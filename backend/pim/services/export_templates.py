"""Export templates for the simplified workflow (2026-12-10).

Three kinds sit side by side in one picker:

* `setup_file`: the built-in VA Product Information Setup File (export.setup_file.COLUMNS).
* `master_file`: the built-in Product Information Master File, one row per SKU (export.master_file.MASTER_COLUMNS).
* `channel:<code>`: an enabled channel (Shopify, Nordstrom, Target+, Walmart). Gaps come from channel readiness;
  the file itself is produced by the channel's own export or package flow.
* saved: an ExportTemplate row the team created from a file they were handed. Its columns use the same source
  language as the setup file, so the same engine exports it.

A gap analysis is always for a template: it lists, per style-color, every column the export would leave blank.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from pim.auth.identity import CurrentUser
from pim.export.master_file import MASTER_COLUMNS, MASTER_FILE_ID, build_master_workbook, gap_rows
from pim.export.setup_file import (
    COLUMNS,
    Column,
    SetupFileResult,
    _load,
    build_setup_workbook,
    column_for_header,
    normalize_header,
    row_values,
)
from pim.models import AssetLink, ExportTemplate, ProductEntity, ProductValue
from pim.models._common import utcnow
from pim.services.metadata import Metadata
from pim.services.readiness import compute_readiness

SETUP_FILE_ID = "setup_file"
CHANNEL_PREFIX = "channel:"

ENTITY_SOURCES: tuple[tuple[str, str], ...] = (
    ("entity:style_number", "Style number"),
    ("entity:color_code", "Color code"),
    ("entity:label", "Product label"),
    ("entity:lifecycle_status", "Lifecycle status"),
    ("entity:launch_date", "Ecomm launch date (product record)"),
    ("entity:family_code", "Family code"),
    ("size_range", "Size range (first to last size)"),
    ("image", "First confirmed image URL"),
    ("family_category", "Category from the family"),
)

_ENTITY_ALIASES: dict[str, str] = {
    "style": "entity:style_number", "style #": "entity:style_number", "style number": "entity:style_number",
    "style no": "entity:style_number", "style_number": "entity:style_number", "parent sku": "entity:style_number",
    "color code": "entity:color_code", "color_code": "entity:color_code", "colour code": "entity:color_code",
    "color": "entity:color_code", "size range": "size_range", "sizes": "size_range", "image": "image",
    "image url": "image", "main image": "image", "style image": "image", "category": "family_category",
    "status": "entity:lifecycle_status", "family": "entity:family_code",
}


@dataclass
class TemplateSpec:
    id: str
    kind: str  # setup_file | master_file | channel | saved
    name: str
    columns: tuple[Column, ...] = ()
    channel_code: str | None = None
    file_format: str = "xlsx"
    description: str | None = None
    row: ExportTemplate | None = None
    key_headers: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "id": self.id, "kind": self.kind, "name": self.name, "channel_code": self.channel_code,
            "file_format": self.file_format, "description": self.description, "key_headers": self.key_headers,
            "columns": [c.to_dict() | {"attribute_code": c.attribute_code} for c in self.columns],
            "created_by": self.row.created_by if self.row else None,
            "created_at": self.row.created_at.isoformat() if self.row else None,
            "last_used_at": self.row.last_used_at.isoformat() if self.row and self.row.last_used_at else None,
            "source_file_name": self.row.source_file_name if self.row else None,
            "editable": self.kind == "saved",
        }


def _setup_spec() -> TemplateSpec:
    # Every setup file column counts for the gap analysis: the team wants to see each one the export would leave blank.
    cols = tuple(Column(c.group, c.header, c.sources, c.aliases, c.width, required=True) for c in COLUMNS)
    return TemplateSpec(SETUP_FILE_ID, "setup_file", "Product Information Setup File", cols,
                        description="The VA setup file layout: group row plus 32 field columns, with a PIM Export Report sheet.")


def _master_spec() -> TemplateSpec:
    return TemplateSpec(MASTER_FILE_ID, "master_file", "Product Information Master File", MASTER_COLUMNS,
                        description="One row per SKU, 88 columns: Full Style Master, setup file fields, ghost flat image "
                                    "and Layer cross-sell, with a PIM Export Report sheet.")


def _channel_spec(meta: Metadata, code: str) -> TemplateSpec | None:
    ch = meta.channels.get(code)
    if ch is None or not ch.enabled:
        return None
    kind_label = {"dtc": "Shopify package", "marketplace": "marketplace feed", "retailer": "retailer feed"}.get(ch.kind, "channel export")
    return TemplateSpec(f"{CHANNEL_PREFIX}{code}", "channel", ch.label, (), channel_code=code,
                        description=f"{ch.label}: gaps come from the channel's required fields; the file is built by its {kind_label}.")


def _saved_spec(row: ExportTemplate) -> TemplateSpec:
    cols = tuple(Column.from_dict(c) for c in (row.columns or []))
    return TemplateSpec(row.id, "saved", row.name, cols, file_format=row.file_format or "xlsx", description=row.description,
                        row=row, key_headers=row.key_headers or {})


def list_templates(session: Session, meta: Metadata) -> list[TemplateSpec]:
    out = [_setup_spec(), _master_spec()]
    for code in sorted(meta.channels, key=lambda c: meta.channels[c].label):
        spec = _channel_spec(meta, code)
        if spec:
            out.append(spec)
    rows = session.execute(select(ExportTemplate).where(ExportTemplate.enabled.is_(True)).order_by(ExportTemplate.name)).scalars().all()
    out.extend(_saved_spec(r) for r in rows)
    return out


def get_template(session: Session, meta: Metadata, template_id: str) -> TemplateSpec | None:
    if template_id == SETUP_FILE_ID:
        return _setup_spec()
    if template_id == MASTER_FILE_ID:
        return _master_spec()
    if template_id.startswith(CHANNEL_PREFIX):
        return _channel_spec(meta, template_id[len(CHANNEL_PREFIX):])
    row = session.get(ExportTemplate, template_id)
    return _saved_spec(row) if row is not None and row.enabled else None


# ---------------------------------------------------------------------------------------------------
# Building a template from a file the team was handed
# ---------------------------------------------------------------------------------------------------
def source_catalog(meta: Metadata, user: CurrentUser) -> list[dict]:
    """Everything a template column can read, for the mapping editor: product record fields, then attributes by group."""
    out = [{"source": s, "label": lbl, "group": "Product record", "group_order": -1} for s, lbl in ENTITY_SOURCES]
    for attr in sorted(meta.attributes.values(), key=lambda a: (meta.groups[a.group_code].sort_order if a.group_code in meta.groups else 999, a.sort_order, a.code)):
        if attr.status == "deprecated" or not attr.level.startswith(("style", "sku")):
            continue
        if not user.can_view_group(attr.group_code):
            continue
        g = meta.groups.get(attr.group_code)
        out.append({"source": f"attr:{attr.code}", "label": attr.label, "group": g.label if g else attr.group_code,
                    "group_order": g.sort_order if g else 999, "level": attr.level, "data_type": attr.data_type,
                    "attribute_code": attr.code})
        if attr.data_type == "reference_entity" and attr.reference_type_code:
            for inner in meta.attributes.values():
                if inner.level == f"ref:{attr.reference_type_code}" and inner.status != "deprecated":
                    out.append({"source": f"ref:{attr.code}.{inner.code}", "label": f"{attr.label}: {inner.label}",
                                "group": g.label if g else attr.group_code, "group_order": g.sort_order if g else 999,
                                "level": attr.level, "data_type": inner.data_type, "attribute_code": attr.code})
    return out


# Names channels use for fields the PIM calls something else.
_COMMON_ALIASES: dict[str, str] = {
    "title": "product_title", "product title": "product_title", "name": "product_name",
    "description": "product_description", "body html": "product_description", "body": "product_description",
    "meta description": "seo_meta_description", "seo description": "seo_meta_description", "keywords": "seo_keywords",
}


def _attr_by_name(meta: Metadata) -> dict[str, str]:
    by: dict[str, str] = {}
    for name, code in _COMMON_ALIASES.items():
        if code in meta.attributes and meta.attributes[code].status != "deprecated":
            by[name] = code
    for attr in meta.attributes.values():
        if attr.status == "deprecated" or not attr.level.startswith(("style", "sku")):
            continue
        for name in (attr.label, attr.code, attr.code.replace("_", " ")):
            by.setdefault(normalize_header(name), attr.code)
    return by


def suggest_columns(meta: Metadata, headers: list[str], groups: list[str | None] | None = None) -> list[dict]:
    """A column per header with the sources the matcher could find: setup file aliases first, then attribute names."""
    names = _attr_by_name(meta)
    out: list[dict] = []
    for i, header in enumerate(headers):
        norm = normalize_header(header)
        sources: list[str] = []
        how = "unmatched"
        setup_col = column_for_header(header)
        if setup_col is not None:
            sources, how = list(setup_col.sources), "setup_file"
        elif norm in _ENTITY_ALIASES:
            sources, how = [_ENTITY_ALIASES[norm]], "product_record"
        elif norm in names:
            sources, how = [f"attr:{names[norm]}"], "attribute"
        else:
            # "SEO Title" -> seo_title, "Product Description (HTML)" -> product description
            squashed = re.sub(r"[^a-z0-9]+", "_", norm).strip("_")
            if squashed in meta.attributes and meta.attributes[squashed].status != "deprecated":
                sources, how = [f"attr:{squashed}"], "attribute"
        out.append({"header": str(header), "group": (groups[i] if groups and i < len(groups) else None) or "",
                    "sources": sources, "required": bool(sources), "width": max(10, min(60, len(str(header)) + 4)),
                    "matched_by": how})
    return out


def validate_columns(meta: Metadata, columns: list[dict]) -> list[Column]:
    cols: list[Column] = []
    seen: set[str] = set()
    for d in columns:
        c = Column.from_dict(d)
        if not c.header:
            raise ValueError("Every column needs a header")
        if c.header in seen:
            raise ValueError(f"Header '{c.header}' appears twice")
        seen.add(c.header)
        for src in c.sources:
            kind, _, arg = src.partition(":")
            if kind == "attr" and arg not in meta.attributes:
                raise ValueError(f"Column '{c.header}': unknown attribute {arg}")
            if kind == "ref":
                ref_attr, _, inner = arg.partition(".")
                if ref_attr not in meta.attributes or inner not in meta.attributes:
                    raise ValueError(f"Column '{c.header}': unknown reference source {arg}")
            if kind == "entity" and arg not in {"style_number", "color_code", "label", "lifecycle_status", "launch_date", "family_code"}:
                raise ValueError(f"Column '{c.header}': unknown product field {arg}")
            if kind not in ("attr", "ref", "entity", "erp") and src not in ("size_range", "image", "family_category"):
                raise ValueError(f"Column '{c.header}': unknown source {src}")
        cols.append(c)
    if not cols:
        raise ValueError("A template needs at least one column")
    return cols


def save_template(session: Session, meta: Metadata, user: CurrentUser, body: dict, row: ExportTemplate | None = None) -> ExportTemplate:
    cols = validate_columns(meta, body.get("columns") or [])
    name = str(body.get("name") or "").strip()
    if not name:
        raise ValueError("Give the template a name")
    fmt = body.get("file_format") or "xlsx"
    if fmt not in ("xlsx", "csv"):
        raise ValueError("file_format must be xlsx or csv")
    if row is None:
        row = ExportTemplate(created_by=user.email)
        session.add(row)
    row.name = name
    row.description = body.get("description") or None
    row.file_format = fmt
    row.columns = [c.to_dict() for c in cols]
    row.key_headers = body.get("key_headers") or {}
    if body.get("source_file_name"):
        row.source_file_name = str(body["source_file_name"])[:300]
    session.flush()
    return row


# ---------------------------------------------------------------------------------------------------
# Gap analysis and export
# ---------------------------------------------------------------------------------------------------
def gap_analysis(session: Session, meta: Metadata, user: CurrentUser, spec: TemplateSpec, ents: list[ProductEntity]) -> dict:
    """Per style-color, the template columns the export would leave blank; per column, how many rows miss it."""
    ents = [e for e in ents if e.level == "style_color"]
    rows: list[dict] = []
    per_column: dict[str, dict] = {}
    if spec.kind == "channel":
        ch = meta.channels[spec.channel_code]  # type: ignore[index]
        # Preload everything compute_readiness needs in a few queries (the same shape as readiness.refresh_snapshots),
        # so a list of thousands does not cost four queries per row.
        ids = [e.id for e in ents]
        styles = {s.id: s for s in session.execute(select(ProductEntity).where(
            ProductEntity.id.in_({e.parent_id for e in ents if e.parent_id}))).scalars()} if ents else {}
        values: dict[str, dict[tuple[str, str], ProductValue]] = {}
        if ids:
            for pv in session.execute(select(ProductValue).where(ProductValue.entity_id.in_(ids + list(styles)))).scalars():
                values.setdefault(pv.entity_id, {})[(pv.attribute_code, pv.channel_code)] = pv
        links: dict[str, list[AssetLink]] = {}
        if ids:
            for lnk in session.execute(select(AssetLink).where(AssetLink.entity_id.in_(ids), AssetLink.status == "confirmed")).scalars():
                links.setdefault(lnk.entity_id, []).append(lnk)
        from pim.services.relationships import broken_links

        broken = broken_links(session, ids)
        for ent in ents:
            style = styles.get(ent.parent_id or "")
            merged = dict(values.get(style.id, {}) if style else {})
            merged.update(values.get(ent.id, {}))
            r = compute_readiness(session, meta, ent, ch, merged, style, links.get(ent.id, []), broken.get(ent.id, []))
            missing = []
            for code in r.missing_attributes:
                attr = meta.attributes.get(code)
                header = attr.label if attr else code
                missing.append({"header": header, "attribute_code": code})
                per_column.setdefault(header, {"header": header, "attribute_code": code, "missing": 0, "required": True})["missing"] += 1
            for shot in r.missing_shots:
                header = f"Image: {meta.shot_types[shot].label if shot in meta.shot_types else shot}"
                missing.append({"header": header, "attribute_code": None})
                per_column.setdefault(header, {"header": header, "attribute_code": None, "missing": 0, "required": True})["missing"] += 1
            rows.append({"entity_id": ent.id, "style_number": ent.style_number, "color_code": ent.color_code, "label": ent.label,
                         "missing": missing, "eligible": r.eligible, "ready": r.ready, "reasons": r.reasons, "invalid": r.invalid})
    elif spec.kind == "master_file":
        # One row per SKU: a style-color has a gap in a column when any of its SKU rows would leave it blank.
        for c in spec.columns:
            if c.required:
                per_column[c.header] = {"header": c.header, "attribute_code": c.attribute_code, "missing": 0, "required": True}
        gaps = gap_rows(session, meta, user, ents, spec.columns)
        for ent in ents:
            missing = [{"header": c.header, "attribute_code": c.attribute_code} for c in gaps.get(ent.id, [])]
            for m in missing:
                per_column[m["header"]]["missing"] += 1
            rows.append({"entity_id": ent.id, "style_number": ent.style_number, "color_code": ent.color_code, "label": ent.label,
                         "missing": missing, "eligible": True, "ready": not missing, "reasons": [], "invalid": []})
    else:
        checked = [c for c in spec.columns if c.required]
        for c in checked:
            per_column[c.header] = {"header": c.header, "attribute_code": c.attribute_code, "missing": 0, "required": True}
        ctx = _load(session, meta, user, ents, spec.columns)
        for ent in ents:
            vals = row_values(ctx, ent, spec.columns)
            missing = [{"header": c.header, "attribute_code": c.attribute_code} for c in checked if vals.get(c.header) is None]
            for m in missing:
                per_column[m["header"]]["missing"] += 1
            rows.append({"entity_id": ent.id, "style_number": ent.style_number, "color_code": ent.color_code, "label": ent.label,
                         "missing": missing, "eligible": True, "ready": not missing, "reasons": [], "invalid": []})
    columns = sorted(per_column.values(), key=lambda c: (-c["missing"], c["header"]))
    return {
        "template": spec.as_dict(),
        "rows": rows,
        "columns": columns,
        "total_rows": len(rows),
        "rows_with_gaps": sum(1 for r in rows if r["missing"]),
        "rows_ready": sum(1 for r in rows if r["ready"]),
        "cells_missing": sum(len(r["missing"]) for r in rows),
        "computed_at": utcnow().isoformat(),
    }


_FORMULA_START = re.compile(r"^[=@]|^[+-](?![0-9.\s]|$)|^[\t\r]")


def _csv_value(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    text = str(v)
    if _FORMULA_START.match(text):
        # Excel runs a CSV cell that starts with = @ + or - as a formula. A leading apostrophe keeps it as text.
        # Plain signed numbers such as -3 or +2.5 are left alone.
        return "'" + text
    return text


def build_csv(session: Session, meta: Metadata, user: CurrentUser, spec: TemplateSpec, ents: list[ProductEntity], title: str) -> SetupFileResult:
    ents = [e for e in ents if e.level == "style_color"]
    ctx = _load(session, meta, user, ents, spec.columns)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([_csv_value(c.header) for c in spec.columns])
    from pim.export.setup_file import RowReport

    reports: list[RowReport] = []
    for n, ent in enumerate(ents, start=2):
        vals = row_values(ctx, ent, spec.columns)
        out = []
        rep = RowReport(row=n, style=ent.style_number, color=ent.color_code or "")
        for c in spec.columns:
            if "entity:style_number" in c.sources:
                out.append(ent.style_number)
            elif "entity:color_code" in c.sources:
                out.append(ent.color_code or "")
            else:
                v = vals.get(c.header)
                (rep.filled if v is not None else rep.blank).append(c.header)
                out.append(_csv_value(v))
        w.writerow(out)
        reports.append(rep)
    content = buf.getvalue().encode("utf-8-sig")
    return SetupFileResult(content, f"{title}_{utcnow().strftime('%Y%m%d')}.csv", reports, {})


def export_file(session: Session, meta: Metadata, user: CurrentUser, spec: TemplateSpec, ents: list[ProductEntity],
                title: str) -> SetupFileResult:
    if spec.kind == "channel":
        raise ValueError("A channel template is exported by its channel: build the package or run the export from the work list")
    if spec.file_format == "csv":
        return build_csv(session, meta, user, spec, ents, title)
    if spec.kind == "master_file":
        return build_master_workbook(session, meta, user, ents, title=title, columns=spec.columns)
    if spec.kind == "setup_file":
        return build_setup_workbook(session, meta, user, ents, title=title)
    return build_setup_workbook(session, meta, user, ents, title=title, columns=spec.columns, sheet_title=spec.name)

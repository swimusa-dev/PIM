"""Work lists: the front door of the simplified workflow (2026-12-10).

A user uploads a file (or pastes a list) of identifiers the ERP already knows: style numbers, style-color codes,
SKUs or UPCs. The service resolves every line to style-colors (a UPC or SKU rolls up to its style-color; a bare style
number brings every color), loads any other columns in the file as approved PIM values, and keeps the list so the
grid, the gap analysis and the export all work on the same set.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from pim.auth.identity import CurrentUser
from pim.export.setup_file import column_for_header, normalize_header
from pim.imports.parsers import ParsedFile, parse_upload
from pim.models import ColumnMapChoice, IdentifierAlias, ProductEntity, ReferenceEntity, WorkList
from pim.models._common import utcnow
from pim.normalization.core import normalize_identifier
from pim.services.metadata import Metadata
from pim.services.readiness import refresh_snapshots
from pim.services.values import ValueError_, coerce, erp_fillable, new_change_set, set_value

STYLE_HEADERS = {"style", "style #", "style#", "style number", "style no", "style no.", "style_number", "stylenumber", "style code"}
COLOR_HEADERS = {"color code", "color_code", "colorcode", "colour code", "color cd", "clr code"}
LOOSE_COLOR_HEADERS = {"color", "colour"}  # used only when no explicit color code column exists
UPC_HEADERS = {"upc", "upc code", "upc #", "gtin", "ean", "barcode", "bar code", "upc/ean"}
SKU_HEADERS = {"sku", "sku #", "sku number", "variant sku", "sku code", "item", "item number"}
STYLE_COLOR_HEADERS = {"style color", "style-color", "style_color", "style/color", "parent sku", "stylecolor", "style color code"}

MAX_LINES = 20_000


class WorkListError(Exception):
    pass


@dataclass
class _Lookup:
    """One batch of alias lookups; every identifier kind resolves to style-color entities."""

    session: Session
    user: CurrentUser
    by_type: dict[str, dict[str, list[ProductEntity]]] = field(default_factory=dict)  # alias type -> normalized -> style-colors
    styles: dict[str, list[ProductEntity]] = field(default_factory=dict)  # style number -> its style-colors
    entities: dict[str, ProductEntity] = field(default_factory=dict)

    def _lift(self, ent: ProductEntity) -> ProductEntity | None:
        cur = ent
        while cur is not None and cur.level != "style_color":
            if cur.level == "style":
                return None
            cur = self.session.get(ProductEntity, cur.parent_id) if cur.parent_id else None
        return cur

    def _keep(self, ent: ProductEntity | None) -> ProductEntity | None:
        if ent is None or ent.level != "style_color" or not self.user.in_brand_scope(ent.brand_scopes or []):
            return None
        self.entities.setdefault(ent.id, ent)
        return ent

    def load_aliases(self, alias_type: str, values: set[str]) -> None:
        norms = {normalize_identifier(v) for v in values if v}
        norms.discard("")
        if not norms:
            return
        table = self.by_type.setdefault(alias_type, {})
        rows = self.session.execute(select(IdentifierAlias).where(IdentifierAlias.alias_type == alias_type,
                                                                  IdentifierAlias.normalized.in_(list(norms)))).scalars().all()
        for a in rows:
            ent = self.session.get(ProductEntity, a.entity_id)
            lifted = self._keep(self._lift(ent)) if ent else None
            if lifted and lifted not in table.setdefault(a.normalized, []):
                table[a.normalized].append(lifted)
        # Fall back to the entity columns for identifiers the alias table does not hold (older loads).
        missing = norms - set(table)
        if not missing:
            return
        if alias_type == "upc":
            col = ProductEntity.upc
        elif alias_type == "sku":
            col = ProductEntity.sku
        else:
            return
        # Stored SKUs keep their dashes, so compare on the normalized form on both sides.
        for e in self.session.execute(select(ProductEntity).where(col.isnot(None),
                                                                  func.upper(func.regexp_replace(col, "[^A-Za-z0-9]", "", "g")).in_(list(missing)))).scalars():
            lifted = self._keep(self._lift(e))
            if lifted:
                table.setdefault(normalize_identifier(getattr(e, alias_type)), []).append(lifted)

    def load_styles(self, styles: set[str]) -> None:
        wanted = {s.strip() for s in styles if s and s.strip()}
        if not wanted:
            return
        norm_map = {normalize_identifier(s): s for s in wanted}
        ents = self.session.execute(select(ProductEntity).where(ProductEntity.level == "style_color",
                                                                ProductEntity.style_number.in_(list(wanted) + list(norm_map)))
                                    .order_by(ProductEntity.style_number, ProductEntity.color_code)).scalars().all()
        for e in ents:
            if self._keep(e):
                self.styles.setdefault(normalize_identifier(e.style_number), []).append(e)

    def style(self, style: str, color: str | None) -> list[ProductEntity]:
        lst = self.styles.get(normalize_identifier(style), [])
        if color:
            c = normalize_identifier(color)
            return [e for e in lst if normalize_identifier(e.color_code) == c]
        return lst

    def alias(self, alias_type: str, value: str) -> list[ProductEntity]:
        return self.by_type.get(alias_type, {}).get(normalize_identifier(value), [])


def _kind_of_free_identifier(value: str) -> str:
    """A pasted line with no header: 12 to 14 digits is a UPC, a dash or slash means style-color or SKU, else a style."""
    v = value.strip()
    digits = re.sub(r"\D", "", v)
    if v.isdigit() and 12 <= len(v) <= 14:
        return "upc"
    if re.search(r"[\s\-/]", v):
        return "style_color" if len(re.split(r"[\s\-/]+", v)) == 2 else "sku"
    return "style" if not (digits == v and len(v) >= 12) else "upc"


def split_style_color(value: str) -> tuple[str, str | None]:
    parts = re.split(r"[\s\-/]+", value.strip(), maxsplit=1)
    return parts[0], (parts[1].strip().upper() if len(parts) > 1 and parts[1].strip() else None)


@dataclass
class KeyColumns:
    style: str | None = None
    color: str | None = None
    upc: str | None = None
    sku: str | None = None
    style_color: str | None = None
    free: str | None = None  # a one-column file with no recognizable header

    @property
    def any(self) -> bool:
        return any((self.style, self.upc, self.sku, self.style_color, self.free))

    def names(self) -> set[str]:
        return {n for n in (self.style, self.color, self.upc, self.sku, self.style_color, self.free) if n}


def detect_key_columns(headers: list[str]) -> KeyColumns:
    k = KeyColumns()
    for h in headers:
        n = normalize_header(h)
        if n in STYLE_HEADERS and not k.style:
            k.style = h
        elif n in COLOR_HEADERS and not k.color:
            k.color = h
        elif n in UPC_HEADERS and not k.upc:
            k.upc = h
        elif n in SKU_HEADERS and not k.sku:
            k.sku = h
        elif n in STYLE_COLOR_HEADERS and not k.style_color:
            k.style_color = h
    if k.style and not k.color:
        k.color = next((h for h in headers if normalize_header(h) in LOOSE_COLOR_HEADERS), None)
    if not k.any and len(headers) == 1:
        k.free = headers[0]
    return k


def parse_lines(text: str) -> ParsedFile:
    """A pasted list, one identifier per line (or comma separated), becomes a one-column file."""
    items = [s.strip() for s in re.split(r"[\n,;]+", text or "") if s.strip()]
    return ParsedFile(name="pasted", sheet=None, header_row=0, group_header_row=None, data_start_row=1,
                      columns=[], rows=[{"Identifier": s} for s in items])


@dataclass
class Resolution:
    line: int
    value: str
    kind: str
    entities: list[ProductEntity] = field(default_factory=list)
    reason: str | None = None


def resolve_rows(session: Session, user: CurrentUser, parsed: ParsedFile, keys: KeyColumns) -> list[Resolution]:
    lk = _Lookup(session, user)
    rows = parsed.rows[:MAX_LINES]
    upcs, skus, styles = set(), set(), set()
    plan: list[tuple[int, str, str, str | None]] = []  # (line, kind, value, color)
    for i, row in enumerate(rows, start=parsed.data_start_row):
        def get(h: str | None, row: dict[str, str] = row) -> str:
            return (row.get(h) or "").strip() if h else ""

        if keys.free:
            v = get(keys.free)
            if not v:
                continue
            kind = _kind_of_free_identifier(v)
            if kind == "style_color":
                s, c = split_style_color(v)
                plan.append((i, "style", s, c))
                styles.add(s)
            elif kind == "sku":
                plan.append((i, "sku", v, None))
                skus.add(v)
            elif kind == "upc":
                plan.append((i, "upc", v, None))
                upcs.add(v)
            else:
                plan.append((i, "style", v, None))
                styles.add(v)
            continue
        if keys.upc and get(keys.upc):
            plan.append((i, "upc", get(keys.upc), None))
            upcs.add(get(keys.upc))
        elif keys.sku and get(keys.sku):
            plan.append((i, "sku", get(keys.sku), None))
            skus.add(get(keys.sku))
        elif keys.style_color and get(keys.style_color):
            s, c = split_style_color(get(keys.style_color))
            plan.append((i, "style", s, c))
            styles.add(s)
        elif keys.style and get(keys.style):
            plan.append((i, "style", get(keys.style), get(keys.color) or None))
            styles.add(get(keys.style))
        else:
            plan.append((i, "none", "", None))
    lk.load_aliases("upc", upcs)
    lk.load_aliases("sku", skus)
    lk.load_styles(styles)
    out: list[Resolution] = []
    for line, kind, value, color in plan:
        if kind == "none":
            out.append(Resolution(line, "", kind, reason="No style number, SKU or UPC on this line"))
            continue
        if kind == "style":
            ents = lk.style(value, color)
            shown = f"{value}-{color}" if color else value
            if not ents:
                reason = ("Style is in the PIM but not that color code" if color and lk.style(value, None)
                          else "Not in the PIM (not loaded from Blue Cherry, or outside your brand scope)")
            else:
                reason = None
            out.append(Resolution(line, shown, "style_color" if color else "style", ents, reason))
        else:
            ents = lk.alias(kind, value)
            out.append(Resolution(line, value, kind, ents, None if ents else f"{kind.upper()} not in the PIM"))
    return out


# ---------------------------------------------------------------------------------------------------
# Loading the other columns of the upload as PIM values
# ---------------------------------------------------------------------------------------------------
def _attribute_names(meta: Metadata) -> dict[str, str]:
    names: dict[str, str] = {}
    for attr in meta.attributes.values():
        if attr.status == "deprecated" or attr.level not in ("style", "style_color", "sku"):
            continue
        for name in (attr.label, attr.code, attr.code.replace("_", " ")):
            names.setdefault(normalize_header(name), attr.code)
    return names


def _auto_code(meta: Metadata, header: str, names: dict[str, str]) -> str | None:
    """The PIM field a header most likely means: a setup file column or alias first, then an attribute label or code."""
    col = column_for_header(header)
    if col is not None:
        for src in col.sources:  # the first live attribute the setup file column reads (Fit Details -> bullet points)
            code = src[5:] if src.startswith("attr:") else None
            if code and code in meta.attributes and meta.attributes[code].status != "deprecated":
                return code
        if any(src.startswith(("ref:", "size_range", "image", "family_category")) for src in col.sources):
            return None  # a field on a Fabric or Print record, or one the PIM works out: never loaded from a cell
    n = normalize_header(header)
    code = names.get(n) or (n.replace(" ", "_") if n.replace(" ", "_") in meta.attributes else None)
    return code if code in meta.attributes and meta.attributes[code].status != "deprecated" else None


def _norm(value: object) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value).lower())


class UploadValues:
    """Turns a cell as a person typed it into what set_value takes: an option matched by its code or label, a Fabric or
    Print matched by its record's code or name. Anything that does not match raises with a message for that cell."""

    def __init__(self, session: Session, meta: Metadata) -> None:
        self.session, self.meta = session, meta
        self._options: dict[str, dict[str, str]] = {}
        self._refs: dict[str, dict[str, str]] = {}

    def _option_index(self, list_code: str | None) -> dict[str, str]:
        key = list_code or ""
        if key not in self._options:
            lst = self.meta.option_lists.get(key)
            idx: dict[str, str] = {}
            for v in (lst.values if lst else []):
                idx.setdefault(_norm(v.code), v.code)
                idx.setdefault(_norm(v.label), v.code)
            self._options[key] = idx
        return self._options[key]

    def _ref_index(self, type_code: str) -> dict[str, str]:
        if type_code not in self._refs:
            idx: dict[str, str] = {}
            for r in self.session.execute(select(ReferenceEntity).where(ReferenceEntity.type_code == type_code)).scalars():
                idx.setdefault(_norm(r.code), r.id)
                idx.setdefault(_norm(r.label), r.id)
            self._refs[type_code] = idx
        return self._refs[type_code]

    def _option(self, attr, raw: str) -> str:  # noqa: ANN001
        idx = self._option_index(attr.option_list_code)
        if not idx:
            return raw
        code = idx.get(_norm(raw))
        if code is None:
            raise ValueError_(f"'{raw}' is not one of the {attr.label} options")
        return code

    def resolve(self, attr, raw: str):  # noqa: ANN001, ANN201
        if attr.data_type == "single_select":
            return self._option(attr, raw)
        if attr.data_type == "multi_select":
            return [self._option(attr, p.strip()) for p in re.split(r"[,;|\n]", raw) if p.strip()]
        if attr.data_type == "reference_entity" and attr.reference_type_code:
            ref = self._ref_index(attr.reference_type_code).get(_norm(raw))
            if ref is None:
                rt = self.meta.reference_types.get(attr.reference_type_code)
                raise ValueError_(f"No {rt.label if rt else attr.reference_type_code} record named '{raw}'. Add it under Reference data")
            return ref
        return raw

    def check(self, attr, raw: str) -> str | None:  # noqa: ANN001
        try:
            coerce(self.meta, attr, self.resolve(attr, raw))
        except ValueError_ as exc:
            return str(exc)
        return None


_DERIVED = {
    "size_range": "From the style-color's sizes",
    "image": "From the confirmed main image in Air",
    "family_category": "From the product family",
}


def loadable_attributes(meta: Metadata, user: CurrentUser) -> list[dict]:
    """The fields a person can pick for a file column, at style or style-color level: the groups they can edit, then
    the Blue Cherry fields an upload may fill where Blue Cherry is blank."""
    out = []
    for a in meta.attributes.values():
        g = meta.groups.get(a.group_code)
        if a.status == "deprecated" or a.level not in ("style", "style_color"):
            continue
        if a.is_erp or (g and g.read_only):
            if not erp_fillable(meta, user, a):
                continue
        elif not user.can_edit_group(a.group_code):
            continue
        erp = a.is_erp or bool(g and g.read_only)
        out.append({"code": a.code, "label": a.label, "group": "Blue Cherry (fills blanks only)" if erp else (g.label if g else a.group_code),
                    "level": a.level, "data_type": a.data_type,
                    "_order": (10_000 if erp else (g.sort_order if g else 999), a.sort_order, a.code)})
    out.sort(key=lambda x: x.pop("_order"))
    return out


def saved_choices(session: Session, user: CurrentUser) -> dict[str, str]:
    rows = session.execute(select(ColumnMapChoice).where(ColumnMapChoice.email == user.email.lower())).scalars()
    return {r.header_key: r.attribute_code for r in rows}


def save_choices(session: Session, user: CurrentUser, column_map: dict[str, str]) -> None:
    """Remember the person's own picks so the next file with the same headers maps the same way."""
    existing = {r.header_key: r for r in session.execute(
        select(ColumnMapChoice).where(ColumnMapChoice.email == user.email.lower())).scalars()}
    for header, code in column_map.items():
        key = normalize_header(header)
        if not key:
            continue
        row = existing.get(key)
        if row is None:
            session.add(ColumnMapChoice(email=user.email.lower(), header_key=key, attribute_code=code or ""))
        else:
            row.attribute_code = code or ""


def plan_columns(session: Session, meta: Metadata, user: CurrentUser, parsed: ParsedFile, keys: KeyColumns,
                 column_map: dict[str, str] | None = None) -> list[dict]:
    """What the upload will do with every column of the file, and why. `column_map` holds the person's own picks for
    this upload (header -> attribute code, "" to leave a column out); their saved picks come next, then the automatic
    match. Every value a loadable column holds is checked the way the load will check it."""
    names = _attribute_names(meta)
    saved = saved_choices(session, user)
    values = UploadValues(session, meta)
    key_names = keys.names()
    used: set[str] = set()
    out: list[dict] = []
    for col in parsed.columns:
        h = col.name
        cells = [(r.get(h) or "").strip() for r in parsed.rows]
        filled = [c for c in cells if c]
        plan = {"header": h, "group": col.group, "samples": list(dict.fromkeys(filled))[:3], "filled": len(filled),
                "rows": len(cells), "status": "unmapped", "attribute_code": None, "attribute_label": None,
                "matched_by": None, "reason": None, "ok": 0, "invalid": 0, "invalid_samples": [], "erp_fill": False}
        out.append(plan)
        if h in key_names:
            plan.update(status="key", reason="Identifies the product")
            continue
        key = normalize_header(h)
        if column_map is not None and h in column_map:
            code, how = (column_map[h] or None), "you"
        elif key in saved:
            code, how = (saved[key] or None), "saved"
        else:
            code, how = _auto_code(meta, h, names), "auto"
        plan["matched_by"] = how if code or how != "auto" else None
        if code is None:
            if how != "auto":
                plan.update(status="skipped", reason="Left out: you chose not to load this column")
                continue
            if not filled:
                plan.update(status="empty", reason="Blank in every row")
                continue
            sc = column_for_header(h)
            derived = next((_DERIVED[x] for x in (sc.sources if sc else ()) if x in _DERIVED), None)
            ref = next((x for x in (sc.sources if sc else ()) if x.startswith("ref:")), None)
            if derived:
                plan.update(status="derived", reason=derived)
            elif ref:
                attr_code, inner = ref[4:].split(".", 1)
                a = meta.attributes.get(attr_code)
                ia = meta.attributes.get(inner)
                plan.update(status="reference_record",
                            reason=f"Lives on the {a.label if a else attr_code} record ({ia.label if ia else inner}). "
                                   "Edit it once on that record under Reference data")
            else:
                plan.update(status="unmapped", reason="No PIM field matches this header. Pick one, or leave it out")
            continue
        attr = meta.attributes.get(code)
        if attr is None or attr.status == "deprecated":
            plan.update(status="unmapped", reason=f"The field {code} no longer exists. Pick another")
            continue
        plan.update(attribute_code=code, attribute_label=attr.label)
        group = meta.groups.get(attr.group_code)
        if code in used:
            plan.update(status="duplicate", reason=f"Another column already loads {attr.label}")
            continue
        erp_owned = attr.is_erp or bool(group and group.read_only)
        if erp_owned and not erp_fillable(meta, user, attr):
            plan.update(status="erp", reason="Owned by Blue Cherry and not filled from a file")
            continue
        if attr.level not in ("style", "style_color"):
            plan.update(status="sku", reason="Size-level field: load it from a file with a SKU or UPC on each row")
            continue
        if not erp_owned and not user.can_edit_group(attr.group_code):
            plan.update(status="no_rights", reason=f"You have no edit rights on {group.label if group else attr.group_code}")
            continue
        used.add(code)
        plan["status"] = "load" if filled else "empty"
        if erp_owned:
            plan["erp_fill"] = True
            plan["reason"] = ("Fills only where Blue Cherry is blank. A Blue Cherry value is kept, and one added in Blue "
                              "Cherry later replaces the file's value")
        if not filled:
            plan["reason"] = "Blank in every row"
        errors: dict[str, str | None] = {}
        for c in filled:
            if c not in errors:
                errors[c] = values.check(attr, c)
            if errors[c] is None:
                plan["ok"] += 1
            else:
                plan["invalid"] += 1
        plan["invalid_samples"] = [{"value": v[:120], "error": e} for v, e in errors.items() if e][:3]
    return out


def load_values(session: Session, meta: Metadata, user: CurrentUser, parsed: ParsedFile, resolutions: list[Resolution],
                mapping: dict[str, str], source_ref: str, description: str) -> tuple[list[dict], int, str | None]:
    """Write the upload's values as approved import values. Returns per-column counts, the total, and the change set id."""
    if not mapping:
        return [], 0, None
    cs = new_change_set(session, "import", user.email, description, source_ref=source_ref)
    values = UploadValues(session, meta)
    counts = {h: {"header": h, "attribute_code": code, "written": 0, "unchanged": 0, "kept_erp": 0, "rejected": 0, "reasons": []}
              for h, code in mapping.items()}
    first_row_note = "style-level field: the first row of each style sets it; later rows of that style with a different value were ignored"
    rows_by_line = {i: r for i, r in enumerate(parsed.rows[:MAX_LINES], start=parsed.data_start_row)}
    touched: dict[str, ProductEntity] = {}
    styles: dict[str, ProductEntity] = {}
    written_styles: set[tuple[str, str]] = set()
    style_values: dict[tuple[str, str], str] = {}
    total = 0
    for res in resolutions:
        row = rows_by_line.get(res.line)
        if not row or not res.entities:
            continue
        for header, code in mapping.items():
            raw = (row.get(header) or "").strip()
            if raw == "":
                continue
            attr = meta.attributes[code]
            c = counts[header]
            targets: list[ProductEntity] = []
            if attr.level == "style_color":
                targets = res.entities
            elif attr.level == "style":
                for e in res.entities:
                    if not e.parent_id:
                        continue
                    if (e.parent_id, code) in written_styles:
                        if style_values.get((e.parent_id, code)) != raw:
                            c["rejected"] += 1
                            if first_row_note not in c["reasons"]:
                                c["reasons"].append(first_row_note)
                        continue
                    st = styles.get(e.parent_id) or session.get(ProductEntity, e.parent_id)
                    if st is not None:
                        styles[e.parent_id] = st
                        targets.append(st)
                        written_styles.add((e.parent_id, code))
                        style_values[(e.parent_id, code)] = raw
            else:
                c["rejected"] += 1
                if "size-level attribute; load it with a SKU import" not in c["reasons"]:
                    c["reasons"].append("size-level attribute; load it with a SKU import")
                continue
            if not targets:
                continue
            try:
                typed = values.resolve(attr, raw)
            except ValueError_ as exc:
                c["rejected"] += len(targets)
                if str(exc) not in c["reasons"] and len(c["reasons"]) < 5:
                    c["reasons"].append(str(exc))
                continue
            for t in targets:
                out = set_value(session, meta, user, t, attr, typed, source_type="import", source_ref=source_ref, change_set=cs,
                                approval_state="approved", confirmed=True, fill_erp_blank=True)
                if out.outcome == "approved":
                    c["written"] += 1
                    total += 1
                    touched[t.id] = t
                elif out.outcome == "unchanged":
                    c["unchanged"] += 1
                elif out.outcome == "kept":
                    c["kept_erp"] += 1
                else:
                    c["rejected"] += 1
                    if out.message and out.message not in c["reasons"]:
                        c["reasons"].append(out.message)
    session.flush()
    if touched:
        scs = [e for e in touched.values() if e.level == "style_color"]
        for e in touched.values():
            if e.level == "style":
                scs.extend(session.execute(select(ProductEntity).where(ProductEntity.parent_id == e.id,
                                                                       ProductEntity.level == "style_color")).scalars())
        refresh_snapshots(session, meta, list({e.id: e for e in scs}.values()))
    return list(counts.values()), total, cs.id


# ---------------------------------------------------------------------------------------------------
# Creating and reading work lists
# ---------------------------------------------------------------------------------------------------
CONFIRM_MESSAGE = ("The file has columns that would load into the PIM as approved values. Confirm that every value in "
                   "the file is approved, or remove those columns and upload the identifiers alone")


def read_upload(file_name: str, content: bytes) -> tuple[ParsedFile, KeyColumns]:
    try:
        parsed_all = parse_upload(file_name, content)
    except ValueError as exc:
        raise WorkListError(str(exc)) from exc
    parsed = next((p for p in parsed_all if p.rows), parsed_all[0] if parsed_all else None)
    if parsed is None:
        raise WorkListError("The file has no rows")
    keys = detect_key_columns([c.name for c in parsed.columns])
    if not keys.any:
        raise WorkListError("Could not find an identifier column: the file needs a Style #, Style-Color, SKU or UPC column")
    return parsed, keys


def preview_upload(session: Session, meta: Metadata, user: CurrentUser, file_name: str, content: bytes,
                   column_map: dict[str, str] | None = None) -> dict:
    """The mapping step: what each column of the file would load, checked value by value, before anything is written."""
    parsed, keys = read_upload(file_name, content)
    columns = plan_columns(session, meta, user, parsed, keys, column_map)
    return {"file_name": file_name, "sheet": parsed.sheet, "header_row": parsed.header_row, "rows": len(parsed.rows),
            "keys": {k: v for k, v in (("style", keys.style), ("color", keys.color), ("style_color", keys.style_color),
                                       ("sku", keys.sku), ("upc", keys.upc)) if v},
            "columns": columns, "choices": loadable_attributes(meta, user),
            "needs_confirmation": any(c["status"] == "load" for c in columns)}


def create_work_list(session: Session, meta: Metadata, user: CurrentUser, *, name: str | None = None,
                     file_name: str | None = None, content: bytes | None = None, text: str | None = None,
                     approve_all: bool = False, column_map: dict[str, str] | None = None) -> WorkList:
    """`approve_all` is the uploader's confirmation that every value column in the file lands approved. Without it a
    file that carries value columns is refused before anything is written. `column_map` holds the person's picks from
    the mapping step (header -> attribute code, "" to leave a column out); they are remembered for the next upload."""
    plans: list[dict] | None = None
    if content is not None and file_name:
        parsed, keys = read_upload(file_name, content)
        headers = [c.name for c in parsed.columns]
        plans = plan_columns(session, meta, user, parsed, keys, column_map)
        if not approve_all and any(p["status"] == "load" for p in plans):
            raise WorkListError(CONFIRM_MESSAGE)
    elif text and text.strip():
        parsed = parse_lines(text)
        headers = ["Identifier"]
        keys = KeyColumns(free="Identifier")
        file_name = None
    else:
        raise WorkListError("Upload a file or paste a list of style numbers, SKUs or UPCs")
    if not parsed.rows:
        raise WorkListError("The file has a header but no rows")
    if len(parsed.rows) > MAX_LINES:
        raise WorkListError(f"The list has more than {MAX_LINES:,} lines; split it")

    resolutions = resolve_rows(session, user, parsed, keys)
    ordered: dict[str, ProductEntity] = {}
    for r in resolutions:
        for e in r.entities:
            ordered.setdefault(e.id, e)
    wl = WorkList(name=(name or "").strip() or (file_name or f"List of {utcnow():%Y-%m-%d %H:%M}"), created_by=user.email,
                  source_file_name=file_name, entity_ids=list(ordered), lines=len(resolutions),
                  unmatched=[{"line": r.line, "value": r.value, "reason": r.reason} for r in resolutions if not r.entities],
                  key_kinds=sorted({r.kind for r in resolutions if r.entities}))
    session.add(wl)
    session.flush()
    if plans is None:
        mapping, skipped = {}, []
    else:
        mapping = {p["header"]: p["attribute_code"] for p in plans if p["status"] == "load"}
        skipped = [p["header"] for p in plans if p["status"] not in ("key", "load", "empty")]
        if column_map:
            valid = {h: c for h, c in column_map.items() if h in headers and (not c or c in meta.attributes)}
            save_choices(session, user, valid)
    loaded, total, cs_id = load_values(session, meta, user, parsed, resolutions, mapping, f"worklist:{wl.id}",
                                       f"Work list upload {file_name or 'pasted list'}")
    wl.loaded_columns, wl.skipped_columns, wl.values_written, wl.change_set_id = loaded, skipped, total, cs_id
    session.flush()
    return wl


def work_list_dict(wl: WorkList) -> dict:
    return {
        "id": wl.id, "name": wl.name, "created_by": wl.created_by, "created_at": wl.created_at.isoformat(),
        "updated_at": wl.updated_at.isoformat(), "source_file_name": wl.source_file_name,
        "entity_ids": wl.entity_ids or [], "matched": len(wl.entity_ids or []), "lines": wl.lines,
        "unmatched": wl.unmatched or [], "key_kinds": wl.key_kinds or [], "loaded_columns": wl.loaded_columns or [],
        "skipped_columns": wl.skipped_columns or [], "values_written": wl.values_written, "change_set_id": wl.change_set_id,
        "template_id": wl.template_id, "last_exported_at": wl.last_exported_at.isoformat() if wl.last_exported_at else None,
    }


def entities_of(session: Session, user: CurrentUser, wl: WorkList) -> list[ProductEntity]:
    ids = list(wl.entity_ids or [])
    if not ids:
        return []
    by_id = {e.id: e for e in session.execute(select(ProductEntity).where(ProductEntity.id.in_(ids))).scalars()}
    return [by_id[i] for i in ids if i in by_id and user.in_brand_scope(by_id[i].brand_scopes or [])]


def add_identifiers(session: Session, meta: Metadata, user: CurrentUser, wl: WorkList, text: str) -> WorkList:
    """Append pasted identifiers to an existing list."""
    parsed = parse_lines(text)
    resolutions = resolve_rows(session, user, parsed, KeyColumns(free="Identifier"))
    ids = list(wl.entity_ids or [])
    for r in resolutions:
        for e in r.entities:
            if e.id not in ids:
                ids.append(e.id)
    wl.entity_ids = ids
    wl.lines = (wl.lines or 0) + len(resolutions)
    wl.unmatched = list(wl.unmatched or []) + [{"line": 0, "value": r.value, "reason": r.reason} for r in resolutions if not r.entities]
    wl.key_kinds = sorted(set(wl.key_kinds or []) | {r.kind for r in resolutions if r.entities})
    session.flush()
    return wl


def remove_entities(wl: WorkList, entity_ids: list[str]) -> WorkList:
    drop = set(entity_ids)
    wl.entity_ids = [i for i in (wl.entity_ids or []) if i not in drop]
    return wl


__all__: list[str] = [
    "KeyColumns", "Resolution", "WorkListError", "add_identifiers", "create_work_list", "detect_key_columns",
    "entities_of", "plan_columns", "preview_upload", "remove_entities", "resolve_rows", "work_list_dict",
]

"""Product Information Master File export (2026-12-14).

The Master File is the one product file e-commerce works from: one row per SKU (style, color, size), 88 columns that
join the Full Style Master (Blue Cherry), the Product Information Setup File, the ghost flat image from Air, and the
Layer cross-sell columns. The header row and order follow `Product_Information_Master_File.xlsx` exactly; the group
row above it names where each column comes from, the way the file's own legend does.

Columns read the same sources the setup file does (see `setup_file.Column`), plus a few that only make sense per SKU:

  sku_key                 STYLE-COLOR-SIZE, the file's own formula (concat style#, "-", color code, "-", size)
  sku:<field>             a field of the SKU record (upc, size, sku)
  image:<shot type>       the first confirmed image of that shot type (Air)
  related:<type>          the style-colors linked by a DM-13 relationship, comma separated
  weight_uom              the Weight attribute's unit, upper case, when the SKU has a weight
  weight_grams            the Weight attribute converted to grams

A column whose attribute the PIM does not define yet comes out blank, and the PIM Export Report names it, so the file
keeps its full layout while the gaps are closed (see docs/master-file-gaps.md).
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy import select
from sqlalchemy.orm import Session

from pim.auth.identity import CurrentUser
from pim.export.setup_file import (
    TEAL,
    Column,
    RowReport,
    SetupFileResult,
    _Context,
    _display,
    _load,
    _resolve,
    _usable,
    _write_report,
    is_blank,
    missing_attributes,
)
from pim.models import Asset, AssetLink, ProductEntity
from pim.models._common import utcnow
from pim.services.metadata import Metadata

MASTER_FILE_ID = "master_file"
SHEET_TITLE = "Sheet1"

# Group row labels: the file's legend, one per source.
FORMULA = "Formula"
AIR = "Air (ghost flat)"
STYLE_MASTER = "Full Style Master"
SETUP = "Product Info Setup File"
LAYER = "Layer app"

_LB_TO_G = 453.59237
_UNIT_TO_G = {"lb": _LB_TO_G, "lbs": _LB_TO_G, "oz": 28.349523125, "g": 1.0, "kg": 1000.0}


def _c(group: str, header: str, sources: tuple[str, ...], width: float = 14, required: bool = True,
       aliases: tuple[str, ...] = ()) -> Column:
    return Column(group, header, sources, aliases, width, required)


# Columns checked for gaps (`required`) are the ones the PIM can fill today or once the attribute exists. The Layer
# columns are not: Layer owns cross-sell data (D-09), so a blank there is expected. Standard Cost is not either: it
# is restricted (D-05), so most people would see it as a gap on every row.
MASTER_COLUMNS: tuple[Column, ...] = (
    _c(FORMULA, "SKU", ("sku_key",), 22),
    _c(AIR, "Ghost Flat Image", ("image:flat_lay", "image:front"), 30, aliases=("ghost flat image", "ghost flat")),
    _c(STYLE_MASTER, "Style Master UPC", ("sku:upc",), 15),
    _c(SETUP, "WHSL Delivery Date", ("attr:erp_delivery_date",), 12),
    _c(SETUP, "Ecomm Launch Date", ("attr:ecomm_launch_date", "entity:launch_date"), 12),
    _c(SETUP, "NEW?", ("attr:is_new",), 7),
    _c(SETUP, "Care Instructions", ("attr:care_instructions", "ref:fabric.fabric_care"), 30),
    _c(STYLE_MASTER, "Division Cd", ("attr:erp_division_code",), 10),
    _c(STYLE_MASTER, "Division Name", ("attr:erp_division", "erp:division"), 16),
    _c(STYLE_MASTER, "Sub Division Cd", ("attr:erp_sub_division_code",), 10),
    _c(STYLE_MASTER, "Sub Division Name", ("attr:erp_sub_division", "erp:sub_division"), 16),
    _c(STYLE_MASTER, "Season Cd", ("attr:erp_season_code", "attr:erp_season", "erp:season"), 12),
    _c(STYLE_MASTER, "Style Description", ("attr:erp_style_description",), 24),
    _c(STYLE_MASTER, "Style Ref Desc", ("attr:erp_style_ref_desc",), 20),
    _c(STYLE_MASTER, "Style Number", ("entity:style_number",), 11),
    _c(STYLE_MASTER, "Color Code", ("entity:color_code",), 9),
    _c(STYLE_MASTER, "Color Name", ("attr:erp_color_description",), 16),
    _c(STYLE_MASTER, "Color NRF", ("attr:erp_color_nrf",), 9),
    _c(STYLE_MASTER, "Color Fabric", ("attr:erp_color_fabric", "ref:fabric.fabric_name"), 16),
    _c(STYLE_MASTER, "Size Class", ("attr:erp_size_class",), 10),
    _c(STYLE_MASTER, "Size Range", ("attr:erp_size_range", "size_range"), 10),
    _c(STYLE_MASTER, "Size Range Cd", ("attr:erp_size_range_code",), 10),
    _c(STYLE_MASTER, "Style Master Size", ("sku:size",), 8),
    _c(STYLE_MASTER, "Country of Origin", ("attr:erp_country_of_origin",), 10),
    _c(STYLE_MASTER, "HTS NUM", ("attr:erp_hts_number", "attr:hts_number"), 14),
    _c(STYLE_MASTER, "Weight Unit of Measure", ("attr:erp_weight_uom", "weight_uom"), 9),
    _c(STYLE_MASTER, "Weight Value", ("attr:erp_weight_value", "attr:weight"), 9),
    _c(STYLE_MASTER, "Weight in grams", ("weight_grams",), 9),
    _c(STYLE_MASTER, "Standard Cost USD", ("attr:erp_standard_cost",), 10, required=False),
    _c(STYLE_MASTER, "Retail MSRP USD", ("attr:erp_retail_msrp",), 10),
    _c(STYLE_MASTER, "Brand Code", ("attr:erp_brand_code",), 9),
    _c(STYLE_MASTER, "Brand Name", ("attr:erp_brand_name", "erp:brand_name"), 14),
    _c(STYLE_MASTER, "Product Category Code", ("attr:erp_product_category_code",), 10),
    _c(STYLE_MASTER, "Product Category", ("attr:erp_product_category",), 14),
    _c(STYLE_MASTER, "Body Type Code", ("attr:erp_body_type_code",), 10),
    _c(STYLE_MASTER, "Body Type", ("attr:erp_body_type",), 14),
    _c(STYLE_MASTER, "Construction Code", ("attr:erp_construction_code",), 10),
    _c(STYLE_MASTER, "Construction", ("attr:erp_construction",), 14),
    _c(STYLE_MASTER, "Silhouette Cd", ("attr:erp_silhouette_code",), 10),
    _c(STYLE_MASTER, "Silhouette", ("attr:erp_silhouette", "attr:silhouette"), 14),
    _c(STYLE_MASTER, "Fabric Type Cd", ("attr:erp_fabric_type_code",), 10),
    _c(STYLE_MASTER, "Fabric Type", ("attr:erp_fabric_type",), 14),
    _c(STYLE_MASTER, "Group Name Cd", ("attr:erp_group_name_code",), 10),
    _c(STYLE_MASTER, "Group Name", ("attr:erp_group_name", "attr:collection"), 14),
    _c(STYLE_MASTER, "Prod Type Cd", ("attr:erp_prod_type_code",), 10),
    _c(STYLE_MASTER, "Prod Type", ("attr:erp_prod_type", "erp:product_type"), 14),
    _c(STYLE_MASTER, "Sub Silhouette Cd", ("attr:erp_sub_silhouette_code",), 10),
    _c(STYLE_MASTER, "Sub Silhouette", ("attr:erp_sub_silhouette",), 14),
    _c(STYLE_MASTER, "Frame Cd", ("attr:erp_frame_code",), 10),
    _c(STYLE_MASTER, "Frame", ("attr:erp_frame",), 14),
    _c(STYLE_MASTER, "Strap Construction", ("attr:erp_strap_construction",), 14),
    _c(STYLE_MASTER, "Bra Construction", ("attr:erp_bra_construction",), 14),
    _c(STYLE_MASTER, "Body Construction", ("attr:erp_body_construction",), 14),
    _c(STYLE_MASTER, "Strap Type", ("attr:erp_strap_type", "attr:strap_type"), 14),
    _c(STYLE_MASTER, "Sleeve Length", ("attr:erp_sleeve_length",), 12),
    _c(STYLE_MASTER, "Garment Back Type", ("attr:erp_garment_back_type",), 14),
    _c(STYLE_MASTER, "Hardware", ("attr:erp_hardware",), 12),
    _c(STYLE_MASTER, "Sheerness Level", ("attr:erp_sheerness_level",), 12),
    _c(STYLE_MASTER, "UPF Rating", ("attr:erp_upf_rating",), 9),
    _c(STYLE_MASTER, "Parent Color", ("attr:erp_parent_color", "attr:color_family"), 12),
    _c(STYLE_MASTER, "Liability Cd", ("attr:erp_liability_code",), 10),
    _c(STYLE_MASTER, "Sub Brand", ("attr:erp_sub_brand",), 12),
    _c(STYLE_MASTER, "Sub Brand Sum", ("attr:erp_sub_brand_sum",), 12),
    _c(STYLE_MASTER, "Print Category", ("attr:erp_print_category", "ref:print.print_category"), 14),
    _c(STYLE_MASTER, "Bottom Coverage", ("attr:erp_bottom_coverage", "attr:coverage"), 14),
    _c(STYLE_MASTER, "Foil Category", ("attr:erp_foil_category",), 12),
    _c(STYLE_MASTER, "Origin Season", ("attr:erp_origin_season",), 12),
    _c(STYLE_MASTER, "Print Placement", ("attr:erp_print_placement",), 12),
    _c(STYLE_MASTER, "Segment Cd", ("attr:erp_segment_code",), 10),
    _c(STYLE_MASTER, "Material Claim", ("attr:erp_material_claim",), 18),
    _c(STYLE_MASTER, "Style Content Code", ("attr:erp_style_content_code",), 12),
    _c(STYLE_MASTER, "Style Content Desc", ("attr:erp_style_content",), 28),
    _c(STYLE_MASTER, "YPLMContent1", ("attr:erp_yplm_content_1",), 20),
    _c(STYLE_MASTER, "YPLMContent2", ("attr:erp_yplm_content_2",), 20),
    _c(STYLE_MASTER, "YPLMContent3", ("attr:erp_yplm_content_3",), 20),
    _c(STYLE_MASTER, "YPLMContent4", ("attr:erp_yplm_content_4",), 20),
    _c(SETUP, "Inseam", ("attr:inseam",), 9),
    _c(SETUP, "Front Rise", ("attr:front_rise",), 9),
    _c(SETUP, "Back Rise", ("attr:back_rise",), 9),
    _c(SETUP, "CFL Length", ("attr:cfl_length",), 9),
    _c(SETUP, "HPS Length", ("attr:hps_length",), 9),
    _c(SETUP, "Strap Length", ("attr:strap_length",), 9),
    _c(SETUP, "Fit Details", ("attr:fit_details", "attr:bullet_points"), 40),
    _c(SETUP, "Product Description", ("attr:product_description",), 60),
    _c(SETUP, "Secondary Description", ("ref:print.print_story", "ref:fabric.fabric_story"), 60),
    _c(SETUP, "Sustainability", ("ref:fabric.fabric_sustainability",), 40),
    _c(LAYER, "Goes Great With", ("related:goes_great_with",), 24, required=False),
    _c(LAYER, "You May Also Like", ("related:you_may_also_like",), 24, required=False),
)

DATE_HEADERS = {"WHSL Delivery Date", "Ecomm Launch Date"}
MONEY_HEADERS = {"Standard Cost USD", "Retail MSRP USD"}
TEXT_HEADERS = {"Style Master UPC", "Style Number", "HTS NUM"}  # identifiers stay text so Excel keeps leading zeros


# ---------------------------------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------------------------------
@dataclass
class _MasterContext:
    base: _Context
    shots: dict[tuple[str, str], str] = field(default_factory=dict)  # (style-color id, shot type) -> image URL
    related: dict[str, dict[str, list[str]]] = field(default_factory=dict)  # style-color id -> type -> style-colors


def _size_order(meta: Metadata, sku: ProductEntity) -> tuple:
    hit = meta.size_scale_entry(sku.size)
    if hit:
        lst, v = hit
        return (0, lst.code, v.sort_order, [x.code for x in lst.values].index(v.code), sku.size or "")
    return (1, "", 0, 0, (sku.size or "").upper())


def skus_for(ctx: _MasterContext, ent: ProductEntity) -> list[ProductEntity]:
    """The style-color's sellable SKUs in size scale order. Prepacks are wholesale assortments, not e-commerce SKUs."""
    skus = [s for s in ctx.base.skus.get(ent.id, []) if s.entity_type != "prepack"]
    return sorted(skus, key=lambda s: _size_order(ctx.base.meta, s))


def load(session: Session, meta: Metadata, user: CurrentUser, ents: list[ProductEntity],
         columns: tuple[Column, ...] = MASTER_COLUMNS) -> _MasterContext:
    ctx = _MasterContext(_load(session, meta, user, ents, columns))
    ids = [e.id for e in ents]
    shot_types = sorted({s[6:] for c in columns for s in c.sources if s.startswith("image:")})
    if ids and shot_types:
        rows = session.execute(
            select(AssetLink.entity_id, AssetLink.shot_type, Asset.thumbnail_url).join(Asset, Asset.id == AssetLink.asset_id)
            .where(AssetLink.entity_id.in_(ids), AssetLink.status == "confirmed", AssetLink.shot_type.in_(shot_types))
            .order_by(AssetLink.entity_id, AssetLink.sort_order, AssetLink.created_at)
        ).all()
        for eid, shot, url in rows:
            if url:
                ctx.shots.setdefault((eid, shot), url)
    rel_types = sorted({s[8:] for c in columns for s in c.sources if s.startswith("related:")})
    if ids and rel_types:
        from pim.services.relationships import related_external_ids_for

        ctx.related = related_external_ids_for(session, ents, rel_types)
    return ctx


# ---------------------------------------------------------------------------------------------------
# Values per SKU row
# ---------------------------------------------------------------------------------------------------
def _weight(ctx: _MasterContext, ent: ProductEntity, sku: ProductEntity | None) -> tuple[Any, str | None]:
    attr = ctx.base.meta.attributes.get("weight")
    if attr is None:
        return None, None
    v = _resolve_one(ctx, ent, sku, "attr:weight")
    return (v, attr.unit) if isinstance(v, (int, float)) else (None, None)


def _resolve_one(ctx: _MasterContext, ent: ProductEntity, sku: ProductEntity | None, source: str) -> Any:
    base = ctx.base
    kind, _, arg = source.partition(":")
    if source == "sku_key":
        if sku is None or not sku.size:
            return None
        return f"{ent.style_number}-{ent.color_code}-{sku.size}"
    if kind == "sku":
        return getattr(sku, arg, None) if sku is not None else None
    if kind == "image":
        return ctx.shots.get((ent.id, arg))
    if kind == "related":
        found = ctx.related.get(ent.id, {}).get(arg) or []
        return ", ".join(found) or None
    if source == "weight_uom":
        v, unit = _weight(ctx, ent, sku)
        return unit.upper() if v is not None and unit else None
    if source == "weight_grams":
        v, unit = _weight(ctx, ent, sku)
        factor = _UNIT_TO_G.get((unit or "").lower())
        return round(float(v) * factor, 1) if v is not None and factor else None
    if kind == "attr" and sku is not None:
        attr = base.meta.attributes.get(arg)
        if attr is not None and attr.level == "sku":
            cl = base.sku_cells.get(sku.id, {}).get(arg)
            return _display(base.meta, arg, cl) if _usable(cl) else None
    return _resolve(base, ent, source)


def master_row_values(ctx: _MasterContext, ent: ProductEntity, sku: ProductEntity | None,
                      columns: tuple[Column, ...] = MASTER_COLUMNS) -> dict[str, Any]:
    """Master File header -> PIM value for one SKU row (None when the PIM has nothing usable)."""
    out: dict[str, Any] = {}
    for col in columns:
        val = None
        for src in col.sources:
            val = _resolve_one(ctx, ent, sku, src)
            if not is_blank(val):
                break
        out[col.header] = None if is_blank(val) else val
    return out


def rows_for(ctx: _MasterContext, ent: ProductEntity) -> list[ProductEntity | None]:
    """One row per sellable SKU; a style-color with no SKUs yet still gets one row so it is not lost."""
    return list(skus_for(ctx, ent)) or [None]


def gap_rows(session: Session, meta: Metadata, user: CurrentUser, ents: list[ProductEntity],
             columns: tuple[Column, ...] = MASTER_COLUMNS) -> dict[str, list[Column]]:
    """Style-color id -> the checked columns at least one of its SKU rows would leave blank."""
    ctx = load(session, meta, user, ents, columns)
    checked = [c for c in columns if c.required]
    out: dict[str, list[Column]] = {}
    for ent in ents:
        missing: dict[str, Column] = {}
        for sku in rows_for(ctx, ent):
            vals = master_row_values(ctx, ent, sku, columns)
            for c in checked:
                if vals.get(c.header) is None:
                    missing.setdefault(c.header, c)
        out[ent.id] = list(missing.values())
    return out


def master_missing_attributes(meta: Metadata, columns: tuple[Column, ...] = MASTER_COLUMNS) -> dict[str, list[str]]:
    """Columns that come out blank for every row because no attribute behind them exists yet (and no fallback)."""
    out = dict(missing_attributes(meta, columns))
    for c in columns:
        codes = [s[5:] for s in c.sources if s.startswith("attr:")]
        if codes and not any(x in meta.attributes for x in codes) and all(s.startswith("attr:") for s in c.sources):
            out[c.header] = codes
    return out


# ---------------------------------------------------------------------------------------------------
# Workbook
# ---------------------------------------------------------------------------------------------------
def _set(ws, row: int, col: int, header: str, value: Any) -> None:  # noqa: ANN001
    from datetime import date, datetime

    c = ws.cell(row=row, column=col)
    if isinstance(value, datetime):
        value = value.date()
    if header in TEXT_HEADERS and value is not None and not isinstance(value, str):
        value = str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)
    if header == "NEW?" and value in ("Yes", "No"):
        value = value.upper()  # the Master File writes YES / NO
    c.value = value
    if c.data_type == "f":
        c.data_type = "s"
    if header == "Ghost Flat Image" and isinstance(value, str) and value.startswith("http"):
        c.hyperlink = value
        c.style = "Hyperlink"
    elif isinstance(value, date):
        c.number_format = "m/d/yyyy"
    elif header in MONEY_HEADERS and isinstance(value, (int, float)):
        c.number_format = "0.00"
    elif header in TEXT_HEADERS:
        c.number_format = "@"
    if isinstance(value, str) and "\n" in value:
        c.alignment = Alignment(wrap_text=True, vertical="top")


def build_master_workbook(session: Session, meta: Metadata, user: CurrentUser, entities: list[ProductEntity],
                          title: str = "PIM_Product_Information_Master_File",
                          columns: tuple[Column, ...] = MASTER_COLUMNS) -> SetupFileResult:
    ents = [e for e in entities if e.level == "style_color"]
    ctx = load(session, meta, user, ents, columns)
    wb = Workbook()
    ws = wb.active
    ws.title = SHEET_TITLE

    groups = [c.group for c in columns]
    ws.append(groups)
    start = 1
    for i in range(2, len(groups) + 2):
        if i == len(groups) + 1 or groups[i - 1] != groups[start - 1]:
            if i - 1 > start:
                ws.merge_cells(start_row=1, start_column=start, end_row=1, end_column=i - 1)
            start = i
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor=TEAL)
        c.alignment = Alignment(horizontal="center")
    ws.append([c.header for c in columns])
    for c in ws[2]:
        c.font = Font(bold=True)
        c.alignment = Alignment(wrap_text=True, vertical="center")
    for i, col in enumerate(columns, start=1):
        ws.column_dimensions[get_column_letter(i)].width = col.width

    col_map = dict(enumerate(columns, start=1))
    reports: list[RowReport] = []
    n = 2
    for ent in ents:
        for sku in rows_for(ctx, ent):
            n += 1
            values = master_row_values(ctx, ent, sku, columns)
            for idx, col in col_map.items():
                v = values.get(col.header)
                if v is not None:
                    _set(ws, n, idx, col.header, v)
            rep = RowReport(row=n, style=ent.style_number, color=ent.color_code or "",
                            name=str(values.get("SKU") or f"{ent.style_number}-{ent.color_code} (no SKUs in the PIM)"))
            rep.filled = [c.header for c in columns if values.get(c.header) is not None]
            rep.blank = [c.header for c in columns if values.get(c.header) is None]
            reports.append(rep)
    ws.freeze_panes = "B3"
    result = SetupFileResult(b"", f"{title}_{utcnow().strftime('%Y%m%d')}.xlsx", reports,
                             master_missing_attributes(meta, columns))
    _write_report(wb, user, result, "new", heading="Swim USA PIM: Product Information Master File export",
                  name_header="SKU")
    buf = io.BytesIO()
    wb.save(buf)
    result.content = buf.getvalue()
    return result


__all__ = [
    "MASTER_COLUMNS",
    "MASTER_FILE_ID",
    "build_master_workbook",
    "gap_rows",
    "master_missing_attributes",
    "master_row_values",
]


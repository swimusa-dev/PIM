"""Product Information Master File export (2026-12-14): one row per SKU, 88 columns in the file's own order."""

import io

from openpyxl import load_workbook
from sqlalchemy import select

from pim.export.master_file import MASTER_COLUMNS, build_master_workbook, master_missing_attributes
from pim.models import ProductEntity
from pim.services.export_templates import export_file, gap_analysis, get_template, list_templates
from pim.services.values import set_value

# The header row of Product_Information_Master_File.xlsx (row 3), with the blank image header named and the
# padded "CFL    Length" and the long Secondary Description note normalized.
FILE_HEADERS = [
    "SKU", "Ghost Flat Image", "Style Master UPC", "WHSL Delivery Date", "Ecomm Launch Date", "NEW?", "Care Instructions",
    "Division Cd", "Division Name", "Sub Division Cd", "Sub Division Name", "Season Cd", "Style Description",
    "Style Ref Desc", "Style Number", "Color Code", "Color Name", "Color NRF", "Color Fabric", "Size Class", "Size Range",
    "Size Range Cd", "Style Master Size", "Country of Origin", "HTS NUM", "Weight Unit of Measure", "Weight Value",
    "Weight in grams", "Standard Cost USD", "Retail MSRP USD", "Brand Code", "Brand Name", "Product Category Code",
    "Product Category", "Body Type Code", "Body Type", "Construction Code", "Construction", "Silhouette Cd", "Silhouette",
    "Fabric Type Cd", "Fabric Type", "Group Name Cd", "Group Name", "Prod Type Cd", "Prod Type", "Sub Silhouette Cd",
    "Sub Silhouette", "Frame Cd", "Frame", "Strap Construction", "Bra Construction", "Body Construction", "Strap Type",
    "Sleeve Length", "Garment Back Type", "Hardware", "Sheerness Level", "UPF Rating", "Parent Color", "Liability Cd",
    "Sub Brand", "Sub Brand Sum", "Print Category", "Bottom Coverage", "Foil Category", "Origin Season", "Print Placement",
    "Segment Cd", "Material Claim", "Style Content Code", "Style Content Desc", "YPLMContent1", "YPLMContent2",
    "YPLMContent3", "YPLMContent4", "Inseam", "Front Rise", "Back Rise", "CFL Length", "HPS Length", "Strap Length",
    "Fit Details", "Product Description", "Secondary Description", "Sustainability", "Goes Great With", "You May Also Like",
]


def _sc(session, style, color):
    return session.execute(select(ProductEntity).where(ProductEntity.level == "style_color", ProductEntity.style_number == style,
                                                       ProductEntity.color_code == color)).scalar_one()


def _msrp(session, meta, sc, price):
    for sku in session.execute(select(ProductEntity).where(ProductEntity.parent_id == sc.id)).scalars():
        set_value(session, meta, None, sku, meta.attributes["erp_retail_msrp"], price, source_type="erp", force=True)
        set_value(session, meta, None, sku, meta.attributes["erp_standard_cost"], 9.5, source_type="erp", force=True)


def test_columns_match_the_master_file_layout():
    assert [c.header for c in MASTER_COLUMNS] == FILE_HEADERS
    assert len(MASTER_COLUMNS) == 88


def test_template_is_listed_and_built_in(session, meta):
    spec = get_template(session, meta, "master_file")
    assert spec is not None and spec.kind == "master_file" and not spec.as_dict()["editable"]
    assert [t.id for t in list_templates(session, meta)][:2] == ["setup_file", "master_file"]


def test_one_row_per_sku_in_size_order(session, ingested, meta, admin):
    fvp = _sc(session, "200809", "FVP")
    set_value(session, meta, admin, fvp, meta.attributes["weight"], 0.25)
    _msrp(session, meta, fvp, 120)
    spec = get_template(session, meta, "master_file")
    result = export_file(session, meta, admin, spec, [fvp, _sc(session, "200810", "ECB")], "Master")
    wb = load_workbook(io.BytesIO(result.content))
    ws = wb["Sheet1"]
    assert ws["A1"].value == "Formula" and ws["C1"].value == "Full Style Master"
    assert [c.value for c in ws[2]] == FILE_HEADERS
    h = {c.value: c.column for c in ws[2]}
    rows = [[ws.cell(r, h[k]).value for k in ("SKU", "Style Master UPC", "Style Master Size", "Style Number", "Color Code")]
            for r in range(3, ws.max_row + 1)]
    assert rows[:3] == [["200809-FVP-XS", "840000000011", "XS", "200809", "FVP"],
                        ["200809-FVP-S", "840000000012", "S", "200809", "FVP"],
                        ["200809-FVP-M", "840000000013", "M", "200809", "FVP"]]
    # The SKU follows the file's formula (style-color-size), whatever the ERP's own SKU spelling is.
    assert [r[0] for r in rows[3:]] == ["200810-ECB-XS/S", "200810-ECB-M/L", "200810-ECB-XLXXL"]
    r3 = {k: ws.cell(3, c).value for k, c in h.items()}
    assert r3["Retail MSRP USD"] == 120 and r3["Style Content Desc"] == "82% RECYCLED POLYESTER 18% SPANDEX"
    assert r3["Division Name"] == "VITAMIN A" and r3["Style Description"] == "SKYLAR TOP"
    assert r3["Weight Value"] == 0.25 and r3["Weight Unit of Measure"] == "LB" and r3["Weight in grams"] == 113.4
    assert r3["Standard Cost USD"] is None  # PIM Admin has no cost rights (D-05)
    assert r3["Body Type"] is None  # no PIM attribute yet
    report = wb["PIM Export Report"]
    text = "\n".join(str(c.value) for row in report.iter_rows() for c in row if c.value)
    assert "Master File" in text and "Body Type" in text


def test_cost_only_for_cost_roles(session, ingested, meta, viewer):
    from conftest import make_user

    fvp = _sc(session, "200809", "FVP")
    _msrp(session, meta, fvp, 120)
    for user, cost in ((viewer, None), (make_user(session, "fin@swimusa.com", ["finance"]), 9.5)):
        ws = load_workbook(io.BytesIO(build_master_workbook(session, meta, user, [fvp]).content))["Sheet1"]
        h = {c.value: c.column for c in ws[2]}
        assert ws.cell(3, h["Standard Cost USD"]).value == cost and ws.cell(3, h["Retail MSRP USD"]).value == 120


def test_gap_analysis_rolls_sku_rows_up_to_the_style_color(session, ingested, meta, admin):
    ecb = _sc(session, "200809", "ECB")  # 200809-ECB-S has no UPC in the fixture
    g = gap_analysis(session, meta, admin, get_template(session, meta, "master_file"), [ecb])
    by_col = {c["header"]: c for c in g["columns"]}
    assert by_col["Style Master UPC"]["missing"] == 1 and by_col["SKU"]["missing"] == 0
    assert "Goes Great With" not in by_col and "Standard Cost USD" not in by_col  # Layer and cost are not gaps
    assert by_col["Product Description"]["missing"] == 1


def test_missing_attributes_name_the_structural_gaps(meta):
    gaps = master_missing_attributes(meta)
    assert gaps == {}  # every column has an attribute: the 42 Style Master fields (D-21) and NEW?
    assert "Silhouette" not in gaps and "Division Name" not in gaps  # these have a PIM attribute behind them


def test_full_style_master_fields_load_and_export(session, meta, admin, tmp_path):
    """D-21: the 42 Full Style Master fields load from the Style Master (Master File headers or _code spellings,
    YPLMContent1 to 4 included) and fill the Master File's columns."""
    import csv

    from conftest import FIXTURES
    from pim.adapters.bluecherry_source import CsvStyleMasterSource
    from pim.services.ingest import run_style_master_ingest
    from pim.services.metadata import invalidate, load_metadata

    with (FIXTURES / "style_master_sample.csv").open(encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    extra = {"Division Cd": "VA", "Sub Division Code": "VACORE", "Body Type": "BRALETTE", "Silhouette Cd": "BRL",
             "Color NRF": "650", "Print Placement": "ALLOVER", "YPLMContent1": "82% RECYCLED NYLON"}
    path = tmp_path / "sm.csv"
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=[*rows[0].keys(), *extra])
        w.writeheader()
        for r in rows:
            w.writerow({**r, **extra})
    run_style_master_ingest(session, CsvStyleMasterSource(path), requested_by="test", launch_workflows=False)
    session.commit()
    invalidate()
    meta = load_metadata(session)
    assert sum(1 for a in meta.attributes.values() if a.erp_column and a.code.startswith("erp_")
               and a.code[4:] in {"division_code", "yplm_content_4", "upf_rating"}) == 3
    assert master_missing_attributes(meta) == {}
    fvp = _sc(session, "200809", "FVP")
    ws = load_workbook(io.BytesIO(build_master_workbook(session, meta, admin, [fvp]).content))["Sheet1"]
    h = {c.value: c.column for c in ws[2]}
    got = {k: ws.cell(3, h[k]).value for k in ("Division Cd", "Sub Division Cd", "Body Type", "Silhouette Cd",
                                                "Color NRF", "Print Placement", "YPLMContent1", "Frame")}
    assert got == {"Division Cd": "VA", "Sub Division Cd": "VACORE", "Body Type": "BRALETTE", "Silhouette Cd": "BRL",
                   "Color NRF": "650", "Print Placement": "ALLOVER", "YPLMContent1": "82% RECYCLED NYLON", "Frame": None}


def test_new_is_a_yes_no_field(session, ingested, meta, admin):
    fvp, ecb = _sc(session, "200809", "FVP"), _sc(session, "200809", "ECB")
    attr = meta.attributes["is_new"]
    assert attr.data_type == "boolean" and attr.level == "style_color"
    set_value(session, meta, admin, fvp, attr, "YES")
    set_value(session, meta, admin, ecb, attr, "no")
    assert set_value(session, meta, admin, ecb, attr, "maybe").outcome == "rejected"
    ws = load_workbook(io.BytesIO(build_master_workbook(session, meta, admin, [fvp, ecb]).content))["Sheet1"]
    col = [c.value for c in ws[2]].index("NEW?") + 1
    assert [ws.cell(r, col).value for r in range(3, ws.max_row + 1)] == ["YES", "YES", "YES", "NO", "NO"]

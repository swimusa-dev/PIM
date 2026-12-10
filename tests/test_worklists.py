"""Simplified workflow (2026-12-10): work lists (upload, match, load, gaps, export) and export templates."""

import io
import json

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
from sqlalchemy import select

from pim.config import get_settings
from pim.models import (
    ColumnMapChoice,
    ExportTemplate,
    ProductEntity,
    ProductValue,
    ReferenceEntity,
    UserRole,
    ValueDraft,
    WorkList,
)
from pim.models._common import utcnow
from pim.services.export_templates import (
    gap_analysis,
    get_template,
    list_templates,
    save_template,
    suggest_columns,
)
from pim.services.values import set_value
from pim.services.worklists import KeyColumns, create_work_list, detect_key_columns, preview_upload

ADMIN = {"X-Forwarded-Email": "admin@swimusa.com", "X-Forwarded-User": "u1"}


@pytest.fixture
def auto_approve(monkeypatch):
    monkeypatch.setattr(get_settings(), "auto_approve_edits", True)


def _sc(session, style, color):
    return session.execute(select(ProductEntity).where(ProductEntity.level == "style_color", ProductEntity.style_number == style,
                                                       ProductEntity.color_code == color)).scalar_one()


def _xlsx(headers, rows):
    wb = Workbook()
    ws = wb.active
    ws.append(headers)
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_key_column_detection():
    k = detect_key_columns(["Style #", "Color Code", "Product name"])
    assert (k.style, k.color, k.upc) == ("Style #", "Color Code", None)
    assert detect_key_columns(["UPC", "Title"]).upc == "UPC"
    assert detect_key_columns(["Parent SKU", "Title"]).style_color == "Parent SKU"
    assert detect_key_columns(["Identifiers"]).free == "Identifiers"
    assert not detect_key_columns(["Title", "Price"]).any
    assert KeyColumns(style="Style #", color="Color Code").names() == {"Style #", "Color Code"}


def test_pasted_list_matches_styles_style_colors_upcs_and_skus(session, ingested, meta, admin):
    wl = create_work_list(session, meta, admin, text="200809\n200810-ECB\n840000000052\n200811-WLY-OS\n999999\n200809-XXX")
    ents = {e.id: e for e in session.execute(select(ProductEntity).where(ProductEntity.id.in_(wl.entity_ids))).scalars()}
    keys = sorted((e.style_number, e.color_code) for e in ents.values())
    # 200809 brings every color; the UPC rolls up to 300100-NVY; the SKU rolls up to 200811-WLY
    assert keys == [("200809", "ECB"), ("200809", "FVP"), ("200810", "ECB"), ("200811", "WLY"), ("300100", "NVY")]
    assert wl.lines == 6 and len(wl.entity_ids) == 5
    assert sorted(wl.key_kinds) == ["sku", "style", "style_color", "upc"]
    unmatched = {u["value"]: u["reason"] for u in wl.unmatched}
    assert "999999" in unmatched and "not in the pim" in unmatched["999999"].lower()
    assert unmatched["200809-XXX"] == "Style is in the PIM but not that color code"
    assert wl.values_written == 0 and wl.loaded_columns == []


def test_upload_loads_extra_columns_as_approved_values(session, ingested, meta, merch):
    # merch has edit-only rights on this group and grid auto-approval is off: a confirmed upload still lands approved
    from pim.services.worklists import CONFIRM_MESSAGE, WorkListError

    merch.data_rights["style_details"] = "edit"
    content = _xlsx(["Style #", "Color Code", "Product name", "Customer-facing color name", "Country Of Origin", "Mystery"],
                    [["200809", "FVP", "Skylar Top", "Festival Pink", "Peru", "x"],
                     ["200809", "ECB", "Skylar Top", "Eco Black", "", "y"],
                     ["300100", "", "Navy One Piece", "", "", ""]])
    # without the uploader's confirmation a file with value columns is refused before anything is written
    with pytest.raises(WorkListError, match="Confirm that every value"):
        create_work_list(session, meta, merch, name="Resort drop", file_name="drop.xlsx", content=content)
    assert session.execute(select(WorkList)).first() is None
    assert CONFIRM_MESSAGE.startswith("The file has columns")
    # identifiers alone need no confirmation
    ids_only = create_work_list(session, meta, merch, file_name="ids.xlsx", content=_xlsx(["Style #", "Color Code"], [["200809", "FVP"]]))
    assert ids_only.values_written == 0 and ids_only.loaded_columns == []
    wl = create_work_list(session, meta, merch, name="Resort drop", file_name="drop.xlsx", content=content, approve_all=True)
    assert wl.name == "Resort drop" and wl.lines == 3 and len(wl.entity_ids) == 3
    cols = {c["header"]: c for c in wl.loaded_columns}
    assert cols["Product name"]["attribute_code"] == "product_name"
    # style-level: written once per style (200809, 300100), not once per color
    assert cols["Product name"]["written"] == 2
    assert cols["Customer-facing color name"]["written"] == 2
    # Blue Cherry already has a country of origin for 200809-FVP: the PIM keeps it (the other rows are blank in the file)
    assert (cols["Country Of Origin"]["written"], cols["Country Of Origin"]["kept_erp"]) == (0, 1)
    assert wl.skipped_columns == ["Mystery"]
    assert wl.values_written == 4 and wl.change_set_id
    fvp = _sc(session, "200809", "FVP")
    pv = session.execute(select(ProductValue).where(ProductValue.entity_id == fvp.id, ProductValue.attribute_code == "customer_color_name")).scalar_one()
    assert pv.value_text == "Festival Pink" and pv.approval_state == "approved" and pv.source_type == "import"
    assert pv.source_ref == f"worklist:{wl.id}" and pv.change_set_id == wl.change_set_id
    assert session.execute(select(ValueDraft)).first() is None
    st = session.get(ProductEntity, fvp.parent_id)
    name = session.execute(select(ProductValue).where(ProductValue.entity_id == st.id, ProductValue.attribute_code == "product_name")).scalar_one()
    assert name.value_text == "Skylar Top"


def test_grid_edits_are_approved_when_auto_approval_is_on(session, ingested, meta, merch, auto_approve):
    merch.data_rights["style_details"] = "edit"
    sc = _sc(session, "200809", "FVP")
    assert set_value(session, meta, merch, sc, meta.attributes["customer_color_name"], "Festival Pink").outcome == "approved"


def test_grid_edits_still_draft_when_auto_approval_is_off(session, ingested, meta, merch):
    merch.data_rights["style_details"] = "edit"
    sc = _sc(session, "200809", "FVP")
    assert set_value(session, meta, merch, sc, meta.attributes["customer_color_name"], "Festival Pink").outcome == "draft"


def _plan(preview):
    return {c["header"]: c for c in preview["columns"]}


def test_mapping_step_explains_every_column(session, ingested, meta, admin):
    content = _xlsx(["Style #", "Color Code", "Key Words", "Weight", "HS Number", "Fit Details", "Category", "Size Range",
                     "Sustainability", "Fabrication", "Care Instructions", "Delivery Date", "Inseam", "Nope"],
                    [["200809", "FVP", "bralette", "4 oz", "6112.41", "Adjustable straps", "Tops", "XS-XL", "Recycled",
                      "Eco Rib", "Hand wash cold. Dry flat.", "2027-01-30", "", "x"],
                     ["200809", "ECB", "bralette", "4 oz", "6112.41", "Adjustable straps", "Tops", "XS-XL", "Recycled",
                      "Unknown Fabric", "Hand Wash Cold, Do Not Iron", "2027-01-30", "", "y"]])
    session.add(ReferenceEntity(type_code="fabric", code="ecorib", label="EcoRib"))
    session.flush()
    p = preview_upload(session, meta, admin, "va.xlsx", content)
    cols = _plan(p)
    assert p["rows"] == 2 and p["keys"] == {"style": "Style #", "color": "Color Code"} and p["needs_confirmation"]
    assert cols["Style #"]["status"] == "key"
    assert (cols["Key Words"]["status"], cols["Key Words"]["attribute_code"], cols["Key Words"]["matched_by"]) == ("load", "seo_keywords", "auto")
    assert cols["HS Number"]["attribute_code"] == "hts_number"
    # the legacy combined field is retired: the setup file column falls through to bullet points
    assert cols["Fit Details"]["attribute_code"] == "bullet_points"
    assert cols["Category"]["status"] == "derived" and cols["Size Range"]["status"] == "derived"
    assert cols["Sustainability"]["status"] == "reference_record" and "Fabric" in cols["Sustainability"]["reason"]
    # a Blue Cherry field loads where Blue Cherry is blank
    assert (cols["Delivery Date"]["status"], cols["Delivery Date"]["erp_fill"]) == ("load", True)
    assert cols["Inseam"]["status"] == "empty"
    assert cols["Nope"]["status"] == "unmapped"
    # Fabric records match by label, ignoring case and spacing; an unknown one is named
    fab = cols["Fabrication"]
    assert (fab["attribute_code"], fab["ok"], fab["invalid"]) == ("fabric", 1, 1)
    assert "No Fabric record named 'Unknown Fabric'" in fab["invalid_samples"][0]["error"]
    # care instructions are free text, so any wording loads
    care = cols["Care Instructions"]
    assert (care["ok"], care["invalid"]) == (2, 0)
    codes = {c["code"] for c in p["choices"]}
    assert "care_instructions" in codes and "erp_delivery_date" in codes and "fit_details" not in codes


def test_mapping_choices_override_and_are_remembered(session, ingested, meta, admin):
    content = _xlsx(["Style #", "Color Code", "Vendor Story", "Weight"], [["200809", "FVP", "Soft rib knit", "4 oz"]])
    p = _plan(preview_upload(session, meta, admin, "a.xlsx", content))
    assert p["Vendor Story"]["status"] == "unmapped" and p["Weight"]["status"] == "load"
    # the person picks a field for one column and leaves another out
    picks = {"Vendor Story": "product_description", "Weight": ""}
    p = _plan(preview_upload(session, meta, admin, "a.xlsx", content, picks))
    assert (p["Vendor Story"]["status"], p["Vendor Story"]["matched_by"]) == ("load", "you")
    assert p["Weight"]["status"] == "skipped"
    wl = create_work_list(session, meta, admin, file_name="a.xlsx", content=content, approve_all=True, column_map=picks)
    assert [c["attribute_code"] for c in wl.loaded_columns] == ["product_description"]
    assert wl.skipped_columns == ["Weight"]
    assert session.execute(select(ColumnMapChoice)).scalars().all()
    # the next file with the same headers maps the same way, without asking again
    p = _plan(preview_upload(session, meta, admin, "b.xlsx", content))
    assert (p["Vendor Story"]["attribute_code"], p["Vendor Story"]["matched_by"]) == ("product_description", "saved")
    assert (p["Weight"]["status"], p["Weight"]["matched_by"]) == ("skipped", "saved")
    sc = _sc(session, "200809", "FVP")
    st = session.get(ProductEntity, sc.parent_id)
    pv = session.execute(select(ProductValue).where(ProductValue.entity_id == st.id, ProductValue.attribute_code == "product_description")).scalar_one()
    assert pv.value_text == "Soft rib knit" and pv.approval_state == "approved"


def test_upload_loads_fabric_and_option_labels(session, ingested, meta, admin):
    fabric = ReferenceEntity(type_code="fabric", code="ecolux", label="EcoLux™ BT")
    session.add(fabric)
    session.flush()
    content = _xlsx(["Style #", "Color Code", "Fabrication", "Coverage", "Care Instructions"],
                    [["200809", "FVP", " ecolux™ bt", "MODERATE", "Hand Wash Cold, Dry Flat, Do Not Iron"]])
    wl = create_work_list(session, meta, admin, file_name="a.xlsx", content=content, approve_all=True)
    cols = {c["header"]: c for c in wl.loaded_columns}
    assert cols["Fabrication"]["written"] == 1 and cols["Coverage"]["written"] == 1 and cols["Care Instructions"]["written"] == 1
    sc = _sc(session, "200809", "FVP")
    pv = session.execute(select(ProductValue).where(ProductValue.entity_id == sc.id, ProductValue.attribute_code == "fabric")).scalar_one()
    assert pv.value_ref == fabric.id
    st = session.get(ProductEntity, sc.parent_id)
    care = session.execute(select(ProductValue).where(ProductValue.entity_id == st.id, ProductValue.attribute_code == "care_instructions")).scalar_one()
    # care instructions are free text: they differ by brand and style
    assert care.value_text == "Hand Wash Cold, Dry Flat, Do Not Iron"
    cov = session.execute(select(ProductValue).where(ProductValue.entity_id == st.id, ProductValue.attribute_code == "coverage")).scalar_one()
    assert cov.value_text == "moderate"


def test_upload_fills_blank_blue_cherry_fields_and_blue_cherry_wins_later(session, ingested, meta, admin, viewer):
    from pim.services.ingest import _Stats, _write_erp_attributes
    from pim.services.metadata import load_metadata

    def country(ent):
        return session.execute(select(ProductValue).where(ProductValue.entity_id == ent.id,
                                                          ProductValue.attribute_code == "erp_country_of_origin")).scalar_one_or_none()

    fvp, ecb = _sc(session, "200809", "FVP"), _sc(session, "200809", "ECB")
    erp_fvp = country(fvp)
    assert erp_fvp is not None and erp_fvp.source_type == "erp"
    if country(ecb) is not None:  # make Blue Cherry blank for 200809-ECB
        session.delete(country(ecb))
        session.flush()
    content = _xlsx(["Style #", "Color Code", "Country of Origin"], [["200809", "FVP", "Narnia"], ["200809", "ECB", "Peru"]])
    # someone without the import permission cannot fill Blue Cherry fields
    assert _plan(preview_upload(session, meta, viewer, "a.xlsx", content))["Country of Origin"]["status"] == "erp"
    wl = create_work_list(session, meta, admin, file_name="a.xlsx", content=content, approve_all=True)
    col = wl.loaded_columns[0]
    assert (col["written"], col["kept_erp"]) == (1, 1)
    assert country(fvp).value_text == erp_fvp.value_text and country(fvp).value_text != "Narnia"
    filled = country(ecb)
    assert (filled.value_text, filled.source_type) == ("Peru", "import")
    # the grid still treats the field as Blue Cherry's
    from pim.services.values import set_value as sv
    assert sv(session, meta, admin, ecb, meta.attributes["erp_country_of_origin"], "Chile").outcome == "rejected"
    # a Blue Cherry load with the field still blank keeps the PIM's value; once Blue Cherry has one, it wins
    m = load_metadata(session)
    _write_erp_attributes(session, m, ecb, {"country_of_origin": ""}, _Stats(), None, utcnow())
    assert country(ecb).value_text == "Peru"
    _write_erp_attributes(session, m, ecb, {"country_of_origin": "Colombia"}, _Stats(), None, utcnow())
    assert (country(ecb).value_text, country(ecb).source_type) == ("Colombia", "erp")


def test_gap_analysis_against_the_setup_file(session, ingested, meta, admin):
    wl = create_work_list(session, meta, admin, text="200809-FVP\n200809-ECB")
    fvp = _sc(session, "200809", "FVP")
    st = session.get(ProductEntity, fvp.parent_id)
    set_value(session, meta, admin, st, meta.attributes["product_name"], "Skylar Top")
    set_value(session, meta, admin, fvp, meta.attributes["customer_color_name"], "Festival Pink")
    spec = get_template(session, meta, "setup_file")
    ents = [fvp, _sc(session, "200809", "ECB")]
    g = gap_analysis(session, meta, admin, spec, ents)
    assert g["total_rows"] == 2 and g["rows_with_gaps"] == 2 and g["rows_ready"] == 0
    by_col = {c["header"]: c for c in g["columns"]}
    assert by_col["Style Name"]["missing"] == 0  # style-level value reaches both colors
    assert by_col["Color/Print"]["missing"] == 0  # FVP has a customer name, ECB falls back to the ERP color description
    assert by_col["Product Description"]["missing"] == 2 and by_col["Product Description"]["attribute_code"] == "product_description"
    assert by_col["Style #"]["missing"] == 0 and by_col["Content"]["missing"] == 0  # ERP-fed columns are filled
    row = next(r for r in g["rows"] if r["entity_id"] == fvp.id)
    assert {"header": "Product Description", "attribute_code": "product_description"} in row["missing"]
    assert wl.id  # the list itself is untouched by a gap run


def test_gap_analysis_against_a_channel_uses_readiness(session, ingested, meta, admin):
    spec = get_template(session, meta, "channel:shopify-vitamina")
    assert spec is not None and spec.kind == "channel"
    fvp = _sc(session, "200809", "FVP")
    g = gap_analysis(session, meta, admin, spec, [fvp])
    assert g["total_rows"] == 1 and g["template"]["channel_code"] == "shopify-vitamina"
    codes = {m["attribute_code"] for m in g["rows"][0]["missing"]}
    assert "product_description" in codes or "product_title" in codes
    assert all(c["missing"] >= 1 for c in g["columns"])


def test_templates_list_suggest_save_and_export(session, ingested, meta, admin):
    ids = [t.id for t in list_templates(session, meta)]
    assert ids[0] == "setup_file" and "channel:shopify-vitamina" in ids
    cols = suggest_columns(meta, ["Style #", "Color Code", "Title", "Product name", "SEO Title", "Key Words", "Vendor Note"])
    by = {c["header"]: c for c in cols}
    assert by["Style #"]["sources"] == ["entity:style_number"] and by["Style #"]["matched_by"] == "setup_file"
    assert by["Product name"]["sources"] == ["attr:product_name"] and by["Product name"]["matched_by"] == "attribute"
    assert by["Title"]["sources"] == ["attr:product_title"]
    assert by["SEO Title"]["sources"] == ["attr:seo_title"]
    assert by["Key Words"]["sources"] == ["attr:seo_keywords"]
    assert by["Vendor Note"]["sources"] == [] and by["Vendor Note"]["required"] is False
    with pytest.raises(ValueError):
        save_template(session, meta, admin, {"name": "Bad", "columns": [{"header": "X", "sources": ["attr:no_such"]}]})
    row = save_template(session, meta, admin, {"name": "Amazon flat file", "file_format": "csv",
                                               "columns": [c for c in cols if c["sources"]]})
    session.commit()
    spec = get_template(session, meta, row.id)
    assert spec.kind == "saved" and spec.file_format == "csv" and len(spec.columns) == 6
    fvp = _sc(session, "200809", "FVP")
    set_value(session, meta, admin, session.get(ProductEntity, fvp.parent_id), meta.attributes["product_name"], "Skylar Top")
    g = gap_analysis(session, meta, admin, spec, [fvp])
    by_col = {c["header"]: c for c in g["columns"]}
    assert by_col["Product name"]["missing"] == 0 and by_col["SEO Title"]["missing"] == 1
    assert "Vendor Note" not in by_col  # an unmapped column is never a gap
    from pim.services.export_templates import export_file

    result = export_file(session, meta, admin, spec, [fvp], "Amazon")
    text = result.content.decode("utf-8-sig")
    assert text.splitlines()[0] == "Style #,Color Code,Title,Product name,SEO Title,Key Words"
    assert text.splitlines()[1].startswith("200809,FVP,") and ",Skylar Top," in text.splitlines()[1]
    xlsx_row = save_template(session, meta, admin, {"name": "Retailer sheet", "columns": [c for c in cols if c["sources"]]})
    session.commit()
    result = export_file(session, meta, admin, get_template(session, meta, xlsx_row.id), [fvp], "Retailer")
    ws = load_workbook(io.BytesIO(result.content))["Retailer sheet"]
    assert [c.value for c in ws[1]] == ["Style #", "Color Code", "Title", "Product name", "SEO Title", "Key Words"]
    assert ws["A2"].value == "200809" and ws["B2"].value == "FVP" and ws["D2"].value == "Skylar Top"


def test_work_list_api_end_to_end(session, ingested, meta, admin):
    if not session.execute(select(UserRole).where(UserRole.email == "admin@swimusa.com", UserRole.role_code == "pim_admin")).first():
        session.add(UserRole(email="admin@swimusa.com", role_code="pim_admin", brand_scopes=[]))
    session.commit()
    from pim.main import app

    client = TestClient(app)
    content = _xlsx(["UPC", "Product name"], [["840000000011", "Skylar Top"], ["840000000052", "Navy One Piece"], ["1", ""]])
    r = client.post("/api/worklists", headers=ADMIN, data={"name": "UPC drop"}, files={"file": ("drop.xlsx", content, "application/octet-stream")})
    assert r.status_code == 400 and "Confirm that every value" in r.json()["detail"]
    pv = client.post("/api/worklists/preview", headers=ADMIN, files={"file": ("drop.xlsx", content, "application/octet-stream")})
    assert pv.status_code == 200, pv.text
    assert {c["header"]: c["status"] for c in pv.json()["columns"]} == {"UPC": "key", "Product name": "load"}
    bad_map = client.post("/api/worklists/preview", headers=ADMIN, data={"column_map": "[1]"},
                          files={"file": ("drop.xlsx", content, "application/octet-stream")})
    assert bad_map.status_code == 400
    assert session.execute(select(WorkList)).first() is None
    r = client.post("/api/worklists", headers=ADMIN, data={"name": "UPC drop", "approve_all": "true"},
                    files={"file": ("drop.xlsx", content, "application/octet-stream")})
    assert r.status_code == 200, r.text
    wl = r.json()
    assert wl["matched"] == 2 and wl["values_written"] == 2 and wl["unmatched"][0]["value"] == "1"
    assert client.get("/api/worklists", headers=ADMIN).json()[0]["id"] == wl["id"]
    # the grid can show exactly this list
    q = client.post("/api/products/query", headers=ADMIN, json={"level": "style_color", "filters": [{"field": "id", "op": "in", "value": wl["entity_ids"]}],
                                                              "columns": ["attr:product_name"]})
    assert q.status_code == 200 and q.json()["total"] == 2
    assert {row["values"]["product_name"]["value"] for row in q.json()["rows"]} == {"Skylar Top", "Navy One Piece"}
    # gaps against the setup file, then an export of the whole list
    g = client.post(f"/api/worklists/{wl['id']}/gaps", headers=ADMIN, json={"template_id": "setup_file"})
    assert g.status_code == 200 and g.json()["total_rows"] == 2
    assert client.get(f"/api/worklists/{wl['id']}", headers=ADMIN).json()["template_id"] == "setup_file"
    x = client.post(f"/api/worklists/{wl['id']}/export", headers=ADMIN, json={"template_id": "setup_file"})
    assert x.status_code == 200, x.text
    summary = json.loads(x.headers["X-Setup-File-Summary"])
    assert summary["rows_exported"] == 2 and summary["template_id"] == "setup_file"
    assert load_workbook(io.BytesIO(x.content))["Sheet1"]["F3"].value in ("Skylar Top", "Navy One Piece")
    # a channel template cannot be downloaded here
    bad = client.post(f"/api/worklists/{wl['id']}/export", headers=ADMIN, json={"template_id": "channel:shopify-vitamina"})
    assert bad.status_code == 400
    # paste more lines, remove one, rename
    more = client.post(f"/api/worklists/{wl['id']}/lines", headers=ADMIN, json={"text": "200810"})
    assert more.json()["matched"] == 3
    rm = client.post(f"/api/worklists/{wl['id']}/remove", headers=ADMIN, json={"entity_ids": [wl["entity_ids"][0]]})
    assert rm.json()["matched"] == 2
    assert client.patch(f"/api/worklists/{wl['id']}", headers=ADMIN, json={"name": "Renamed"}).json()["name"] == "Renamed"
    # templates API: suggest from a file, save, list, retire
    s = client.post("/api/export-templates/suggest", headers=ADMIN, files={"file": ("amazon.xlsx", _xlsx(["Parent SKU", "Color Code", "Vendor Note"], []), "application/octet-stream")})
    assert s.status_code == 200, s.text
    assert s.json()["unmatched"] == ["Vendor Note"] and s.json()["key_headers"] == {"style": "Parent SKU", "color": "Color Code"}
    saved = client.post("/api/export-templates", headers=ADMIN, json={"name": "Amazon", "columns": s.json()["columns"], "key_headers": s.json()["key_headers"]})
    assert saved.status_code == 201, saved.text
    assert any(t["id"] == saved.json()["id"] for t in client.get("/api/export-templates", headers=ADMIN).json())
    assert client.get("/api/export-templates/sources", headers=ADMIN).json()[0]["source"] == "entity:style_number"
    assert client.delete(f"/api/export-templates/{saved.json()['id']}", headers=ADMIN).status_code == 204
    assert session.get(ExportTemplate, saved.json()["id"]).enabled is False
    assert client.delete(f"/api/worklists/{wl['id']}", headers=ADMIN).status_code == 204
    assert session.get(WorkList, wl["id"]) is None


def test_review_fixes_sheet_title_color_header_sku_fallback_and_first_row_note(session, ingested, meta, admin):
    from pim.models import IdentifierAlias
    from pim.services.export_templates import export_file

    # a template name with characters Excel forbids in a sheet name still exports
    row = save_template(session, meta, admin, {"name": "Nordstrom / Spring: [A]", "columns": [{"header": "Style #", "sources": ["entity:style_number"]}]})
    session.commit()
    fvp = _sc(session, "200809", "FVP")
    result = export_file(session, meta, admin, get_template(session, meta, row.id), [fvp], "x")
    assert load_workbook(io.BytesIO(result.content)).sheetnames[0] == "Nordstrom Spring A"
    # an explicit Color Code column wins over a Color column that comes first
    k = detect_key_columns(["Style #", "Color", "Color Code"])
    assert k.color == "Color Code"
    assert detect_key_columns(["Style #", "Colour"]).color == "Colour"
    # a SKU missing from the alias table still resolves through the entity column
    session.execute(IdentifierAlias.__table__.delete().where(IdentifierAlias.alias_type == "sku"))
    wl = create_work_list(session, meta, admin, text="200811-WLY-OS")
    assert len(wl.entity_ids) == 1
    # differing style-level values on later rows of the same style are reported, not silently dropped
    content = _xlsx(["Style #", "Color Code", "Product name"], [["200809", "FVP", "Skylar Top"], ["200809", "ECB", "Skylar Bralette"]])
    wl = create_work_list(session, meta, admin, file_name="drop.xlsx", content=content, approve_all=True)
    col = wl.loaded_columns[0]
    assert col["written"] == 1 and col["rejected"] == 1 and "first row" in col["reasons"][0]


def test_clear_value_follows_auto_approval(session, ingested, meta, merch, auto_approve):
    from pim.services.values import clear_value

    merch.data_rights["style_details"] = "edit"
    sc = _sc(session, "200809", "FVP")
    assert set_value(session, meta, merch, sc, meta.attributes["customer_color_name"], "Festival Pink").outcome == "approved"
    assert clear_value(session, meta, merch, sc, meta.attributes["customer_color_name"]).outcome == "approved"


def test_exports_never_carry_live_formulas(session, ingested, meta, admin):
    from pim.services.export_templates import _csv_value, export_file

    assert _csv_value('=HYPERLINK("http://x")') == '\'=HYPERLINK("http://x")'
    assert _csv_value("@cmd") == "'@cmd" and _csv_value("+SUM(1)") == "'+SUM(1)"
    assert _csv_value("-3") == "-3" and _csv_value("+2.5") == "+2.5" and _csv_value("- 1/2") == "- 1/2"
    cols = suggest_columns(meta, ["Style #", "Color Code", "Product name"])
    cols.append({"header": "=1+1", "sources": [], "required": False})
    row = save_template(session, meta, admin, {"name": "Formula sheet", "columns": cols})
    session.commit()
    fvp = _sc(session, "200809", "FVP")
    set_value(session, meta, admin, session.get(ProductEntity, fvp.parent_id), meta.attributes["product_name"], "=CMD()")
    result = export_file(session, meta, admin, get_template(session, meta, row.id), [fvp], "Formula")
    ws = load_workbook(io.BytesIO(result.content))["Formula sheet"]
    assert ws["D1"].value == "=1+1" and ws["D1"].data_type == "s"
    assert ws["C2"].value == "=CMD()" and ws["C2"].data_type == "s"


def test_xlsx_upload_rejects_a_zip_bomb(session, ingested, meta, admin):
    import zipfile

    from pim.imports.parsers import check_xlsx_size

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("xl/worksheets/sheet1.xml", b"<row/>" * 2_000_000)  # 12 MB unpacked, tiny packed
    content = buf.getvalue()
    assert len(content) < 100_000
    check_xlsx_size(content)  # within the default cap
    with pytest.raises(ValueError, match="unpacks to more than"):
        check_xlsx_size(content, limit=1024 * 1024)
    with pytest.raises(ValueError, match="not a valid XLSX"):
        check_xlsx_size(b"not a zip")
    # A forged central directory that claims the member is tiny is still rejected: bytes are counted as they
    # actually inflate, and zipfile itself truncates at the declared size and then fails the CRC check.
    forged = bytearray(content)
    name = b"xl/worksheets/sheet1.xml"
    cd = forged.rfind(b"PK\x01\x02")
    assert cd > 0 and forged[cd + 46:cd + 46 + len(name)] == name
    forged[cd + 24:cd + 28] = (10).to_bytes(4, "little")  # uncompressed size in the central directory
    with pytest.raises(ValueError, match="unpacks to more than|not a valid XLSX"):
        check_xlsx_size(bytes(forged), limit=1024 * 1024)
    from pim.services.worklists import WorkListError

    with pytest.raises(WorkListError, match="not a valid XLSX"):
        create_work_list(session, meta, admin, file_name="bomb.xlsx", content=b"not a zip")

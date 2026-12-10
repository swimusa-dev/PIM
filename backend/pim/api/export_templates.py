"""Export templates (simplified workflow, 2026-12-10): list the built-in, channel and saved templates; build a new one
from a file the team was handed; edit and retire saved ones."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel

from pim.api.deps import CurrentUser, Metadata, Session, get_current_user, get_meta, get_session
from pim.api.packages import safe_filename
from pim.auth.identity import require_permission
from pim.imports.parsers import parse_upload
from pim.models import ExportTemplate
from pim.services import export_templates as svc

router = APIRouter(prefix="/api/export-templates", tags=["export-templates"])

MAX_UPLOAD_BYTES = 20 * 1024 * 1024


class TemplateBody(BaseModel):
    name: str
    description: str | None = None
    file_format: str = "xlsx"
    columns: list[dict]
    key_headers: dict = {}
    source_file_name: str | None = None


@router.get("")
def list_templates(session: Session = Depends(get_session), meta: Metadata = Depends(get_meta),
                   user: CurrentUser = Depends(get_current_user)) -> list[dict]:
    return [t.as_dict() for t in svc.list_templates(session, meta)]


@router.get("/sources")
def sources(meta: Metadata = Depends(get_meta), user: CurrentUser = Depends(get_current_user)) -> list[dict]:
    return svc.source_catalog(meta, user)


@router.post("/suggest")
async def suggest(file: UploadFile = File(...), header_row: int | None = Form(None),
                  meta: Metadata = Depends(get_meta), user: CurrentUser = Depends(require_permission("export"))) -> dict:
    """Read the headers of a file someone was handed and propose a column per header."""
    content = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "The file is larger than 20 MB")
    name = safe_filename(file.filename, "template.xlsx")
    try:
        parsed_all = parse_upload(name, content, header_row=header_row)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    parsed = parsed_all[0]
    headers = [c.name for c in parsed.columns]
    groups = [c.group for c in parsed.columns]
    columns = svc.suggest_columns(meta, headers, groups)
    key_headers = {}
    for c in columns:
        if "entity:style_number" in c["sources"] and "style" not in key_headers:
            key_headers["style"] = c["header"]
        if "entity:color_code" in c["sources"] and "color" not in key_headers:
            key_headers["color"] = c["header"]
    return {"source_file_name": name, "sheet": parsed.sheet, "header_row": parsed.header_row, "rows_in_file": len(parsed.rows),
            "columns": columns, "key_headers": key_headers,
            "sheets": [p.sheet for p in parsed_all], "unmatched": [c["header"] for c in columns if not c["sources"]]}


@router.get("/{template_id}")
def detail(template_id: str, session: Session = Depends(get_session), meta: Metadata = Depends(get_meta),
           user: CurrentUser = Depends(get_current_user)) -> dict:
    spec = svc.get_template(session, meta, template_id)
    if spec is None:
        raise HTTPException(404, "Unknown export template")
    return spec.as_dict()


@router.post("", status_code=201)
def create(body: TemplateBody, session: Session = Depends(get_session), meta: Metadata = Depends(get_meta),
           user: CurrentUser = Depends(require_permission("export"))) -> dict:
    try:
        row = svc.save_template(session, meta, user, body.model_dump())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    session.commit()
    return svc.get_template(session, meta, row.id).as_dict()  # type: ignore[union-attr]


@router.put("/{template_id}")
def update(template_id: str, body: TemplateBody, session: Session = Depends(get_session), meta: Metadata = Depends(get_meta),
           user: CurrentUser = Depends(require_permission("export"))) -> dict:
    row = session.get(ExportTemplate, template_id)
    if row is None or not row.enabled:
        raise HTTPException(404, "Only saved templates can be edited")
    if row.created_by != user.email and not user.can("admin_metadata"):
        raise HTTPException(403, "Only the person who saved this template, or a PIM Admin, can change it")
    try:
        svc.save_template(session, meta, user, body.model_dump(), row=row)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    session.commit()
    return svc.get_template(session, meta, row.id).as_dict()  # type: ignore[union-attr]


@router.delete("/{template_id}", status_code=204)
def delete(template_id: str, session: Session = Depends(get_session),
           user: CurrentUser = Depends(require_permission("export"))) -> Response:
    row = session.get(ExportTemplate, template_id)
    if row is None:
        raise HTTPException(404, "Only saved templates can be deleted")
    if row.created_by != user.email and not user.can("admin_metadata"):
        raise HTTPException(403, "Only the person who saved this template, or a PIM Admin, can delete it")
    row.enabled = False
    session.commit()
    return Response(status_code=204)

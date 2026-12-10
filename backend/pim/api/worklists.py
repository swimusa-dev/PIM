"""Work lists (simplified workflow, 2026-12-10): upload or paste a list, match it, load its columns, run a gap analysis
against an export template, and export."""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import select

from pim.api.deps import CurrentUser, Metadata, Session, get_current_user, get_meta, get_session
from pim.api.packages import safe_filename
from pim.auth.identity import require_permission
from pim.export.setup_file import XLSX_MEDIA_TYPE, SetupFileResult
from pim.models import WorkList
from pim.models._common import utcnow
from pim.services import worklists as svc
from pim.services.export_templates import export_file, gap_analysis, get_template

router = APIRouter(prefix="/api/worklists", tags=["worklists"])

MAX_UPLOAD_BYTES = 50 * 1024 * 1024


class PatchBody(BaseModel):
    name: str | None = None
    template_id: str | None = None


class GapsBody(BaseModel):
    template_id: str


class ExportBody(BaseModel):
    template_id: str
    file_name: str | None = None
    entity_ids: list[str] | None = None  # a subset of the list, for example only the rows still with gaps


class LinesBody(BaseModel):
    text: str


class RemoveBody(BaseModel):
    entity_ids: list[str]


def _get(session: Session, user: CurrentUser, wl_id: str) -> WorkList:
    wl = session.get(WorkList, wl_id)
    if wl is None:
        raise HTTPException(404, "Work list not found")
    return wl


def _owner_or_admin(user: CurrentUser, wl: WorkList) -> None:
    if wl.created_by != user.email and not user.can("admin_metadata"):
        raise HTTPException(403, "Only the person who made this list, or a PIM Admin, can change it")


def _column_map(raw: str | None) -> dict[str, str] | None:
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise HTTPException(400, "column_map must be a JSON object of file column -> PIM field") from exc
    if not isinstance(data, dict) or not all(isinstance(k, str) and isinstance(v, (str, type(None))) for k, v in data.items()):
        raise HTTPException(400, "column_map must be a JSON object of file column -> PIM field")
    return {k: (v or "") for k, v in data.items()}


async def _read_file(file: UploadFile) -> tuple[str, bytes]:
    content = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "The file is larger than 50 MB")
    return safe_filename(file.filename, "list.xlsx"), content


@router.post("/preview")
async def preview(file: UploadFile = File(...), column_map: str | None = Form(None), session: Session = Depends(get_session),
                  meta: Metadata = Depends(get_meta), user: CurrentUser = Depends(get_current_user)) -> dict:
    """The mapping step: every column of the file with the PIM field it would load into, checked value by value.
    Nothing is written."""
    file_name, content = await _read_file(file)
    try:
        return svc.preview_upload(session, meta, user, file_name, content, _column_map(column_map))
    except svc.WorkListError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("")
async def create(file: UploadFile | None = File(None), text: str | None = Form(None), name: str | None = Form(None),
                 approve_all: bool = Form(False), column_map: str | None = Form(None), session: Session = Depends(get_session),
                 meta: Metadata = Depends(get_meta), user: CurrentUser = Depends(get_current_user)) -> dict:
    content = None
    file_name = None
    if file is not None and file.filename:
        file_name, content = await _read_file(file)
    try:
        wl = svc.create_work_list(session, meta, user, name=name, file_name=file_name, content=content, text=text,
                                  approve_all=approve_all, column_map=_column_map(column_map))
    except svc.WorkListError as exc:
        raise HTTPException(400, str(exc)) from exc
    session.commit()
    return svc.work_list_dict(wl)


@router.get("")
def list_work_lists(mine: bool = False, limit: int = 50, session: Session = Depends(get_session),
                    user: CurrentUser = Depends(get_current_user)) -> list[dict]:
    stmt = select(WorkList).order_by(WorkList.updated_at.desc()).limit(max(1, min(limit, 200)))
    if mine:
        stmt = stmt.where(WorkList.created_by == user.email)
    return [svc.work_list_dict(w) for w in session.execute(stmt).scalars()]


@router.get("/{wl_id}")
def detail(wl_id: str, session: Session = Depends(get_session), user: CurrentUser = Depends(get_current_user)) -> dict:
    return svc.work_list_dict(_get(session, user, wl_id))


@router.patch("/{wl_id}")
def patch(wl_id: str, body: PatchBody, session: Session = Depends(get_session), meta: Metadata = Depends(get_meta),
          user: CurrentUser = Depends(get_current_user)) -> dict:
    wl = _get(session, user, wl_id)
    _owner_or_admin(user, wl)
    if body.name is not None and body.name.strip():
        wl.name = body.name.strip()[:200]
    if body.template_id is not None:
        if body.template_id and get_template(session, meta, body.template_id) is None:
            raise HTTPException(404, "Unknown export template")
        wl.template_id = body.template_id or None
    session.commit()
    return svc.work_list_dict(wl)


@router.delete("/{wl_id}", status_code=204)
def delete(wl_id: str, session: Session = Depends(get_session), user: CurrentUser = Depends(get_current_user)) -> Response:
    wl = _get(session, user, wl_id)
    _owner_or_admin(user, wl)
    session.delete(wl)
    session.commit()
    return Response(status_code=204)


@router.post("/{wl_id}/lines")
def add_lines(wl_id: str, body: LinesBody, session: Session = Depends(get_session), meta: Metadata = Depends(get_meta),
              user: CurrentUser = Depends(get_current_user)) -> dict:
    wl = _get(session, user, wl_id)
    _owner_or_admin(user, wl)
    svc.add_identifiers(session, meta, user, wl, body.text)
    session.commit()
    return svc.work_list_dict(wl)


@router.post("/{wl_id}/remove")
def remove(wl_id: str, body: RemoveBody, session: Session = Depends(get_session), user: CurrentUser = Depends(get_current_user)) -> dict:
    wl = _get(session, user, wl_id)
    _owner_or_admin(user, wl)
    svc.remove_entities(wl, body.entity_ids)
    session.commit()
    return svc.work_list_dict(wl)


@router.post("/{wl_id}/gaps")
def gaps(wl_id: str, body: GapsBody, session: Session = Depends(get_session), meta: Metadata = Depends(get_meta),
         user: CurrentUser = Depends(get_current_user)) -> dict:
    wl = _get(session, user, wl_id)
    spec = get_template(session, meta, body.template_id)
    if spec is None:
        raise HTTPException(404, "Unknown export template")
    ents = svc.entities_of(session, user, wl)
    result = gap_analysis(session, meta, user, spec, ents)
    if wl.template_id != spec.id and (wl.created_by == user.email or user.can("admin_metadata")):
        wl.template_id = spec.id
        session.commit()
    return result


def _file_response(result: SetupFileResult, extra: dict | None = None) -> Response:
    media = XLSX_MEDIA_TYPE if result.file_name.lower().endswith(".xlsx") else "text/csv; charset=utf-8"
    summary = {**result.summary, **(extra or {})}
    return Response(content=result.content, media_type=media, headers={
        "Content-Disposition": f'attachment; filename="{result.file_name}"',
        "X-Setup-File-Summary": json.dumps(summary, ensure_ascii=True),
        "Access-Control-Expose-Headers": "X-Setup-File-Summary, Content-Disposition",
    })


@router.post("/{wl_id}/export")
def export(wl_id: str, body: ExportBody, session: Session = Depends(get_session), meta: Metadata = Depends(get_meta),
           user: CurrentUser = Depends(require_permission("export"))) -> Response:
    wl = _get(session, user, wl_id)
    spec = get_template(session, meta, body.template_id)
    if spec is None:
        raise HTTPException(404, "Unknown export template")
    ents = svc.entities_of(session, user, wl)
    if body.entity_ids:
        keep = set(body.entity_ids)
        ents = [e for e in ents if e.id in keep]
    if not ents:
        raise HTTPException(404, "The list has no style-colors to export")
    stem = safe_filename(body.file_name, "").removesuffix(".xlsx").removesuffix(".csv") or safe_filename(f"{wl.name}_{spec.name}", "PIM_export")
    try:
        result = export_file(session, meta, user, spec, ents, title=stem)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    wl.last_exported_at = utcnow()
    wl.template_id = spec.id
    if spec.row is not None:
        spec.row.touch()
    session.commit()
    return _file_response(result, {"template_id": spec.id, "rows_exported": len(ents)})

"""The simplified workflow of 2026-12-10: a work list (upload, match, review, export) and saved export templates."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from pim.db.session import Base
from pim.models._common import IdMixin, TimestampMixin, utcnow


class WorkList(Base, IdMixin, TimestampMixin):
    """A list of style-colors a user is working: where it came from, what matched, and what the upload loaded."""

    __tablename__ = "work_list"
    __table_args__ = (Index("ix_work_list_owner", "created_by", "created_at"),)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    created_by: Mapped[str] = mapped_column(String(200), nullable=False)
    source_file_name: Mapped[str | None] = mapped_column(String(300), nullable=True)
    entity_ids: Mapped[list] = mapped_column(JSON, default=list)  # style-color ids, in upload order
    lines: Mapped[int] = mapped_column(Integer, default=0)  # identifier lines in the upload
    unmatched: Mapped[list] = mapped_column(JSON, default=list)  # [{"line": 3, "value": "6000150-XYZ", "reason": "..."}]
    key_kinds: Mapped[list] = mapped_column(JSON, default=list)  # identifier kinds seen: style, style_color, upc, sku
    loaded_columns: Mapped[list] = mapped_column(JSON, default=list)  # [{"header": "...", "attribute_code": "...", "written": 12, "rejected": 0}]
    skipped_columns: Mapped[list] = mapped_column(JSON, default=list)  # headers the upload had that map to nothing
    values_written: Mapped[int] = mapped_column(Integer, default=0)
    change_set_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    template_id: Mapped[str | None] = mapped_column(String(64), nullable=True)  # last export template picked
    last_exported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ExportTemplate(Base, IdMixin, TimestampMixin):
    """A saved export layout: an ordered list of columns, each reading PIM sources in order (see export.setup_file).

    Built-in templates (the setup file, the channel feeds) are not rows here; they come from code and metadata and
    are listed beside these by services.export_templates.
    """

    __tablename__ = "export_template"
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    file_format: Mapped[str] = mapped_column(String(8), default="xlsx")  # xlsx | csv
    columns: Mapped[list] = mapped_column(JSON, default=list)  # [{"header", "group", "sources", "required", "width"}]
    key_headers: Mapped[dict] = mapped_column(JSON, default=dict)  # {"style": "Style #", "color": "Color Code"}
    source_file_name: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_by: Mapped[str] = mapped_column(String(200), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    __table_args__ = (Index("ix_export_template_name", "name"),)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    def touch(self) -> None:
        self.last_used_at = utcnow()


class ColumnMapChoice(Base, IdMixin):
    """A person's own answer to "which PIM field does this file column load into", remembered for their next upload.
    An empty attribute_code means they chose not to load the column."""

    __tablename__ = "column_map_choice"
    __table_args__ = (UniqueConstraint("email", "header_key", name="uq_column_map_choice"),)
    email: Mapped[str] = mapped_column(String(200), nullable=False)
    header_key: Mapped[str] = mapped_column(String(300), nullable=False)  # normalize_header() of the file column
    attribute_code: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

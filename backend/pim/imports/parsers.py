"""IMP-01 file parsing: CSV and XLSX (multiple sheets, header row not necessarily row 1, merged group header rows
like today's setup file, dates as text, curly quotes). Also recognizes keyed worksheets (IMP-12) by their hidden
`_pim` sheet. Everything is returned as strings; typing happens in validation against attribute metadata."""

from __future__ import annotations

import csv
import hashlib
import io
import re
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from openpyxl import load_workbook

WORKSHEET_SHEET = "_pim"
MAX_HEADER_SCAN = 15


@dataclass
class ColumnInfo:
    name: str
    group: str | None = None
    samples: list[str] = field(default_factory=list)
    index: int = 0


@dataclass
class ParsedFile:
    name: str
    sheet: str | None
    header_row: int  # 1-based
    group_header_row: int | None
    data_start_row: int
    columns: list[ColumnInfo]
    rows: list[dict[str, str]]
    worksheet_meta: dict | None = None
    hidden_columns: list[str] = field(default_factory=list)

    def as_dict(self, index: int, precedence: int) -> dict:
        return {"index": index, "name": self.name, "sheet": self.sheet, "header_row": self.header_row,
                "group_header_row": self.group_header_row, "data_start_row": self.data_start_row, "rows": len(self.rows),
                "columns": [{"name": c.name, "group": c.group, "samples": c.samples} for c in self.columns],
                "precedence": precedence, "worksheet_meta": self.worksheet_meta, "signature": structure_signature([c.name for c in self.columns])}


def _cell_str(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, datetime):
        return v.date().isoformat() if v.time() == datetime.min.time() else v.isoformat()
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).replace("“", '"').replace("”", '"').replace("‘", "'").replace("’", "'").strip()


def normalize_header(h: str) -> str:
    return re.sub(r"\s+", " ", h.strip().lower())


def structure_signature(headers: list[str]) -> str:
    """Stable id of a file layout (IMP-02 auto-apply): hash of the normalized header names in order."""
    joined = "|".join(normalize_header(h) for h in headers if h)
    return hashlib.sha1(joined.encode("utf-8")).hexdigest()[:16]


def detect_header(grid: list[list[str]]) -> tuple[int, int | None]:
    """Return (header_row_idx, group_header_row_idx) as 0-based indexes.

    The header row is the row within the first MAX_HEADER_SCAN rows with the most distinct non-empty text cells.
    The row above it is a group header when it is mostly text, has fewer distinct values than filled cells (merged
    group cells repeat after forward-fill, or are blank), and the row above that is not more header-like."""
    best, best_score = 0, -1
    for i, row in enumerate(grid[:MAX_HEADER_SCAN]):
        cells = [c for c in row if c]
        if not cells:
            continue
        texts = [c for c in cells if not _looks_numeric(c)]
        score = len(set(texts)) + (0.5 if len(texts) == len(cells) else 0)
        if score > best_score:
            best, best_score = i, score
    group_idx = None
    if best > 0:
        above = [c for c in grid[best - 1] if c]
        header_filled = len([c for c in grid[best] if c])
        # a group row repeats values (or leaves merged cells blank), is all text, and has fewer distinct values
        # than the header has columns; a single title cell does not qualify
        if len(above) >= 2 and all(not _looks_numeric(c) for c in above) and len(set(above)) < header_filled:
            group_idx = best - 1
    return best, group_idx


def _looks_numeric(s: str) -> bool:
    try:
        float(s.replace(",", ""))
        return True
    except ValueError:
        return False


def _build(name: str, sheet: str | None, grid: list[list[str]], header_row: int | None = None,
           group_row: int | None = None, worksheet_meta: dict | None = None, hidden: list[str] | None = None,
           data_start: int | None = None) -> ParsedFile:
    """Indexes are 0-based. When header_row is given, group_row is used as given (None means no group row) and
    data_start defaults to the row after the header."""
    if header_row is None:
        h, g = detect_header(grid)
    else:
        h, g = header_row, group_row
    if not grid or h < 0 or h >= len(grid):
        raise ValueError(f"Header row {h + 1} is outside the file ({len(grid)} rows)")
    if g is not None and (g < 0 or g >= h):
        raise ValueError("The group header row must be above the header row")
    first_data = h + 1 if data_start is None else data_start
    if first_data <= h:
        raise ValueError("Data must start below the header row")
    headers_raw = grid[h] if h < len(grid) else []
    width = max((len(r) for r in grid), default=0)
    headers: list[str] = []
    seen: dict[str, int] = {}
    for i in range(width):
        hname = headers_raw[i] if i < len(headers_raw) else ""
        hname = hname or f"Column {i + 1}"
        if hname in seen:
            seen[hname] += 1
            hname = f"{hname} ({seen[hname]})"
        else:
            seen[hname] = 1
        headers.append(hname)
    groups: list[str | None] = [None] * width
    if g is not None:
        last = None
        for i in range(width):
            val = grid[g][i] if i < len(grid[g]) else ""
            if val:
                last = val
            groups[i] = last
    rows: list[dict[str, str]] = []
    for r in grid[first_data:]:
        if not any(c for c in r):
            continue
        rows.append({headers[i]: (r[i] if i < len(r) else "") for i in range(width)})
    columns = []
    for i, hname in enumerate(headers):
        samples = [row[hname] for row in rows if row.get(hname)][:3]
        columns.append(ColumnInfo(name=hname, group=groups[i], samples=samples, index=i))
    return ParsedFile(name=name, sheet=sheet, header_row=h + 1, group_header_row=(g + 1) if g is not None else None,
                      data_start_row=first_data + 1, columns=columns, rows=rows, worksheet_meta=worksheet_meta, hidden_columns=hidden or [])


def _idx(v: int | None) -> int | None:
    return None if v is None else v - 1


def parse_csv(name: str, content: bytes, header_row: int | None = None, group_header_row: int | None = None,
              data_start_row: int | None = None) -> ParsedFile:
    text = content.decode("utf-8-sig", errors="replace")
    grid = [[_cell_str(c) for c in row] for row in csv.reader(io.StringIO(text))]
    return _build(name, None, grid, _idx(header_row), _idx(group_header_row), data_start=_idx(data_start_row))


MAX_UNPACKED_BYTES = 100 * 1024 * 1024
"""An xlsx is a zip. A small crafted file can unpack to many gigabytes of sheet XML, so the unpacked size is
checked before openpyxl builds every cell in memory."""


def check_xlsx_size(content: bytes, limit: int = MAX_UNPACKED_BYTES) -> None:
    too_big = f"The workbook unpacks to more than {limit // (1024 * 1024)} MB; split it into smaller files"
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as zf:
            unpacked = 0
            for info in zf.infolist():
                if info.file_size > limit:
                    raise ValueError(too_big)
                # The declared size can be forged, so count the bytes as they actually inflate.
                with zf.open(info) as member:
                    while chunk := member.read(1024 * 1024):
                        unpacked += len(chunk)
                        if unpacked > limit:
                            raise ValueError(too_big)
    except zipfile.BadZipFile as exc:
        raise ValueError("The file is not a valid XLSX workbook") from exc


def parse_xlsx(name: str, content: bytes, header_row: int | None = None, group_header_row: int | None = None,
               data_start_row: int | None = None, only_sheet: str | None = None) -> list[ParsedFile]:
    check_xlsx_size(content)
    wb = load_workbook(io.BytesIO(content), data_only=True, read_only=False)
    meta = read_worksheet_meta(wb)
    out: list[ParsedFile] = []
    for ws in wb.worksheets:
        if ws.title == WORKSHEET_SHEET or ws.sheet_state != "visible" and meta is None:
            continue
        if meta is not None and ws.title.lower() == "instructions":
            continue
        if only_sheet is not None and ws.title != only_sheet:
            continue
        grid = [[_cell_str(c) for c in row] for row in ws.iter_rows(values_only=True)]
        if not any(any(c for c in r) for r in grid):
            continue
        hidden = [k for k, dim in ws.column_dimensions.items() if dim.hidden]
        hr, gr, ds = (None, None, None)
        if meta is not None:
            hr, gr = int(meta.get("header_row", 2)) - 1, int(meta.get("group_header_row", 1)) - 1
        elif header_row is not None:
            hr, gr, ds = _idx(header_row), _idx(group_header_row), _idx(data_start_row)
        out.append(_build(name, ws.title, grid, hr, gr, meta, hidden, data_start=ds))
        if meta is not None:
            break  # a keyed worksheet has one data sheet
    return out


def read_worksheet_meta(wb) -> dict | None:  # noqa: ANN001
    if WORKSHEET_SHEET not in wb.sheetnames:
        return None
    ws = wb[WORKSHEET_SHEET]
    meta: dict[str, Any] = {}
    for row in ws.iter_rows(values_only=True):
        if row and row[0] is not None:
            meta[str(row[0])] = row[1]
    return meta if meta.get("worksheet_id") else None


def parse_upload(filename: str, content: bytes, header_row: int | None = None, group_header_row: int | None = None,
                 data_start_row: int | None = None, only_sheet: str | None = None) -> list[ParsedFile]:
    """Rows are 1-based as a person reads them in Excel. With header_row given, detection is skipped."""
    lower = filename.lower()
    if lower.endswith(".csv") or lower.endswith(".txt"):
        return [parse_csv(filename, content, header_row, group_header_row, data_start_row)]
    if lower.endswith(".xlsx") or lower.endswith(".xlsm"):
        return parse_xlsx(filename, content, header_row, group_header_row, data_start_row, only_sheet)
    raise ValueError("Unsupported file type; upload CSV or XLSX")

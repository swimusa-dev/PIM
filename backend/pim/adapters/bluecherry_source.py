"""BlueCherry Style Master source (IMP-09, P1). The ERP already lands in Delta (catalog swim_data_whse).

Two implementations behind one interface:
  - DeltaStyleMasterSource: reads the Delta table through a SQL warehouse (Databricks SQL Statement API).
    Once the Lakebase synced table exists (PLT-00 step 6), point `table` at it via the same SQL.
  - CsvStyleMasterSource: reads a CSV export (local dev, tests, fixtures).

Both yield dicts with lower_snake_case keys. The hierarchy keys the app needs are: style_number, color_code, size,
sku, upc. Everything else is mapped to attributes through AttributeDefinition.erp_column (metadata, not code).
PLM columns (YPLM*) are ignored on purpose (D-08), except YPLMContent1 to 4, which the Product Information Master
File carries as export-only fields (D-21).
"""

from __future__ import annotations

import csv
import re
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

from pim.config import get_settings

KEY_ALIASES = {
    # canonical -> accepted column headers (normalized lower_snake). Extend as the real Style Master dictates.
    "style_number": ["style_number", "style", "style_no", "style_#", "correct_style_#", "style_num"],
    "color_code": ["color_code", "color", "colour_code", "color_cd"],
    "size": ["size", "size_code", "style_master_size", "sz"],
    "sku": ["sku", "sku_number", "upc_sku", "item_number"],
    "upc": ["upc", "upc_code", "style_master_upc", "gtin", "ean"],
    "parent_sku": ["parent_sku"],
    "gms_style_no": ["gms_style_no", "gms_style_number", "legacy_style"],
    "product_type": ["product_type", "class", "category", "item_type"],
    "division": ["division", "division_desc", "division_name", "div"],
    "sub_division": ["sub_division", "subdivision", "sub_div", "sub_division_desc", "sub_division_name"],
    "brand_name": ["brand_name", "brand"],
    "brand_classification": ["brand_classification"],
    "style_description": ["style_description", "style_desc", "description"],
    "color_description": ["color_description", "color_desc", "color_name", "colour_description"],
    "season": ["season", "season_code", "season_cd"],
    "style_status": ["style_status", "status", "style_status_desc"],
    "delivery_date": ["delivery_date", "wholesale_delivery_date", "delivery"],
    "discontinued": ["discontinued", "is_discontinued", "inactive"],
    "pack_type": ["pack_type", "prepack", "assortment"],
    "pack_components": ["pack_components", "component_skus"],
}


# Full Style Master fields the Product Information Master File carries (D-21). Canonical key -> accepted headers. The
# canonical key is the attribute's erp_column; the Master File header (division_cd) and the _code spelling are accepted.
STYLE_MASTER_ALIASES = {
    "division_code": ["division_code", "division_cd"],
    "sub_division_code": ["sub_division_code", "sub_division_cd", "subdivision_cd", "subdivision_code"],
    "style_ref_desc": ["style_ref_desc", "style_ref_description", "style_reference_desc"],
    "color_nrf": ["color_nrf", "color_nrf_code", "nrf_color"],
    "size_class": ["size_class"],
    "size_range_code": ["size_range_code", "size_range_cd"],
    "brand_code": ["brand_code", "brand_cd"],
    "product_category_code": ["product_category_code", "product_category_cd"],
    "product_category": ["product_category"],
    "body_type_code": ["body_type_code", "body_type_cd"],
    "body_type": ["body_type"],
    "construction_code": ["construction_code", "construction_cd"],
    "construction": ["construction"],
    "silhouette_code": ["silhouette_code", "silhouette_cd"],
    "fabric_type_code": ["fabric_type_code", "fabric_type_cd"],
    "fabric_type": ["fabric_type"],
    "group_name_code": ["group_name_code", "group_name_cd"],
    "prod_type_code": ["prod_type_code", "prod_type_cd"],
    "sub_silhouette_code": ["sub_silhouette_code", "sub_silhouette_cd"],
    "sub_silhouette": ["sub_silhouette"],
    "frame_code": ["frame_code", "frame_cd"],
    "frame": ["frame"],
    "strap_construction": ["strap_construction"],
    "bra_construction": ["bra_construction"],
    "body_construction": ["body_construction"],
    "sleeve_length": ["sleeve_length"],
    "garment_back_type": ["garment_back_type"],
    "hardware": ["hardware"],
    "sheerness_level": ["sheerness_level"],
    "upf_rating": ["upf_rating", "upf"],
    "liability_code": ["liability_code", "liability_cd"],
    "sub_brand": ["sub_brand"],
    "sub_brand_sum": ["sub_brand_sum"],
    "foil_category": ["foil_category"],
    "origin_season": ["origin_season"],
    "print_placement": ["print_placement"],
    "segment_code": ["segment_code", "segment_cd"],
    "style_content_code": ["style_content_code", "style_content_cd"],
    **{f"yplm_content_{n}": [f"yplm_content_{n}", f"yplmcontent{n}", f"yplm_content{n}"] for n in range(1, 5)},
}
KEY_ALIASES.update(STYLE_MASTER_ALIASES)


def normalize_header(h: str) -> str:
    return re.sub(r"[^a-z0-9#]+", "_", h.strip().lower()).strip("_")


def canonicalize(row: dict[str, Any]) -> dict[str, Any]:
    """Rename recognized headers to canonical keys; keep every other column as normalized lower_snake."""
    out: dict[str, Any] = {}
    normalized = {normalize_header(k): v for k, v in row.items() if k is not None}
    taken: set[str] = set()
    for canon, aliases in KEY_ALIASES.items():
        for a in aliases:
            if a in normalized and a not in taken:
                out[canon] = normalized[a]
                taken.add(a)
                break
    for k, v in normalized.items():
        if k not in taken and k not in out:
            if k.startswith("yplm"):
                continue  # D-08: PLM is not a competing source (YPLMContent1 to 4 are kept above, D-21)
            out[k] = v
    return out


class CsvStyleMasterSource:
    name = "bluecherry_csv"

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def read_changes(self, since: datetime | None = None) -> Iterator[dict[str, Any]]:
        with self.path.open(newline="", encoding="utf-8-sig") as fh:
            for row in csv.DictReader(fh):
                yield canonicalize(row)


class DeltaStyleMasterSource:
    """Reads the Style Master through Databricks SQL (Statement Execution API via the SDK).

    The Image Relay export view repeats each SKU once per warehouse (3 million rows for 127 thousand SKUs) across
    166 columns, far past the 25 MB inline result limit. So the source asks only for the columns the ingest uses
    (`wanted_columns`, set by the ingest from the attribute metadata, plus every key alias), de-duplicates in SQL,
    and reads the table in hash slices of the style number so each result stays small.
    """

    name = "bluecherry_delta"
    SLICES = 16

    def __init__(self, table: str | None = None, warehouse_id: str | None = None, updated_column: str | None = None) -> None:
        s = get_settings()
        self.table = table or s.style_master_table
        self.warehouse_id = warehouse_id or s.sql_warehouse_id
        self.updated_column = updated_column
        # Normalized headers (see normalize_header) the ingest reads beyond the key aliases; None means every column.
        self.wanted_columns: set[str] | None = None
        self._w: Any = None
        self._columns: list[str] | None = None
        self._style_col: str | None = None

    def _execute(self, w: Any, sql: str) -> tuple[list[str], Iterator[list[Any]]]:
        from databricks.sdk.service.sql import Disposition, Format, StatementState

        resp = w.statement_execution.execute_statement(
            statement=sql, warehouse_id=self.warehouse_id, wait_timeout="50s",
            disposition=Disposition.INLINE, format=Format.JSON_ARRAY,
        )
        while resp.status and resp.status.state in (StatementState.PENDING, StatementState.RUNNING):
            resp = w.statement_execution.get_statement(resp.statement_id)
        if resp.status and resp.status.state != StatementState.SUCCEEDED:
            raise RuntimeError(f"Style Master query failed: {resp.status.error}")
        cols = [c.name for c in resp.manifest.schema.columns]

        def rows() -> Iterator[list[Any]]:
            chunk = resp.result
            while chunk is not None:
                yield from chunk.data_array or []
                if chunk.next_chunk_index is None:
                    break
                chunk = w.statement_execution.get_statement_result_chunk_n(resp.statement_id, chunk.next_chunk_index)

        return cols, rows()

    def _select_columns(self, w: Any) -> list[str]:
        _, described = self._execute(w, f"DESCRIBE TABLE {self.table}")
        names: list[str] = []
        for row in described:
            name = (row[0] or "").strip()
            if not name or name.startswith("#"):
                break  # DESCRIBE lists partition and detail sections after a blank or "#" row
            names.append(name)
        if self.wanted_columns is None:
            return names
        wanted = {a for aliases in KEY_ALIASES.values() for a in aliases} | self.wanted_columns
        return [n for n in names if normalize_header(n) in wanted]

    def _plan(self, w: Any) -> tuple[list[str], str | None]:
        """The columns to select and the style column the slices hash (None: the table has no recognizable one)."""
        if self._columns is None:
            self._columns = self._select_columns(w)
            by_header = {normalize_header(c): c for c in self._columns}
            self._style_col = next((by_header[a] for a in KEY_ALIASES["style_number"] if a in by_header), None)
        return self._columns, self._style_col

    def _client(self) -> Any:
        from databricks.sdk import WorkspaceClient

        if not self.warehouse_id:
            raise RuntimeError("PIM_SQL_WAREHOUSE_ID is required for Delta reads")
        if self._w is None:
            self._w = WorkspaceClient()
        return self._w

    def slice_ids(self) -> list[int]:
        """Slice numbers for read_slice. A table with no style column cannot be sliced and is one slice."""
        _, style_col = self._plan(self._client())
        return list(range(self.SLICES)) if style_col else [0]

    def read_slice(self, k: int, since: datetime | None = None) -> Iterator[dict[str, Any]]:
        """Rows whose style number hashes to slice k, narrowed to the needed columns and de-duplicated in SQL."""
        w = self._client()
        columns, style_col = self._plan(w)
        select = ", ".join(f"`{c}`" for c in columns)
        conds = []
        if since and self.updated_column:
            conds.append(f"`{self.updated_column}` >= '{since.isoformat()}'")
        if style_col:
            conds.append(f"pmod(xxhash64(`{style_col}`), {self.SLICES}) = {int(k)}")
        sql = f"SELECT DISTINCT {select} FROM {self.table}" + (f" WHERE {' AND '.join(conds)}" if conds else "")
        cols, rows = self._execute(w, sql)
        for arr in rows:
            yield canonicalize(dict(zip(cols, arr, strict=False)))

    def read_changes(self, since: datetime | None = None) -> Iterator[dict[str, Any]]:
        for k in self.slice_ids():
            yield from self.read_slice(k, since)

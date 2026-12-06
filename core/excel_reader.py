"""
Robust Excel ingestion.

* Detects the *real* file format from magic bytes (files named ``.xls`` are often
  XLSX in disguise — exactly the case for the sample files).
* Locates the sheet and header row that best match the expected schema.
* Maps arbitrary header spellings to canonical field names.
* Never mutates the source: everything is read from an in-memory copy of the bytes.
"""
from __future__ import annotations

import hashlib
import io
import logging
import re
import warnings
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO

import pandas as pd

logger = logging.getLogger(__name__)

XLSX_MAGIC = b"PK\x03\x04"
XLS_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
HEADER_SCAN_ROWS = 15


class ExcelReadError(Exception):
    """Raised when a file cannot be interpreted as a supported spreadsheet."""


@dataclass
class SourceFile:
    """An immutable, in-memory copy of an uploaded file."""

    name: str
    data: bytes

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.data).hexdigest()

    @property
    def size_kb(self) -> float:
        return round(len(self.data) / 1024, 1)

    @classmethod
    def from_path(cls, path: str | Path) -> "SourceFile":
        p = Path(path)
        return cls(name=p.name, data=p.read_bytes())

    @classmethod
    def from_upload(cls, uploaded: BinaryIO, name: str | None = None) -> "SourceFile":
        data = uploaded.getvalue() if hasattr(uploaded, "getvalue") else uploaded.read()
        return cls(name=name or getattr(uploaded, "name", "uploaded_file"), data=bytes(data))


@dataclass
class LoadedTable:
    """A parsed table plus everything we learned about its structure."""

    source: SourceFile
    file_format: str
    sheet_name: str
    sheet_names: list[str]
    header_row: int                      # 0-based row index of the header within the sheet
    df: pd.DataFrame                     # original columns, original order, data rows only
    column_map: dict[str, str]           # canonical field -> original header
    missing_required: list[str] = field(default_factory=list)
    missing_recommended: list[str] = field(default_factory=list)
    unmapped_columns: list[str] = field(default_factory=list)
    applied_batches: list[str] = field(default_factory=list)   # sync batches already applied
    row_numbers: list[int] = field(default_factory=list)       # 1-based sheet row of each data row

    def col(self, canonical: str) -> str | None:
        return self.column_map.get(canonical)

    def excel_row(self, idx: int) -> int:
        """1-based Excel row number of a data row (exact even when blank rows were skipped)."""
        if self.row_numbers:
            return self.row_numbers[int(idx)]
        return self.header_row + 2 + int(idx)

    @property
    def is_valid(self) -> bool:
        return not self.missing_required


def sniff_format(data: bytes, name: str = "") -> str:
    """Return 'xlsx', 'xls' or 'csv' based on content, falling back to the extension."""
    if data.startswith(XLSX_MAGIC):
        return "xlsx"
    if data.startswith(XLS_MAGIC):
        return "xls"
    suffix = Path(name).suffix.lower()
    if suffix in {".csv", ".txt"}:
        return "csv"
    head = data[:2048]
    try:
        text = head.decode("utf-8")
        if "," in text or "\t" in text:
            return "csv"
    except UnicodeDecodeError:
        pass
    raise ExcelReadError(
        f"'{name}' is not a recognised spreadsheet (expected XLSX, XLS or CSV content)."
    )


def normalize_header(text: object) -> str:
    return re.sub(r"[^a-z0-9]", "", str(text).strip().lower())


def _read_raw_sheets(src: SourceFile, fmt: str) -> dict[str, pd.DataFrame]:
    buf = io.BytesIO(src.data)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # openpyxl "unknown extension" noise
        if fmt == "csv":
            return {"Sheet1": pd.read_csv(buf, header=None, dtype=object)}
        engine = "openpyxl" if fmt == "xlsx" else "xlrd"
        try:
            return pd.read_excel(buf, sheet_name=None, header=None, dtype=object, engine=engine)
        except ImportError as exc:  # xlrd missing for legacy .xls
            raise ExcelReadError(f"Reading legacy .xls requires the '{engine}' package.") from exc
        except Exception as exc:  # corrupted / password-protected / etc.
            raise ExcelReadError(f"Could not open '{src.name}': {exc}") from exc


def _score_header(values: list[object], schema: dict[str, list[str]]) -> tuple[int, dict[str, int]]:
    """How many schema fields are recognised in a candidate header row."""
    normalized = [normalize_header(v) for v in values]
    mapping: dict[str, int] = {}
    used: set[int] = set()
    # Exact canonical / alias match first, in schema order, so "MRP" isn't stolen by "price".
    for canonical, aliases in schema.items():
        alias_norm = [normalize_header(a) for a in [canonical, *aliases]]
        for pos, h in enumerate(normalized):
            if pos in used or not h:
                continue
            if h in alias_norm:
                mapping[canonical] = pos
                used.add(pos)
                break
    return len(mapping), mapping


def _read_applied_batches(src: SourceFile, fmt: str) -> list[str]:
    """Batch IDs stamped into a workbook previously produced by this system."""
    if fmt != "xlsx":
        return []
    try:
        from openpyxl import load_workbook

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            wb = load_workbook(io.BytesIO(src.data), read_only=True)
        props = getattr(wb, "custom_doc_props", None)
        if props is None:
            return []
        for prop in props.props:
            if prop.name == "SyncAppliedBatches" and prop.value:
                return [b for b in str(prop.value).split(",") if b]
    except Exception:  # metadata is best-effort only
        logger.debug("No custom properties readable in %s", src.name)
    return []


def load_table(src: SourceFile, schema: dict[str, list[str]], required: list[str],
               recommended: list[str] | None = None) -> LoadedTable:
    """Load the best-matching sheet of ``src`` and map its columns onto ``schema``."""
    fmt = sniff_format(src.data, src.name)
    sheets = _read_raw_sheets(src, fmt)
    if not sheets:
        raise ExcelReadError(f"'{src.name}' contains no sheets.")

    best: tuple[int, str, int, dict[str, int]] | None = None
    for sheet_name, raw in sheets.items():
        for r in range(min(HEADER_SCAN_ROWS, len(raw))):
            score, mapping = _score_header(raw.iloc[r].tolist(), schema)
            if best is None or score > best[0]:
                best = (score, sheet_name, r, mapping)
    if best is None or best[0] == 0:
        raise ExcelReadError(
            f"No recognisable header row found in '{src.name}'. "
            f"Expected columns such as: {', '.join(required)}."
        )

    _, sheet_name, header_row, pos_map = best
    raw = sheets[sheet_name]
    headers = [str(h).strip() if pd.notna(h) else f"Unnamed_{i}" for i, h in enumerate(raw.iloc[header_row])]
    df = raw.iloc[header_row + 1:].copy()
    df.columns = headers
    df = df.dropna(how="all")                           # fully blank rows are not records
    row_numbers = [int(r) + 1 for r in df.index]       # raw index is the 0-based sheet row
    df = df.reset_index(drop=True)
    # Drop fully empty, unnamed trailing columns that Excel sometimes carries along.
    empty_unnamed = [c for c in df.columns if c.startswith("Unnamed_") and df[c].isna().all()]
    df = df.drop(columns=empty_unnamed)

    column_map = {canon: headers[pos] for canon, pos in pos_map.items()}
    recommended = recommended or []
    table = LoadedTable(
        source=src,
        file_format=fmt,
        sheet_name=sheet_name,
        sheet_names=list(sheets.keys()),
        header_row=header_row,
        df=df,
        column_map=column_map,
        missing_required=[c for c in required if c not in column_map],
        missing_recommended=[c for c in recommended if c not in column_map],
        unmapped_columns=[c for c in df.columns if c not in column_map.values()],
        applied_batches=_read_applied_batches(src, fmt),
        row_numbers=row_numbers,
    )
    logger.info(
        "Loaded '%s' [%s] sheet='%s' header_row=%d rows=%d mapped=%d/%d missing_required=%s",
        src.name, fmt, sheet_name, header_row, len(df), len(column_map), len(schema),
        table.missing_required,
    )
    return table


def load_catalogue(src: SourceFile) -> LoadedTable:
    from config import CATALOGUE_COLUMNS, CATALOGUE_RECOMMENDED, CATALOGUE_REQUIRED

    return load_table(src, CATALOGUE_COLUMNS, CATALOGUE_REQUIRED, CATALOGUE_RECOMMENDED)


def load_farmer_extract(src: SourceFile) -> LoadedTable:
    from config import FARMER_COLUMNS, FARMER_RECOMMENDED, FARMER_REQUIRED

    return load_table(src, FARMER_COLUMNS, FARMER_REQUIRED, FARMER_RECOMMENDED)

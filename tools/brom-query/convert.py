# -*- coding: utf-8 -*-
"""Convert pybrom ТаблицаЗначений to CSV / JSON-ready rows."""
from __future__ import annotations

import csv
import json
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable


def column_names(table) -> list[str]:
    """Column names from ТаблицаЗначений.Колонки."""
    names: list[str] = []
    columns = getattr(table, "Колонки", None)
    if columns is None:
        return names
    for col in columns:
        name = getattr(col, "Имя", None) or getattr(col, "Name", None) or str(col)
        names.append(str(name))
    return names


def cell_to_jsonable(value: Any) -> Any:
    """Map 1C / pybrom cell to JSON-serializable Python value (no secrets assumed)."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float, str)):
        return value
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, datetime):
        return value.isoformat(sep=" ", timespec="seconds")
    if isinstance(value, date):
        return value.isoformat()
    # Ссылки / перечисления / прочие объекты pybrom
    for attr in ("Представление", "Код", "Номер", "Наименование"):
        try:
            part = getattr(value, attr, None)
        except Exception:
            part = None
        if part not in (None, ""):
            return str(part)
    try:
        return str(value)
    except Exception:
        return repr(value)


def cell_to_csv(value: Any) -> str:
    """String for CSV cell."""
    mapped = cell_to_jsonable(value)
    if mapped is None:
        return ""
    if isinstance(mapped, bool):
        return "Истина" if mapped else "Ложь"
    return str(mapped)


def iter_row_dicts(table) -> Iterable[dict[str, Any]]:
    names = column_names(table)
    for row in table:
        item: dict[str, Any] = {}
        if names:
            for name in names:
                try:
                    raw = row[name]
                except Exception:
                    raw = getattr(row, name, None)
                item[name] = cell_to_jsonable(raw)
        else:
            # Fallback: treat row as mapping / sequence
            try:
                keys = list(row.keys())  # type: ignore[attr-defined]
            except Exception:
                keys = []
            if keys:
                for name in keys:
                    item[str(name)] = cell_to_jsonable(row[name])
            else:
                item["value"] = cell_to_jsonable(row)
        yield item


def write_csv(path: Path, table) -> int:
    """Write UTF-8 BOM CSV with ';' delimiter. Returns row count."""
    if path.exists() and path.is_dir():
        raise ValueError(f"--out-csv points to a directory, not a file: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)

    names = column_names(table)
    rows = list(iter_row_dicts(table))
    if not names and rows:
        names = list(rows[0].keys())

    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh, delimiter=";", lineterminator="\n")
        if names:
            writer.writerow(names)
        for row in rows:
            writer.writerow([cell_to_csv(row.get(n)) for n in names])
    return len(rows)


def write_json(path: Path, table) -> int:
    """Write JSON array of objects. Returns row count."""
    if path.exists() and path.is_dir():
        raise ValueError(f"--out-json points to a directory, not a file: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = list(iter_row_dicts(table))
    path.write_text(
        json.dumps(rows, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return len(rows)


def preview_rows(table, limit: int) -> list[dict[str, Any]]:
    if limit <= 0:
        return []
    out: list[dict[str, Any]] = []
    for i, row in enumerate(iter_row_dicts(table)):
        if i >= limit:
            break
        out.append(row)
    return out

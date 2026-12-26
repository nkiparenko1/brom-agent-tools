# -*- coding: utf-8 -*-
"""Read-only brom-history snapshots.

`write_begin` / `write_finish` store a query slice on disk. They do not
change the infobase. The markdown file is the plan and a short preview;
`.before.json` / `.after.json` are the rows.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

from client import BromConfigError
from convert import column_names, iter_row_dicts

BEGIN_SOURCE = "brom-query history begin"
FINISH_SOURCE = "brom-query history finish"
PREVIEW_LIMIT = 20
CELL_LIMIT = 120
MAX_TEXT = 2000

RESULT_LABELS = {
    "ok": "записано",
    "error": "ошибка",
    "not-written": "не записано",
}

_IDENT = re.compile(r"^\w+$")
_FIRST_KEYWORD = re.compile(r"(?<![\w])ПЕРВЫЕ(?![\w])", re.IGNORECASE)
_AFTER_HEADING = re.compile(
    r"^## После изменения(?: \(попытка \d+\))?\s*$",
    re.MULTILINE,
)
_UNSAFE_FILENAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def normalize_query(text: str) -> str:
    """BOM-stripped query with LF newlines and no surrounding whitespace."""
    return text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").strip()


def query_sha256(text: str) -> str:
    """SHA-256 of the normalized query text."""
    return hashlib.sha256(normalize_query(text).encode("utf-8")).hexdigest()


def columns_and_rows(table) -> tuple[list[str], list[dict[str, Any]]]:
    """Column names and JSON-ready rows from a Brom query result."""
    rows = list(iter_row_dicts(table))
    columns = column_names(table)
    if not columns and rows:
        columns = list(rows[0].keys())
    return columns, rows


def validate_begin(
    *,
    object_name: str,
    intent: str,
    keys: Sequence[tuple[str, str]],
    params: Sequence[tuple[str, str]],
    query: str,
) -> str:
    """Check a begin request. Return the normalized query."""
    object_text = _one_line(object_name)
    intent_text = _one_line(intent)
    if not object_text:
        raise BromConfigError("--object is empty")
    if not intent_text:
        raise BromConfigError("--intent is empty")
    if len(intent_text) > MAX_TEXT:
        raise BromConfigError(f"--intent is longer than {MAX_TEXT} characters")
    if not keys:
        raise BromConfigError("history begin requires at least one --key name=value")
    _reject_duplicate_params(params)

    normalized = normalize_query(query)
    if not normalized:
        raise BromConfigError("Query text is empty")
    if _FIRST_KEYWORD.search(normalized):
        raise BromConfigError(
            "history query must not use ПЕРВЫЕ; it has to return the whole slice"
        )

    seen: set[tuple[str, str]] = set()
    for name, value in keys:
        key_name = name.strip()
        key_value = value.strip()
        if not _IDENT.fullmatch(key_name):
            raise BromConfigError(
                f"Key name must be one identifier, got {name!r}"
            )
        if not key_value:
            raise BromConfigError(f"Key {key_name} has an empty value")
        if len(key_value) > MAX_TEXT:
            raise BromConfigError(
                f"Key {key_name} value is longer than {MAX_TEXT} characters"
            )
        if (key_name.casefold(), key_value) in seen:
            raise BromConfigError(f"Duplicate key {key_name}={key_value}")
        seen.add((key_name.casefold(), key_value))
        if not _token_present(normalized, key_name, ignore_case=True):
            raise BromConfigError(
                f"Key name {key_name} is not in the query text"
            )
        if not _value_bound(normalized, params, key_value):
            raise BromConfigError(
                f"Key value for {key_name} is not in the query text or --param"
            )
    return normalized


def validate_finish(
    md_path: Path,
    *,
    query: str,
    params: Sequence[tuple[str, str]],
    attempt: bool,
    typed: bool = False,
) -> int:
    """Check that finish matches begin. Return the attempt number to append."""
    before_path = _before_path(md_path)
    payload = _load_before(before_path)
    if payload.get("parameter_encoding", "legacy") != ("typed-v1" if typed else "legacy"):
        raise BromConfigError("finish must use the same --typed-params mode as begin")
    normalized = normalize_query(query)
    if not normalized:
        raise BromConfigError("Query text is empty")
    _reject_duplicate_params(params)
    if (
        payload.get("query_sha256") != query_sha256(normalized)
        or payload.get("query") != normalized
    ):
        raise BromConfigError("finish query does not match the begin snapshot")
    if _pairs(payload.get("params"), "params") != list(params):
        raise BromConfigError(
            "finish --param does not match the begin snapshot "
            "(same names, values, and order)"
        )

    md_text = md_path.read_text(encoding="utf-8")
    region = _after_region(md_text)
    count = len(_AFTER_HEADING.findall(region))
    if count >= 1 and not attempt:
        raise BromConfigError(
            "Snapshot already has an after-state. "
            "Start a new history begin, or pass --attempt"
        )
    attempt_no = count + 1
    after_path = _after_path(md_path, attempt_no)
    if after_path.exists():
        raise BromConfigError(f"after snapshot already exists: {after_path.name}")
    return attempt_no


def resolve_history_md(repo_root: Path, file_arg: Path) -> Path:
    """Resolve `--file` to a markdown snapshot directly inside brom-history/."""
    path = file_arg if file_arg.is_absolute() else Path.cwd() / file_arg
    path = path.resolve()
    root = (repo_root / "brom-history").resolve()
    if path.parent != root:
        raise BromConfigError(f"History file must be directly inside {root}")
    if path.suffix.lower() != ".md":
        raise BromConfigError("History file must be a .md file")
    if not path.is_file():
        raise BromConfigError(f"History file not found: {path}")
    return path


def write_begin(
    history_dir: Path,
    *,
    object_name: str,
    intent: str,
    keys: Sequence[tuple[str, str]],
    params: Sequence[tuple[str, str]],
    query: str,
    columns: Sequence[str],
    rows: Sequence[dict[str, Any]],
    secrets: Sequence[str],
    when: datetime | None = None,
    typed: bool = False,
) -> dict[str, Any]:
    """Write the plan markdown and `.before.json`. Return paths and row count."""
    normalized = validate_begin(
        object_name=object_name,
        intent=intent,
        keys=keys,
        params=params,
        query=query,
    )
    moment = when or datetime.now()
    object_text = _one_line(object_name)
    intent_text = _one_line(intent)
    key_pairs = [(name.strip(), value.strip()) for name, value in keys]
    param_pairs = [(name, value) for name, value in params]
    column_list, row_list = _rows(columns, rows)

    history_dir.mkdir(parents=True, exist_ok=True)
    stem = _allocate_stem(history_dir, moment, _object_file_part(object_text))
    md_path = history_dir / f"{stem}.md"
    before_path = history_dir / f"{stem}.before.json"
    _must_stay_inside(history_dir, md_path)
    _must_stay_inside(history_dir, before_path)

    payload = {
        "source": BEGIN_SOURCE,
        "phase": "before",
        "captured_at": _iso(moment),
        "object": object_text,
        "intent": intent_text,
        "keys": [{"name": name, "value": value} for name, value in key_pairs],
        "params": [{"name": name, "value": value} for name, value in param_pairs],
        "query_sha256": query_sha256(normalized),
        "query": normalized,
        "row_count": len(row_list),
        "columns": column_list,
        "rows": row_list,
    }
    if typed:
        payload["parameter_encoding"] = "typed-v1"
    json_text = _dump(payload)
    md_text = _render_begin(
        object_name=object_text,
        intent=intent_text,
        keys=key_pairs,
        params=param_pairs,
        query=normalized,
        columns=column_list,
        rows=row_list,
        when=moment,
        before_name=before_path.name,
    )
    assert_no_secrets(json_text + md_text, secrets)
    _atomic_write(before_path, json_text, exclusive=True)
    try:
        _atomic_write(md_path, md_text, exclusive=True)
    except Exception:
        before_path.unlink(missing_ok=True)
        raise
    return {"md": md_path, "before": before_path, "rows": len(row_list)}


def write_finish(
    md_path: Path,
    *,
    query: str,
    params: Sequence[tuple[str, str]],
    result: str,
    note: str,
    columns: Sequence[str],
    rows: Sequence[dict[str, Any]],
    secrets: Sequence[str],
    attempt: bool,
    when: datetime | None = None,
    typed: bool = False,
) -> dict[str, Any]:
    """Re-read result: append the after section and write `.after.json`."""
    if result not in RESULT_LABELS:
        raise BromConfigError(
            "--result must be one of: " + ", ".join(RESULT_LABELS)
        )
    note_text = _one_line(note)
    if len(note_text) > MAX_TEXT:
        raise BromConfigError(f"--note is longer than {MAX_TEXT} characters")

    attempt_no = validate_finish(
        md_path,
        query=query,
        params=params,
        attempt=attempt,
        typed=typed,
    )
    before = _load_before(_before_path(md_path))
    moment = when or datetime.now()
    normalized = normalize_query(query)
    column_list, row_list = _rows(columns, rows)
    after_path = _after_path(md_path, attempt_no)
    label = RESULT_LABELS[result]
    payload = {
        "source": FINISH_SOURCE,
        "phase": "after",
        "captured_at": _iso(moment),
        "attempt": attempt_no,
        "result": label,
        "note": note_text,
        "object": before.get("object", ""),
        "intent": before.get("intent", ""),
        "keys": before.get("keys", []),
        "params": before.get("params", []),
        "query_sha256": query_sha256(normalized),
        "query": normalized,
        "row_count": len(row_list),
        "columns": column_list,
        "rows": row_list,
    }
    if typed:
        payload["parameter_encoding"] = "typed-v1"
    json_text = _dump(payload)
    section = _render_after(
        when=moment,
        result_label=label,
        note=note_text,
        attempt_no=attempt_no,
        columns=column_list,
        rows=row_list,
        after_name=after_path.name,
        query_hash=payload["query_sha256"],
    )
    md_text = _mark_finished(md_path.read_text(encoding="utf-8"))
    if not md_text.endswith("\n"):
        md_text += "\n"
    if not md_text.endswith("\n\n"):
        md_text += "\n"
    new_md = md_text + section
    assert_no_secrets(json_text + section, secrets)
    _atomic_write(after_path, json_text, exclusive=True)
    try:
        _atomic_write(md_path, new_md, exclusive=False)
    except Exception:
        after_path.unlink(missing_ok=True)
        raise
    return {
        "md": md_path,
        "after": after_path,
        "rows": len(row_list),
        "result": label,
        "attempt": attempt_no,
    }


def _token_present(text: str, token: str, *, ignore_case: bool) -> bool:
    flags = re.IGNORECASE if ignore_case else 0
    pattern = re.compile(rf"(?<![\w]){re.escape(token)}(?![\w])", flags)
    return pattern.search(text) is not None


def _value_bound(
    query: str,
    params: Sequence[tuple[str, str]],
    value: str,
) -> bool:
    if _token_present(query, value, ignore_case=False):
        return True
    return any(
        _token_present(param_value, value, ignore_case=False)
        for _, param_value in params
    )


def _reject_duplicate_params(params: Sequence[tuple[str, str]]) -> None:
    """pybrom takes one value per parameter name. The snapshot must match the call."""
    seen: set[str] = set()
    for name, _value in params:
        if name in seen:
            raise BromConfigError(
                f"duplicate --param name {name}; pass each parameter once"
            )
        seen.add(name)


def _one_line(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%S")


def _human(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%d %H:%M:%S")


def _object_file_part(object_name: str) -> str:
    cleaned = _UNSAFE_FILENAME.sub("_", object_name)
    cleaned = re.sub(r"\s+", "_", cleaned)
    cleaned = re.sub(r"_+", "_", cleaned).strip(" ._")
    if not cleaned:
        raise BromConfigError("--object is empty after sanitizing the file name")
    if len(cleaned) > 80:
        cleaned = cleaned[:80].rstrip("._")
    return cleaned


def _allocate_stem(directory: Path, moment: datetime, object_part: str) -> str:
    base = f"{moment.strftime('%Y-%m-%dT%H%M%S')}-{object_part}"
    stem = base
    number = 2
    while (directory / f"{stem}.md").exists() or (
        directory / f"{stem}.before.json"
    ).exists():
        stem = f"{base}-{number}"
        number += 1
        if number > 100:
            raise BromConfigError(
                "too many history files for the same timestamp and object"
            )
    return stem


def _must_stay_inside(directory: Path, path: Path) -> None:
    root = directory.resolve()
    resolved = path.resolve()
    if resolved.parent != root:
        raise BromConfigError("history path escaped brom-history/")


def _before_path(md_path: Path) -> Path:
    return md_path.with_name(f"{md_path.stem}.before.json")


def _after_path(md_path: Path, attempt_no: int) -> Path:
    if attempt_no == 1:
        name = f"{md_path.stem}.after.json"
    else:
        name = f"{md_path.stem}.after-{attempt_no}.json"
    return md_path.with_name(name)


def _rows(
    columns: Sequence[str],
    rows: Sequence[dict[str, Any]],
) -> tuple[list[str], list[dict[str, Any]]]:
    row_list = [dict(row) for row in rows]
    column_list = [str(name) for name in columns]
    if not column_list and row_list:
        column_list = [str(name) for name in row_list[0].keys()]
    return column_list, row_list


def _pairs(items: Any, label: str) -> list[tuple[str, str]]:
    if not isinstance(items, list):
        raise BromConfigError(f"snapshot {label} are not a list")
    pairs: list[tuple[str, str]] = []
    for item in items:
        if not isinstance(item, dict) or "name" not in item or "value" not in item:
            raise BromConfigError(f"snapshot {label} must be name/value objects")
        pairs.append((str(item["name"]), str(item["value"])))
    return pairs


def _load_before(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise BromConfigError(f"before snapshot is missing: {path.name}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as ex:
        raise BromConfigError(
            f"before snapshot is not valid JSON: {path.name}"
        ) from ex
    if not isinstance(payload, dict):
        raise BromConfigError(f"before snapshot is not a JSON object: {path.name}")
    if payload.get("source") != BEGIN_SOURCE or payload.get("phase") != "before":
        raise BromConfigError(
            "before snapshot was not written by brom-query history begin"
        )
    rows = payload.get("rows")
    if not isinstance(rows, list) or payload.get("row_count") != len(rows):
        raise BromConfigError("before snapshot row_count does not match rows")
    if not isinstance(payload.get("columns"), list):
        raise BromConfigError("before snapshot columns are not a list")
    return payload


def _after_region(md_text: str) -> str:
    marker = "## До изменения"
    index = md_text.rfind(marker)
    if index < 0:
        raise BromConfigError('history markdown has no "## До изменения" section')
    return md_text[index:]


def _dump(payload: dict[str, Any]) -> str:
    try:
        return json.dumps(
            payload,
            ensure_ascii=False,
            indent=2,
            allow_nan=False,
        ) + "\n"
    except (TypeError, ValueError) as ex:
        raise BromConfigError(f"snapshot is not valid JSON: {ex}") from ex


def assert_no_secrets(text: str, secrets: Sequence[str]) -> None:
    """Refuse when a .dev.env secret would be written. The error omits the secret."""
    for secret in secrets:
        if secret and secret in text:
            raise BromConfigError(
                "Refusing to write brom-history: content contains a .dev.env secret"
            )


def _atomic_write(path: Path, text: str, *, exclusive: bool) -> None:
    if exclusive and path.exists():
        raise BromConfigError(f"snapshot already exists: {path.name}")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_text(text, encoding="utf-8", newline="\n")
        tmp.replace(path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def _md_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        text = "Истина" if value else "Ложь"
    else:
        text = str(value)
    text = text.replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
    text = text.replace("|", "\\|")
    if len(text) > CELL_LIMIT:
        text = text[: CELL_LIMIT - 3] + "..."
    return text


def _preview_shortens(
    columns: Sequence[str],
    rows: Sequence[dict[str, Any]],
) -> bool:
    for row in rows[:PREVIEW_LIMIT]:
        for name in columns:
            value = row.get(name)
            if value is None or isinstance(value, bool):
                continue
            text = str(value).replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
            if len(text) > CELL_LIMIT:
                return True
    return False


def _markdown_table(
    columns: Sequence[str],
    rows: Sequence[dict[str, Any]],
) -> str:
    if not columns or not rows:
        return ""
    shown = list(rows[:PREVIEW_LIMIT])
    header = "| " + " | ".join(_md_cell(name) for name in columns) + " |"
    separator = "| " + " | ".join("---" for _ in columns) + " |"
    body = [
        "| " + " | ".join(_md_cell(row.get(name)) for name in columns) + " |"
        for row in shown
    ]
    return "\n".join([header, separator, *body])


def _preview_block(
    columns: Sequence[str],
    rows: Sequence[dict[str, Any]],
    json_name: str,
) -> str:
    total = len(rows)
    shown = min(total, PREVIEW_LIMIT)
    lines = [f"Полные строки — в `{json_name}`. Строк: {total}."]
    if total == 0:
        lines.append("Запрос вернул 0 строк.")
        return "\n".join(lines)
    shortened = ""
    if _preview_shortens(columns, rows):
        shortened = " Длинные значения в таблице сокращены."
    lines.append(f"Ниже первые {shown} из {total}.{shortened}")
    lines.append("")
    lines.append(_markdown_table(columns, rows))
    return "\n".join(lines)


def _fence(text: str) -> str:
    tick = "```"
    while tick in text:
        tick += "`"
    return f"{tick}\n{text}\n{tick}\n"


def _format_pairs(pairs: Sequence[tuple[str, str]]) -> str:
    if not pairs:
        return "нет"
    return "; ".join(
        f"{_one_line(name)}={_one_line(value)}" for name, value in pairs
    )


def _render_begin(
    *,
    object_name: str,
    intent: str,
    keys: Sequence[tuple[str, str]],
    params: Sequence[tuple[str, str]],
    query: str,
    columns: Sequence[str],
    rows: Sequence[dict[str, Any]],
    when: datetime,
    before_name: str,
) -> str:
    title_intent = intent if len(intent) <= 120 else intent[:117] + "..."
    lines = [
        f"# {object_name} — {title_intent}",
        "",
        "- Статус: до изменения",
        f"- Запланировано: {_human(when)}",
        f"- Объект: {object_name}",
        f"- Отбор или ключ: {_format_pairs(keys)}",
        f"- Что меняем: {intent}",
        f"- Параметры запроса: {_format_pairs(params)}",
        f"- Запрос SHA-256: {query_sha256(query)}",
        f"- Строк до изменения: {len(rows)}",
        f"- Снимок: {before_name}",
        f"- Источник: {BEGIN_SOURCE}",
        "",
        "## Запрос",
        "",
        _fence(query).rstrip("\n"),
        "",
        "## До изменения",
        "",
        "Записано до вызова записи в базу.",
        "",
        _preview_block(columns, rows, before_name),
        "",
    ]
    return "\n".join(lines)


def _render_after(
    *,
    when: datetime,
    result_label: str,
    note: str,
    attempt_no: int,
    columns: Sequence[str],
    rows: Sequence[dict[str, Any]],
    after_name: str,
    query_hash: str,
) -> str:
    heading = "## После изменения"
    if attempt_no > 1:
        heading = f"## После изменения (попытка {attempt_no})"
    lines = [
        heading,
        "",
        f"- Записано в базу: {_human(when)}",
        f"- Результат: {result_label}",
        f"- Попытка: {attempt_no}",
        f"- Строк после изменения: {len(rows)}",
        f"- Снимок: {after_name}",
        f"- Запрос SHA-256: {query_hash}",
    ]
    if note:
        lines.append(f"- Примечание: {note}")
    lines.extend(
        [
            "",
            _preview_block(columns, rows, after_name),
            "",
        ]
    )
    return "\n".join(lines)


def _mark_finished(md_text: str) -> str:
    """Flip the plan status. Do not touch the query text below the first heading."""
    lines = md_text.split("\n")
    for index, line in enumerate(lines):
        if line.startswith("## "):
            break
        if line == "- Статус: до изменения":
            lines[index] = "- Статус: после изменения"
            break
    return "\n".join(lines)

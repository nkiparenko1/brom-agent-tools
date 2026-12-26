# -*- coding: utf-8 -*-
"""CLI: read-only Brom queries and history snapshots (pybrom + IBServer_*)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Support the existing direct script launchers.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from brom_client.sdk import Reference, encode, execute_query, parse_params, validate_query
from brom_client.transport import get_constant, get_object, get_session_parameter, query as typed_query
from uuid import UUID

from client import (
    BromConfigError,
    BromDependencyError,
    create_client,
    load_dev_env,
    resolve_repo_root,
)
from history import (
    assert_no_secrets,
    columns_and_rows,
    resolve_history_md,
    validate_begin,
    validate_finish,
    write_begin,
    write_finish,
)
from convert import preview_rows, write_csv, write_json
from meta import (
    ACCOUNTING_COLLECTIONS,
    describe_object_from_soap,
    dump_accounting,
    list_objects,
    parse_collections,
    write_index_json,
    write_index_md,
)
from soap_ops import (
    brom_fault_text,
    get_access_context,
    get_additional_reports,
    get_children_names,
    get_extensions,
    value_to_plain,
)


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8")
            except Exception:
                pass


def _sanitize_error(exc: BaseException) -> str:
    """Human message without leaking password-like fragments from env."""
    text = f"{type(exc).__name__}: {exc}"
    # Strip accidental password echoes if a library embeds them (best-effort).
    lowered = text.lower()
    for marker in ("password=", "пароль=", "passwd="):
        idx = lowered.find(marker)
        if idx >= 0:
            text = text[: idx + len(marker)] + "***"
            break
    return text


def _parse_param(raw: str) -> tuple[str, str]:
    if "=" not in raw:
        raise argparse.ArgumentTypeError(
            f"Bad --param {raw!r}; expected name=value"
        )
    name, value = raw.split("=", 1)
    name = name.strip()
    if not name:
        raise argparse.ArgumentTypeError(f"Bad --param {raw!r}; empty name")
    return name, value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="brom-query",
        description=(
            "Read-only Brom CLI for working KA. "
            "Credentials: IBServer_* in .dev.env. Stack: pybrom. "
            "history begin/finish only read a slice into brom-history/."
        ),
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=None,
        help="Project root with .dev.env (default: auto-detect)",
    )
    parser.add_argument(
        "--timeout-sec",
        type=float,
        default=600.0,
        help="SOAP read timeout seconds (default: 600)",
    )
    parser.add_argument(
        "--publish-url",
        default=None,
        help="Override publication base URL (local IB). Default: IBServer_PUBLISH_URL",
    )
    parser.add_argument("--target", choices=("work", "local"))
    parser.add_argument(
        "--user",
        default=None,
        help="Override user when --publish-url is set (default: IB_USER)",
    )
    parser.add_argument(
        "--password",
        default=None,
        help="Override password when --publish-url is set (default: IB_PASSWORD)",
    )

    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("ping", help="Brom Ping()")

    for domain in ("object", "constant", "session"):
        read = sub.add_parser(domain, help=f"Read a Brom {domain}")
        get = read.add_subparsers(dest="read_command", required=True).add_parser("get")
        get.add_argument("name")
        if domain == "object":
            get.add_argument("uuid", type=UUID)
            get.add_argument("--field", action="append", required=True)

    sub.add_parser("info", help="ПолучитьИнформациюОСистеме() — brief, no secrets")

    q = sub.add_parser("query", help="ВыполнитьЗапрос (SELECT-oriented)")
    _add_query_args(q)
    q.add_argument("--typed-json", action="store_true", help="Return typed JSON values")
    q.add_argument("--batch", action="store_true", help="Execute a read-only query batch as typed JSON")
    q.add_argument(
        "--out-csv",
        type=Path,
        default=None,
        help="Write UTF-8 BOM CSV with ';' delimiter",
    )
    q.add_argument(
        "--out-json",
        type=Path,
        default=None,
        help="Write JSON array of row objects",
    )
    q.add_argument(
        "--preview",
        type=int,
        default=5,
        metavar="N",
        help="Print first N rows to stdout as JSON (default: 5; 0 = none)",
    )

    meta = sub.add_parser(
        "meta",
        help="Read-only metadata: list / show / dump-accounting",
    )
    meta_sub = meta.add_subparsers(dest="meta_command", required=True)

    m_list = meta_sub.add_parser(
        "list",
        help="List objects in collections (default: accounting contour)",
    )
    m_list.add_argument(
        "--collections",
        type=str,
        default=None,
        help=(
            "Comma-separated Brom collections "
            f"(default: {','.join(ACCOUNTING_COLLECTIONS)})"
        ),
    )
    m_list.add_argument(
        "--pack-size",
        type=int,
        default=100,
        help="ЗагрузитьМетаданные pack size (default: 100)",
    )
    m_list.add_argument(
        "--out-md",
        type=Path,
        default=None,
        help="Write Markdown index",
    )
    m_list.add_argument(
        "--out-json",
        type=Path,
        default=None,
        help="Write JSON array index",
    )

    m_show = meta_sub.add_parser(
        "show",
        help="Describe one object (attributes / tabular sections)",
    )
    m_show.add_argument(
        "--object",
        required=True,
        help="Документ.X or Документы.X (query or collection form)",
    )
    m_show.add_argument(
        "--pack-size",
        type=int,
        default=100,
        help="ЗагрузитьМетаданные pack size (default: 100)",
    )
    m_show.add_argument(
        "--out-json",
        type=Path,
        default=None,
        help="Write object description JSON",
    )

    m_dump = meta_sub.add_parser(
        "dump-accounting",
        help="Dump accounting contour into temp/metadata folder",
    )
    m_dump.add_argument(
        "--out-dir",
        type=Path,
        required=True,
        help="Output directory (e.g. temp/metadata)",
    )
    m_dump.add_argument(
        "--collections",
        type=str,
        default=None,
        help="Override collections (default: accounting contour)",
    )
    m_dump.add_argument(
        "--pack-size",
        type=int,
        default=100,
        help="ЗагрузитьМетаданные pack size (default: 100)",
    )
    m_dump.add_argument(
        "--index-only",
        action="store_true",
        help="Write index only (skip per-object JSON details)",
    )
    m_dump.add_argument(
        "--full",
        action="store_true",
        help="DANGEROUSLY slow: load '*' instead of accounting contour",
    )

    m_names = meta_sub.add_parser(
        "names",
        help="GetMetadaChildrenNames for a collection parent",
    )
    m_names.add_argument(
        "--parent",
        required=True,
        help="Collection parent, e.g. ОпределяемыеТипы or Справочник",
    )

    sub.add_parser("extensions", help="GetExtensions — configuration extension cards")
    sub.add_parser(
        "additional-reports",
        help="GetAdditionalReportsAndProcessors — catalog cards without storage",
    )
    access = sub.add_parser(
        "access-context",
        help="GetAccessContext — user, Brom roles, read rights",
    )
    access.add_argument(
        "--objects",
        default="",
        help="Comma-separated metadata object names",
    )

    hist = sub.add_parser(
        "history",
        help="Read-only before/after snapshot in brom-history/",
    )
    hist_sub = hist.add_subparsers(dest="history_command", required=True)

    begin = hist_sub.add_parser(
        "begin",
        help="Read the slice and write .md + .before.json before a mutation",
    )
    begin.add_argument(
        "--object",
        required=True,
        help="Object label, e.g. Справочник.X or РегистрСведений.X",
    )
    begin.add_argument(
        "--intent",
        required=True,
        help="What the following mutation will change",
    )
    begin.add_argument(
        "--key",
        action="append",
        required=True,
        type=_parse_param,
        metavar="NAME=VALUE",
        help="Slice key (repeatable). Name and value must appear in the query",
    )
    _add_query_args(begin)

    finish = hist_sub.add_parser(
        "finish",
        help="Re-read the same slice and append .after.json",
    )
    finish.add_argument(
        "--file",
        required=True,
        type=Path,
        help="Markdown snapshot written by history begin",
    )
    finish.add_argument(
        "--result",
        required=True,
        choices=("ok", "error", "not-written"),
        help="ok=записано, error=ошибка, not-written=не записано",
    )
    finish.add_argument(
        "--note",
        default="",
        help="Short note stored in the after section",
    )
    finish.add_argument(
        "--attempt",
        action="store_true",
        help="Append another after-state when one already exists",
    )
    _add_query_args(finish)
    for command in (begin, finish):
        command.add_argument("--typed-params", action="store_true")

    return parser


def _add_query_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--query", type=str, default=None, help="Query text")
    parser.add_argument(
        "--query-file",
        type=Path,
        default=None,
        help="UTF-8 file with query text",
    )
    parser.add_argument(
        "--param",
        action="append",
        default=None,
        type=_parse_param,
        metavar="NAME=VALUE",
        help="Query parameter (repeatable); passed to ВыполнитьЗапрос",
    )


def cmd_ping(client) -> int:
    result = client.Ping()
    print(f"OK ping={result!r}")
    return 0


def _structure_to_dict(info) -> dict:
    """Brief safe view of ПолучитьИнформациюОСистеме (scalars only)."""
    payload: dict = {"type": type(info).__name__}
    try:
        keys = list(info.keys())  # type: ignore[attr-defined]
    except Exception:
        keys = []
    for key in keys:
        try:
            val = info[key]
        except Exception:
            continue
        if isinstance(val, (str, int, float, bool)):
            text = str(val)
            if "password" in text.lower() or "пароль" in text.lower():
                continue
            payload[str(key)] = val
        elif val is None:
            continue
        elif str(key) == "РасширениеБром":
            try:
                nested_keys = list(val.keys())  # type: ignore[attr-defined]
            except Exception:
                nested_keys = []
            nested: dict = {}
            for nk in nested_keys:
                try:
                    nv = val[nk]
                except Exception:
                    continue
                if isinstance(nv, (str, int, float, bool)):
                    nested[str(nk)] = nv
            if nested:
                payload["РасширениеБром"] = nested
    if len(payload) == 1:
        payload["repr"] = repr(info)[:500]
    return payload


def cmd_info(client) -> int:
    info = client.ПолучитьИнформациюОСистеме()
    print(json.dumps(_structure_to_dict(info), ensure_ascii=False, indent=2))
    return 0


def _load_query_text(args: argparse.Namespace) -> str:
    has_q = bool(args.query)
    has_f = args.query_file is not None
    if has_q and has_f:
        raise BromConfigError("Use either --query or --query-file, not both")
    if not has_q and not has_f:
        raise BromConfigError("Provide --query or --query-file")
    if has_f:
        path: Path = args.query_file
        if not path.is_file():
            raise BromConfigError(f"--query-file not found: {path}")
        # utf-8-sig strips BOM (PowerShell Set-Content -Encoding utf8 writes BOM)
        return path.read_text(encoding="utf-8-sig")
    return (args.query or "").lstrip("\ufeff")


def cmd_query(client, args: argparse.Namespace) -> int:
    text = _load_query_text(args)
    if args.typed_json or args.batch:
        result = typed_query(client, text, parse_params(args.param or ()), batch=args.batch)
        payload = json.dumps(encode(result), ensure_ascii=False, indent=2)
        if args.out_json is None:
            print(payload)
        else:
            args.out_json.write_text(payload + "\n", encoding="utf-8")
        return 0
    params = dict(args.param) if args.param else None

    print("Running query...", file=sys.stderr)
    table = execute_query(client, text, params)

    try:
        row_count = len(table)
    except Exception:
        row_count = None

    written_csv = None
    written_json = None
    if args.out_csv is not None:
        n = write_csv(args.out_csv, table)
        written_csv = args.out_csv.resolve()
        if row_count is None:
            row_count = n
    if args.out_json is not None:
        n = write_json(args.out_json, table)
        written_json = args.out_json.resolve()
        if row_count is None:
            row_count = n
    if row_count is None:
        row_count = sum(1 for _ in table)

    print(f"rows={row_count}")
    if written_csv is not None:
        print(f"csv={written_csv}")
    if written_json is not None:
        print(f"json={written_json}")

    if args.preview > 0:
        preview = preview_rows(table, args.preview)
        print("--- preview ---")
        print(json.dumps(preview, ensure_ascii=False, indent=2))
    return 0


def cmd_meta_list(client, args: argparse.Namespace) -> int:
    if getattr(args, "full", False):
        collections = ["*"]
    else:
        collections = parse_collections(args.collections)
    print(
        f"Loading metadata collections={collections!r} pack={args.pack_size}...",
        file=sys.stderr,
    )
    rows = list_objects(client, collections, pack_size=args.pack_size)
    print(f"objects={len(rows)}")
    if args.out_md is not None:
        write_index_md(
            args.out_md,
            rows,
            title="Metadata index",
        )
        print(f"md={args.out_md.resolve()}")
    if args.out_json is not None:
        write_index_json(args.out_json, rows)
        print(f"json={args.out_json.resolve()}")
    if args.out_md is None and args.out_json is None:
        # Short stdout preview
        for row in rows[:30]:
            syn = row["synonym"]
            extra = f" — {syn}" if syn else ""
            print(f"{row['query_ref']}{extra}")
        if len(rows) > 30:
            print(f"... and {len(rows) - 30} more (use --out-md / --out-json)")
    return 0


def cmd_meta_show(client, args: argparse.Namespace) -> int:
    print(f"Loading object {args.object!r}...", file=sys.stderr)
    desc = describe_object_from_soap(client, args.object, pack_size=args.pack_size)
    text = json.dumps(desc, ensure_ascii=False, indent=2)
    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(text + "\n", encoding="utf-8")
        print(f"json={args.out_json.resolve()}")
    print(text)
    art = next(
        (
            item
            for item in desc.get("attributes") or []
            if item.get("name") == "Артикул"
        ),
        None,
    )
    if art:
        types = ",".join(art.get("types") or [])
        length = art.get("string_length")
        print(
            f"attribute=Артикул types={types} string_length={length}",
            file=sys.stderr,
        )
    return 0


def cmd_meta_names(client, args: argparse.Namespace) -> int:
    names = get_children_names(client, args.parent)
    print(json.dumps(value_to_plain(client, names), ensure_ascii=False, indent=2))
    return 0


def cmd_extensions(client) -> int:
    payload = value_to_plain(client, get_extensions(client))
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def cmd_additional_reports(client) -> int:
    payload = value_to_plain(client, get_additional_reports(client))
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def cmd_access_context(client, args: argparse.Namespace) -> int:
    payload = value_to_plain(client, get_access_context(client, args.objects))
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def cmd_meta_dump_accounting(client, args: argparse.Namespace) -> int:
    if args.full:
        collections = ["*"]
        print(
            "WARNING: --full loads ALL metadata (*); may be slow / timeout",
            file=sys.stderr,
        )
    else:
        collections = parse_collections(args.collections)
    print(
        f"Dumping metadata to {args.out_dir} collections={collections!r}...",
        file=sys.stderr,
    )
    summary = dump_accounting(
        client,
        args.out_dir,
        collections=collections,
        pack_size=args.pack_size,
        with_object_details=not args.index_only,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def _env_secrets(repo_root: Path) -> list[str]:
    """Password-like .dev.env values. The caller must not print them."""
    env = load_dev_env(repo_root / ".dev.env")
    secrets: list[str] = []
    for key, value in env.items():
        upper = key.upper()
        if any(part in upper for part in ("PASSWORD", "SECRET", "PASSWD")):
            if value and len(value) >= 4:
                secrets.append(value)
    return secrets


def _history_request_text(args: argparse.Namespace) -> str:
    """Text of a history request that must not contain a .dev.env secret."""
    parts = [_load_query_text(args)]
    if args.history_command == "begin":
        parts.append(args.object)
        parts.append(args.intent)
        parts.extend(f"{name}={value}" for name, value in args.key)
    else:
        parts.append(args.note)
    parts.extend(f"{name}={value}" for name, value in (args.param or []))
    return "\n".join(parts)


def _validate_history_args(args: argparse.Namespace, repo_root: Path) -> None:
    """Reject a bad history request before opening the infobase."""
    text = _load_query_text(args)
    params = list(args.param or [])
    if args.typed_params:
        parse_params(params)
    assert_no_secrets(_history_request_text(args), _env_secrets(repo_root))
    if args.history_command == "begin":
        validate_begin(
            object_name=args.object,
            intent=args.intent,
            keys=list(args.key),
            params=params,
            query=text,
        )
        return
    if args.history_command == "finish":
        md_path = resolve_history_md(repo_root, args.file)
        validate_finish(
            md_path,
            query=text,
            params=params,
            attempt=bool(args.attempt),
            typed=args.typed_params,
        )
        return
    raise BromConfigError(f"Unknown history command: {args.history_command}")


def _run_slice(client, query: str, params: list[tuple[str, str]]):
    print("Running query...", file=sys.stderr)
    return execute_query(client, query, dict(params) if params else None)


def _snapshot_rows(client, text, params, typed):
    if not typed:
        return columns_and_rows(_run_slice(client, text, params))
    rows = encode(typed_query(client, text, parse_params(params), batch=False))
    return list(rows[0]) if rows else [], rows


def cmd_history_begin(client, args: argparse.Namespace, repo_root: Path) -> int:
    text = _load_query_text(args)
    params = list(args.param or [])
    columns, rows = _snapshot_rows(client, text, params, args.typed_params)
    written = write_begin(
        repo_root / "brom-history",
        object_name=args.object,
        intent=args.intent,
        keys=list(args.key),
        params=params,
        query=text,
        columns=columns,
        rows=rows,
        secrets=_env_secrets(repo_root),
        typed=args.typed_params,
    )
    print(f"history={written['md'].resolve()}")
    print(f"before={written['before'].resolve()}")
    print(f"rows={written['rows']}")
    return 0


def cmd_history_finish(client, args: argparse.Namespace, repo_root: Path) -> int:
    text = _load_query_text(args)
    params = list(args.param or [])
    md_path = resolve_history_md(repo_root, args.file)
    columns, rows = _snapshot_rows(client, text, params, args.typed_params)
    written = write_finish(
        md_path,
        query=text,
        params=params,
        result=args.result,
        note=args.note,
        columns=columns,
        rows=rows,
        secrets=_env_secrets(repo_root),
        attempt=bool(args.attempt),
        typed=args.typed_params,
    )
    print(f"history={written['md'].resolve()}")
    print(f"after={written['after'].resolve()}")
    print(f"rows={written['rows']}")
    print(f"result={written['result']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.target == "local" and not args.publish_url:
            raise BromConfigError("--target local requires --publish-url")
        if args.target == "work" and args.publish_url is not None:
            raise BromConfigError("--target work cannot override the publication URL")
        if args.publish_url is not None and not args.publish_url.strip():
            raise BromConfigError("--publish-url cannot be empty")
        if args.command in {"query", "history"}:
            validate_query(_load_query_text(args), batch=getattr(args, "batch", False))
        if args.command == "query" and (args.typed_json or args.batch):
            if args.out_csv is not None:
                raise BromConfigError("Typed JSON cannot be combined with --out-csv")
            parse_params(args.param or ())
        repo_root = resolve_repo_root(args.repo_root)
        if args.command == "history":
            _validate_history_args(args, repo_root)
        client = create_client(
            repo_root,
            args.timeout_sec,
            publish_url=args.publish_url,
            user=args.user,
            password=args.password,
        )

        if args.command == "ping":
            return cmd_ping(client)
        if args.command == "info":
            return cmd_info(client)
        if args.command == "query":
            return cmd_query(client, args)
        if args.command in {"object", "constant", "session"}:
            if args.command == "object":
                value = get_object(client, Reference(args.name, args.uuid), args.field)
            elif args.command == "constant":
                value = get_constant(client, args.name)
            else:
                value = get_session_parameter(client, args.name)
            print(json.dumps(encode(value), ensure_ascii=False, indent=2))
            return 0
        if args.command == "history":
            if args.history_command == "begin":
                return cmd_history_begin(client, args, repo_root)
            if args.history_command == "finish":
                return cmd_history_finish(client, args, repo_root)
            parser.error(f"Unknown history command: {args.history_command}")
            return 2
        if args.command == "meta":
            if args.meta_command == "list":
                return cmd_meta_list(client, args)
            if args.meta_command == "show":
                return cmd_meta_show(client, args)
            if args.meta_command == "dump-accounting":
                return cmd_meta_dump_accounting(client, args)
            if args.meta_command == "names":
                return cmd_meta_names(client, args)
            parser.error(f"Unknown meta command: {args.meta_command}")
            return 2
        if args.command == "extensions":
            return cmd_extensions(client)
        if args.command == "additional-reports":
            return cmd_additional_reports(client)
        if args.command == "access-context":
            return cmd_access_context(client, args)
        parser.error(f"Unknown command: {args.command}")
        return 2
    except BromDependencyError as ex:
        print(_sanitize_error(ex), file=sys.stderr)
        return 2
    except BromConfigError as ex:
        print(_sanitize_error(ex), file=sys.stderr)
        return 2
    except ValueError as ex:
        print(_sanitize_error(ex), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("Interrupted", file=sys.stderr)
        return 130
    except Exception as ex:
        fault = brom_fault_text(ex)
        if fault.startswith("BROM_"):
            print(fault, file=sys.stderr)
        else:
            print(_sanitize_error(ex), file=sys.stderr)
        print(
            "Hint: check IBServer_* in .dev.env, network/VPN, pybrom "
            "(tools/requirements-brom.txt).",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

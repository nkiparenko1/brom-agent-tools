# -*- coding: utf-8 -*-
"""Read-only metadata dump helpers for brom-query (pybrom)."""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

# Accounting contour (default dump). Collection names as in Brom metadata tree.
ACCOUNTING_COLLECTIONS: tuple[str, ...] = (
    "Справочники",
    "Документы",
    "РегистрыСведений",
    "РегистрыНакопления",
    "РегистрыБухгалтерии",
    "ПланыСчетов",
    "Перечисления",
    "Константы",
)

# Metadata collection plural -> query-language singular prefix
COLLECTION_TO_QUERY: dict[str, str] = {
    "Справочники": "Справочник",
    "Документы": "Документ",
    "РегистрыСведений": "РегистрСведений",
    "РегистрыНакопления": "РегистрНакопления",
    "РегистрыБухгалтерии": "РегистрБухгалтерии",
    "ПланыСчетов": "ПланСчетов",
    "Перечисления": "Перечисление",
    "Константы": "Константа",
    "ПланыВидовХарактеристик": "ПланВидовХарактеристик",
    "ПланыВидовРасчета": "ПланВидовРасчета",
    "ПланыОбмена": "ПланОбмена",
    "БизнесПроцессы": "БизнесПроцесс",
    "Задачи": "Задача",
    "Роли": "Роль",
    "HTTPСервисы": "HTTPСервис",
    "WebСервисы": "WebСервис",
    "РегламентныеЗадания": "РегламентноеЗадание",
    "ПодпискиНаСобытия": "ПодпискаНаСобытие",
    "ФункциональныеОпции": "ФункциональнаяОпция",
    "ОпределяемыеТипы": "ОпределяемыйТип",
    "ПараметрыСеанса": "ПараметрСеанса",
    "КритерииОтбора": "КритерийОтбора",
    "ЖурналыДокументов": "ЖурналДокументов",
    "Обработки": "Обработка",
    "Отчеты": "Отчет",
    "Последовательности": "Последовательность",
    "ОбщиеМодули": "ОбщийМодуль",
    "РегистрыРасчета": "РегистрРасчета",
}

QUERY_TO_COLLECTION: dict[str, str] = {
    v: k for k, v in COLLECTION_TO_QUERY.items()
}

_SAFE_FILE_RE = re.compile(r"[^\w.\-]+", re.UNICODE)


def parse_collections(raw: str | None) -> list[str]:
    """Comma/semicolon separated collection names; default = accounting contour."""
    if not raw or not raw.strip():
        return list(ACCOUNTING_COLLECTIONS)
    parts = re.split(r"[,;]+", raw)
    out: list[str] = []
    for p in parts:
        name = p.strip()
        if name:
            out.append(name)
    if not out:
        raise ValueError("Empty --collections list")
    return out


def normalize_object_ref(raw: str) -> tuple[str, str, str]:
    """
    Parse 'Документ.X' or 'Документы.X' -> (collection, object_name, query_ref).
    query_ref uses singular prefix for 1C query language.
    """
    text = raw.strip().lstrip("\ufeff")
    if "." not in text:
        raise ValueError(
            f"Bad --object {raw!r}; expected Type.Name "
            f"(e.g. Документ.РеализацияТоваровУслуг)"
        )
    prefix, name = text.split(".", 1)
    prefix = prefix.strip()
    name = name.strip()
    if not prefix or not name:
        raise ValueError(f"Bad --object {raw!r}")

    if prefix in COLLECTION_TO_QUERY:
        collection = prefix
        query_prefix = COLLECTION_TO_QUERY[prefix]
    elif prefix in QUERY_TO_COLLECTION:
        collection = QUERY_TO_COLLECTION[prefix]
        query_prefix = prefix
    else:
        collection = prefix
        query_prefix = COLLECTION_TO_QUERY.get(prefix, prefix)

    return collection, name, f"{query_prefix}.{name}"


def _safe_call(fn, default: Any = "") -> Any:
    try:
        return fn()
    except Exception:
        return default


def node_name(node) -> str:
    return str(_safe_call(node.Имя, "") or "")


def node_synonym(node) -> str:
    return str(_safe_call(node.Синоним, "") or "")


def node_full_name(node) -> str:
    return str(_safe_call(node.ПолноеИмя, "") or node_name(node))


def iter_child_nodes(node) -> Iterable[tuple[str, Any]]:
    """Yield (name, child_node) for direct children."""
    try:
        names = list(node.ИменаПодчиненных())
    except Exception:
        names = []
    if not names:
        try:
            for key, value in node:
                yield str(key), value
            return
        except Exception:
            return
    for name in names:
        child = None
        try:
            child = node.НайтиПодчиненный(name)
        except Exception:
            child = None
        if child is None:
            try:
                child = node[name]
            except Exception:
                try:
                    child = node.Найти(name)
                except Exception:
                    continue
        if child is not None:
            yield str(name), child


def load_metadata(client, composition: str, pack_size: int = 100) -> None:
    """ЗагрузитьМетаданные — pack_size 0 means one shot (avoid for large dumps)."""
    if pack_size and pack_size > 0:
        client.ЗагрузитьМетаданные(composition, pack_size)
    else:
        client.ЗагрузитьМетаданные(composition)


def collection_composition(collections: list[str]) -> str:
    return ", ".join(collections)


def list_objects(
    client,
    collections: list[str],
    *,
    pack_size: int = 100,
) -> list[dict[str, str]]:
    """Return [{collection, name, synonym, query_ref}, ...] sorted."""
    if collections == ["*"] or (len(collections) == 1 and collections[0] == "*"):
        load_metadata(client, "*", pack_size)
        root = client.Метаданные
        try:
            collections = [
                n
                for n in root.ИменаПодчиненных()
                if n in COLLECTION_TO_QUERY or n in ACCOUNTING_COLLECTIONS
            ]
            if not collections:
                collections = list(root.ИменаПодчиненных())
        except Exception:
            collections = list(ACCOUNTING_COLLECTIONS)
    else:
        load_metadata(client, collection_composition(collections), pack_size)

    rows: list[dict[str, str]] = []
    root = client.Метаданные
    for coll_name in collections:
        try:
            coll = root.Найти(coll_name)
        except Exception:
            coll = None
        if coll is None:
            try:
                coll = getattr(root, coll_name, None)
            except Exception:
                coll = None
        if coll is None:
            continue
        q_prefix = COLLECTION_TO_QUERY.get(coll_name, coll_name)
        for obj_name, obj_node in iter_child_nodes(coll):
            if obj_name in (
                "Реквизиты",
                "ТабличныеЧасти",
                "Измерения",
                "Ресурсы",
                "СтандартныеРеквизиты",
            ):
                continue
            syn = node_synonym(obj_node)
            rows.append(
                {
                    "collection": coll_name,
                    "name": obj_name,
                    "synonym": syn,
                    "query_ref": f"{q_prefix}.{obj_name}",
                }
            )
    rows.sort(key=lambda r: (r["collection"], r["name"].lower()))
    return rows


def _attrs_of(container) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    if container is None:
        return out
    for name, node in iter_child_nodes(container):
        out.append(
            {
                "name": name,
                "synonym": node_synonym(node),
                "full_name": node_full_name(node),
            }
        )
    out.sort(key=lambda x: x["name"].lower())
    return out


def _attr_card(node: dict[str, Any]) -> dict[str, Any]:
    card: dict[str, Any] = {
        "name": node.get("Name") or "",
        "synonym": node.get("Title") or "",
        "full_name": node.get("FullName") or node.get("Name") or "",
        "extension_name": node.get("ExtensionName") or "",
        "types": list(node.get("Types") or []),
    }
    if "StringLength" in node and node.get("StringLength") is not None:
        card["string_length"] = node.get("StringLength")
    if "NumberDigits" in node and node.get("NumberDigits") is not None:
        card["number_digits"] = node.get("NumberDigits")
        card["number_fraction_digits"] = node.get("NumberFractionDigits")
    if node.get("DateFractions"):
        card["date_fractions"] = node.get("DateFractions")
    return card


def describe_object_from_soap(client, object_ref: str, *, pack_size: int = 0) -> dict[str, Any]:
    """Describe one object from raw GetMetadata so types and register fields stay."""
    from soap_ops import first_metadata_object, get_metadata

    collection, obj_name, query_ref = normalize_object_ref(object_ref)
    tree = get_metadata(client, object_ref, pack_size=pack_size)
    node = first_metadata_object(tree)
    attributes = [_attr_card(item) for item in (node.get("Attribute") or [])]
    standard_attributes = [_attr_card(item) for item in (node.get("StandardAttribute") or [])]
    dimensions = [_attr_card(item) for item in (node.get("Dimension") or [])]
    resources = [_attr_card(item) for item in (node.get("Resource") or [])]
    tabular: list[dict[str, Any]] = []
    for section in node.get("TableSection") or []:
        tabular.append(
            {
                "name": section.get("Name") or "",
                "synonym": section.get("Title") or "",
                "extension_name": section.get("ExtensionName") or "",
                "attributes": [_attr_card(item) for item in (section.get("Attribute") or [])],
            }
        )

    desc: dict[str, Any] = {
        "collection": collection,
        "name": node.get("Name") or obj_name,
        "query_ref": query_ref,
        "synonym": node.get("Title") or "",
        "full_name": node.get("FullName") or query_ref,
        "extension_name": node.get("ExtensionName") or "",
        "changed_by_extensions": node.get("ChangedByExtensions"),
        "standard_attributes": standard_attributes,
        "attributes": attributes,
        "dimensions": dimensions,
        "resources": resources,
        "tabular_sections": tabular,
    }
    extra_keys = {
        "Periodicity": "periodicity",
        "WriteMode": "write_mode",
        "RegisterType": "register_type",
        "ChartOfAccounts": "chart_of_accounts",
        "Correspondence": "correspondence",
        "RootURL": "root_url",
        "Namespace": "namespace",
        "MethodName": "method_name",
        "Use": "use",
        "Event": "event",
        "Handler": "handler",
        "Storage": "storage",
        "URLTemplate": "url_templates",
        "Operation": "operations",
        "Source": "sources",
        "Types": "types",
        "StringLength": "string_length",
        "NumberDigits": "number_digits",
        "NumberFractionDigits": "number_fraction_digits",
        "DateFractions": "date_fractions",
    }
    for soap_key, json_key in extra_keys.items():
        if soap_key in node and node.get(soap_key) not in (None, []):
            desc[json_key] = node.get(soap_key)
    return desc


def describe_object(client, object_ref: str, *, pack_size: int = 100) -> dict[str, Any]:
    """Load one object and describe attributes / tabular sections."""
    collection, obj_name, query_ref = normalize_object_ref(object_ref)
    load_metadata(client, f"{collection}.{obj_name}", pack_size)

    root = client.Метаданные
    try:
        node = root.Найти(f"{collection}.{obj_name}")
    except Exception:
        node = None
    if node is None:
        try:
            node = root.Найти(collection).Найти(obj_name)
        except Exception as ex:
            raise ValueError(
                f"Metadata object not found: {collection}.{obj_name} ({ex})"
            ) from ex

    attrs: list[dict[str, str]] = []
    standard_attrs: list[dict[str, str]] = []
    dimensions: list[dict[str, str]] = []
    resources: list[dict[str, str]] = []
    tabular: list[dict[str, Any]] = []

    child_map = dict(iter_child_nodes(node))

    if "Реквизиты" in child_map:
        attrs = _attrs_of(child_map["Реквизиты"])
    if "СтандартныеРеквизиты" in child_map:
        standard_attrs = _attrs_of(child_map["СтандартныеРеквизиты"])
    if "Измерения" in child_map:
        dimensions = _attrs_of(child_map["Измерения"])
    if "Ресурсы" in child_map:
        resources = _attrs_of(child_map["Ресурсы"])
    if "ТабличныеЧасти" in child_map:
        for ts_name, ts_node in iter_child_nodes(child_map["ТабличныеЧасти"]):
            ts_children = dict(iter_child_nodes(ts_node))
            ts_attrs = _attrs_of(ts_children.get("Реквизиты", ts_node))
            tabular.append(
                {
                    "name": ts_name,
                    "synonym": node_synonym(ts_node),
                    "attributes": ts_attrs,
                }
            )

    if not attrs and not tabular and not dimensions and not resources:
        skip = {
            "Реквизиты",
            "ТабличныеЧасти",
            "Измерения",
            "Ресурсы",
            "СтандартныеРеквизиты",
            "Формы",
            "Команды",
            "Макеты",
        }
        for name, child in child_map.items():
            if name in skip:
                continue
            attrs.append(
                {
                    "name": name,
                    "synonym": node_synonym(child),
                    "full_name": node_full_name(child),
                }
            )

    return {
        "collection": collection,
        "name": obj_name,
        "query_ref": query_ref,
        "synonym": node_synonym(node),
        "full_name": node_full_name(node),
        "standard_attributes": standard_attrs,
        "attributes": attrs,
        "dimensions": dimensions,
        "resources": resources,
        "tabular_sections": tabular,
    }


def safe_object_filename(query_ref: str) -> str:
    cleaned = _SAFE_FILE_RE.sub("_", query_ref.strip())
    return cleaned[:180] or "object"


def write_index_md(path: Path, rows: list[dict[str, str]], *, title: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        f"# {title}",
        "",
        f"Generated: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
        "",
        "| Query ref | Synonym | Collection |",
        "|---|---|---|",
    ]
    for r in rows:
        syn = (r.get("synonym") or "").replace("|", "\\|")
        lines.append(
            f"| `{r['query_ref']}` | {syn} | {r['collection']} |"
        )
    lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def write_index_json(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(rows, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def dump_accounting(
    client,
    out_dir: Path,
    *,
    collections: list[str] | None = None,
    pack_size: int = 100,
    with_object_details: bool = True,
) -> dict[str, Any]:
    """
    Write metadata index + optional per-object JSON under out_dir.

    Layout:
      out_dir/objects-index.md
      out_dir/objects-index.json
      out_dir/objects/<QueryRef>.json
    """
    colls = collections or list(ACCOUNTING_COLLECTIONS)
    out_dir = out_dir.resolve()
    objects_dir = out_dir / "objects"
    objects_dir.mkdir(parents=True, exist_ok=True)

    rows = list_objects(client, colls, pack_size=pack_size)
    write_index_md(
        out_dir / "objects-index.md",
        rows,
        title="Metadata index (accounting contour)",
    )
    write_index_json(out_dir / "objects-index.json", rows)

    detailed = 0
    errors: list[str] = []
    if with_object_details:
        for r in rows:
            try:
                desc = describe_object(client, r["query_ref"], pack_size=pack_size)
                fname = safe_object_filename(r["query_ref"]) + ".json"
                (objects_dir / fname).write_text(
                    json.dumps(desc, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
                detailed += 1
            except Exception as ex:
                errors.append(f"{r['query_ref']}: {type(ex).__name__}: {ex}")

    summary = {
        "out_dir": str(out_dir),
        "collections": colls,
        "objects_listed": len(rows),
        "objects_detailed": detailed,
        "errors": len(errors),
    }
    (out_dir / "dump-summary.json").write_text(
        json.dumps(
            {**summary, "error_samples": errors[:20]},
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return summary

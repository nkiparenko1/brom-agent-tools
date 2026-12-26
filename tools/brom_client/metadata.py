# -*- coding: utf-8 -*-
"""Raw Brom SOAP helpers that keep new GetMetadata fields pybrom drops."""
from __future__ import annotations

import re
from typing import Any

_BROM_CODE_RE = re.compile(r"(BROM_[A-Z0-9_]+:[^\r\n]*)")


def soap_service(client):
    """Return the zeep service bound to the pybrom client."""
    return client.SoapКлиент.service


def brom_fault_text(exc: BaseException) -> str:
    """Return the BROM_ fault line when the SOAP error contains one."""
    text = str(exc)
    match = _BROM_CODE_RE.search(text)
    if match:
        return match.group(1).strip()
    return text


def to_plain(value: Any) -> Any:
    """Convert a zeep object into JSON-serializable Python data."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (list, tuple)):
        return [to_plain(item) for item in value]
    if isinstance(value, dict):
        return {str(key): to_plain(item) for key, item in value.items() if not str(key).startswith("_")}

    try:
        from zeep.helpers import serialize_object

        serialized = serialize_object(value, dict)
        if serialized is not value:
            return to_plain(serialized)
    except Exception:
        pass

    payload: dict[str, Any] = {}
    for name in dir(value):
        if name.startswith("_"):
            continue
        try:
            item = getattr(value, name)
        except Exception:
            continue
        if callable(item):
            continue
        payload[name] = to_plain(item)
    return payload


def get_metadata(client, nodes: str, pack_size: int = 0) -> dict[str, Any]:
    """Call GetMetadata and merge packed collections into one tree."""
    service = soap_service(client)
    size = pack_size if pack_size and pack_size > 0 else 0
    index = 0
    merged: dict[str, Any] | None = None
    collections: dict[str, dict[str, Any]] = {}

    while True:
        try:
            response = service.GetMetadata(nodes, size, index)
        except Exception as exc:
            from zeep.exceptions import Fault

            if not size or not isinstance(exc, Fault) or "Несоответствие типов XDTO" not in str(exc):
                raise
            response = service.GetMetadata(nodes, size, index)
        pack = to_plain(response)
        if not isinstance(pack, dict):
            raise ValueError("GetMetadata returned an unexpected payload")
        if merged is None:
            merged = {
                key: pack.get(key)
                for key in (
                    "Name",
                    "Title",
                    "FullName",
                    "ExtensionName",
                    "TotalObjectsCount",
                    "RequestedObjectsCount",
                    "PackSize",
                    "PackIndex",
                )
            }
        for collection in pack.get("Collection") or []:
            if not isinstance(collection, dict):
                continue
            name = str(collection.get("Name") or "")
            bucket = collections.setdefault(
                name,
                {
                    "Name": name,
                    "Title": collection.get("Title"),
                    "FullName": collection.get("FullName"),
                    "ExtensionName": collection.get("ExtensionName"),
                    "TotalObjectsCount": collection.get("TotalObjectsCount"),
                    "RequestedObjectsCount": collection.get("RequestedObjectsCount"),
                    "Item": [],
                },
            )
            items = collection.get("Item") or []
            if isinstance(items, dict):
                items = [items]
            bucket["Item"].extend(items)

        requested = int(pack.get("RequestedObjectsCount") or 0)
        pack_len = int(pack.get("PackSize") or 0)
        if size <= 0 or pack_len <= 0:
            break
        total_packs = (requested + pack_len - 1) // pack_len if pack_len else 1
        if index >= total_packs - 1:
            break
        index += 1

    if merged is None:
        raise ValueError("GetMetadata returned no packs")
    merged["Collection"] = list(collections.values())
    return merged


def first_metadata_object(tree: dict[str, Any]) -> dict[str, Any]:
    """Return the first exported metadata object from a GetMetadata tree."""
    for collection in tree.get("Collection") or []:
        items = collection.get("Item") or []
        if items:
            item = items[0]
            if isinstance(item, dict):
                return item
    raise ValueError("GetMetadata returned no objects")


def describe(client, name: str, *, pack_size: int = 0) -> dict[str, Any]:
    return first_metadata_object(get_metadata(client, name, pack_size))


def resolve_path(describe_object, root: str, path: str):
    """Keep every candidate branch of a composite reference."""
    parts = path.split(".")
    if not root or any(not item for item in parts) or len(parts) > 8:
        raise ValueError("Provide a root and a field path of one to eight segments")
    branches = [(root, [])]
    missing = []
    cards = {}
    for index, name in enumerate(parts):
        next_branches = []
        for owner, chain in branches:
            if owner not in cards:
                cards[owner] = describe_object(owner)
            card = cards[owner]
            fields = [
                field for kind in ("Attribute", "StandardAttribute", "Dimension", "Resource")
                for field in card.get(kind) or () if field.get("Name") == name
            ]
            if not fields:
                missing.append({"owner": owner, "field": name})
            for field in fields:
                step = [*chain, {"owner": owner, "field": field}]
                if index == len(parts) - 1:
                    next_branches.append((owner, step))
                    continue
                targets = []
                for value in field.get("Types") or ():
                    kind, separator, target = value.partition(".")
                    if separator and kind.endswith("Ссылка") and target:
                        targets.append(f"{kind.removesuffix('Ссылка')}.{target}")
                if not targets:
                    missing.append({"owner": owner, "field": name, "reason": "no_reference_type"})
                next_branches.extend((target, step) for target in dict.fromkeys(targets))
        branches = next_branches
        if not branches:
            break
    return {"status": "ambiguous" if len(branches) > 1 else "resolved" if branches else "not_found",
            "branches": [chain for _, chain in branches], "unresolved": missing}


def search(client, nodes: str, term: str = "", *, reference_type=None, dimension=None,
           limit: int = 20, pack_size: int = 100):
    """Search an explicit metadata scope without a full-catalog default."""
    needle = term.strip().casefold()
    if not nodes.strip() or not (needle or reference_type or dimension) or limit < 1:
        raise ValueError("Provide a metadata scope, search criteria and positive limit")
    if reference_type:
        kind, separator, name = reference_type.partition(".")
        if not separator or not kind or not name:
            raise ValueError("Provide a qualified reference type")
        reference_type = f"{kind.removesuffix('Ссылка')}Ссылка.{name}"
    result = []
    tree = get_metadata(client, nodes, pack_size)
    for collection in tree.get("Collection") or ():
        for item in collection.get("Item") or ():
            if dimension and not any(
                field.get("Name") == dimension for field in item.get("Dimension") or ()
            ):
                continue
            names = (item.get("Name"), item.get("Title"), item.get("FullName"))
            fields = (
                field
                for parent in (item, *(item.get("TableSection") or ()))
                for kind in ("Attribute", "StandardAttribute", "Dimension", "Resource")
                for field in parent.get(kind) or ()
            )
            matching_fields = [
                field for field in fields
                if (not reference_type or reference_type in (field.get("Types") or ()))
                and (not needle or any(needle in str(value).casefold() for value in (
                    field.get("Name"), field.get("Title"), *(field.get("Types") or ()),
                ) if value is not None))
            ]
            if matching_fields or not reference_type and (
                not needle or any(needle in value.casefold() for value in names if value)
            ):
                result.append({"name": names[0], "title": names[1], "full_name": names[2],
                               "matching_fields": matching_fields})
                if len(result) == limit:
                    return result
    return result


def get_children_names(client, parents: str) -> Any:
    """Call GetMetadaChildrenNames and deserialize the ValueMap."""
    raw = soap_service(client).GetMetadaChildrenNames(parents)
    return client.Сериализатор().ИзЗначенияБром(raw)


def get_access_context(client, objects: str) -> Any:
    raw = soap_service(client).GetAccessContext(objects)
    return client.Сериализатор().ИзЗначенияБром(raw)


def get_extensions(client) -> Any:
    raw = soap_service(client).GetExtensions()
    return client.Сериализатор().ИзЗначенияБром(raw)


def get_additional_reports(client) -> Any:
    raw = soap_service(client).GetAdditionalReportsAndProcessors()
    return client.Сериализатор().ИзЗначенияБром(raw)


def value_to_plain(client, value: Any) -> Any:
    """Best-effort conversion of a Brom ValueMap / structure to plain data."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (list, tuple)):
        return [value_to_plain(client, item) for item in value]
    if isinstance(value, dict):
        return {str(key): value_to_plain(client, item) for key, item in value.items()}

    try:
        keys = list(value.keys())  # type: ignore[attr-defined]
    except Exception:
        keys = []
    if keys:
        out: dict[str, Any] = {}
        for key in keys:
            try:
                out[str(key)] = value_to_plain(client, value[key])
            except Exception:
                continue
        return out

    try:
        return [value_to_plain(client, item) for item in value]
    except Exception:
        return to_plain(value)

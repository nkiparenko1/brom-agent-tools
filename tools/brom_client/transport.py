"""Typed read operations using the SOAP factories from the pinned pybrom."""

import base64
from datetime import datetime
from decimal import Decimal
from uuid import UUID
from zeep.exceptions import LookupError as ZeepLookupError

from .sdk import BromError, Reference, SpecialValue, validate_query


def patch_basic_auth_utf8():
    """Keep the CLI's existing UTF-8 Basic Auth behavior for all entry points."""
    import requests.auth

    def basic_auth_str(username, password):
        pieces = [value.encode("utf-8") if isinstance(value, str) else value
                  for value in (username, password)]
        return "Basic " + base64.b64encode(b":".join(pieces)).decode("ascii")

    requests.auth._basic_auth_str = basic_auth_str


def connect(profile, *, timeouts=None):
    from brom import БромКлиент

    patch_basic_auth_utf8()
    timeouts = timeouts if timeouts is not None else (min(30, profile.timeout), profile.timeout)
    return БромКлиент(
        публикация=profile.publication, пользователь=profile.user, пароль=profile.password,
        timeout=timeouts, operation_timeout=timeouts,
    )


def legacy_query(client, text, params=None, *, batch=False):
    """Preserve pybrom table formatting for the historical CSV and snapshot paths."""
    validate_query(text, batch=batch)
    if any(isinstance(value, (Reference, UUID)) for value in (params or {}).values()):
        raise BromError("UNSUPPORTED_VALUE", "Use the typed transport for reference or UUID parameters")
    execute = client.ВыполнитьПакетныйЗапрос if batch else client.ВыполнитьЗапрос
    return execute(text, параметры=params or None)


def pack(factory, value):
    if isinstance(value, Reference):
        create = factory.ValueObjectRef if isinstance(value.identity, UUID) else factory.ValueEnumRef
        return create(Type=value.type, Value=str(value.identity))
    if isinstance(value, UUID):
        try:
            guid = factory.ValueGuid
        except (AttributeError, ZeepLookupError):
            raise BromError("UNSUPPORTED_VALUE", "The publication does not expose ValueGuid") from None
        return guid(Value=str(value))
    if value is SpecialValue.NULL:
        return factory.ValueDBNull()
    if value is None or value is SpecialValue.UNDEFINED:
        return factory.ValueNull()
    if isinstance(value, bool):
        return factory.ValueBoolean(Value=value)
    if isinstance(value, (Decimal, int, float)):
        number = Decimal(str(value))
        if not number.is_finite():
            raise BromError("INVALID_PARAMETER", "A numeric parameter must be finite")
        return factory.ValueNumber(Value=number)
    if isinstance(value, datetime):
        return factory.ValueDate(Value=value)
    if isinstance(value, str):
        return factory.ValueString(Value=value)
    raise BromError("UNSUPPORTED_VALUE", "Unsupported query parameter type")


def properties(items):
    return {item.Name: unpack(item) for item in (items or ())}


def unpack(value):
    if value is None:
        return None
    kind = type(value).__name__
    if kind == "ValueNumber":
        return Decimal(str(value.Value))
    if kind == "ValueObjectRef":
        return Reference(value.Type, UUID(value.Value), value.Presentation or None)
    if kind == "ValueEnumRef":
        return Reference(value.Type, value.Value, value.Presentation or None)
    if kind in {"ValueString", "ValueDate", "ValueBoolean"}:
        return value.Value
    if kind == "ValueNull":
        return SpecialValue.UNDEFINED
    if kind == "ValueDBNull":
        return SpecialValue.NULL
    if kind == "ValueGuid":
        return UUID(value.Value)
    if kind == "ValueTable":
        return [properties(row.Property) for row in (value.Row or ())]
    if kind == "ValueArray":
        return [unpack(item) for item in (value.Item or ())]
    if kind == "ValueStruct":
        return properties(value.Property)
    raise BromError("UNSUPPORTED_VALUE", f"Unsupported SOAP result type: {kind}")


def query(client, text, params, *, batch):
    validate_query(text, batch=batch)
    factory = client.Сериализатор().Фабрика
    settings = factory.ExecuteRequest_Settings(
        Parameter=[factory.RequestParameter(Key=name, Value=pack(factory, value))
                   for name, value in (params or {}).items()],
        QueryResultIteration="Прямой",
    )
    service = client.SoapКлиент.service
    execute = service.ExecuteRequestBatch if batch else service.ExecuteRequest
    return unpack(execute(text, settings))


def _validate_reference(reference):
    if not isinstance(reference, Reference) or not isinstance(reference.identity, UUID) or not reference.identity.int:
        raise BromError("INVALID_PARAMETER", "A nonempty object reference is required")


def _read_object(client, reference, fields):
    factory = client.Сериализатор().Фабрика
    settings = factory.GetObject_Settings(
        Field=[factory.RequestField(Key=name) for name in fields],
        FieldAutoinclusion=factory.RequestFieldAutoinclusionSettings(
            DefaultFields=False, CustomFields=False, Tables=False,
        ),
        PropertiesHierarchyType="Hierarchy",
        AddSkippedProperties=False,
    )
    return client.SoapКлиент.service.GetObject(pack(factory, reference), settings)


def get_object(client, reference, fields):
    return get_objects(client, [reference], fields)[0]


def get_objects(client, references, fields):
    references = tuple(references)
    if isinstance(fields, str):
        raise BromError("INVALID_PARAMETER", "Provide a list of object fields")
    fields = tuple(fields)
    if not fields or any(not isinstance(name, str) or not name.strip() for name in fields):
        raise BromError("INVALID_PARAMETER", "Provide a list of object fields")
    for reference in references:
        _validate_reference(reference)
    loaded = {ref: properties(_read_object(client, ref, fields).Property)
              for ref in dict.fromkeys(references)}
    return [dict(loaded[ref]) for ref in references]


def resolve_presentations(client, references):
    references = tuple(references)
    for reference in references:
        _validate_reference(reference)
    known = {ref: ref.presentation for ref in references if ref.presentation is not None}
    for reference in dict.fromkeys(references):
        if reference not in known:
            known[reference] = _read_object(client, reference, ()).Presentation or None
    return [Reference(ref.type, ref.identity, known[ref]) for ref in references]


def get_constant(client, name):
    return unpack(client.SoapКлиент.service.GetConstant(name, None))


def get_session_parameter(client, name):
    return unpack(client.SoapКлиент.service.GetSessionParameter(name))

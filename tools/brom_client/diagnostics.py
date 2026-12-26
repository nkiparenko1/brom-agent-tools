"""Sanitized diagnostic mapping and WSDL capability discovery."""

import re

from requests.exceptions import ConnectionError, HTTPError, Timeout
from zeep.exceptions import Fault, TransportError

from .sdk import BromError

_OPERATIONS = {
    "query": "ExecuteRequest",
    "query_batch": "ExecuteRequestBatch",
    "get_object": "GetObject",
    "get_constant": "GetConstant",
    "get_session_parameter": "GetSessionParameter",
    "metadata": "GetMetadata",
    "access_context": "GetAccessContext",
    "extensions": "GetExtensions",
}

_MESSAGES = {
    "ACCESS_DENIED": "The publication or current user denied access",
    "CONNECTION_TIMEOUT": "The Brom request timed out",
    "CONNECTION_FAILED": "The Brom publication could not be reached",
    "METADATA_XDTO_ERROR": "Brom could not decode a metadata response",
    "OBJECT_NOT_FOUND": "The requested object was not found",
    "PARAMETER_TYPE_MISMATCH": "A query parameter has the wrong type",
    "QUERY_AMBIGUOUS_FIELD": "The query contains an ambiguous field",
    "QUERY_FIELD_NOT_FOUND": "A query field was not found",
    "QUERY_SYNTAX_ERROR": "Brom rejected the query syntax",
    "READ_FAILED": "Brom read operation failed",
}


def classify(error, operation):
    source = str(error) if isinstance(error, Fault) else ""
    text = source.casefold()
    match = re.search(r"\bBROM_[A-Z0-9_]+(?=:)", source)
    brom_code = match.group() if match else None
    status = getattr(error, "status_code", None) if isinstance(error, TransportError) else None
    if isinstance(error, HTTPError) and error.response is not None:
        status = error.response.status_code
    category = "READ_FAILED"
    if isinstance(error, Timeout) or status in {408, 504}:
        category = "CONNECTION_TIMEOUT"
    elif status in {401, 403} or brom_code == "BROM_DATA_READ_DENIED" or any(
        phrase in text for phrase in ("недостаточно прав", "доступ запрещен", "access denied")
    ):
        category = "ACCESS_DENIED"
    elif isinstance(error, ConnectionError):
        category = "CONNECTION_FAILED"
    elif operation in {"describe", "search"} and "несоответствие типов xdto" in text:
        category = "METADATA_XDTO_ERROR"
    elif brom_code in {"BROM_METADATA_OBJECT_NOT_FOUND", "BROM_OBJECT_NOT_FOUND"}:
        category = "OBJECT_NOT_FOUND"
    elif operation == "query":
        for phrase, code in (
            ("неоднозначное поле", "QUERY_AMBIGUOUS_FIELD"),
            ("поле не найдено", "QUERY_FIELD_NOT_FOUND"),
            ("несоответствие типов", "PARAMETER_TYPE_MISMATCH"),
            ("синтаксическая ошибка", "QUERY_SYNTAX_ERROR"),
        ):
            if phrase in text:
                category = code
                break
    return BromError(category, _MESSAGES[category], brom_code=brom_code,
                     retryable=category in {"CONNECTION_TIMEOUT", "CONNECTION_FAILED"})


def capabilities(client):
    service = client.SoapКлиент.service
    operations = {name: "supported" if getattr(service, soap_name, None) is not None else "unsupported"
                  for name, soap_name in _OPERATIONS.items()}
    return {"source": "wsdl", "operations": operations, "authorization": "unknown"}


def require_operation(client, name):
    soap_name = _OPERATIONS[name]
    if getattr(client.SoapКлиент.service, soap_name, None) is None:
        raise BromError("UNSUPPORTED_OPERATION", f"The publication does not advertise {soap_name}")

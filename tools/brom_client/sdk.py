"""Agent-facing values and admission for the Brom read API."""

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import Enum
import re
from urllib.parse import urlsplit
from uuid import UUID
from time import perf_counter


class BromError(ValueError):
    def __init__(self, code, message, *, brom_code=None, retryable=False):
        super().__init__(message)
        self.code = code
        self.brom_code = brom_code
        self.retryable = retryable


@dataclass(frozen=True)
class Profile:
    target: str
    publication: str
    user: str
    password: str = field(repr=False)
    timeout: float = 30

    def __post_init__(self):
        url = urlsplit(self.publication)
        if self.target not in {"work", "local"} or url.scheme not in {"http", "https"} or not url.hostname or url.username or url.password:
            raise BromError("INVALID_PROFILE", "An explicit target and HTTP publication URL are required")
        if not 0 < self.timeout < float("inf"):
            raise BromError("INVALID_PROFILE", "Timeout must be finite and positive")


@dataclass(frozen=True)
class Reference:
    type: str
    identity: UUID | str
    presentation: str | None = field(default=None, compare=False)

    @classmethod
    def from_json(cls, payload):
        if payload.get("$type") != "ref" or ("uuid" in payload) == ("member" in payload):
            raise BromError("INVALID_PARAMETER", "Expected a typed reference with one identity")
        identity = UUID(payload["uuid"]) if "uuid" in payload else payload["member"]
        return cls(payload["type"], identity, payload.get("presentation"))


class SpecialValue(Enum):
    NULL = "null"
    UNDEFINED = "undefined"


def encode(value):
    """Encode typed values without accessing remote reference properties."""
    if isinstance(value, Reference):
        kind = "uuid" if isinstance(value.identity, UUID) else "member"
        result = {"$type": "ref", "type": value.type, kind: str(value.identity)}
        if value.presentation is not None:
            result["presentation"] = value.presentation
        return result
    if isinstance(value, SpecialValue):
        return {"$type": value.value}
    for cls, label in ((UUID, "uuid"), (Decimal, "decimal"), (datetime, "datetime")):
        if isinstance(value, cls):
            return {"$type": label, "value": value.isoformat() if cls is datetime else str(value)}
    if isinstance(value, dict):
        return {key: encode(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [encode(item) for item in value]
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    raise BromError("UNSUPPORTED_VALUE", f"Unsupported result type: {type(value).__name__}")


def parse_params(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise BromError("INVALID_PARAMETER", f"Duplicate parameter: {name}")
        tag, _, payload = value.partition(":")
        try:
            if tag == "str" and ":" in value:
                value = payload
            elif tag in {"date", "uuid", "num", "bool", "ref"} and ":" in value:
                if tag == "date":
                    value = datetime.fromisoformat(payload)
                elif tag == "uuid":
                    value = UUID(payload)
                elif tag == "num":
                    value = Decimal(payload)
                    if not value.is_finite():
                        raise ValueError()
                elif tag == "bool":
                    value = {"true": True, "false": False}[payload.lower()]
                else:
                    object_type, identity = payload.split(":", 1)
                    if not re.fullmatch(r"\w+\.\w+", object_type):
                        raise ValueError()
                    value = Reference(object_type, UUID(identity))
        except (ValueError, KeyError, ArithmeticError):
            raise BromError("INVALID_PARAMETER", f"Invalid {tag} parameter: {name}") from None
        result[name] = value
    return result


_TOKEN = re.compile(r'\s+|//[^\r\n]*|"(?:""|[^"])*"|[\w]+|[;(),.&+*/%<>=!?:|\-]')
_FORBIDDEN = {"ИЗМЕНИТЬ", "УДАЛИТЬ", "ВСТАВИТЬ", "ОБНОВИТЬ", "ВЫПОЛНИТЬ",
              "ДЛЯИЗМЕНЕНИЯ", "UPDATE", "INSERT", "DELETE", "EXECUTE", "ALTER", "DROP"}


def validate_query(text, *, batch=False):
    statements = [[]]
    depth = 0
    position = 0
    while position < len(text):
        match = _TOKEN.match(text, position)
        if not match:
            raise BromError("READ_ONLY_VIOLATION", "Unsupported query token")
        token = match.group()
        position = match.end()
        if token.isspace() or token.startswith("//"):
            continue
        if token == "(":
            depth += 1
        elif token == ")":
            depth -= 1
        if depth < 0 or (token == ";" and depth):
            raise BromError("READ_ONLY_VIOLATION", "Invalid query boundaries")
        if token == ";":
            statements.append([])
        else:
            statements[-1].append(token.upper())
    if not statements[-1]:
        statements.pop()
    if depth or not statements or (not batch and len(statements) != 1):
        raise BromError("READ_ONLY_VIOLATION", "Invalid query or batch boundaries")
    for words in statements:
        if (not words or words[0] != "ВЫБРАТЬ" or _FORBIDDEN.intersection(words)
                or not batch and "ПОМЕСТИТЬ" in words
                or any(pair == ("ДЛЯ", "ИЗМЕНЕНИЯ") for pair in zip(words, words[1:]))):
            raise BromError("READ_ONLY_VIOLATION", "Only supported read queries are allowed")


class BromReadOnlyClient:
    """Expose read methods while keeping the pybrom client private."""

    def __init__(self, profile, *, cache=None):
        self.profile = profile
        self.cache = cache
        self.__transport = None
        self.__soap_calls = 0
        self.__soap_seconds = 0.0

    def stats(self):
        """Cumulative SOAP POST attempts and elapsed time, excluding WSDL loads."""
        return {"soap_calls": self.__soap_calls, "soap_elapsed_ms": round(self.__soap_seconds * 1000, 3)}

    def __instrument(self):
        transport = self.__transport.SoapКлиент.transport
        post = transport.post

        def counted_post(*args, **kwargs):
            started = perf_counter()
            self.__soap_calls += 1
            try:
                return post(*args, **kwargs)
            finally:
                self.__soap_seconds += perf_counter() - started

        transport.post = counted_post

    def __call(self, operation, *args, **kwargs):
        try:
            if self.__transport is None:
                from .transport import connect
                self.__transport = connect(self.profile)
                self.__instrument()
            if operation == "query":
                from .transport import query
                from .diagnostics import require_operation
                require_operation(self.__transport, "query_batch" if kwargs.get("batch") else "query")
                return query(self.__transport, *args, **kwargs)
            if operation == "capabilities":
                from .diagnostics import capabilities
                return capabilities(self.__transport)
            from .transport import get_constant, get_object, get_objects, get_session_parameter, resolve_presentations
            from .metadata import describe, get_access_context, get_extensions, search, value_to_plain
            read = {
                "object": get_object, "constant": get_constant, "session": get_session_parameter,
                "objects": get_objects, "presentations": resolve_presentations,
                "describe": describe, "search": search,
                "access": get_access_context, "extensions": get_extensions,
            }
            from .diagnostics import require_operation
            capability = {
                "object": "get_object", "objects": "get_object", "presentations": "get_object",
                "constant": "get_constant", "session": "get_session_parameter",
                "describe": "metadata", "search": "metadata", "access": "access_context",
                "extensions": "extensions",
            }[operation]
            require_operation(self.__transport, capability)
            result = read[operation](self.__transport, *args, **kwargs)
            if operation in {"access", "extensions"}:
                return value_to_plain(self.__transport, result)
            return result
        except BromError:
            raise
        except Exception as exc:
            from .diagnostics import classify
            raise classify(exc, operation) from None

    def query(self, text, params=None, *, batch=False):
        validate_query(text, batch=batch)
        return self.__call("query", text, params, batch=batch)

    def preview(self, text, params=None, *, max_rows=100, max_bytes=64000):
        from .results import bounded_preview
        if max_rows < 0 or max_bytes < 1:
            raise BromError("INVALID_LIMIT", "Row limit must be nonnegative and byte limit positive")
        return bounded_preview(self.query(text, params), max_rows=max_rows, max_bytes=max_bytes)

    def get_object(self, reference, *, fields):
        return self.__call("object", reference, fields)

    def get_objects(self, references, *, fields):
        """Read projected objects in input order, once per distinct reference."""
        references = tuple(references)
        return self.__call("objects", references, fields) if references else []

    def resolve_presentations(self, references):
        """Resolve missing display text without loading object fields."""
        references = tuple(references)
        return self.__call("presentations", references) if references else []

    def get_constant(self, name):
        return self.__call("constant", name)

    def get_session_parameter(self, name):
        return self.__call("session", name)

    def describe_metadata(self, name, *, pack_size=0, refresh=False):
        def load():
            return self.__call("describe", name, pack_size=pack_size)

        if self.cache is None:
            return load()
        return self.cache.read(self.profile, name, load, refresh=refresh)

    def resolve_metadata_path(self, root, path):
        from .metadata import resolve_path
        return resolve_path(self.describe_metadata, root, path)

    def export_query(self, text, destination, params=None):
        """Write typed JSON Lines to a new file and return a small summary."""
        import json
        from pathlib import Path
        from tempfile import NamedTemporaryFile

        destination = Path(destination).resolve()
        if destination.exists():
            raise FileExistsError(destination)
        rows = self.query(text, params)
        temporary = None
        try:
            with NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                    dir=destination.parent, delete=False) as handle:
                temporary = Path(handle.name)
                for row in rows:
                    handle.write(json.dumps(encode(row), ensure_ascii=False) + "\n")
            destination.hardlink_to(temporary)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        return {"path": str(destination), "rows": len(rows), "bytes": destination.stat().st_size}

    def search_metadata(self, nodes, term="", *, reference_type=None, dimension=None, limit=20, pack_size=100):
        return self.__call("search", nodes, term, reference_type=reference_type, dimension=dimension,
                           limit=limit, pack_size=pack_size)

    def access_context(self, objects):
        return self.__call("access", objects)

    def extensions(self):
        return self.__call("extensions")

    def capabilities(self):
        return self.__call("capabilities")


def execute_query(client, text, params=None, *, batch=False):
    """Shared admission for SDK, CLI and history queries."""
    from .transport import legacy_query
    return legacy_query(client, text, params, batch=batch)

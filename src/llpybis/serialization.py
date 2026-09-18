"""Wire (de)serialization for the openBIS V3 JSON-RPC API.

openBIS writes a repeated object once, tagging it ``"@id": N``, and every later occurrence is the
bare integer ``N``. Reversing that safely needs type information: an integer is a back-reference
only where the field's declared type is an openBIS DTO. Guessing from field *names* — what pybis
does — both misses references and, on a cache miss, overwrites them with ``None``.

The type information comes from the generated classes' own annotations; see :mod:`.typeinfo`.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from ._generated.types import ATTR_TO_WIRE
from .typeinfo import FieldInfo, class_for, fields_for, fields_for_type

logger = logging.getLogger(__name__)


def parse_response(payload: Any) -> Any:
    """Resolve ``@id`` back-references in a decoded JSON-RPC result, in place."""
    index: dict[int, dict[str, Any]] = {}
    _index_objects(payload, index)
    if index:
        _resolve(payload, index, set())
    return payload


def _index_objects(node: Any, index: dict[int, dict[str, Any]]) -> None:
    """Cache every ``@id``-bearing object, wherever it appears."""
    if isinstance(node, list):
        for item in node:
            _index_objects(item, index)
    elif isinstance(node, dict):
        ident = node.get("@id")
        if isinstance(ident, int):
            index[ident] = node
        for value in node.values():
            _index_objects(value, index)


def _deref(value: Any, index: dict[int, dict[str, Any]]) -> Any:
    """Replace a bare integer with its target, leaving a miss untouched."""
    if isinstance(value, int) and not isinstance(value, bool):
        return index.get(value, value)
    return value


def _resolve(node: Any, index: dict[int, dict[str, Any]], seen: set[int]) -> None:
    if id(node) in seen:
        return
    seen.add(id(node))

    if isinstance(node, list):
        for item in node:
            if isinstance(item, (dict, list)):
                _resolve(item, index, seen)
        return
    if not isinstance(node, dict):
        return

    fields = fields_for_type(node.get("@type"))
    for key, value in list(node.items()):
        if key == "@id":
            continue
        info = fields.get(str(key))
        is_ref = info.is_reference if info else False

        if isinstance(value, int) and not isinstance(value, bool):
            if is_ref:
                target = index.get(value)
                if target is not None:
                    node[key] = target
                else:
                    # Never write None: a miss means the server is newer than the client.
                    logger.warning(
                        "unresolved reference %s on %s.%s", value, node.get("@type"), key
                    )
        elif isinstance(value, list):
            # Mutate in place: a nested object may already be indexed, and replacing the
            # container would break the identity the caller relies on.
            if is_ref:
                for i, item in enumerate(value):
                    value[i] = _deref(item, index)
            _resolve(value, index, seen)
        elif isinstance(value, dict):
            # A nested object is itself a dict, so only its *values* may be references
            # (Map<String, Sample>); the dict must never be replaced wholesale.
            if is_ref and "@type" not in value:
                for k in list(value):
                    value[k] = _deref(value[k], index)
            _resolve(value, index, seen)


def to_objects(payload: Any) -> Any:
    """Rebuild generated DTO instances from a resolved payload."""
    return _instantiate(payload, {})


def _instantiate(node: Any, built: dict[int, Any]) -> Any:
    if isinstance(node, list):
        return [_instantiate(i, built) for i in node]
    if not isinstance(node, dict):
        return node

    key = id(node)
    if key in built:
        return built[key]

    json_type = node.get("@type")
    cls = class_for(str(json_type)) if json_type else None
    if cls is None:
        return {k: _instantiate(v, built) for k, v in node.items() if k not in ("@id", "@type")}

    instance = cls.__new__(cls)
    # Register before recursing: openBIS graphs are cyclic (a parent lists its children,
    # each of which points back at the parent).
    built[key] = instance

    fields = fields_for(cls)
    for k, v in node.items():
        if k in ("@id", "@type"):
            continue
        name = str(k)
        info = fields.get(name)
        setattr(instance, info.attr if info else name, _convert(v, info, built))
    for wire, info in fields.items():
        if not hasattr(instance, info.attr):
            setattr(instance, info.attr, None)
    return instance


def _convert(value: Any, info: FieldInfo | None, built: dict[int, Any]) -> Any:
    if info is not None and info.is_date and isinstance(value, int):
        return datetime.fromtimestamp(value / 1000, tz=timezone.utc)
    return _instantiate(value, built)


def serialize(value: Any) -> Any:
    """Encode DTOs for the wire, assigning ``@id`` so a repeated object is written once."""
    return _encode(value, {}, [0])


def _encode(value: Any, seen: dict[int, int], counter: list[int]) -> Any:
    from .dto_base import DtoBase

    if isinstance(value, DtoBase):
        key = id(value)
        if key in seen:
            return seen[key]
        counter[0] += 1
        ident = counter[0]
        seen[key] = ident
        out: dict[str, Any] = {"@type": value.JSON_TYPE, "@id": ident}
        for k, v in value.__dict__.items():
            if k.startswith("_") or v is None:
                continue
            out[ATTR_TO_WIRE.get(k, k)] = _encode(v, seen, counter)
        return out
    if isinstance(value, dict):
        return {k: _encode(v, seen, counter) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_encode(v, seen, counter) for v in value]
    if isinstance(value, datetime):
        return int(value.replace(tzinfo=value.tzinfo or timezone.utc).timestamp() * 1000)
    return value

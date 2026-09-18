"""Wire (de)serialization for the openBIS V3 JSON-RPC API.

openBIS writes a repeated object once, tagging it ``"@id": N``, and every later occurrence is the
bare integer ``N``. Reversing that safely needs type information: an integer is a back-reference
only where the field's declared Java type is an openBIS DTO. Guessing from field *names* — what
pybis does — both misses references and, on a cache miss, overwrites them with ``None``.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from ._generated.types import ATTR_TO_WIRE, FIELD_TYPES, TYPE_TO_CLASS

WIRE_TO_ATTR = {wire: attr for attr, wire in ATTR_TO_WIRE.items()}

logger = logging.getLogger(__name__)

_DTO_PREFIXES = (
    "ch.ethz.sis.openbis.generic.asapi.v3.dto.",
    "ch.ethz.sis.openbis.generic.dssapi.v3.dto.",
)


def _element_type(java_type: str) -> str:
    """Innermost element of a declared type: ``List<Sample>`` -> ``…Sample``.

    For a ``Map`` the *value* type is what can hold a reference, so take the last type argument.
    """
    t = java_type
    if "<" in t:
        t = t[t.index("<") + 1 : t.rindex(">")]
        depth = 0
        split = -1
        for i, ch in enumerate(t):
            if ch == "<":
                depth += 1
            elif ch == ">":
                depth -= 1
            elif ch == "," and depth == 0:
                split = i
        if split >= 0:
            t = t[split + 1 :]
    return t.strip().replace("[]", "")


def _is_reference_field(java_type: str | None) -> bool:
    """True when a bare integer in this field must be a back-reference to a DTO.

    ``Map<String, Serializable>`` (user property values) is excluded automatically — an integer
    there is a genuine number.
    """
    if java_type is None:
        return False
    return _element_type(java_type).startswith(_DTO_PREFIXES)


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

    fields = FIELD_TYPES.get(str(node.get("@type", "")), {})
    for key, value in list(node.items()):
        if key == "@id":
            continue
        declared = fields.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            if _is_reference_field(declared):
                target = index.get(value)
                if target is not None:
                    node[key] = target
                else:
                    # Never write None: a miss means our type table is older than the server.
                    logger.warning(
                        "unresolved reference %s on %s.%s", value, node.get("@type"), key
                    )
        elif isinstance(value, list):
            if _is_reference_field(declared):
                for i, item in enumerate(value):
                    if isinstance(item, int) and not isinstance(item, bool):
                        target = index.get(item)
                        if target is not None:
                            value[i] = target
            _resolve(value, index, seen)
        elif isinstance(value, dict):
            if _is_reference_field(declared):
                for k, item in list(value.items()):
                    if isinstance(item, int) and not isinstance(item, bool):
                        target = index.get(item)
                        if target is not None:
                            value[k] = target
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
    cls_name = TYPE_TO_CLASS.get(json_type) if json_type else None
    if cls_name is None:
        return {k: _instantiate(v, built) for k, v in node.items() if k not in ("@id", "@type")}

    from ._generated import dto as dto_module

    cls = getattr(dto_module, cls_name)
    instance = cls.__new__(cls)
    # Register before recursing: openBIS graphs are cyclic (a parent lists its children,
    # each of which points back at the parent).
    built[key] = instance

    fields = FIELD_TYPES.get(str(json_type), {})
    for k, v in node.items():
        if k in ("@id", "@type"):
            continue
        name = str(k)
        setattr(instance, WIRE_TO_ATTR.get(name, name), _convert(v, fields.get(name), built))
    for name in fields:
        attr = WIRE_TO_ATTR.get(name, name)
        if not hasattr(instance, attr):
            setattr(instance, attr, None)
    return instance


def _convert(value: Any, declared: str | None, built: dict[int, Any]) -> Any:
    if declared and _element_type(declared) == "java.util.Date" and isinstance(value, int):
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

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
from typing import Any, Callable

from ._generated.types import ATTR_TO_WIRE
from .typeinfo import FieldInfo, class_for, defaults_for, fields_for, fields_for_type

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


def to_objects(payload: Any, client: Any = None) -> Any:
    """Rebuild DTO instances from a resolved payload.

    With a ``client``, every object carries it as ``_openbis``, and ``client.dto_class_for`` picks
    the class for each ``@type`` — which is how the compat layer gets its own subclasses back.
    """
    resolve = getattr(client, "dto_class_for", None) or class_for
    return _instantiate(payload, {}, client, resolve)


def _instantiate(
    node: Any, built: dict[int, Any], client: Any, resolve: Callable[[str], Any]
) -> Any:
    if isinstance(node, list):
        return [_instantiate(i, built, client, resolve) for i in node]
    if not isinstance(node, dict):
        return node

    key = id(node)
    if key in built:
        return built[key]

    json_type = node.get("@type")
    cls = resolve(str(json_type)) if json_type else None
    if cls is None:
        return {
            k: _instantiate(v, built, client, resolve)
            for k, v in node.items()
            if k not in ("@id", "@type")
        }

    instance = cls.__new__(cls)
    # Register before recursing: openBIS graphs are cyclic (a parent lists its children,
    # each of which points back at the parent).
    built[key] = instance
    # Written through __dict__: a subclass may give __setattr__ meaning (recording an edit).
    state = instance.__dict__
    if client is not None:
        state["_openbis"] = client

    fields = fields_for(cls)
    for k, v in node.items():
        if k in ("@id", "@type"):
            continue
        name = str(k)
        info = fields.get(name)
        state[info.attr if info else name] = _convert(v, info, built, client, resolve)
    defaults = defaults_for(cls)
    for info in fields.values():
        if state.get(info.attr) is None:
            default = defaults.get(info.attr)
            state[info.attr] = default() if isinstance(default, type) else default
    instance._on_load()
    return instance


def _convert(
    value: Any, info: FieldInfo | None, built: dict[int, Any], client: Any,
    resolve: Callable[[str], Any],
) -> Any:
    if info is not None and info.is_date and isinstance(value, int):
        return datetime.fromtimestamp(value / 1000, tz=timezone.utc)
    return _instantiate(value, built, client, resolve)


def serialize(value: Any) -> Any:
    """Encode DTOs for the wire, assigning ``@id`` so a repeated object is written once."""
    return _encode(value, {}, [0], False)


def _encode(value: Any, seen: dict[int, int], counter: list[int], as_text: bool) -> Any:
    """``as_text``: inside a map the server declares untyped (``Map<String, Object>`` — service
    parameters, properties, metaData), where an id or entity must go out as its string."""
    from .dto_base import DtoBase, is_id, text_of

    if isinstance(value, DtoBase):
        if as_text and (value._is_id() or value._is_entity()):
            return text_of(value)
        key = id(value)
        if key in seen:
            return seen[key]
        counter[0] += 1
        ident = counter[0]
        seen[key] = ident
        out: dict[str, Any] = {"@type": value.JSON_TYPE, "@id": ident}
        fields = fields_for(type(value))
        for k, v in value.__dict__.items():
            if k.startswith("_") or v is None:
                continue
            wire = ATTR_TO_WIRE.get(k, k)
            info = fields.get(wire)
            if info is not None and info.is_text and is_id(v):
                # `SamplePermId(permId=sample.permId)`: an id nested in an id is a server 500.
                out[wire] = str(v)
                continue
            if info is not None and info.required and _is_unmodified_holder(v):
                # Java starts every update holder unmodified, so omitting one changes nothing.
                continue
            untyped_map = info is not None and not info.is_reference and isinstance(v, dict)
            out[wire] = _encode(v, seen, counter, untyped_map)
        return out
    if isinstance(value, dict):
        return {k: _encode(v, seen, counter, as_text) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_encode(v, seen, counter, as_text) for v in value]
    if isinstance(value, datetime):
        return int(value.replace(tzinfo=value.tzinfo or timezone.utc).timestamp() * 1000)
    return value


def _is_unmodified_holder(value: Any) -> bool:
    """An update holder nothing was set on: a ``FieldUpdateValue`` or a list update without
    actions."""
    from ._generated import dto

    if isinstance(value, dto.FieldUpdateValue):
        return not value.getIsModified()
    if isinstance(value, dto.ListUpdateValue):
        return not value.getActions()
    return False

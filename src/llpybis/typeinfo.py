"""Per-field wire information, derived from the generated DTO annotations.

The generated classes already carry their own schema: every field has a getter annotated with its
real type. That is enough to decide the only question the deserializer asks — *is a bare integer in
this field a back-reference to another object, or a genuine number?* — so the annotations are the
single source of truth rather than a parallel table of Java type strings.

Derivation is lazy and cached per class, so the cost is paid only for types actually seen.
"""

from __future__ import annotations

import typing
from datetime import datetime
from enum import Enum
from functools import lru_cache
from typing import Any

from .dto_base import DtoBase


class FieldInfo(typing.NamedTuple):
    """What the wire layer needs to know about one field."""

    attr: str
    """Python attribute name, which differs from the wire name for keywords (``from`` -> ``from_``)."""

    is_reference: bool
    """Whether a bare integer here is an ``@id`` back-reference rather than a number."""

    is_date: bool
    """Whether an integer here is an epoch-millis timestamp."""

    is_text: bool = False
    """Whether the field is declared ``str`` — where an id DTO must go out as its string."""

    required: bool = False
    """Whether the field is never ``None``: Java initializes it (an update holder, a primitive)."""


def _unwrap_optional(hint: Any) -> list[Any]:
    """``X | None`` -> ``[X]``; anything else -> ``[hint]``."""
    origin = typing.get_origin(hint)
    if origin is typing.Union or type(hint) is type(int | str):
        return [a for a in typing.get_args(hint) if a is not type(None)]
    return [hint]


def _is_dto(hint: Any) -> bool:
    """Does this annotation denote something openBIS serializes as a referencable object?

    An enum is excluded deliberately: it is a ``@JsonObject`` on the Java side, but it goes over
    the wire as a bare string and is never an ``@id`` target, so treating an integer in an
    enum-typed field as a reference would corrupt it.
    """
    for candidate in _unwrap_optional(hint):
        origin = typing.get_origin(candidate)
        if origin is not None:
            # A subscripted DTO generic (FieldUpdateValue[ISpaceId]) is itself a DTO.
            if isinstance(origin, type) and issubclass(origin, DtoBase):
                return True
            args = typing.get_args(candidate)
            if origin in (list, set, frozenset, tuple):
                if any(_is_dto(a) for a in args):
                    return True
                continue
            if origin is dict:
                if args and _is_dto(args[-1]):
                    return True
                continue
            if any(_is_dto(a) for a in args):
                return True
            continue
        if isinstance(candidate, type):
            if issubclass(candidate, Enum):
                continue
            if issubclass(candidate, DtoBase):
                return True
    return False


def _is_required(hint: Any) -> bool:
    """A hint without ``| None``: the generator emits one only for a field Java never nulls."""
    return type(None) not in typing.get_args(hint) and hint is not Any


def _is_text(hint: Any) -> bool:
    return _unwrap_optional(hint) == [str]


def _is_date(hint: Any) -> bool:
    return any(
        isinstance(c, type) and issubclass(c, datetime) for c in _unwrap_optional(hint)
    )


_FIELDS: dict[type, dict[str, FieldInfo]] = {}


def fields_for(cls: type[DtoBase]) -> dict[str, FieldInfo]:
    """Wire field name -> :class:`FieldInfo`, for one generated class.

    Cached in a plain dict rather than with ``lru_cache``: ``DtoBase`` overrides ``__eq__``, which
    makes type checkers treat the *class object* as unhashable even though classes always are.
    """
    cached = _FIELDS.get(cls)
    if cached is not None:
        return cached
    generated = generated_base(cls)
    if generated is not cls:
        # A subclass (the compat layer) adds snake_case `get_*` methods that are not fields.
        _FIELDS[cls] = fields_for(generated)
        return _FIELDS[cls]

    from ._generated.types import ATTR_TO_WIRE

    attr_to_wire = ATTR_TO_WIRE
    out: dict[str, FieldInfo] = {}
    for name in dir(cls):
        if not name.startswith("get") or len(name) < 4:
            continue
        getter = getattr(cls, name, None)
        if not callable(getter):
            continue
        attr = name[3].lower() + name[4:]
        # A field a method of the same name would shadow (`freeze()`, `isModified()`) is stored
        # with a trailing underscore.
        if f"{attr}_" in attr_to_wire and callable(getattr(cls, attr, None)):
            attr = f"{attr}_"
        try:
            hint = typing.get_type_hints(getter).get("return")
        except Exception:
            # A hint that cannot be resolved must not make the field invisible; treat it as opaque.
            hint = None
        wire = attr_to_wire.get(attr, attr)
        out[wire] = FieldInfo(
            attr=attr,
            is_reference=_is_dto(hint) if hint is not None else False,
            is_date=_is_date(hint) if hint is not None else False,
            is_text=_is_text(hint) if hint is not None else False,
            required=_is_required(hint) if hint is not None else False,
        )
    _FIELDS[cls] = out
    return out


_GENERATED_MODULE = "llpybis._generated.dto"


def generated_base(cls: type[DtoBase]) -> type[DtoBase]:
    """The nearest generated class in ``cls``'s MRO; ``cls`` itself for a generated class."""
    for klass in cls.__mro__:
        if klass.__module__ == _GENERATED_MODULE and issubclass(klass, DtoBase):
            return klass
    return cls


@lru_cache(maxsize=None)
def class_for(json_type: str) -> type[DtoBase] | None:
    """Generated class for a wire ``@type``, or ``None`` if the server is newer than the client."""
    from ._generated import dto
    from ._generated.types import TYPE_TO_CLASS

    name = TYPE_TO_CLASS.get(json_type)
    cls = getattr(dto, name, None) if name else None
    return cls if isinstance(cls, type) and issubclass(cls, DtoBase) else None


_DEFAULTS: dict[type, dict[str, Any]] = {}


def defaults_for(cls: type[DtoBase]) -> dict[str, Any]:
    """Attribute -> the value a fresh instance starts with, for each required field.

    Read off a real instance, so it is exactly what the generated ``__init__`` sets. A DTO value
    (an update holder) is given as its class: each object needs its own.
    """
    cached = _DEFAULTS.get(cls)
    if cached is None:
        generated = generated_base(cls)
        template = generated().__dict__
        cached = {}
        for info in fields_for(generated).values():
            if info.required and info.attr in template:
                value = template[info.attr]
                cached[info.attr] = type(value) if isinstance(value, DtoBase) else value
        _DEFAULTS[cls] = cached
    return cached


def fields_for_type(json_type: str | None) -> dict[str, FieldInfo]:
    if not json_type:
        return {}
    cls = class_for(json_type)
    return fields_for(cls) if cls is not None else {}

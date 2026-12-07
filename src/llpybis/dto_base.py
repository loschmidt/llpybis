"""Base class for the generated openBIS DTOs."""

from __future__ import annotations

import re
from typing import Any, Literal, TypeGuard, TypeVar, cast

from .errors import NotFetchedException

_D = TypeVar("_D", bound="DtoBase")


#: the fields that identify an object, best first: an entity is addressed by its permId, then its
#: identifier; types and vocabularies carry only a code; deletions and role assignments an id.
IDENTITY_FIELDS = ("permId", "identifier", "techId", "id", "code")


def is_id(value: Any) -> bool:
    """Whether ``value`` is an id DTO (``SamplePermId``), as opposed to an entity or plain value."""
    return isinstance(value, DtoBase) and value._is_id()


#: generated permIds are ``<yyyyMMddHHmmssSSS>-<sequence>``
_PERM_ID = re.compile(r"\d{17}-\d+")


def is_perm_id(text: Any) -> bool:
    """Whether ``text`` is a generated openBIS permId (not a code or an identifier)."""
    return isinstance(text, str) and _PERM_ID.fullmatch(text) is not None


#: codes are alphanumeric and underscore only
_CODE = re.compile(r"\w+", re.ASCII)


def is_code(text: Any) -> TypeGuard[str]:
    """Whether ``text`` is a bare entity code (not an identifier or a permId)."""
    return isinstance(text, str) and _CODE.fullmatch(text) is not None


_C = r"\w+"
#: unique identifiers: a path of codes. A project needs its space and an experiment its project;
#: an object may sit in a space, a project or neither, and may be a ``CONTAINER:COMPONENT``.
_IDENTIFIERS = {
    "project": re.compile(rf"/{_C}/{_C}", re.ASCII),
    "experiment": re.compile(rf"/{_C}/{_C}/{_C}", re.ASCII),
    "sample": re.compile(rf"/{_C}(?:/{_C}){{0,2}}(?::{_C})?", re.ASCII),
}


def is_identifier(text: Any, level: str | None = None) -> bool:
    """Whether ``text`` is a well-formed identifier of a ``level`` entity (any level if omitted)."""
    if not isinstance(text, str):
        return False
    patterns = [_IDENTIFIERS[level]] if level else _IDENTIFIERS.values()
    return any(p.fullmatch(text) for p in patterns)


def text_of(value: Any) -> Any:
    """An id DTO, entity or plain value, down to the string openBIS addresses it by.

    ``None`` and strings pass through; a dict (pybis JSON) is read by the same field order.
    """
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    for field in IDENTITY_FIELDS:
        inner = value.get(field) if isinstance(value, dict) else getattr(value, field, None)
        if inner is not None:
            return text_of(inner)
    return str(value)


class DtoBase:
    """Common behaviour for every generated DTO.

    ``JSON_TYPE`` is the wire discriminator openBIS serializes as ``@type``; the generated
    subclasses set it. Instances keep their state in ordinary attributes so the serializer can
    walk ``__dict__`` without a schema.
    """

    JSON_TYPE: str = ""

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        # An id is immutable once built, as in Java: it is hashed by value, and a changed permId
        # would silently re-address whatever holds it.
        if ".id." in cls.__dict__.get("JSON_TYPE", ""):
            own = cls.__dict__.get("__init__")

            def __init__(self: DtoBase, *args: Any, **kw: Any) -> None:
                if own is not None:
                    own(self, *args, **kw)
                else:
                    super(cls, self).__init__(*args, **kw)
                if type(self) is cls:
                    self.__dict__["_frozen"] = True

            cls.__init__ = __init__  # type: ignore[method-assign]

    def __setattr__(self, name: str, value: Any) -> None:
        if self.__dict__.get("_frozen"):
            raise AttributeError(f"{type(self).__name__} is immutable")
        object.__setattr__(self, name, value)

    def __init__(self, **kwargs: Any) -> None:
        unknown = set(kwargs) - set(self._field_names())
        if unknown:
            raise TypeError(
                f"{type(self).__name__} got unexpected field(s): {', '.join(sorted(unknown))}"
            )

    @classmethod
    def _field_names(cls) -> set[str]:
        from .typeinfo import fields_for

        return set(fields_for(cls))

    def _require_fetched(self, has_method: str, field: str) -> None:
        """Raise unless the fetch options asked for this field.

        Ported from the Java getters, which throw ``NotFetchedException``. Returning ``None``
        instead would make "you did not request it" indistinguishable from "it is empty".
        """
        options = getattr(self, "fetchOptions", None)
        if options is None:
            return
        check = getattr(options, has_method, None)
        if callable(check) and not check():
            raise NotFetchedException(
                f"{type(self).__name__}.{field} has not been fetched. "
                f"Add {has_method.replace('has', 'with', 1)}() to the fetch options."
            )

    def _with_field(self, field: str, factory: type[_D]) -> _D:
        """A fetch option: lazily create the sub-object and store it in its real field.

        Mirrors ``SampleFetchOptions.withType()``, which assigns the ``type`` field.
        """
        existing = getattr(self, field, None)
        if existing is None:
            existing = factory()
            setattr(self, field, existing)
        return cast(_D, existing)

    def _with_container(self, field: str, factory: type) -> None:
        """A fetch option that lazily creates a plain container rather than a DTO.

        ``WebAppSettingsFetchOptions.withSetting()`` keeps a set of setting names; Java returns
        void, so this does too.
        """
        if getattr(self, field, None) is None:
            setattr(self, field, factory())

    def _with_criterion(self, factory: type[_D], field_name: Any = None) -> _D:
        """A search criterion: append to the inherited ``criteria`` list and return it.

        Mirrors ``AbstractCompositeSearchCriteria.with()``. Unlike a fetch option this may be
        called repeatedly, each call adding another criterion. ``field_name`` carries the
        argument of builders like ``withProperty("CODE")``, which names the field the criterion
        applies to.
        """
        # setattr, not `self.criteria = …`: a direct assignment would declare the attribute on
        # DtoBase as list[Any] and clash with the precise type each generated subclass gives it.
        criteria = getattr(self, "criteria", None)
        if criteria is None:
            criteria = []
            setattr(self, "criteria", criteria)
        criterion = factory()
        if field_name is not None:
            setattr(criterion, "fieldName", field_name)
        criteria.append(criterion)
        return criterion

    # -- list updates ----------------------------------------------------------
    # openBIS models a collection update as a list of typed actions rather than a plain value.
    # Passing a bare dict/list is accepted by the wire format and then silently ignored, so these
    # helpers exist to make the correct shape the easy one. They are only meaningful on the
    # generated ListUpdateValue subclasses.

    def _action(self, kind: Literal["Set", "Add", "Remove"], items: Any) -> "DtoBase":
        from ._generated import dto

        cls = getattr(dto, f"ListUpdateAction{kind}")
        action = cls()
        action.setItems(items if isinstance(items, list) else [items])
        actions = getattr(self, "actions", None)
        if actions is None:
            actions = []
            setattr(self, "actions", actions)
        actions.append(action)
        return self

    def set(self, items: Any) -> "DtoBase":
        """Replace the whole collection."""
        return self._action("Set", items)

    def add(self, items: Any) -> "DtoBase":
        """Add to the collection, leaving existing entries alone."""
        return self._action("Add", items)

    def remove(self, items: Any) -> "DtoBase":
        """Remove from the collection."""
        return self._action("Remove", items)

    def put(self, key: str, value: str) -> "DtoBase":
        """Add one map entry, mirroring ``ListUpdateMapValues.put``."""
        return self._action("Add", [{key: value}])

    def _set_field_value(self, factory: type, value: Any) -> None:
        """A terminal ``that*``: wrap the value in its typed value object.

        Java returns void here, so the chain ends — this returns None deliberately.
        """
        setattr(self, "fieldValue", factory(value=value))

    def __repr__(self) -> str:
        shown = {
            k: v
            for k, v in self.__dict__.items()
            if not k.startswith("_") and v is not None
        }
        inner = ", ".join(f"{k}={v!r}" for k, v in list(shown.items())[:6])
        if len(shown) > 6:
            inner += ", …"
        return f"{type(self).__name__}({inner})"

    #: the value an id carries, in the order Java's toString() prefers
    _STR_FIELDS = ("permId", "identifier", "techId", "code")

    def __str__(self) -> str:
        """An id renders as its value, matching ``ObjectPermId.toString()`` in Java.

        ``str(sample.getPermId())`` is how a caller passes an id on, so it must not produce a
        repr — the resulting string is routinely sent straight back to the server. Only the
        ``*.id.*`` classes are ids; ``Sample.code`` is an attribute, not an identity.
        """
        if self._is_id():
            for field in self._STR_FIELDS:
                value = self.__dict__.get(field)
                if value is not None and not isinstance(value, DtoBase):
                    return str(value)
        return repr(self)

    def _is_id(self) -> bool:
        return ".id." in self.JSON_TYPE

    @classmethod
    def _is_entity(cls) -> bool:
        """Whether instances have an identity (a permId or id field): samples, types, tags, …"""
        cached = _ENTITY_CLASSES.get(cls)
        if cached is None:
            from .typeinfo import fields_for

            fields = fields_for(cls)
            cached = (
                ".id." not in cls.JSON_TYPE
                and ".search." not in cls.JSON_TYPE
                and ("permId" in fields or "id" in fields)
            )
            _ENTITY_CLASSES[cls] = cached
        return cached

    def _identity(self) -> Any:
        """The string this object is addressed by, or ``None`` for one not yet saved."""
        for field in IDENTITY_FIELDS:
            value = self.__dict__.get(field)
            if value is not None:
                return text_of(value)
        return None

    def _is_modified(self) -> bool:
        """Whether local changes are waiting to be saved; the compat layer tracks them."""
        return False

    def _public(self) -> dict[str, Any]:
        """The wire fields: ``_``-prefixed state (client, pending edits) is not data."""
        return {k: v for k, v in self.__dict__.items() if not k.startswith("_")}

    def _shallow(self) -> dict[str, Any]:
        """The fields, with every nested entity reduced to its identity — never recursing into it."""
        return {k: _reference(v) for k, v in self._public().items()}

    def __eq__(self, other: object) -> bool:
        # An id equals its own string form, so `sample.permId == "2024…-1"` holds.
        if isinstance(other, str):
            return self._is_id() and str(self) == other
        if not isinstance(other, DtoBase):
            return NotImplemented
        from .typeinfo import generated_base

        if generated_base(type(other)) is not generated_base(type(self)):
            return NotImplemented
        if not self._is_entity():
            return self._public() == other._public()
        # Entities are the same when they address the same object; their fields only matter once
        # one of them holds unsaved changes.
        mine, theirs = self._identity(), other._identity()
        if mine is None or theirs is None:
            return self is other
        if mine != theirs:
            return False
        if not (self._is_modified() or other._is_modified()):
            return True
        return self._shallow() == other._shallow()

    def __hash__(self) -> int:
        # Consistent with __eq__: an id hashes as its string, an entity as its identity.
        if self._is_id():
            return hash(str(self))
        if self._is_entity():
            identity = self._identity()
            if identity is not None:
                from .typeinfo import generated_base

                return hash((generated_base(type(self)).JSON_TYPE, identity))
        return id(self)

    def _on_load(self) -> None:
        """Called by the deserializer once this object's own fields are set."""
        if self._is_id():
            self.__dict__["_frozen"] = True


_ENTITY_CLASSES: dict[type, bool] = {}


def _reference(value: Any) -> Any:
    if isinstance(value, DtoBase) and value._is_entity():
        return (type(value).__name__, value._identity())
    if isinstance(value, list):
        return [_reference(v) for v in value]
    if isinstance(value, dict):
        return {k: _reference(v) for k, v in value.items()}
    return value

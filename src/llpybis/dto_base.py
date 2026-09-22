"""Base class for the generated openBIS DTOs."""

from __future__ import annotations

from typing import Any, TypeVar, cast

from .errors import NotFetchedException

_D = TypeVar("_D", bound="DtoBase")


class DtoBase:
    """Common behaviour for every generated DTO.

    ``JSON_TYPE`` is the wire discriminator openBIS serializes as ``@type``; the generated
    subclasses set it. Instances keep their state in ordinary attributes so the serializer can
    walk ``__dict__`` without a schema.
    """

    JSON_TYPE: str = ""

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

    def _field_update(self, field: str) -> Any:
        """The ``FieldUpdateValue`` for an update field, created on demand."""
        from ._generated import dto

        existing = getattr(self, field, None)
        if existing is None:
            existing = dto.FieldUpdateValue()
            setattr(self, field, existing)
        return existing

    def _field_update_list(self, field: str) -> Any:
        """The ``ListUpdateValue`` for an update field, created on demand."""
        from ._generated import dto

        existing = getattr(self, field, None)
        if existing is None:
            existing = dto.ContentCopyListUpdateValue()
            setattr(self, field, existing)
        return existing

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

    def _action(self, kind: str, items: Any) -> "DtoBase":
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
        if ".id." in getattr(self, "JSON_TYPE", ""):
            for field in self._STR_FIELDS:
                value = self.__dict__.get(field)
                if value is not None and not isinstance(value, DtoBase):
                    return str(value)
        return repr(self)

    def __eq__(self, other: object) -> bool:
        if type(other) is not type(self):
            return NotImplemented
        return self.__dict__ == other.__dict__

    def __hash__(self) -> int:
        return id(self)

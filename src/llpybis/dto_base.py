"""Base class for the generated openBIS DTOs."""

from __future__ import annotations

from typing import Any


class DtoBase:
    """Common behaviour for every generated DTO.

    ``JSON_TYPE`` is the wire discriminator openBIS serializes as ``@type``; the generated
    subclasses set it. Instances keep their state in ordinary attributes so the serializer can
    walk ``__dict__`` without a schema.
    """

    JSON_TYPE: str = ""

    def __class_getitem__(cls, item: Any) -> type:
        """Allow generic spellings such as ``SearchResult[Sample]`` in the generated hints."""
        return cls

    def __init__(self, **kwargs: Any) -> None:
        unknown = set(kwargs) - set(self._field_names())
        if unknown:
            raise TypeError(
                f"{type(self).__name__} got unexpected field(s): {', '.join(sorted(unknown))}"
            )

    @classmethod
    def _field_names(cls) -> set[str]:
        from ._generated.types import FIELD_TYPES

        return set(FIELD_TYPES.get(cls.JSON_TYPE, {}))

    def _sub(self, slot: str, factory: type) -> Any:
        """Lazily create and remember a fluent sub-object, mirroring the Java builders."""
        existing = getattr(self, slot, None)
        if existing is None:
            existing = factory()
            setattr(self, slot, existing)
        return existing

    def _set_criterion(self, name: str, values: tuple[Any, ...]) -> None:
        """Record a terminal ``that*`` call. Java returns void here, so the chain ends."""
        criteria = self.__dict__.setdefault("_criteria", [])
        criteria.append((name, values[0] if len(values) == 1 else values))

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

    def __eq__(self, other: object) -> bool:
        if type(other) is not type(self):
            return NotImplemented
        return self.__dict__ == other.__dict__

    def __hash__(self) -> int:
        return id(self)

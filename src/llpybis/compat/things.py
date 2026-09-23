"""``Things`` — the pybis result collection.

pybis backs this with a pandas DataFrame, but only builds it on demand: when the objects are
already materialised, indexing and iteration use them directly. This client always has real DTOs,
so the common paths never touch pandas and it stays an optional dependency — ``.df`` imports it
lazily and raises a clear error if it is missing.
"""

from __future__ import annotations

from typing import Any, Callable, Generic, Iterator, Sequence, TypeVar, overload

from ..errors import LLPybisError

_E = TypeVar("_E")


class Things(Generic[_E]):
    """A search result: a sequence of entities plus paging information.

    Generic in the element type, so ``things[0].`` offers the entity's own members rather than
    ``Any``.
    """

    def __init__(
        self,
        openbis_obj: Any,
        entity: str,
        objects: Sequence[_E] | None = None,
        identifier_name: str = "code",
        start_with: int | None = None,
        count: int | None = None,
        totalCount: int | None = None,
        single_item_method: Callable[..., Any] | None = None,
        attrs: Sequence[str] | None = None,
        props: Sequence[str] | None = None,
    ) -> None:
        self.openbis = openbis_obj
        self.entity = entity
        self.identifier_name = identifier_name
        self.start_with = start_with
        self.count = count
        self.totalCount = totalCount if totalCount is not None else len(objects or [])
        self.single_item_method = single_item_method
        self._objects: list[_E] = list(objects or [])
        self._attrs = list(attrs or [])
        self._props = list(props or [])
        self._df: Any = None

    # -- access ----------------------------------------------------------------

    @property
    def objects(self) -> list[_E]:
        return self._objects

    def is_objects_initialised(self) -> bool:
        """Always true: the objects are built when the result is constructed."""
        return True

    def is_df_initialised(self) -> bool:
        """Whether the pandas DataFrame has been built yet (it is built on first use)."""
        return self._df is not None

    def __len__(self) -> int:
        return len(self._objects)

    def __iter__(self) -> Iterator[_E]:
        return iter(self._objects)

    def __bool__(self) -> bool:
        return bool(self._objects)

    @overload
    def __getitem__(self, key: int) -> _E: ...

    @overload
    def __getitem__(self, key: slice) -> list[_E]: ...

    @overload
    def __getitem__(self, key: str) -> _E: ...

    @overload
    def __getitem__(self, key: list[str]) -> Any: ...

    def __getitem__(self, key: Any) -> Any:
        """Row by position, entity by identifier, or columns by list (as pybis does)."""
        if isinstance(key, int):
            return self._objects[key]
        if isinstance(key, slice):
            return self._objects[key]
        if isinstance(key, list):
            return self.df[key]
        wanted = str(key).upper()
        for obj in self._objects:
            if str(_identifier_of(obj, self.identifier_name)).upper() == wanted:
                return obj
        raise KeyError(key)

    def __repr__(self) -> str:
        head = f"{len(self._objects)} {self.entity}(s)"
        if self.totalCount and self.totalCount != len(self._objects):
            head += f" of {self.totalCount}"
        if not self._objects:
            return head
        lines = [
            f"  {_identifier_of(obj, self.identifier_name)}" for obj in self._objects[:10]
        ]
        if len(self._objects) > 10:
            lines.append(f"  … {len(self._objects) - 10} more")
        return "\n".join([head, *lines])

    # -- pandas (optional) -----------------------------------------------------

    @property
    def df(self) -> Any:
        """A DataFrame of the results. Imports pandas only when actually used."""
        if self._df is None:
            self._df = self._build_df()
        return self._df

    def _build_df(self) -> Any:
        try:
            from pandas import DataFrame
        except ImportError as exc:
            raise LLPybisError(
                "Things.df needs pandas, which is an optional dependency. "
                "Install it, or iterate over the result instead."
            ) from exc

        columns = self._attrs or _default_columns(self._objects, self.identifier_name)
        rows = []
        for obj in self._objects:
            row = {name: _attribute_of(obj, name) for name in columns}
            for prop in self._props:
                row[prop] = _property_of(obj, prop)
            rows.append(row)
        return DataFrame(rows, columns=list(columns) + list(self._props))

    def _repr_html_(self) -> str:
        html: str = self.df._repr_html_()
        return html


def _identifier_of(obj: Any, identifier_name: str) -> Any:
    value = _attribute_of(obj, identifier_name)
    return value if value is not None else _attribute_of(obj, "permId")


def _attribute_of(obj: Any, name: str) -> Any:
    """Read an attribute off an entity wrapper, a DTO or a plain dict."""
    if isinstance(obj, dict):
        return obj.get(name)
    getter = getattr(obj, "get" + name[:1].upper() + name[1:], None)
    if callable(getter):
        value = getter()
        return _scalar(value)
    return _scalar(getattr(obj, name, None))


def _property_of(obj: Any, code: str) -> Any:
    props = getattr(obj, "p", None)
    if props is not None:
        return props[code]
    getter = getattr(obj, "getProperties", None)
    if callable(getter):
        return (getter() or {}).get(code.upper())
    return None


def _scalar(value: Any) -> Any:
    """Flatten an id/type DTO to something printable in a table cell."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    for attr in ("permId", "identifier", "code"):
        inner = getattr(value, attr, None)
        if isinstance(inner, str):
            return inner
    return value


def _default_columns(objects: Sequence[Any], identifier_name: str) -> list[str]:
    base = [identifier_name, "permId", "identifier", "registrationDate"]
    if not objects:
        return [identifier_name]
    first = objects[0]
    return [name for name in base if _attribute_of(first, name) is not None] or [
        identifier_name
    ]

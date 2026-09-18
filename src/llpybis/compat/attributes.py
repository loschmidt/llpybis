"""pybis-compatible attribute and relationship access (``sample.a``).

pybis exposes the same set/add/del triple for each relationship kind (parents, children,
containers, components, tags, users). They differ only in the field they touch, so they are
generated from one table here rather than written out thirty times.
"""

from __future__ import annotations

from typing import Any, Callable, Iterable

from ..errors import LLPybisError

#: relationship name -> the identifier kind its members are resolved to
RELATIONSHIPS: dict[str, str] = {
    "parents": "sample",
    "children": "sample",
    "container": "sample",
    "components": "sample",
    "tags": "tag",
    "users": "person",
    "attachments": "attachment",
}

#: attributes every entity carries, used to decide what `.a` answers
COMMON_ATTRIBUTES = (
    "code",
    "permId",
    "identifier",
    "type",
    "space",
    "project",
    "experiment",
    "registrator",
    "registrationDate",
    "modifier",
    "modificationDate",
    "frozen",
)


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return list(value)
    return [value]


class AttrHolder:
    """``entity.a`` — attributes and relationships of one entity.

    Holds a plain dict of attribute values plus pending relationship edits, which the owning
    entity turns into a V3 creation or update when it is saved.
    """

    def __init__(self, openbis_obj: Any, entity: str, type_: Any = None) -> None:
        self.__dict__["_openbis"] = openbis_obj
        self.__dict__["_entity"] = entity
        self.__dict__["_type"] = type_
        self.__dict__["_data"] = {}
        # Relationship edits are recorded rather than applied, so a save can express them as the
        # set/add/remove actions the V3 API expects.
        self.__dict__["_edits"] = {}

    # -- raw access ------------------------------------------------------------

    def __call__(self, data: dict[str, Any]) -> None:
        """Load server data into the holder."""
        self.__dict__["_data"] = dict(data or {})

    @property
    def _data_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = self.__dict__["_data"]
        return d

    def all(self) -> dict[str, Any]:
        return dict(self.__dict__["_data"])

    def get_type(self) -> Any:
        return self.__dict__["_type"] or self.__dict__["_data"].get("type")

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        data = self.__dict__["_data"]
        if name in data:
            return data[name]
        raise AttributeError(
            f"{self.__dict__['_entity']} has no attribute '{name}'"
        )

    def __setattr__(self, name: str, value: Any) -> None:
        if name.startswith("_"):
            self.__dict__[name] = value
            return
        self.__dict__["_data"][name] = value

    def __dir__(self) -> list[str]:
        return sorted(set(self.__dict__["_data"]) | set(RELATIONSHIPS))

    def __repr__(self) -> str:
        rows = {k: v for k, v in self.__dict__["_data"].items() if v is not None}
        if not rows:
            return f"<{self.__dict__['_entity']}: no attributes>"
        width = max(len(k) for k in rows)
        return "\n".join(f"{k.ljust(width)}  {v!r}" for k, v in sorted(rows.items()))

    # -- relationships ---------------------------------------------------------

    def _edit(self, field: str) -> dict[str, list[Any]]:
        edits: dict[str, dict[str, list[Any]]] = self.__dict__["_edits"]
        return edits.setdefault(field, {"set": [], "add": [], "remove": []})

    def pending_edits(self) -> dict[str, dict[str, list[Any]]]:
        """Recorded relationship changes, for the owning entity's save."""
        edits: dict[str, dict[str, list[Any]]] = self.__dict__["_edits"]
        return {f: e for f, e in edits.items() if any(e.values())}

    def clear_edits(self) -> None:
        self.__dict__["_edits"] = {}

    def get_relationship(self, field: str) -> list[Any]:
        if field not in RELATIONSHIPS:
            raise LLPybisError(f"Unknown relationship '{field}'")
        return _as_list(self.__dict__["_data"].get(field))

    def set_relationship(self, field: str, items: Any) -> None:
        edit = self._edit(field)
        edit["set"] = _as_list(items)
        edit["add"].clear()
        edit["remove"].clear()

    def add_relationship(self, field: str, items: Any) -> None:
        self._edit(field)["add"].extend(_as_list(items))

    def del_relationship(self, field: str, items: Any) -> None:
        self._edit(field)["remove"].extend(_as_list(items))


def _bind(field: str) -> tuple[Callable[..., Any], ...]:
    """Build the get/set/add/del quadruple for one relationship."""

    def getter(self: AttrHolder, **kwargs: Any) -> list[Any]:
        return self.get_relationship(field)

    def setter(self: AttrHolder, items: Any) -> None:
        self.set_relationship(field, items)

    def adder(self: AttrHolder, items: Any) -> None:
        self.add_relationship(field, items)

    def deleter(self: AttrHolder, items: Any) -> None:
        self.del_relationship(field, items)

    return getter, setter, adder, deleter


def _install_relationship_methods() -> None:
    """Attach get_/set_/add_/del_ methods for every relationship, as pybis exposes them."""
    singular = {"parents": "parent", "children": "child", "components": "component",
                "containers": "container", "tags": "tag", "users": "user",
                "attachments": "attachment"}
    for field in RELATIONSHIPS:
        plural = "containers" if field == "container" else field
        getter, setter, adder, deleter = _bind(field)
        one = singular.get(plural, plural.rstrip("s"))
        getter.__name__ = f"get_{plural}"
        setter.__name__ = f"set_{plural}"
        adder.__name__ = f"add_{plural}"
        deleter.__name__ = f"del_{plural}"
        setattr(AttrHolder, f"get_{plural}", getter)
        setattr(AttrHolder, f"set_{plural}", setter)
        setattr(AttrHolder, f"add_{plural}", adder)
        setattr(AttrHolder, f"del_{plural}", deleter)
        # pybis also exposes the singular add/del for some kinds (add_parent, del_child).
        setattr(AttrHolder, f"add_{one}", adder)
        setattr(AttrHolder, f"del_{one}", deleter)


_install_relationship_methods()

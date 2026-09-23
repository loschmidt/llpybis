"""pybis-compatible property access, with case handled correctly.

pybis lowercases every property code and keys its registry that way. ``__setattr__`` lowercases
before looking up, so writes work in any case, but reads do not: ``p["DISPLAY_NAME"]`` misses the
registry and falls through to ``__dict__``, returning ``None`` with no error. Callers end up
writing ``p["display_name"]`` to work around it.

Here lookup is case-insensitive in both directions and the wire always carries the canonical
uppercase code, so both spellings work and neither is silently wrong.
"""

from __future__ import annotations

from typing import Any, Iterator

from ..errors import LLPybisError


class PropertyTypeInfo:
    """What the holder needs to know about one assigned property type."""

    __slots__ = ("code", "label", "data_type", "mandatory", "multi_value", "terms")

    def __init__(
        self,
        code: str,
        label: str | None = None,
        data_type: str | None = None,
        mandatory: bool = False,
        multi_value: bool = False,
        terms: list[str] | None = None,
    ) -> None:
        self.code = code
        self.label = label
        self.data_type = data_type
        self.mandatory = mandatory
        self.multi_value = multi_value
        self.terms = terms

    def __repr__(self) -> str:
        return f"PropertyTypeInfo({self.code!r}, {self.data_type!r})"


class PropertyHolder:
    """``sample.p`` / ``sample.props``.

    Values are kept under the canonical (uppercase) code; every lookup folds case, so
    ``p["DISPLAY_NAME"]``, ``p["display_name"]`` and ``p.display_name`` are the same property.
    """

    def __init__(
        self, openbis_obj: Any = None, property_types: dict[str, PropertyTypeInfo] | None = None
    ) -> None:
        # Bypass __setattr__, which is reserved for property assignment.
        self.__dict__["_openbis"] = openbis_obj
        self.__dict__["_types"] = {}
        self.__dict__["_values"] = {}
        # Codes written since the last save. An update sends only these: pybis re-submits every
        # property via _all_props(), which duplicates multi-valued ones.
        self.__dict__["_dirty"] = set()
        for code, info in (property_types or {}).items():
            self.__dict__["_types"][code.upper()] = info

    # -- internals -------------------------------------------------------------

    def _is_known(self, name: str) -> bool:
        return name.upper() in self.__dict__["_types"]

    def _type_of(self, name: str) -> PropertyTypeInfo | None:
        info: PropertyTypeInfo | None = self.__dict__["_types"].get(name.upper())
        return info

    def _set_raw(self, code: str, value: Any) -> None:
        """Load a value from the server without validation, leaving it clean."""
        self.__dict__["_values"][code.upper()] = value
        self.__dict__["_dirty"].discard(code.upper())

    def changed(self) -> dict[str, Any]:
        """Properties written since the last save."""
        values = self.__dict__["_values"]
        return {code: values.get(code) for code in sorted(self.__dict__["_dirty"])}

    def mark_clean(self) -> None:
        """Forget which properties changed, so the next save sends none of them.

        Called after a successful save; you rarely need it directly.
        """
        self.__dict__["_dirty"] = set()

    def mandatory_missing(self) -> list[str]:
        """Mandatory property codes with no value, checked before a create."""
        values = self.__dict__["_values"]
        return [
            code
            for code, info in sorted(self.__dict__["_types"].items())
            if info.mandatory and values.get(code) in (None, "")
        ]

    # -- mapping-ish surface ---------------------------------------------------

    def all(self) -> dict[str, Any]:
        """Every assigned property, by canonical code."""
        known = list(self.__dict__["_types"])
        values = self.__dict__["_values"]
        out = {code: values.get(code) for code in known}
        # Values the server sent for codes the type does not declare are still real data.
        for code, value in values.items():
            out.setdefault(code, value)
        return out

    def all_nonempty(self) -> dict[str, Any]:
        """Every property that has a value, skipping the unset ones."""
        return {k: v for k, v in self.all().items() if v is not None}

    def get(self, *args: Any) -> Any:
        """One property value, or every property as a dict when called with no argument.

        ``get(code, default)`` returns ``default`` when the property is unset.
        """
        if not args:
            return self.all()
        if len(args) == 1 and not isinstance(args[0], list):
            return self[args[0]]
        names = args[0] if isinstance(args[0], list) else list(args)
        return {name: self.__dict__["_values"].get(str(name).upper()) for name in names}

    def set(self, *args: Any) -> None:
        """Set several properties from a dict."""
        if len(args) == 2:
            self[args[0]] = args[1]
        elif len(args) == 1 and isinstance(args[0], dict):
            for key, value in args[0].items():
                self[key] = value

    def __call__(self, *args: Any) -> Any:
        if not args:
            return self.all()
        if len(args) == 1:
            return self[args[0]]
        if len(args) == 2:
            self[args[0]] = args[1]
            return None
        raise ValueError("called properties with more than 2 arguments")

    def __getitem__(self, key: str) -> Any:
        return self.__dict__["_values"].get(str(key).upper())

    def __setitem__(self, key: str, value: Any) -> None:
        code = str(key).upper()
        info = self.__dict__["_types"].get(code)
        if info is None and self.__dict__["_types"]:
            allowed = ", ".join(sorted(self.__dict__["_types"]))
            raise KeyError(f"No such property: «{key}». Allowed properties are: {allowed}")
        self.__dict__["_values"][code] = _coerce(info, value)
        self.__dict__["_dirty"].add(code)

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        if name == "_ipython_canary_method_should_not_exist_":
            raise AttributeError(name)
        # A trailing underscore asks for the property's *type*, as in pybis.
        if name.endswith("_"):
            info = self._type_of(name.rstrip("_"))
            if info is None:
                return None
            if info.data_type == "CONTROLLEDVOCABULARY":
                return info.terms
            syntax: dict[str, Any] = {info.label or info.code: info.data_type}
            if info.data_type == "TIMESTAMP":
                syntax["syntax"] = "YYYY-MM-DD HH:MIN:SS"
            return syntax
        return self.__dict__["_values"].get(name.upper())

    def __setattr__(self, name: str, value: Any) -> None:
        if name.startswith("_"):
            self.__dict__[name] = value
            return
        self[name] = value

    def __contains__(self, key: object) -> bool:
        return str(key).upper() in self.__dict__["_values"]

    def __iter__(self) -> Iterator[str]:
        return iter(self.all())

    def __dir__(self) -> list[str]:
        return sorted(self.__dict__["_types"])

    def __repr__(self) -> str:
        rows = self.all_nonempty()
        if not rows:
            return "<no properties set>"
        width = max(len(k) for k in rows)
        return "\n".join(f"{k.ljust(width)}  {v!r}" for k, v in sorted(rows.items()))


def _coerce(info: PropertyTypeInfo | None, value: Any) -> Any:
    """Validate and normalize a value the way pybis does, minus the quirks."""
    if value == "":
        value = None
    if value is None or info is None:
        return value

    data_type = info.data_type
    if data_type == "CONTROLLEDVOCABULARY" and info.terms:
        values = value if isinstance(value, list) else [value]
        normalized = [str(v).upper() for v in values]
        unknown = [v for v in normalized if v not in info.terms]
        if unknown:
            raise LLPybisError(
                f"Value for «{info.code}» must be one of: {', '.join(info.terms)}; got {unknown}"
            )
        return normalized if info.multi_value else normalized[0]

    if isinstance(value, list) and not info.multi_value and not (data_type or "").startswith(
        "ARRAY_"
    ):
        raise LLPybisError(f"Property type {info.code} is not a multi-value property!")
    if info.multi_value and not isinstance(value, list):
        return [value]
    return value

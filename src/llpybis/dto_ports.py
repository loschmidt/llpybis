"""Hand ports of DTO method bodies the generator cannot port by shape.

Each ``<Dto>Ports`` class is mixed into the generated class ``<Dto>`` by the generator, which
also stops emitting ``NotImplementedError`` stubs for the methods defined here. Every method is
ported from the Java body of the same name in ``api-openbis-java``
(``ch.ethz.sis.openbis.generic.asapi.v3.dto``); Java arrays and lists are Python lists and
``ZonedDateTime`` is a timezone-aware ``datetime``.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import datetime
from typing import TYPE_CHECKING, Any, TypeVar

from .errors import LLPybisError

if TYPE_CHECKING:
    from ._generated.dto import SamplePermId, SortOrder

_T = TypeVar("_T")

_TIMESTAMP_FORMAT = "%Y-%m-%d %H:%M:%S %z"
# Java's pattern letter X also accepts an hour-only offset (+02), which %z does not.
_HOUR_ONLY_OFFSET = re.compile(r"([+-]\d\d)$")


def _parse_timestamp(value: Any) -> datetime:
    """``ZonedDateTime.parse(value, ofPattern("yyyy-MM-dd HH:mm:ss X"))``."""
    text = _HOUR_ONLY_OFFSET.sub(r"\g<1>00", str(value))
    return datetime.strptime(text, _TIMESTAMP_FORMAT)


def _format_timestamp(value: datetime) -> str:
    """``value.format(ofPattern("yyyy-MM-dd HH:mm:ss Z"))``."""
    if value.tzinfo is None:
        raise LLPybisError("A timestamp property needs a timezone-aware datetime")
    return value.strftime(_TIMESTAMP_FORMAT)


def _is_blank(value: Any) -> bool:
    return value is None or not str(value).strip()


def _parse_boolean(value: Any) -> bool:
    """``Boolean.parseBoolean``: true only for "true", ignoring case."""
    return str(value).lower() == "true"


def _list_of_values(value: Any, fun: Callable[[Any], _T]) -> list[_T] | None:
    """``AbstractEntityPropertyHolder.getListOfValues``: a multi-value property may hold one value."""
    if value is None:
        return None
    if isinstance(value, list):
        return [fun(v) for v in value]
    return [fun(value)]


def _sample_perm_id(value: Any) -> SamplePermId:
    """``new SamplePermId(value)``, which rejects null."""
    from ._generated.dto import SamplePermId

    if value is None:
        raise LLPybisError("PermId cannot be null")
    return SamplePermId(permId=value)


class AbstractEntityPropertyHolderPorts:
    """``as.dto.common.entity.AbstractEntityPropertyHolder``: the typed property accessors."""

    if TYPE_CHECKING:

        def getProperties(self) -> Any: ...

        def setProperty(self, propertyName: Any, propertyValue: Any) -> None: ...

    def getProperty(self, propertyName: str) -> Any:
        properties = self.getProperties()
        return properties.get(propertyName) if properties is not None else None

    def _array(self, propertyName: str) -> list[Any] | None:
        properties = self.getProperties()
        values = properties.get(propertyName) if properties is not None else None
        return None if values is None else list(values)

    def getIntegerProperty(self, propertyName: str) -> int | None:
        value = self.getProperty(propertyName)
        return None if _is_blank(value) else int(value)

    def setIntegerProperty(self, propertyName: str, propertyValue: int | None) -> None:
        self.setProperty(propertyName, None if propertyValue is None else str(propertyValue))

    def getRealProperty(self, propertyName: str) -> float | None:
        value = self.getProperty(propertyName)
        return None if _is_blank(value) else float(value)

    def setRealProperty(self, propertyName: str, propertyValue: float | None) -> None:
        self.setProperty(propertyName, None if propertyValue is None else str(propertyValue))

    def getBooleanProperty(self, propertyName: str) -> bool | None:
        value = self.getProperty(propertyName)
        return None if _is_blank(value) else _parse_boolean(value)

    def setBooleanProperty(self, propertyName: str, propertyValue: bool | None) -> None:
        self.setProperty(
            propertyName, None if propertyValue is None else str(propertyValue).lower()
        )

    def getTimestampProperty(self, propertyName: str) -> datetime | None:
        value = self.getProperty(propertyName)
        return None if value is None else _parse_timestamp(value)

    def setTimestampProperty(self, propertyName: str, propertyValue: datetime | None) -> None:
        self.setProperty(
            propertyName, None if propertyValue is None else _format_timestamp(propertyValue)
        )

    def getSampleProperty(self, propertyName: str) -> SamplePermId:
        return _sample_perm_id(self.getProperty(propertyName))

    def setSampleProperty(self, propertyName: str, propertyValue: SamplePermId | None) -> None:
        self.setProperty(propertyName, None if propertyValue is None else propertyValue.getPermId())

    def getIntegerArrayProperty(self, propertyName: str) -> list[int | None] | None:
        values = self._array(propertyName)
        return None if values is None else [None if x is None else int(str(x)) for x in values]

    def getRealArrayProperty(self, propertyName: str) -> list[float | None] | None:
        values = self._array(propertyName)
        return None if values is None else [None if x is None else float(str(x)) for x in values]

    def getStringArrayProperty(self, propertyName: str) -> list[str | None] | None:
        values = self._array(propertyName)
        return None if values is None else [None if x is None else str(x) for x in values]

    def getTimestampArrayProperty(self, propertyName: str) -> list[datetime | None] | None:
        values = self._array(propertyName)
        return (
            None
            if values is None
            else [None if x is None else _parse_timestamp(x) for x in values]
        )

    def setTimestampArrayProperty(
        self, propertyName: str, propertyValue: list[datetime | None] | None
    ) -> None:
        self.setProperty(
            propertyName,
            None
            if propertyValue is None
            else [None if x is None else _format_timestamp(x) for x in propertyValue],
        )

    def getMultiValueIntegerProperty(self, propertyName: str) -> list[int] | None:
        return _list_of_values(self.getProperty(propertyName), lambda x: int(x))

    def setMultiValueIntegerProperty(
        self, propertyName: str, propertyValues: list[int] | None
    ) -> None:
        self.setProperty(propertyName, None if propertyValues is None else list(propertyValues))

    def getMultiValueStringProperty(self, propertyName: str) -> list[str] | None:
        return _list_of_values(self.getProperty(propertyName), lambda x: x)

    def setMultiValueStringProperty(
        self, propertyName: str, propertyValues: list[str] | None
    ) -> None:
        self.setProperty(propertyName, None if propertyValues is None else list(propertyValues))

    def getMultiValueControlledVocabularyProperty(self, propertyName: str) -> list[str] | None:
        properties = self.getProperties()
        if properties is None or properties.get(propertyName) is None:
            return None
        return _list_of_values(properties[propertyName], lambda x: x)

    def setMultiValueControlledVocabularyProperty(
        self, propertyName: str, propertyValues: list[str] | None
    ) -> None:
        self.setProperty(propertyName, None if propertyValues is None else list(propertyValues))

    def getMultiValueSampleProperty(self, propertyName: str) -> list[SamplePermId] | None:
        properties = self.getProperties()
        if properties is None or properties.get(propertyName) is None:
            return None
        return _list_of_values(properties[propertyName], _sample_perm_id)

    def setMultiValueSampleProperty(
        self, propertyName: str, propertyValue: list[SamplePermId] | None
    ) -> None:
        self.setProperty(
            propertyName,
            None if propertyValue is None else [x.getPermId() for x in propertyValue],
        )

    def getMultiValueRealProperty(self, propertyName: str) -> list[float] | None:
        return _list_of_values(self.getProperty(propertyName), lambda x: float(x))

    def setMultiValueRealProperty(
        self, propertyName: str, propertyValue: list[float] | None
    ) -> None:
        self.setProperty(propertyName, None if propertyValue is None else list(propertyValue))

    def getMultiValueTimestampProperty(self, propertyName: str) -> list[datetime] | None:
        return _list_of_values(self.getProperty(propertyName), _parse_timestamp)

    def setMultiValueTimestampProperty(
        self, propertyName: str, propertyValue: list[datetime] | None
    ) -> None:
        self.setProperty(
            propertyName,
            None if propertyValue is None else [_format_timestamp(x) for x in propertyValue],
        )

    def getMultiValueBooleanProperty(self, propertyName: str) -> list[bool] | None:
        return _list_of_values(self.getProperty(propertyName), _parse_boolean)

    def setMultiValueBooleanProperty(
        self, propertyName: str, propertyValue: list[bool] | None
    ) -> None:
        self.setProperty(propertyName, None if propertyValue is None else list(propertyValue))

    def getMultiValueHyperlinkProperty(self, propertyName: str) -> list[str] | None:
        return _list_of_values(self.getProperty(propertyName), lambda x: x)

    def setMultiValueHyperlinkProperty(
        self, propertyName: str, propertyValue: list[str] | None
    ) -> None:
        self.setProperty(propertyName, None if propertyValue is None else list(propertyValue))

    def getMultiValueXmlProperty(self, propertyName: str) -> list[str] | None:
        return _list_of_values(self.getProperty(propertyName), lambda x: x)

    def setMultiValueXmlProperty(
        self, propertyName: str, propertyValue: list[str] | None
    ) -> None:
        self.setProperty(propertyName, None if propertyValue is None else list(propertyValue))

    def getMultiValueIntegerArrayProperty(self, propertyName: str) -> list[list[int]] | None:
        return _list_of_values(
            self.getProperty(propertyName), lambda x: [int(str(v)) for v in x]
        )

    def setMultiValueIntegerArrayProperty(
        self, propertyName: str, propertyValue: list[list[int]] | None
    ) -> None:
        self.setProperty(
            propertyName, None if propertyValue is None else [list(x) for x in propertyValue]
        )

    def getMultiValueRealArrayProperty(self, propertyName: str) -> list[list[float]] | None:
        return _list_of_values(
            self.getProperty(propertyName), lambda x: [float(str(v)) for v in x]
        )

    def setMultiValueRealArrayProperty(
        self, propertyName: str, propertyValue: list[list[float]] | None
    ) -> None:
        self.setProperty(
            propertyName, None if propertyValue is None else [list(x) for x in propertyValue]
        )

    def getMultiValueStringArrayProperty(self, propertyName: str) -> list[list[str]] | None:
        return _list_of_values(self.getProperty(propertyName), lambda x: [str(v) for v in x])

    def setMultiValueStringArrayProperty(
        self, propertyName: str, propertyValue: list[list[str]] | None
    ) -> None:
        self.setProperty(
            propertyName, None if propertyValue is None else [list(x) for x in propertyValue]
        )

    def getMultiValueTimestampArrayProperty(
        self, propertyName: str
    ) -> list[list[datetime]] | None:
        return _list_of_values(
            self.getProperty(propertyName), lambda x: [_parse_timestamp(v) for v in x]
        )

    def setMultiValueTimestampArrayProperty(
        self, propertyName: str, propertyValue: list[list[datetime]] | None
    ) -> None:
        self.setProperty(
            propertyName,
            None
            if propertyValue is None
            else [[_format_timestamp(v) for v in x] for x in propertyValue],
        )

    def getMultiValueJsonProperty(self, propertyName: str) -> list[str] | None:
        return _list_of_values(self.getProperty(propertyName), lambda x: x)

    def setMultiValueJsonProperty(
        self, propertyName: str, propertyValue: list[str] | None
    ) -> None:
        self.setProperty(propertyName, None if propertyValue is None else list(propertyValue))


class SortOptionsPorts:
    """``as.dto.common.fetchoptions.SortOptions``: finding and adding a sorting by field."""

    if TYPE_CHECKING:
        from ._generated.dto import Sorting

        sortings: list[Sorting] | None

    def getSorting(self, field: str) -> SortOrder | None:
        for sorting in self.sortings or []:
            if field == sorting.getField():
                return sorting.getOrder()
        return None

    def getOrCreateSortingWithParameters(
        self, field: str, parameters: dict[str, str] | None
    ) -> SortOrder:
        from ._generated.dto import SortOrder, Sorting

        order = self.getSorting(field)
        if order is None:
            order = SortOrder()
            # Java initialises sortings to an empty list.
            if self.sortings is None:
                self.sortings = []
            self.sortings.append(Sorting(field=field, order=order, parameters=parameters))
        return order


class EntityWithPropertiesSortOptionsPorts:
    """``as.dto.common.fetchoptions.EntityWithPropertiesSortOptions``: the score sortings."""

    if TYPE_CHECKING:

        def getOrCreateSortingWithParameters(
            self, field: str, parameters: dict[str, str] | None
        ) -> SortOrder: ...

    def fetchedFieldsScore(self) -> SortOrder:
        parameters = {
            "FULL_MATCH_CODE_BOOST": "1000000",
            "PARTIAL_MATCH_CODE_BOOST": "100000",
            "FULL_MATCH_PROPERTY_BOOST": "10000",
            "FULL_MATCH_TYPE_BOOST": "1000",
            "PARTIAL_MATCH_PROPERTY_BOOST": "100",
        }
        return self.getOrCreateSortingWithParameters("FETCHED_FIELDS_SCORE", parameters)

    def stringMatchPropertyScore(self, propertyName: str, propertyValue: str) -> SortOrder:
        return self.getOrCreateSortingWithParameters(
            "PROP_SCORE" + propertyName, {"MATCH_VALUE": propertyValue}
        )

    def stringPrefixMatchPropertyScore(self, propertyName: str, propertyValue: str) -> SortOrder:
        return self.getOrCreateSortingWithParameters(
            "PROP_SCORE" + propertyName, {"PREFIX_MATCH_VALUE": propertyValue}
        )

    def stringMatchAnyPropertyScore(self, propertyValue: str) -> SortOrder:
        return self.getOrCreateSortingWithParameters(
            "ANY_PR_SCORE", {"MATCH_VALUE": propertyValue}
        )

    def stringPrefixMatchAnyPropertyScore(self, propertyValue: str) -> SortOrder:
        return self.getOrCreateSortingWithParameters(
            "ANY_PR_SCORE", {"PREFIX_MATCH_VALUE": propertyValue}
        )

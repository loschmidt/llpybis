"""Translating pybis's keyword-argument search into V3 criteria DTOs.

``get_samples(type="X", space="Y", where={"NAME": ">= 5"})`` becomes a tree of search criteria.
The value grammar is pybis's and is preserved: a leading comparison operator (``>``, ``>=``, ``<``,
``<=``, ``=``) selects the comparison, ``*`` turns on wildcards, a date-looking value in a
date-named property compares as a date, and a ``parent_``/``child_``/``container_`` prefix moves
the criterion onto that relation.
"""

from __future__ import annotations

import re
from typing import Any, Sequence

from .._generated import dto
from ..dto_base import text_of

_OPERATOR = re.compile(r"^(?P<op>>=|>|<=|<|==|=)\s*(?P<value>.*)$", re.S)
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")

#: prefix -> the sub-criteria factory it selects, per entity
_RELATION_CRITERIA: dict[str, dict[str, str]] = {
    "sample": {
        "parent": "SampleParentsSearchCriteria",
        "parents": "SampleParentsSearchCriteria",
        "child": "SampleChildrenSearchCriteria",
        "children": "SampleChildrenSearchCriteria",
        "container": "SampleContainerSearchCriteria",
    },
    "dataset": {
        "parent": "DataSetParentsSearchCriteria",
        "parents": "DataSetParentsSearchCriteria",
        "child": "DataSetChildrenSearchCriteria",
        "children": "DataSetChildrenSearchCriteria",
        "container": "DataSetContainerSearchCriteria",
    },
}


def _is_number(value: Any) -> bool:
    try:
        float(str(value))
    except (TypeError, ValueError):
        return False
    return True


def split_operator(value: Any) -> tuple[str, Any]:
    """``">= 5"`` -> ``(">=", "5")``; a plain value -> ``("=", value)``."""
    if isinstance(value, str):
        match = _OPERATOR.match(value.strip())
        if match:
            return match.group("op"), match.group("value").strip()
    return "=", value


def apply_property_criterion(
    criteria: Any, name: str, value: Any, entity: str = "sample"
) -> None:
    """Add one property (or date-attribute) criterion, honouring the value grammar."""
    relations = _RELATION_CRITERIA.get(entity, {})
    prefix, _, rest = name.partition("_")
    if prefix.lower() in relations and rest:
        factory = getattr(dto, relations[prefix.lower()])
        apply_property_criterion(criteria._with_criterion(factory), rest, value, entity)
        return

    operator, raw = split_operator(value)
    lowered = name.lower()
    is_date = "date" in lowered and bool(_DATE.search(str(raw)))

    # The with*Property builders take the property code and set fieldType for us.
    if is_date and lowered.endswith("registrationdate"):
        target = criteria.withRegistrationDate()
    elif is_date and lowered.endswith("modificationdate"):
        target = criteria.withModificationDate()
    elif is_date:
        target = criteria.withDateProperty(name.upper())
    elif _is_number(raw) and operator != "=":
        target = criteria.withNumberProperty(name.upper())
    else:
        target = criteria.withProperty(name.upper())

    if "*" in str(raw) and hasattr(target, "setUseWildcards"):
        target.setUseWildcards(True)

    _apply_comparison(target, operator, raw, is_date=is_date, is_number=_is_number(raw))


def _apply_comparison(
    target: Any, operator: str, value: Any, *, is_date: bool, is_number: bool
) -> None:
    text = str(value)
    if operator in ("=", "=="):
        target.thatEquals(text)
        return
    if is_date:
        # openBIS has no strict date comparison; pybis maps < and <= alike, as does the server.
        method = {
            ">": "thatIsLaterThanOrEqualTo",
            ">=": "thatIsLaterThanOrEqualTo",
            "<": "thatIsEarlierThanOrEqualTo",
            "<=": "thatIsEarlierThanOrEqualTo",
        }[operator]
    else:
        method = {
            ">": "thatIsGreaterThan",
            ">=": "thatIsGreaterThanOrEqualTo",
            "<": "thatIsLessThan",
            "<=": "thatIsLessThanOrEqualTo",
        }[operator]
    getattr(target, method)(float(text) if is_number and not is_date else text)


def build_sample_criteria(
    *,
    code: Any = None,
    permId: Any = None,
    type: Any = None,
    space: Any = None,
    project: Any = None,
    experiment: Any = None,
    tags: Any = None,
    withParents: Any = None,
    withChildren: Any = None,
    properties: dict[str, Any] | None = None,
) -> Any:
    """pybis ``get_samples`` keywords -> a ``SampleSearchCriteria``. Everything ANDs."""
    criteria = dto.SampleSearchCriteria()

    if code is not None:
        # A contained sample's identifier is /SPACE/PROJECT/CONTAINER:CODE, and openBIS's code
        # search does not match those at all, so fall back to matching the identifier's tail.
        text = str(code)
        if text.startswith("/"):
            criteria.withIdentifier().thatEquals(text)
        else:
            sub = criteria.withSubcriteria()
            sub.withOrOperator()
            sub.withCode().thatEquals(text)
            sub.withIdentifier().thatEndsWith(":" + text)
    if permId is not None:
        criteria.withPermId().thatEquals(str(permId))
    if type is not None:
        criteria.withType().withCode().thatEquals(text_of(type))
    if space is not None:
        criteria.withSpace().withCode().thatEquals(text_of(space))
    if project is not None:
        _apply_project(criteria.withProject(), project)
    if experiment is not None:
        _apply_identifier_or_code(criteria.withExperiment(), experiment)
    for tag in _as_list(tags):
        criteria.withTag().withCode().thatEquals(text_of(tag))
    if withParents is not None:
        _apply_identifier_or_code(criteria.withParents(), withParents)
    if withChildren is not None:
        _apply_identifier_or_code(criteria.withChildren(), withChildren)

    for name, value in (properties or {}).items():
        apply_property_criterion(criteria, name, value, entity="sample")
    return criteria


def build_experiment_criteria(
    *,
    code: Any = None,
    permId: Any = None,
    type: Any = None,
    space: Any = None,
    project: Any = None,
    tags: Any = None,
    properties: dict[str, Any] | None = None,
) -> Any:
    criteria = dto.ExperimentSearchCriteria()
    if code is not None:
        criteria.withCode().thatEquals(str(code))
    if permId is not None:
        criteria.withPermId().thatEquals(str(permId))
    if type is not None:
        criteria.withType().withCode().thatEquals(text_of(type))
    if space is not None:
        criteria.withProject().withSpace().withCode().thatEquals(text_of(space))
    if project is not None:
        _apply_project(criteria.withProject(), project)
    for tag in _as_list(tags):
        criteria.withTag().withCode().thatEquals(text_of(tag))
    for name, value in (properties or {}).items():
        apply_property_criterion(criteria, name, value, entity="sample")
    return criteria


def build_dataset_criteria(
    *,
    code: Any = None,
    permId: Any = None,
    type: Any = None,
    space: Any = None,
    project: Any = None,
    experiment: Any = None,
    sample: Any = None,
    tags: Any = None,
    status: Any = None,
    withParents: Any = None,
    withChildren: Any = None,
    properties: dict[str, Any] | None = None,
) -> Any:
    criteria = dto.DataSetSearchCriteria()
    if code is not None:
        criteria.withCode().thatEquals(str(code))
    if permId is not None:
        criteria.withPermId().thatEquals(str(permId))
    if type is not None:
        criteria.withType().withCode().thatEquals(text_of(type))
    if sample is not None:
        _apply_identifier_or_code(criteria.withSample(), sample)
    if experiment is not None:
        _apply_identifier_or_code(criteria.withExperiment(), experiment)
    if space is not None:
        criteria.withExperiment().withProject().withSpace().withCode().thatEquals(
            text_of(space)
        )
    if project is not None:
        _apply_project(criteria.withExperiment().withProject(), project)
    for tag in _as_list(tags):
        criteria.withTag().withCode().thatEquals(text_of(tag))
    if status is not None:
        # Status is an enum field, so it is set directly rather than compared as a string.
        criteria.withPhysicalData().withStatus().setFieldValue(str(status))
    if withParents is not None:
        _apply_identifier_or_code(criteria.withParents(), withParents)
    if withChildren is not None:
        _apply_identifier_or_code(criteria.withChildren(), withChildren)
    for name, value in (properties or {}).items():
        apply_property_criterion(criteria, name, value, entity="dataset")
    return criteria


def build_project_criteria(
    *, code: Any = None, permId: Any = None, space: Any = None
) -> Any:
    criteria = dto.ProjectSearchCriteria()
    if code is not None:
        criteria.withCode().thatEquals(str(code))
    if permId is not None:
        criteria.withPermId().thatEquals(str(permId))
    if space is not None:
        criteria.withSpace().withCode().thatEquals(text_of(space))
    return criteria


def _apply_project(criterion: Any, project: Any) -> None:
    text = text_of(project)
    if isinstance(text, str) and text.startswith("/"):
        # /SPACE/PROJECT - the project criterion matches on code, so split the space off.
        parts = [p for p in text.split("/") if p]
        if len(parts) == 2:
            criterion.withSpace().withCode().thatEquals(parts[0])
            criterion.withCode().thatEquals(parts[1])
            return
    criterion.withCode().thatEquals(text)


#: an openBIS permId: registration timestamp, dash, sequence number
_PERM_ID = re.compile(r"^\d{17}-\d+$")


def _apply_identifier_or_code(criterion: Any, value: Any) -> None:
    """Match an entity, id, identifier, permId or code — whichever ``value`` is."""
    text = text_of(value)
    if isinstance(text, str) and text.startswith("/") and hasattr(criterion, "withIdentifier"):
        criterion.withIdentifier().thatEquals(text)
    elif isinstance(text, str) and _PERM_ID.match(text) and hasattr(criterion, "withPermId"):
        criterion.withPermId().thatEquals(text)
    else:
        criterion.withCode().thatEquals(text)


def _as_list(value: Any) -> Sequence[Any]:
    if value is None:
        return ()
    if isinstance(value, (list, tuple, set)):
        return list(value)
    return (value,)

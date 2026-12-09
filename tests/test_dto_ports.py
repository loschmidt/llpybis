"""Hand-ported DTO method bodies: typed property accessors, sort options and related fixes."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from llpybis._generated import dto
from llpybis.errors import LLPybisError, NotFetchedException
from llpybis.serialization import serialize


def _holder(**properties):
    holder = dto.SampleCreation()
    holder.properties = dict(properties)
    return holder


def _stored(holder, name):
    return holder.properties[name]


# --- scalar properties -------------------------------------------------------------------


def test_set_property_creates_dict_and_get_returns_value():
    holder = dto.SampleCreation()
    assert holder.getProperties() is None
    holder.setProperty("A", "x")
    assert holder.getProperty("A") == "x"
    assert holder.getProperty("MISSING") is None


def test_get_property_without_properties_is_none():
    assert dto.SampleCreation().getProperty("A") is None


@pytest.mark.parametrize(
    "setter, getter, value, stored",
    [
        ("setIntegerProperty", "getIntegerProperty", 5, "5"),
        ("setRealProperty", "getRealProperty", 1.5, "1.5"),
        ("setBooleanProperty", "getBooleanProperty", True, "true"),
        ("setBooleanProperty", "getBooleanProperty", False, "false"),
    ],
)
def test_scalars_are_stored_as_strings(setter, getter, value, stored):
    holder = dto.SampleCreation()
    getattr(holder, setter)("N", value)
    assert _stored(holder, "N") == stored
    assert getattr(holder, getter)("N") == value


@pytest.mark.parametrize(
    "setter", ["setIntegerProperty", "setRealProperty", "setBooleanProperty"]
)
def test_setting_none_stores_none(setter):
    holder = dto.SampleCreation()
    getattr(holder, setter)("N", None)
    assert "N" in holder.properties
    assert holder.properties["N"] is None


@pytest.mark.parametrize(
    "getter", ["getIntegerProperty", "getRealProperty", "getBooleanProperty"]
)
@pytest.mark.parametrize("raw", ["", "   ", None])
def test_blank_or_missing_scalar_is_none(getter, raw):
    holder = _holder(N=raw)
    assert getattr(holder, getter)("N") is None
    assert getattr(dto.SampleCreation(), getter)("N") is None


@pytest.mark.parametrize(
    "raw, expected",
    [("true", True), ("TRUE", True), ("True", True), ("yes", False), ("false", False)],
)
def test_boolean_is_true_only_for_case_insensitive_true(raw, expected):
    assert _holder(B=raw).getBooleanProperty("B") is expected


@pytest.mark.parametrize(
    "kind", ["ControlledVocabulary", "Hyperlink", "Xml", "Json", "RichText", "String"]
)
def test_text_properties_are_stored_unchanged(kind):
    holder = dto.SampleCreation()
    getattr(holder, f"set{kind}Property")("T", "<v>")
    assert _stored(holder, "T") == "<v>"
    assert getattr(holder, f"get{kind}Property")("T") == "<v>"


# --- timestamps --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw, offset",
    [
        ("2024-05-01 12:30:00 +0200", timedelta(hours=2)),
        ("2024-05-01 12:30:00 +02:00", timedelta(hours=2)),
        ("2024-05-01 12:30:00 +02", timedelta(hours=2)),
        ("2024-05-01 12:30:00 -0130", -timedelta(hours=1, minutes=30)),
        ("2024-05-01 12:30:00 Z", timedelta(0)),
    ],
)
def test_timestamp_parses_offset_variants(raw, offset):
    parsed = _holder(T=raw).getTimestampProperty("T")
    assert parsed.replace(tzinfo=None) == datetime(2024, 5, 1, 12, 30, 0)
    assert parsed.utcoffset() == offset


def test_timestamp_missing_is_none():
    assert dto.SampleCreation().getTimestampProperty("T") is None


def test_set_timestamp_formats_aware_datetime():
    holder = dto.SampleCreation()
    value = datetime(2024, 5, 1, 12, 30, 0, tzinfo=timezone(timedelta(hours=2)))
    holder.setTimestampProperty("T", value)
    assert _stored(holder, "T") == "2024-05-01 12:30:00 +0200"
    assert holder.getTimestampProperty("T") == value


def test_set_timestamp_rejects_naive_datetime():
    with pytest.raises(LLPybisError):
        dto.SampleCreation().setTimestampProperty("T", datetime(2024, 5, 1, 12, 30, 0))


# --- sample references -------------------------------------------------------------------


def test_sample_property_round_trip():
    holder = dto.SampleCreation()
    holder.setSampleProperty("S", dto.SamplePermId(permId="20240101-1"))
    assert _stored(holder, "S") == "20240101-1"
    result = holder.getSampleProperty("S")
    assert isinstance(result, dto.SamplePermId)
    assert result.getPermId() == "20240101-1"


def test_sample_property_missing_raises():
    with pytest.raises(LLPybisError):
        dto.SampleCreation().getSampleProperty("S")


# --- arrays ------------------------------------------------------------------------------


def test_integer_array_set_stores_list_and_get_converts():
    holder = dto.SampleCreation()
    holder.setIntegerArrayProperty("A", [1, 2])
    assert _stored(holder, "A") == [1, 2]
    assert holder.getIntegerArrayProperty("A") == [1, 2]


@pytest.mark.parametrize(
    "getter, raw, expected",
    [
        ("getIntegerArrayProperty", ["1", None, 3], [1, None, 3]),
        ("getRealArrayProperty", ["1.5", None, 2], [1.5, None, 2.0]),
        ("getStringArrayProperty", ["a", None, 3], ["a", None, "3"]),
    ],
)
def test_array_getters_convert_and_keep_none(getter, raw, expected):
    assert getattr(_holder(A=raw), getter)("A") == expected


@pytest.mark.parametrize(
    "getter",
    ["getIntegerArrayProperty", "getRealArrayProperty", "getStringArrayProperty",
     "getTimestampArrayProperty"],
)
def test_missing_array_is_none(getter):
    assert getattr(dto.SampleCreation(), getter)("A") is None


def test_timestamp_array_round_trip_keeps_none():
    tz = timezone(timedelta(hours=2))
    first = datetime(2024, 5, 1, 12, 30, 0, tzinfo=tz)
    holder = dto.SampleCreation()
    holder.setTimestampArrayProperty("A", [first, None])
    assert _stored(holder, "A") == ["2024-05-01 12:30:00 +0200", None]
    assert holder.getTimestampArrayProperty("A") == [first, None]


# --- multi-value -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw, expected", [("a", ["a"]), (["a", "b"], ["a", "b"]), (None, None)]
)
def test_multi_value_string_accepts_scalar_or_list(raw, expected):
    assert _holder(M=raw).getMultiValueStringProperty("M") == expected


def test_multi_value_missing_is_none():
    assert dto.SampleCreation().getMultiValueStringProperty("M") is None
    assert dto.SampleCreation().getMultiValueSampleProperty("M") is None


def test_multi_value_integer():
    assert _holder(M=["1", "2"]).getMultiValueIntegerProperty("M") == [1, 2]
    assert _holder(M="7").getMultiValueIntegerProperty("M") == [7]


def test_multi_value_boolean():
    assert _holder(M=["true", "no"]).getMultiValueBooleanProperty("M") == [True, False]


def test_multi_value_timestamp():
    tz = timezone(timedelta(hours=2))
    parsed = _holder(M=["2024-05-01 12:30:00 +0200"]).getMultiValueTimestampProperty("M")
    assert parsed == [datetime(2024, 5, 1, 12, 30, 0, tzinfo=tz)]


def test_multi_value_sample_get_returns_perm_ids():
    result = _holder(M=["P1", "P2"]).getMultiValueSampleProperty("M")
    assert [type(x) for x in result] == [dto.SamplePermId, dto.SamplePermId]
    assert [x.getPermId() for x in result] == ["P1", "P2"]


def test_multi_value_integer_array():
    holder = _holder(M=[["1", "2"], ["3"]])
    assert holder.getMultiValueIntegerArrayProperty("M") == [[1, 2], [3]]


@pytest.mark.parametrize(
    "setter, value",
    [
        ("setMultiValueIntegerProperty", [1, 2]),
        ("setMultiValueStringProperty", ["a", "b"]),
        ("setMultiValueRealProperty", [1.5]),
        ("setMultiValueBooleanProperty", [True, False]),
        ("setMultiValueIntegerArrayProperty", [[1], [2, 3]]),
    ],
)
def test_multi_value_setters_store_lists_and_none(setter, value):
    holder = dto.SampleCreation()
    getattr(holder, setter)("M", value)
    assert _stored(holder, "M") == value
    getattr(holder, setter)("M", None)
    assert _stored(holder, "M") is None


def test_multi_value_sample_setter_stores_perm_id_strings():
    holder = dto.SampleCreation()
    holder.setMultiValueSampleProperty(
        "M", [dto.SamplePermId(permId="P1"), dto.SamplePermId(permId="P2")]
    )
    assert _stored(holder, "M") == ["P1", "P2"]
    holder.setMultiValueSampleProperty("M", None)
    assert _stored(holder, "M") is None


def test_multi_value_timestamp_array_setter_formats_nested():
    tz = timezone(timedelta(hours=2))
    value = datetime(2024, 5, 1, 12, 30, 0, tzinfo=tz)
    holder = dto.SampleCreation()
    holder.setMultiValueTimestampArrayProperty("M", [[value], [value, value]])
    stamp = "2024-05-01 12:30:00 +0200"
    assert _stored(holder, "M") == [[stamp], [stamp, stamp]]
    holder.setMultiValueTimestampArrayProperty("M", None)
    assert _stored(holder, "M") is None


# --- not fetched -------------------------------------------------------------------------


def test_properties_not_fetched_raise():
    sample = dto.Sample()
    sample.setFetchOptions(dto.SampleFetchOptions())
    sample.properties = {"X": "3"}
    with pytest.raises(NotFetchedException):
        sample.getProperty("X")
    with pytest.raises(NotFetchedException):
        sample.getIntegerProperty("X")


def test_properties_fetched_are_readable():
    fo = dto.SampleFetchOptions()
    fo.withProperties()
    sample = dto.Sample()
    sample.setFetchOptions(fo)
    sample.properties = {"X": "3"}
    assert sample.getProperty("X") == "3"
    assert sample.getIntegerProperty("X") == 3


# --- fetch options accessors -------------------------------------------------------------


@pytest.mark.parametrize(
    "entity, options",
    [
        (dto.Sample, dto.SampleFetchOptions),
        (dto.DataSet, dto.DataSetFetchOptions),
        (dto.Experiment, dto.ExperimentFetchOptions),
    ],
)
def test_entity_fetch_options_accessors(entity, options):
    obj = entity()
    fo = options()
    obj.setFetchOptions(fo)
    assert obj.getFetchOptions() is fo


# --- sorting -----------------------------------------------------------------------------


def test_sort_by_code_desc_serializes_single_sorting():
    fo = dto.SampleFetchOptions()
    fo.sortBy().code().desc()
    assert fo.sortBy() is fo.sortBy()
    sortings = serialize(fo)["sort"]["sortings"]
    assert len(sortings) == 1
    assert sortings[0]["field"] == "CODE"
    assert sortings[0]["order"]["asc"] is False


def test_get_or_create_sorting_does_not_duplicate():
    fo = dto.SampleFetchOptions()
    first = fo.sortBy().code()
    second = fo.sortBy().code()
    assert first is second
    assert len(fo.sortBy().getSortings()) == 1


def test_get_sorting_returns_order_or_none():
    fo = dto.SampleFetchOptions()
    order = fo.sortBy().code()
    assert fo.sortBy().getCode() is order
    assert isinstance(order, dto.SortOrder)
    assert dto.SampleSortOptions().getCode() is None


def test_property_sorting_field_is_prefixed():
    fo = dto.SampleFetchOptions()
    fo.sortBy().property("NAME")
    assert [s.getField() for s in fo.sortBy().getSortings()] == ["PROPERTYNAME"]


def test_sort_order_asc_after_desc():
    order = dto.SortOrder()
    order.desc()
    assert order.getAsc() is False
    order.asc()
    assert order.getAsc() is True


def test_string_match_property_score_sorting():
    options = dto.SampleSortOptions()
    order = options.stringMatchPropertyScore("NAME", "x")
    (sorting,) = options.getSortings()
    assert sorting.getField() == "PROP_SCORENAME"
    assert sorting.getParameters() == {"MATCH_VALUE": "x"}
    assert sorting.getOrder() is order


def test_string_prefix_match_property_score_sorting():
    options = dto.SampleSortOptions()
    options.stringPrefixMatchPropertyScore("NAME", "x")
    (sorting,) = options.getSortings()
    assert sorting.getField() == "PROP_SCORENAME"
    assert sorting.getParameters() == {"PREFIX_MATCH_VALUE": "x"}


@pytest.mark.parametrize(
    "method, parameter",
    [
        ("stringMatchAnyPropertyScore", "MATCH_VALUE"),
        ("stringPrefixMatchAnyPropertyScore", "PREFIX_MATCH_VALUE"),
    ],
)
def test_any_property_score_sorting(method, parameter):
    options = dto.SampleSortOptions()
    getattr(options, method)("x")
    (sorting,) = options.getSortings()
    assert sorting.getField() == "ANY_PR_SCORE"
    assert sorting.getParameters() == {parameter: "x"}


def test_fetched_fields_score_sorting_has_boosts():
    options = dto.SampleSortOptions()
    order = options.fetchedFieldsScore()
    (sorting,) = options.getSortings()
    assert sorting.getField() == "FETCHED_FIELDS_SCORE"
    assert sorting.getParameters() == {
        "FULL_MATCH_CODE_BOOST": "1000000",
        "PARTIAL_MATCH_CODE_BOOST": "100000",
        "FULL_MATCH_PROPERTY_BOOST": "10000",
        "FULL_MATCH_TYPE_BOOST": "1000",
        "PARTIAL_MATCH_PROPERTY_BOOST": "100",
    }
    assert options.getFetchedFieldsScore() is order


# --- other generated fixes ---------------------------------------------------------------


def test_sample_update_object_id_is_sample_id():
    update = dto.SampleUpdate()
    sample_id = dto.SamplePermId(permId="P")
    update.setSampleId(sample_id)
    assert update.getObjectId() is sample_id


def test_property_type_internal_name_space_is_managed_internally():
    property_type = dto.PropertyType()
    property_type.setInternalNameSpace(True)
    assert property_type.isManagedInternally() is True
    assert property_type.getManagedInternally() is True
    assert property_type.isInternalNameSpace() is True


def test_is_getters_exist_alongside_get():
    assert dto.Sample(frozen=True).isFrozen() is True
    assert dto.Sample().isFrozen() is False


def test_add_parent_annotation_creates_dict_and_returns_self():
    relationship = dto.Relationship()
    assert relationship.getParentAnnotations() is None
    assert relationship.addParentAnnotation("k", "v") is relationship
    assert relationship.getParentAnnotations() == {"k": "v"}


def test_string_field_search_criteria_wildcards():
    criteria = dto.StringFieldSearchCriteria()
    assert criteria.withoutWildcards() is criteria
    assert criteria.useWildcards is False
    assert criteria.withWildcards() is criteria
    assert criteria.useWildcards is True


def test_web_app_settings_with_setting_is_a_set():
    fo = dto.WebAppSettingsFetchOptions()
    assert fo.withSetting("a") is None
    assert fo.withSetting("a") is None
    assert fo.getSettings() == ["a"]


def test_count_and_from_return_self_and_serialize():
    fo = dto.SampleFetchOptions()
    assert fo.count(10) is fo
    assert fo.from_(5) is fo
    encoded = serialize(fo)
    assert encoded["count"] == 10
    assert encoded["from"] == 5

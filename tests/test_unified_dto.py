"""The compat classes *are* the generated DTOs.

A response is rebuilt straight into ``compat.Sample`` & co. (the compat client's
``dto_class_for``), each object carrying its client, so the typed V3 fields and the pybis surface
are one object.
"""

from __future__ import annotations

from typing import Any

import pytest

from llpybis._generated import dto
from llpybis.client import Openbis as TypedOpenbis
from llpybis.compat import DataSet, Openbis, Project, PropertyAssignment, Sample, SampleType, Things
from llpybis.compat.simple_entities import Deletion, Person
from llpybis.dto_base import text_of
from llpybis.errors import LLPybisError
from llpybis.serialization import parse_response, serialize, to_objects
from llpybis.typeinfo import fields_for

SAMPLE_WIRE = {
    "@type": "as.dto.sample.Sample",
    "@id": 1,
    "permId": {"@type": "as.dto.sample.id.SamplePermId", "permId": "C-1"},
    "code": "CHILD",
    "registrator": {"@type": "as.dto.person.Person", "userId": "admin"},
    "parents": [{
        "@type": "as.dto.sample.Sample",
        "@id": 2,
        "permId": {"@type": "as.dto.sample.id.SamplePermId", "permId": "P-1"},
        "code": "PARENT",
        "children": [1],
    }],
    "properties": {"NAME": "n"},
}


def _compat_client() -> Openbis:
    return Openbis.__new__(Openbis)


def _load(client: Any) -> Any:
    return to_objects(parse_response(_deep_copy(SAMPLE_WIRE)), client)


def _deep_copy(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _deep_copy(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_deep_copy(v) for v in value]
    return value


def test_response_objects_are_compat_classes_carrying_the_client():
    client = _compat_client()
    sample = _load(client)

    assert isinstance(sample, Sample) and isinstance(sample, dto.Sample)
    assert isinstance(sample.registrator, Person)
    (parent,) = sample.parents
    assert isinstance(parent, Sample)
    assert parent.children[0] is sample
    assert sample.openbis is client and parent.openbis is client
    assert sample.p["name"] == "n"


def test_typed_client_keeps_the_generated_classes():
    client = TypedOpenbis.__new__(TypedOpenbis)
    sample = _load(client)
    assert type(sample) is dto.Sample
    assert sample.__dict__["_openbis"] is client


def test_assigning_a_relationship_records_an_edit_and_keeps_fetched_data():
    sample = _load(_compat_client())
    fetched = sample.parents

    sample.parents = ["P-2"]

    assert sample.parents is fetched
    assert sample.a.pending_edits()["parents"]["set"] == ["P-2"]


def test_an_id_equals_its_string():
    perm_id = dto.SamplePermId(permId="X-1")
    assert perm_id == "X-1" and "X-1" == perm_id
    assert perm_id != "X-2"
    assert {"X-1": 1}[perm_id] == 1
    assert dto.Sample(code="X-1") != "X-1"


def test_compat_subclass_has_exactly_the_generated_fields():
    assert fields_for(Sample) == fields_for(dto.Sample)
    assert fields_for(SampleType) == fields_for(dto.SampleType)


def test_serializing_skips_client_and_edit_state():
    sample = _load(_compat_client())
    sample.add_parents(["P-2"])
    sample.p["name"] = "changed"
    wire = serialize(sample)
    assert not [k for k in wire if k.startswith("_")]


def test_an_id_passed_where_a_string_is_declared_goes_out_as_the_string():
    sample = _load(_compat_client())
    wire = serialize(dto.SamplePermId(permId=sample.permId))
    assert wire["permId"] == "C-1"


def test_container_is_a_single_id_on_create_and_update():
    class Api:
        def __init__(self) -> None:
            self.calls: list[Any] = []

        def createSamples(self, creations: Any) -> Any:
            self.calls.append(creations[0])
            return [dto.SamplePermId(permId="NEW")]

        def updateSamples(self, updates: Any) -> None:
            self.calls.append(updates[0])

    class Client:
        v3 = Api()

        def get_sample(self, *_args: Any, **_kwargs: Any) -> None:
            return None

    client = Client()
    new = Sample(client, code="S", container="20240101120000123-1")
    new.save()
    creation = client.v3.calls[-1]
    assert creation.getContainerId() == dto.SamplePermId(permId="20240101120000123-1")

    loaded = Sample(client, data={"permId": "S-1"})
    loaded.container = "20240101120000123-2"
    loaded.save()
    update = client.v3.calls[-1]
    assert update.getContainerId().getValue() == dto.SamplePermId(permId="20240101120000123-2")


def test_property_assignment_reads_code_like_pybis_data():
    assignment = PropertyAssignment(None, data={
        "propertyType": dto.PropertyType(code="VOLUME", dataType=dto.DataType.REAL),
    })
    assert assignment.code == "VOLUME"
    assert assignment.data["code"] == "VOLUME"
    assert assignment.dataType == dto.DataType.REAL


def test_an_entity_is_not_mistaken_for_its_own_id():
    class V3:
        def __init__(self) -> None:
            self.ids: Any = None

        def revertDeletions(self, ids: Any) -> None:
            self.ids = ids

    client = _compat_client()
    client.v3 = V3()
    deletion = Deletion(None, data={"id": dto.DeletionTechId(techId=7)})
    client.revert_deletions([deletion])
    assert client.v3.ids == [dto.DeletionTechId(techId=7)]


def test_a_type_loaded_from_a_response_saves_nothing_when_unchanged():
    class V3:
        def __init__(self) -> None:
            self.updates: list[Any] = []

        def updateSampleTypes(self, updates: Any) -> None:
            self.updates.append(updates)

    client = _compat_client()
    client.v3 = V3()
    client.use_cache = False
    client._type_cache = {}
    wire = {"@type": "as.dto.sample.SampleType", "code": "T", "description": "d",
            "metaData": {"k": "v"}}
    sample_type = to_objects(parse_response(wire), client)
    sample_type._reload = lambda: None

    sample_type.save()
    assert client.v3.updates == []

    sample_type.description = "changed"
    sample_type.save()
    (update,) = client.v3.updates[0]
    assert update.getDescription().getValue() == "changed"


# -- attributes: unknown ones raise, set ones are sent -------------------------


class _RecordingApi:
    def __init__(self) -> None:
        self.sent: list[Any] = []

    def __getattr__(self, name: str) -> Any:
        def call(items: Any, *_rest: Any) -> Any:
            self.sent.append(items[0])
            return [dto.SamplePermId(permId="NEW")]

        return call


class _RecordingClient:
    def __init__(self) -> None:
        self.v3 = _RecordingApi()

    def __getattr__(self, name: str) -> Any:
        return lambda *_a, **_k: None


def test_an_unknown_attribute_raises_on_assignment():
    sample = Sample(None)
    with pytest.raises(LLPybisError, match="No such attribute: «desciption»"):
        sample.desciption = "typo"


def test_pybis_eln_spellings_are_accepted():
    sample = Sample(None, collection="/S/P/E")
    assert sample.experiment == "/S/P/E"


def test_every_set_attribute_reaches_the_creation():
    client = _RecordingClient()
    Project(client, code="P", space="S", description="d").save()
    (creation,) = client.v3.sent
    assert creation.getDescription() == "d"
    assert creation.getSpaceId() == dto.SpacePermId(permId="S")


def test_an_attribute_the_update_cannot_carry_raises():
    client = _RecordingClient()
    sample = Sample(client, data={"permId": "S-1"})
    sample.code = "RENAMED"
    with pytest.raises(LLPybisError, match="«code» cannot be set on a SampleUpdate"):
        sample.save()


def test_a_changed_location_is_sent_on_update():
    client = _RecordingClient()
    sample = Sample(client, data={"permId": "S-1"})
    sample.experiment = "/S/P/E"
    sample.save()
    (update,) = client.v3.sent
    assert update.getExperimentId().getValue() == dto.ExperimentIdentifier(identifier="/S/P/E")


def test_a_non_editable_type_attribute_raises():
    sample_type = SampleType(None, data={"code": "T"})
    sample_type.generatedCodePrefix = "X"  # editable
    sample_type.permId = dto.EntityTypePermId(permId="OTHER")
    with pytest.raises(LLPybisError, match="permId cannot be changed"):
        sample_type.save()


# -- ids are strings wherever the server declares no type ----------------------


def test_ids_in_service_parameters_and_properties_go_out_as_strings():
    sample = _load(_compat_client())
    options = dto.CustomASServiceExecutionOptions()
    options.setParameters({"samplePermIds": [sample.permId], "sample": sample})
    assert serialize(options)["parameters"] == {"samplePermIds": ["C-1"], "sample": "C-1"}

    update = dto.SampleUpdate()
    update.getParentIds().add([sample.permId])
    update.setProperties({"LINK": sample})
    wire = serialize(update)
    assert wire["properties"] == {"LINK": "C-1"}
    assert wire["parentIds"]["actions"][0]["items"][0]["@type"] == "as.dto.sample.id.SamplePermId"


# -- identity --------------------------------------------------------------------


def test_text_of_prefers_perm_id_then_identifier_then_code():
    sample = dto.Sample(
        permId=dto.SamplePermId(permId="P-1"),
        identifier=dto.SampleIdentifier(identifier="/S/P/C"),
        code="C",
    )
    assert text_of(sample) == "P-1"
    assert text_of(dto.Sample(identifier=dto.SampleIdentifier(identifier="/S/P/C"))) == "/S/P/C"
    assert text_of(dto.SampleType(code="T")) == "T"
    assert text_of({"code": "T"}) == "T" and text_of(None) is None


def test_entities_are_equal_by_identity_until_one_is_modified():
    a, b = _load(_compat_client()), _load(_compat_client())
    assert a is not b and a == b and hash(a) == hash(b)
    assert dto.SampleType(code="T") == SampleType(None, data={"code": "T"})

    b.p["name"] = "changed"
    assert a != b
    b.p["name"] = "n"
    b.p.mark_clean()
    assert a == b


def test_comparing_modified_entities_does_not_recurse_into_the_graph():
    a, b = _load(_compat_client()), _load(_compat_client())
    a.add_parents(["X"])
    b.add_parents(["X"])
    # parents point back at the child: a recursive comparison would never finish
    assert a == b


def test_ids_are_immutable():
    perm_id = dto.SamplePermId(permId="P-1")
    with pytest.raises(AttributeError, match="immutable"):
        perm_id.setPermId("P-2")
    loaded = _load(_compat_client()).permId
    with pytest.raises(AttributeError, match="immutable"):
        loaded.permId = "P-2"


# -- data sets are created as pybis creates them -------------------------------


class _Response:
    def __init__(self, size: int) -> None:
        self.ok, self.status_code, self.text = True, 200, ""
        self._size = size

    def json(self) -> Any:
        return {"size": self._size}


class _UploadSession:
    def __init__(self) -> None:
        self.posts: list[tuple[dict[str, Any], bytes | None]] = []

    def post(self, url: str, params: dict[str, Any], data: Any = None, **_: Any) -> _Response:
        self.posts.append((params, data))
        return _Response(len(data) if data else 0)


class _DssClient:
    """Records the workspace upload and the DSS/AS creations a data-set save sends."""

    def __init__(self) -> None:
        self.session = _UploadSession()
        self.transport = type("T", (), {
            "_session": self.session, "verify_certificates": False, "timeout": None,
            "url_for": lambda self, path: "https://dss" + path,
        })()
        self.dss_transport = self.transport
        self.uploaded: list[Any] = []
        self.created: list[Any] = []
        outer = self

        class Dss:
            def createUploadedDataSet(self, creation: Any) -> Any:
                outer.uploaded.append(creation)
                return dto.DataSetPermId(permId="DS-1")

        class V3:
            def createDataSets(self, creations: Any) -> Any:
                outer.created.append(creations[0])
                return [dto.DataSetPermId(permId="DS-2")]

            def searchDataStores(self, criteria: Any, options: Any) -> Any:
                assert criteria.criteria[0].getDataStoreKinds() == [dto.DataStoreKind.DSS]
                return dto.SearchResult(objects=[dto.DataStore(code="DSS1")], totalCount=1)

        self.dss, self.v3 = Dss(), V3()

    def require_token(self) -> str:
        return "tok"

    def get_dataset(self, *_a: Any, **_k: Any) -> None:
        return None


def _new_dataset(client: Any, **kwargs: Any) -> DataSet:
    return DataSet(client, type_=dto.DataSetType(code="RAW_DATA"), **kwargs)


def test_a_physical_data_set_is_uploaded_to_the_dss_and_registered(tmp_path: Any):
    file = tmp_path / "result.csv"
    file.write_bytes(b"a,b\n1,2\n")
    client = _DssClient()
    dataset = _new_dataset(client, sample="20260101000000000-1", props={"NOTES": "n"})
    dataset.__dict__["_pending_files"] = [file]
    dataset.save()

    ((params, data),) = client.session.posts
    (creation,) = client.uploaded
    assert params["filename"] == f"{creation.getUploadId()}/result.csv"
    assert (params["endByte"], params["sessionID"], data) == (8, "tok", b"a,b\n1,2\n")
    assert creation.getSampleId() == dto.SamplePermId(permId="20260101000000000-1")
    assert creation.getTypeId().getEntityKind() == dto.EntityKind.DATA_SET
    assert creation.getProperties() == {"NOTES": "n"}


def test_large_files_are_chunked_and_empty_folders_kept(tmp_path: Any, monkeypatch: Any):
    monkeypatch.setattr("llpybis.compat.uploads.CHUNK_SIZE", 4)
    folder = tmp_path / "run"
    (folder / "empty").mkdir(parents=True)
    (folder / "data.bin").write_bytes(b"0123456789")
    client = _DssClient()
    dataset = _new_dataset(client, experiment="/S/P/E")
    dataset.__dict__["_pending_files"] = [folder]
    dataset.save()

    chunks = [(p["id"], p["startByte"], p["endByte"], d) for p, d in client.session.posts
              if p["filename"].endswith("data.bin")]
    assert chunks == [(1, 0, 3, b"0123"), (2, 4, 7, b"4567"), (3, 8, 10, b"89")]
    assert any(p["emptyFolder"] and p["filename"].endswith("run/empty/")
               for p, _ in client.session.posts)
    (creation,) = client.uploaded
    assert creation.getExperimentId() == dto.ExperimentIdentifier(identifier="/S/P/E")


def test_a_container_data_set_is_created_on_the_as_with_a_data_store():
    client = _DssClient()
    dataset = _new_dataset(client, sample="20260101000000000-1")
    dataset.a.dataSetKind = "CONTAINER"
    dataset.save()

    (creation,) = client.created
    assert creation.getDataStoreId() == dto.DataStorePermId(permId="DSS1")
    assert creation.getAutoGeneratedCode() is True
    assert creation.getSampleId() == dto.SamplePermId(permId="20260101000000000-1")
    assert client.session.posts == [] and client.uploaded == []


def test_a_data_set_needs_an_owner_and_a_physical_one_a_file():
    with pytest.raises(LLPybisError, match="connected to a Sample or an Experiment"):
        _new_dataset(_DssClient()).save()
    with pytest.raises(LLPybisError, match="without a file"):
        _new_dataset(_DssClient(), sample="20260101000000000-1").save()


# -- a fetched sample validates against its full type ---------------------------


def test_properties_of_a_searched_sample_are_checked_against_the_full_type():
    full = SampleType(None, data={"code": "T", "propertyAssignments": [
        dto.PropertyAssignment(propertyType=dto.PropertyType(code="NAME", dataType="VARCHAR")),
    ]})
    requested: list[Any] = []

    client = _compat_client()
    client.get_sample_type = lambda code, **_: requested.append(code) or full  # type: ignore[method-assign]
    wire = {"@type": "as.dto.sample.Sample", "permId": {"@type": "as.dto.sample.id.SamplePermId",
            "permId": "S-1"}, "type": {"@type": "as.dto.sample.SampleType", "code": "T"},
            "properties": {}}
    sample = to_objects(parse_response(wire), client)

    sample.p["name"] = "ok"
    with pytest.raises(KeyError, match="No such property"):
        sample.p["NOPE"] = "x"
    assert requested == ["T"]


# -- relations: fetched ones are used, missing ones read from the server ----------


def test_fetched_relations_are_used_and_missing_ones_are_looked_up():
    client = _compat_client()
    searches: list[Any] = []
    client.get_samples = lambda **kw: searches.append(kw) or Things(client, "sample", [])  # type: ignore[method-assign]
    sample = _load(client)

    assert [p.code for p in sample.get_parents()] == ["PARENT"]
    assert searches == []

    sample.get_children()
    ((keywords,),) = [tuple(s.values()) for s in searches]
    assert keywords is sample and "withParents" in searches[0]


def test_get_sample_fetches_every_relation():
    client = _compat_client()
    calls: list[Any] = []
    client.get_samples = lambda **kw: calls.append(kw) or Things(client, "sample", [dto.Sample()])  # type: ignore[method-assign]
    client.get_sample("/S/P/CODE")
    assert calls[0]["code"] == "/S/P/CODE"
    assert set(calls[0]["attrs"]) == {"parents", "children", "components", "container"}


# -- fields Java never nulls ------------------------------------------------------


def test_update_holders_always_exist_and_are_per_instance():
    a, b = dto.SampleTypeUpdate(), dto.SampleTypeUpdate(description=None)
    assert isinstance(a.getDescription(), dto.FieldUpdateValue)
    assert isinstance(b.getDescription(), dto.FieldUpdateValue)
    assert a.getDescription() is not b.getDescription()
    a.setDescription("d")
    assert a.getDescription().getIsModified() and not b.getDescription().getIsModified()


def test_primitives_start_at_their_java_default():
    assert dto.FieldUpdateValue().getIsModified() is False
    assert dto.SampleTypeUpdate().getTypeId() is None  # a reference field stays optional


def test_a_rebuilt_object_gets_the_defaults_the_wire_omitted():
    update = to_objects(parse_response({"@type": "as.dto.sample.update.SampleTypeUpdate"}))
    assert isinstance(update.getDescription(), dto.FieldUpdateValue)
    assert update.getDescription().getIsModified() is False
    holder = to_objects(parse_response({"@type": "as.dto.common.update.FieldUpdateValue"}))
    assert holder.getIsModified() is False


def test_unmodified_holders_are_left_off_the_wire():
    update = dto.SampleUpdate()
    update.setSampleId(dto.SamplePermId(permId="S-1"))
    update.setExperimentId(dto.ExperimentIdentifier(identifier="/S/P/E"))
    update.getParentIds().add([dto.SamplePermId(permId="P-1")])
    wire = serialize(update)
    holders = {k for k, v in wire.items() if isinstance(v, dict)}
    assert holders == {"sampleId", "experimentId", "parentIds"}
    assert wire["experimentId"]["isModified"] is True

"""Entity classes and ``Things``.

The interesting behaviour is what a save *sends*: pybis re-submits every property on every update
(``_all_props()``), which can turn a single value into a two-element list, and it strips
``metaData`` unless the server reports a SNAPSHOT version.
"""

from __future__ import annotations

import pytest

from llpybis._generated import dto
from llpybis.compat import PropertyTypeInfo, Sample, Space, Things
from llpybis.compat.properties import PropertyHolder
from llpybis.errors import LLPybisError
from llpybis.serialization import serialize


class FakeApi:
    """Records the DTOs handed to the V3 facade."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, list]] = []

    def createSamples(self, creations):
        self.calls.append(("createSamples", creations))
        return [dto.SamplePermId(permId="NEW-1")]

    def updateSamples(self, updates):
        self.calls.append(("updateSamples", updates))
        return None

    def createSpaces(self, creations):
        self.calls.append(("createSpaces", creations))
        return [dto.SpacePermId(permId="S")]


class FakeClient:
    def __init__(self) -> None:
        self.v3 = FakeApi()

    def get_sample(self, *_args, **_kwargs):
        return None

    def get_space(self, *_args, **_kwargs):
        return None


def sample_type(**props: str):
    """A stand-in entity type carrying property assignments."""
    assignments = [
        {"propertyType": {"code": code, "dataType": dt}, "mandatory": False}
        for code, dt in props.items()
    ]
    return type("T", (), {"code": "HIERARCHY", "property_assignments": assignments})()


def test_create_sends_properties_and_type():
    client = FakeClient()
    s = Sample(client, type_=sample_type(NAME="VARCHAR"), code="S1", space="SP")
    s.p["name"] = "hello"
    s.save()

    method, (creation,) = client.v3.calls[0]
    assert method == "createSamples"
    wire = serialize(creation)
    assert wire["code"] == "S1"
    assert wire["properties"] == {"NAME": "hello"}
    assert wire["typeId"]["permId"] == "HIERARCHY"
    assert wire["spaceId"]["permId"] == "SP"


def test_update_sends_only_changed_properties():
    """pybis re-submits every property here, which duplicates multi-valued ones."""
    client = FakeClient()
    s = Sample(
        client,
        type_=sample_type(A="VARCHAR", B="VARCHAR"),
        data={"permId": "X", "properties": {"A": "unchanged", "B": "also unchanged"}},
    )
    s.p["B"] = "new value"
    s.save()

    _, (update,) = client.v3.calls[0]
    assert serialize(update)["properties"] == {"B": "new value"}


def test_update_with_no_property_change_sends_none():
    client = FakeClient()
    s = Sample(client, data={"permId": "X", "properties": {"A": "v"}})
    s.save()
    assert "properties" not in serialize(client.v3.calls[0][1][0])


def test_saving_marks_properties_clean():
    client = FakeClient()
    s = Sample(client, type_=sample_type(A="VARCHAR"), data={"permId": "X"})
    s.p["A"] = "1"
    s.save()
    s.save()
    assert "properties" not in serialize(client.v3.calls[1][1][0])


def test_metadata_is_always_sent():
    """pybis deletes metaData unless the server version looks like a SNAPSHOT."""
    client = FakeClient()
    s = Sample(client, data={"permId": "X", "metaData": {"k": "v"}})
    s.save()

    wire = serialize(client.v3.calls[0][1][0])
    (action,) = wire["metaData"]["actions"]
    assert action["items"] == [{"k": "v"}]


def test_mandatory_property_is_checked_on_create():
    client = FakeClient()
    type_ = type(
        "T",
        (),
        {
            "code": "T",
            "property_assignments": [
                {"propertyType": {"code": "NEED", "dataType": "VARCHAR"}, "mandatory": True}
            ],
        },
    )()
    s = Sample(client, type_=type_, code="S1")
    with pytest.raises(LLPybisError, match="NEED"):
        s.save()


def test_relationship_edits_reach_the_update():
    client = FakeClient()
    s = Sample(client, data={"permId": "X"})
    s.a.add_parents(["20240101120000123-8"])
    s.save()

    wire = serialize(client.v3.calls[0][1][0])
    (action,) = wire["parentIds"]["actions"]
    assert action["items"][0]["permId"] == "20240101120000123-8"


def test_relationship_annotations_reach_the_update():
    client = FakeClient()
    s = Sample(client, data={"permId": "X"})
    s.a.add_parent_metadata("20240101120000123-9", {"ll_rel:a:b": "1"})
    s.save()

    wire = serialize(client.v3.calls[0][1][0])
    assert wire["relationships"]["20240101120000123-9"]["parentAnnotations"]["actions"][0]["items"] == [
        {"ll_rel:a:b": "1"}
    ]


def test_annotations_on_a_new_sample_follow_the_creation():
    client = FakeClient()
    s = Sample(client, type_=sample_type(), code="S1", space="SP")
    s.a.add_parents(["20240101120000123-9"])
    s.a.add_parent_metadata("20240101120000123-9", {"ll_rel:a:b": "1"})
    s.save()

    assert [name for name, _ in client.v3.calls] == ["createSamples", "updateSamples"]
    creation = serialize(client.v3.calls[0][1][0])
    assert creation["parentIds"][0]["permId"] == "20240101120000123-9"
    update = serialize(client.v3.calls[1][1][0])
    assert update["sampleId"]["permId"] == "NEW-1"
    assert update["relationships"]["20240101120000123-9"]["parentAnnotations"]["actions"][0]["items"] == [
        {"ll_rel:a:b": "1"}
    ]


def test_a_new_sample_without_annotations_is_only_created():
    client = FakeClient()
    s = Sample(client, type_=sample_type(), code="S1", space="SP")
    s.a.add_parents(["20240101120000123-9"])
    s.save()
    assert [name for name, _ in client.v3.calls] == ["createSamples"]


def test_identifier_parents_use_an_identifier_id():
    client = FakeClient()
    s = Sample(client, data={"permId": "X"})
    s.a.add_parents(["/SPACE/PROJ/CODE"])
    s.save()
    action = serialize(client.v3.calls[0][1][0])["parentIds"]["actions"][0]
    assert action["items"][0]["@type"] == "as.dto.sample.id.SampleIdentifier"


def test_edits_are_cleared_after_save():
    client = FakeClient()
    s = Sample(client, data={"permId": "X"})
    s.a.add_parents(["20240101120000123-9"])
    s.save()
    assert s.a.pending_edits() == {}


def test_space_uses_its_own_creation_type():
    client = FakeClient()
    Space(client, code="SP").save()
    method, (creation,) = client.v3.calls[0]
    assert method == "createSpaces"
    assert serialize(creation)["@type"] == "as.dto.space.create.SpaceCreation"


# -- Things -------------------------------------------------------------------


def things_of(*codes: str) -> Things:
    objects = [dto.Sample(code=c, permId=dto.SamplePermId(permId=f"id-{c}")) for c in codes]
    return Things(None, "sample", objects=objects, totalCount=len(codes))


def test_things_is_a_sequence():
    t = things_of("A", "B")
    assert len(t) == 2
    assert [s.getCode() for s in t] == ["A", "B"]
    assert t[0].getCode() == "A"
    assert bool(t)


def test_things_lookup_by_identifier():
    t = things_of("A", "B")
    assert t["a"].getCode() == "A"
    with pytest.raises(KeyError):
        t["MISSING"]


def test_things_reports_total_count():
    t = Things(None, "sample", objects=[], totalCount=9074)
    assert t.totalCount == 9074
    assert len(t) == 0
    assert not t


def test_things_df_is_lazy():
    """pandas is optional, so the DataFrame must only be built when asked for."""
    t = things_of("A")
    assert not t.is_df_initialised()
    pytest.importorskip("pandas")
    assert list(t.df["code"]) == ["A"]
    assert t.is_df_initialised()


def test_things_df_includes_requested_properties():
    pytest.importorskip("pandas")
    obj = dto.Sample(code="A", properties={"NAME": "n"})
    t = Things(None, "sample", objects=[obj], props=["NAME"])
    assert list(t.df["NAME"]) == ["n"]


def test_property_holder_tracks_dirty_codes():
    p = PropertyHolder({"A": "from server"}, {"A": PropertyTypeInfo(code="A", data_type="VARCHAR")})
    assert p.changed() == {}
    p["a"] = "written"
    assert p.changed() == {"A": "written"}
    p.mark_clean()
    assert p.changed() == {}


def test_perm_id_is_a_string_not_an_id_dto():
    """pybis exposes a plain string, and callers pass it straight into the next request."""
    sample = Sample(None, data={"permId": dto.SamplePermId(permId="X-1"),
                                "identifier": dto.SampleIdentifier(identifier="/A/B/C")})
    assert sample.permId == "X-1"
    assert sample.identifier == "/A/B/C"
    # nesting it inside another id is what makes the server answer 500
    assert dto.SamplePermId(permId=sample.permId).getPermId() == "X-1"


def test_property_assignments_flatten_the_property_type():
    """pybis lifts code/dataType out of the nested propertyType; callers read `p.data['code']`."""
    from llpybis.compat import SampleType

    property_type = dto.PropertyType()
    property_type.setCode("VOLUME")
    property_type.setDataType(dto.DataType.REAL)
    assignment = dto.PropertyAssignment()
    assignment.setPropertyType(property_type)
    assignment.setMandatory(True)
    assignment.setSection("General")

    sample_type = SampleType(None, data={"code": "T", "propertyAssignments": [assignment]})
    assignments = sample_type.get_property_assignments()

    assert len(assignments) == 1
    assert {p.data["code"] for p in assignments} == {"VOLUME"}
    assert assignments[0].data["dataType"] == dto.DataType.REAL
    assert assignments[0].data["mandatory"] is True


# -- entity types -------------------------------------------------------------


class _RecordingV3:
    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        return lambda *args: self.calls.append((name, args))


class _TypeClient:
    """Enough of Openbis for an entity type to save and reload itself."""

    def __init__(self, loaded=None):
        self.v3 = _RecordingV3()
        self._loaded = loaded

    def clear_cache(self, entity=None):
        pass

    def get_sample_type(self, code):
        from llpybis.compat import SampleType

        return SampleType(self, data=self._loaded) if self._loaded else None


def test_new_object_type_is_a_sample_type_with_its_connection():
    """schema/utils.s() dispatches on the class and reads `.openbis` when a type already exists."""
    from llpybis.compat import Openbis, SampleType

    client = Openbis.__new__(Openbis)
    ot = client.new_object_type(code="PROC", generatedCodePrefix="PROC_")
    assert type(ot) is SampleType
    assert ot.openbis is client
    assert ot.is_new and ot.metaData == {}


def test_saving_a_loaded_type_sends_only_what_changed():
    """A loaded type also carries registrator, property assignments…; none of that is an update."""
    from llpybis.compat import SampleType

    loaded = {"code": "PROC", "description": "old", "generatedCodePrefix": "PROC_",
              "metaData": {"keep": "1", "drop": "2"}, "propertyAssignments": ["not an update"],
              "registrator": "admin"}
    client = _TypeClient(loaded=loaded)
    ot = SampleType(client, data=dict(loaded, metaData=dict(loaded["metaData"])))
    ot.description = "new"
    ot.metaData["added"] = "3"
    del ot.metaData["drop"]
    ot.save()

    ((method, (updates,)),) = client.v3.calls
    wire = serialize(updates[0])
    assert method == "updateSampleTypes"
    assert wire["description"]["value"] == "new" and wire["description"]["isModified"]
    assert "generatedCodePrefix" not in wire  # unmodified holders are omitted
    actions = {a["@type"].rsplit(".", 1)[-1]: a["items"] for a in wire["metaData"]["actions"]}
    assert actions == {"ListUpdateActionAdd": [{"added": "3"}], "ListUpdateActionRemove": ["drop"]}
    assert "not an update" not in str(wire)


def test_an_unchanged_type_sends_no_update():
    from llpybis.compat import SampleType

    loaded = {"code": "PROC", "description": "same", "metaData": {}}
    client = _TypeClient(loaded=loaded)
    SampleType(client, data=dict(loaded)).save()
    assert client.v3.calls == []


def test_validation_plugin_is_sent_as_an_id():
    from llpybis.compat import SampleType

    loaded = {"code": "PROC", "metaData": {}}
    client = _TypeClient(loaded=loaded)
    ot = SampleType(client, data=dict(loaded))
    ot.validationPlugin = "CHECK"
    ot.save()
    wire = serialize(client.v3.calls[0][1][0][0])
    assert wire["validationPluginId"]["value"]["permId"] == "CHECK"


# -- project/experiment given by code ------------------------------------------


class LookupClient(FakeClient):
    """A client whose project/experiment searches return the given identifiers."""

    def __init__(self, projects=(), experiments=()) -> None:
        super().__init__()
        self.projects = projects
        self.experiments = experiments

    @staticmethod
    def _found(identifiers):
        return [
            type("E", (), {"identifier": ident, "permId": f"20240101000000000-{n}"})()
            for n, ident in enumerate(identifiers, 1)
        ]

    def get_projects(self, **_kwargs):
        return self._found(self.projects)

    def get_experiments(self, **_kwargs):
        return self._found(self.experiments)


def created(client) -> dict:
    return serialize(client.v3.calls[0][1][0])


def test_project_code_is_qualified_by_the_space():
    client = LookupClient()
    Sample(client, type_=sample_type(), space="sp", project="proj").save()
    project_id = created(client)["projectId"]
    assert project_id["@type"] == "as.dto.project.id.ProjectIdentifier"
    assert project_id["identifier"] == "/SP/PROJ"


def test_experiment_code_is_qualified_by_space_and_project():
    client = LookupClient()
    Sample(client, type_=sample_type(), space="SP", project="PROJ", experiment="EXP").save()
    assert created(client)["experimentId"]["identifier"] == "/SP/PROJ/EXP"


def test_experiment_code_under_a_project_identifier():
    client = LookupClient()
    Sample(client, type_=sample_type(), project="/SP/PROJ", collection="EXP").save()
    assert created(client)["experimentId"]["identifier"] == "/SP/PROJ/EXP"


def test_project_code_without_space_is_looked_up():
    client = LookupClient(projects=["/SP/PROJ"])
    Sample(client, type_=sample_type(), project="PROJ").save()
    project_id = created(client)["projectId"]
    assert project_id["@type"] == "as.dto.project.id.ProjectPermId"
    assert project_id["permId"] == "20240101000000000-1"


@pytest.mark.parametrize("projects", [[], ["/A/PROJ", "/B/PROJ"]])
def test_unresolvable_project_code_names_the_matches(projects):
    client = LookupClient(projects=projects)
    s = Sample(client, type_=sample_type(), project="PROJ")
    with pytest.raises(LLPybisError, match="give the space too"):
        s.save()
    assert client.v3.calls == []


def test_identifiers_and_perm_ids_pass_through():
    client = LookupClient()
    Sample(client, type_=sample_type(), project="20240101000000000-7").save()
    assert created(client)["projectId"]["permId"] == "20240101000000000-7"


def test_bare_project_code_becomes_an_identifier_within_the_space():
    client = FakeClient()
    Sample(client, type_=sample_type(), code="S1", space="SP", project="PR").save()
    wire = serialize(client.v3.calls[0][1][0])
    assert wire["projectId"]["@type"] == "as.dto.project.id.ProjectIdentifier"
    assert wire["projectId"]["identifier"] == "/SP/PR"


def test_bare_project_code_without_a_space_is_rejected():
    client = FakeClient()
    with pytest.raises(LLPybisError):
        Sample(client, type_=sample_type(), code="S1", project="PR").save()


def test_generated_project_perm_id_is_not_taken_for_a_code():
    client = FakeClient()
    Sample(client, type_=sample_type(), code="S1", project="20240101120000123-45").save()
    wire = serialize(client.v3.calls[0][1][0])
    assert wire["projectId"]["permId"] == "20240101120000123-45"


def test_bare_experiment_code_is_qualified_by_space_and_project():
    client = FakeClient()
    Sample(client, type_=sample_type(), code="S1", space="SP", project="PR", experiment="EX").save()
    wire = serialize(client.v3.calls[0][1][0])
    assert wire["experimentId"]["identifier"] == "/SP/PR/EX"


def test_bare_experiment_code_without_a_project_is_rejected():
    client = FakeClient()
    with pytest.raises(LLPybisError):
        Sample(client, type_=sample_type(), code="S1", space="SP", experiment="EX").save()


def test_bare_container_code_is_refused():
    client = FakeClient()
    s = Sample(client, type_=sample_type(), code="S1", space="SP", project="PR", container="BOX")
    with pytest.raises(LLPybisError):
        s.save()


def test_generated_project_perm_id_is_not_taken_for_a_code():
    client = FakeClient()
    Sample(client, type_=sample_type(), code="S1", project="20240101120000123-45").save()
    wire = serialize(client.v3.calls[0][1][0])
    assert wire["projectId"]["permId"] == "20240101120000123-45"


def test_bare_experiment_code_is_qualified_by_space_and_project():
    client = FakeClient()
    Sample(client, type_=sample_type(), code="S1", space="SP", project="PR", experiment="EX").save()
    wire = serialize(client.v3.calls[0][1][0])
    assert wire["experimentId"]["identifier"] == "/SP/PR/EX"


def test_bare_experiment_code_without_a_project_is_rejected():
    client = FakeClient()
    with pytest.raises(LLPybisError):
        Sample(client, type_=sample_type(), code="S1", space="SP", experiment="EX").save()


def test_a_bare_code_is_refused_for_parents():
    client = FakeClient()
    s = Sample(client, type_=sample_type(), code="S1", space="SP")
    s.a.add_parents(["P"])
    with pytest.raises(LLPybisError):
        s.save()


@pytest.mark.parametrize("parent", ["/CODE", "/SP/CODE", "/SP/PR/CODE"])
def test_sample_identifiers_of_one_to_three_segments_are_accepted(parent):
    client = FakeClient()
    s = Sample(client, type_=sample_type(), code="S1", space="SP")
    s.a.add_parents([parent])
    s.save()
    assert serialize(client.v3.calls[0][1][0])["parentIds"][0]["identifier"] == parent


@pytest.mark.parametrize("bad", ["/SP/PR/EX/CODE", "/", "/SP//CODE"])
def test_malformed_sample_identifiers_are_refused(bad):
    client = FakeClient()
    s = Sample(client, type_=sample_type(), code="S1", space="SP")
    s.a.add_parents([bad])
    with pytest.raises(LLPybisError):
        s.save()


@pytest.mark.parametrize("project,experiment", [("/SP/PR/X", None), ("/SP", None), (None, "/SP/EX")])
def test_malformed_project_and_experiment_identifiers_are_refused(project, experiment):
    client = FakeClient()
    with pytest.raises(LLPybisError):
        Sample(client, type_=sample_type(), code="S1", project=project, experiment=experiment).save()


def test_in_place_metadata_edit_is_saved_on_a_simple_entity():
    from llpybis.compat.simple_entities import TypeGroup

    client = FakeClient()
    client.v3.updateTypeGroups = lambda updates: client.v3.calls.append(("updateTypeGroups", updates))
    group = TypeGroup(client, data={"code": "G", "permId": "G", "metaData": {"keep": "1", "drop": "2"}})
    assert "metaData" not in group._changed_attrs()

    group.metaData["new"] = "3"
    del group.metaData["drop"]
    group.save()

    actions = serialize(client.v3.calls[0][1][0])["metaData"]["actions"]
    assert [(a["@type"].rsplit(".", 1)[1], a["items"]) for a in actions] == [
        ("ListUpdateActionAdd", [{"new": "3"}]),
        ("ListUpdateActionRemove", ["drop"]),
    ]


def test_in_place_metadata_edit_is_seen_on_a_deserialized_entity():
    from llpybis.compat.simple_entities import TypeGroup
    from llpybis.serialization import to_objects

    client = FakeClient()
    client.dto_class_for = lambda json_type: TypeGroup if json_type.endswith("TypeGroup") else None
    group = to_objects(
        {"@type": "as.dto.typegroup.TypeGroup", "code": "G", "metaData": {"k": "v"}}, client
    )
    assert group._changed_attrs() == set()

    group.metaData["new"] = "1"
    assert group._written() == {"metaData": {"k": "v", "new": "1"}}

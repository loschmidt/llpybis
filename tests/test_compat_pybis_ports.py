"""Behaviour of the pybis methods ported onto the entity, type, ``Things`` and AFS classes."""

from __future__ import annotations

import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from llpybis._generated import dto
from llpybis.afs.client import AfsClient, File
from llpybis.compat.entities import DataSet, Experiment, Project, Sample, Space
from llpybis.compat.entity_types import SampleType
from llpybis.compat.server_information import ServerInformation
from llpybis.compat.simple_entities import (
    Group, Person, PersonalAccessToken, RoleAssignment, VocabularyTerm,
)
from llpybis.compat.things import Things
from llpybis.compat.uploads import upload_to_session_workspace
from llpybis.errors import LLPybisError
from llpybis.serialization import serialize


class Recorder:
    """A client that records every method call and answers from ``answers``."""

    def __init__(self, **answers: Any) -> None:
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []
        self.answers = answers
        self.transport = type("T", (), {"base_url": "https://host"})()

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)

        def call(*args: Any, **kwargs: Any) -> Any:
            self.calls.append((name, args, kwargs))
            answer = self.answers.get(name)
            return answer(*args, **kwargs) if callable(answer) else answer

        return call


def _loaded(cls: type, client: Any, **fields: Any) -> Any:
    return cls(client, data=getattr(dto, cls.__mro__[1].__name__ if cls is VocabularyTerm else
                                    cls.__name__)(**fields))


# -- entity navigation -----------------------------------------------------------


def test_space_lookups_by_code_build_identifiers():
    client = Recorder()
    space = Space(client, data=dto.Space(code="LAB"))

    space.get_sample("S1")
    space.get_sample("S1", project_code="P")
    space.get_sample("/OTHER/S2")
    assert [c[1][0] for c in client.calls] == ["/LAB/S1", "/LAB/P/S1", "/OTHER/S2"]


def test_space_get_project_by_code_searches_the_space():
    found = Things(None, "project", objects=["P-OBJ"])
    client = Recorder(get_projects=found)
    assert Space(client, data=dto.Space(code="LAB")).get_project("P") == "P-OBJ"
    assert client.calls == [("get_projects", (), {"code": "P", "space": "LAB"})]


def test_space_get_experiment_raises_when_missing():
    client = Recorder(get_experiments=Things(None, "experiment"))
    with pytest.raises(LLPybisError, match="No experiment named E"):
        Space(client, data=dto.Space(code="LAB")).get_experiment("E")


def test_space_new_project_and_sample_pass_the_space():
    client = Recorder()
    space = Space(client, data=dto.Space(code="LAB"))
    space.new_project("P", "desc")
    space.new_sample(type="T")
    assert client.calls[0] == ("new_project", ("LAB", "P", "desc"), {})
    assert client.calls[1][2] == {"space": space, "type": "T"}


def test_project_get_sample_by_code_is_project_scoped():
    client = Recorder()
    project = Project(client, data=dto.Project(identifier=dto.ProjectIdentifier(identifier="/LAB/P")))
    project.get_sample("S1")
    project.get_sample("20260101-1")
    assert [c[1][0] for c in client.calls] == ["/LAB/P/S1", "20260101-1"]


def test_get_projects_resolves_the_owning_project():
    client = Recorder()
    sample = Sample(client, data=dto.Sample(
        identifier=dto.SampleIdentifier(identifier="/LAB/P/S1"),
        project=dto.Project(permId=dto.ProjectPermId(permId="2026-7")),
    ))
    sample.get_projects()
    experiment = Experiment(client, data=dto.Experiment(
        identifier=dto.ExperimentIdentifier(identifier="/LAB/P/E")
    ))
    experiment.get_projects()
    assert client.calls == [
        ("get_projects", (), {"permId": "2026-7"}),
        ("get_projects", (), {"space": "LAB", "code": "P"}),
    ]


def test_a_space_sample_has_no_project():
    client = Recorder()
    sample = Sample(client, data=dto.Sample(identifier=dto.SampleIdentifier(identifier="/LAB/S1")))
    assert len(sample.get_projects()) == 0
    assert client.calls == []


def test_locations_an_entity_kind_lacks_are_none():
    space = Space(None, data=dto.Space(code="LAB"))
    assert space.project is None and space.sample is None and space.experiment is None


def test_add_samples_moves_and_saves_each_sample():
    saved: list[Any] = []
    sample = Sample(None, data=dto.Sample(code="S1"))
    sample.__dict__["save"] = lambda: saved.append(sample)
    experiment = Experiment(None, data=dto.Experiment(
        identifier=dto.ExperimentIdentifier(identifier="/LAB/P/E")
    ))
    experiment.add_samples(sample)
    assert saved == [sample]
    assert sample.experiment == "/LAB/P/E"


def test_add_samples_refuses_a_sample_already_in_an_experiment():
    sample = Sample(None, data=dto.Sample(code="S1", experiment=dto.Experiment(code="OTHER")))
    experiment = Experiment(None, data=dto.Experiment(code="E"))
    with pytest.raises(LLPybisError, match="already belongs"):
        experiment.add_samples(sample)


def test_eln_urls_follow_pybis():
    client = Recorder()
    space = Space(client, data=dto.Space(code="LAB"))
    assert space.get_eln_url() == (
        "https://host/webapp/eln-lims/?menuUniqueId=%7B%27type%27%3A%20%27SPACE%27%2C%20"
        "%27id%27%3A%20%27LAB%27%7D&viewName=showSpacePage&viewData=LAB"
    )


# -- data sets -------------------------------------------------------------------


def test_dataset_status_refetches_physical_data():
    physical = dto.PhysicalData(status=dto.ArchivingStatus.AVAILABLE)
    v3 = Recorder(getDataSets=lambda ids, fo: {"DS-1": dto.DataSet(physicalData=physical)})
    client = Recorder()
    client.v3 = v3  # type: ignore[attr-defined]
    dataset = DataSet(client, data=dto.DataSet(permId=dto.DataSetPermId(permId="DS-1")))
    assert dataset.status == dto.ArchivingStatus.AVAILABLE
    assert v3.calls[0][1][1].hasPhysicalData()


def test_upload_files_v3_names_the_requested_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    seen: dict[str, Any] = {}

    def fake(client: Any, paths: Any, folder: Any = None) -> str:
        seen.update(paths=paths, folder=folder)
        return "UPLOAD"

    monkeypatch.setattr("llpybis.compat.entities.upload_to_session_workspace", fake)
    file = tmp_path / "a.txt"
    assert DataSet(Recorder()).upload_files_v3(str(file), folder="sub") == "UPLOAD"
    assert seen == {"paths": [file], "folder": "sub"}


def test_session_workspace_folder_sits_under_the_upload_id(tmp_path: Path):
    posted: list[str] = []

    class Session:
        def post(self, url: str, params: Any, data: Any, verify: Any, timeout: Any) -> Any:
            posted.append(params["filename"])
            return type("R", (), {"ok": True, "json": lambda self: {"size": 1}})()

    transport = type("T", (), {
        "_session": Session(), "verify_certificates": True, "timeout": None,
        "url_for": lambda self, path: path,
    })()
    client = type("C", (), {"dss_transport": transport, "require_token": lambda self: "t"})()
    (tmp_path / "a.txt").write_bytes(b"x")
    upload_id = upload_to_session_workspace(client, [tmp_path / "a.txt"], "sub")
    assert posted == [f"{upload_id}/sub/a.txt"]


def test_zipit_keeps_a_folder_name_at_the_root(tmp_path: Path):
    (tmp_path / "dir" / "inner").mkdir(parents=True)
    (tmp_path / "dir" / "inner" / "f.txt").write_text("x")
    (tmp_path / "top.txt").write_text("y")
    archive = tmp_path / "out.zip"
    with zipfile.ZipFile(archive, "w") as zipf:
        DataSet(None).zipit(str(tmp_path / "dir"), zipf)
        DataSet(None).zipit(str(tmp_path / "top.txt"), zipf)
    assert sorted(zipfile.ZipFile(archive).namelist()) == ["dir/inner/f.txt", "top.txt"]


def test_upload_files_v1_is_refused():
    with pytest.raises(NotImplementedError, match="V1"):
        DataSet(None).upload_files_v1()


def test_download_attachments_writes_each_file(tmp_path: Path):
    import base64

    attachment = dto.Attachment(fileName="docs/a.txt", content=base64.b64encode(b"hi").decode())
    v3 = Recorder(getSamples=lambda ids, fo: {"S-1": dto.Sample(attachments=[attachment])})
    client = Recorder()
    client.v3 = v3  # type: ignore[attr-defined]
    sample = Sample(client, data=dto.Sample(permId=dto.SamplePermId(permId="S-1")))

    written = sample.a.download_attachments(str(tmp_path))
    assert written == [str(tmp_path / "a.txt")]
    assert (tmp_path / "a.txt").read_bytes() == b"hi"
    fetch = v3.calls[0][1][1]
    assert fetch.getAttachments().hasContent()


def test_tags_are_codes():
    sample = Sample(None, data=dto.Sample(tags=[dto.Tag(code="RED")]))
    assert sample.a.tags == ["RED"]


# -- types -------------------------------------------------------------------------


def test_next_code_is_prefix_plus_sequence():
    client = Recorder(execute_custom_as_service=7)
    sample_type = SampleType(client, data=dto.SampleType(code="CHEM", generatedCodePrefix="CH"))
    assert sample_type.get_next_code() == "CH7"
    assert client.calls[0][1] == (
        "as-eln-lims-api", {"method": "getNextSequenceForType", "sampleTypeCode": "CHEM"}
    )


def test_next_code_fails_without_a_sequence():
    client = Recorder(execute_custom_as_service=lambda *a: (_ for _ in ()).throw(LLPybisError("x")))
    with pytest.raises(LLPybisError, match="next code"):
        SampleType(client, data=dto.SampleType(code="CHEM")).get_next_code()


def test_semantic_annotation_is_created_on_the_sample_type():
    annotation = Recorder()
    client = Recorder(new_semantic_annotation=annotation)
    SampleType(client, data=dto.SampleType(code="CHEM")).add_semantic_annotation(predicateOntologyId="o")
    type_id = client.calls[0][2]["entityType"]
    assert (type_id.permId, type_id.entityKind) == ("CHEM", dto.EntityKind.SAMPLE)
    assert annotation.calls == [("save", (), {})]


# -- roles, tokens, terms -------------------------------------------------------------


def _role(role: str, space: str | None = None, deleted: list[Any] | None = None) -> Any:
    assignment = RoleAssignment(None, data=dto.RoleAssignment(
        role=dto.Role(role), space=dto.Space(code=space) if space else None,
    ))
    assignment.__dict__["delete"] = lambda reason: deleted.append((role, space, reason))
    return assignment


def test_revoke_role_deletes_the_assignment_matching_role_and_scope():
    deleted: list[Any] = []
    person = Person(Recorder(), data=dto.Person(userId="u"))
    roles = [_role("ADMIN", deleted=deleted), _role("ADMIN", "LAB", deleted), _role("USER", "LAB", deleted)]
    person.__dict__["get_roles"] = lambda **kw: roles

    person.revoke_role("admin", space="lab", reason="r")
    assert deleted == [("ADMIN", "LAB", "r")]


def test_assign_role_passes_the_holder_and_tolerates_an_existing_one():
    def refuse(**kwargs: Any) -> None:
        raise LLPybisError("Role assignment already exists")

    client = Recorder(assign_role=refuse)
    group = Group(client, data=dto.AuthorizationGroup(code="G"))
    group.assign_role("ADMIN", space="LAB")
    assert client.calls[0][2] == {"role": "ADMIN", "group": group, "space": "LAB"}


def test_renewed_token_keeps_the_validity_length():
    client = Recorder()
    token = PersonalAccessToken(client, data=dto.PersonalAccessToken(
        sessionName="s", validFromDate=datetime(2026, 1, 1), validToDate=datetime(2026, 1, 31),
    ))
    token.renew(validFrom=datetime(2026, 6, 1))
    assert client.calls[0][2] == {
        "sessionName": "s", "validFrom": datetime(2026, 6, 1), "validTo": datetime(2026, 7, 1),
        "force": True,
    }


def test_moving_a_term_sends_previous_term_on_save():
    v3 = Recorder()
    client = Recorder(get_term=None)
    client.v3 = v3  # type: ignore[attr-defined]
    term = VocabularyTerm(client, data=dto.VocabularyTerm(
        code="B", permId=dto.VocabularyTermPermId(code="B", vocabularyCode="V"),
    ))
    assert term.vocabularyCode == "V"

    term.move_after_term("a")
    term.save()
    (update,) = v3.calls[0][1][0]
    previous = serialize(update)["previousTermId"]
    assert previous["isModified"] and previous["value"]["code"] == "A"
    assert previous["value"]["vocabularyCode"] == "V"

    term.move_to_top()
    term.save()
    (update,) = v3.calls[1][1][0]
    top = serialize(update)["previousTermId"]
    assert top["isModified"] and top.get("value") is None


# -- Things ------------------------------------------------------------------------


def test_things_pool_one_search_per_object():
    client = Recorder(get_samples=lambda **kw: [f"child-of-{kw['withParents']}"])
    samples = Things(client, "sample", objects=[
        dto.Sample(identifier=dto.SampleIdentifier(identifier="/A")),
        dto.Sample(identifier=dto.SampleIdentifier(identifier="/B")),
    ], identifier_name="identifier")
    children = samples.get_children()
    assert children is not None and list(children) == ["child-of-/A", "child-of-/B"]


def test_things_navigation_checks_the_entity_kind():
    with pytest.raises(LLPybisError, match="spaces do not have parents"):
        Things(None, "space").get_parents()


def test_experiment_things_list_their_datasets():
    client = Recorder(get_datasets=lambda **kw: [kw["experiment"]])
    experiments = Things(client, "experiment", objects=[
        dto.Experiment(identifier=dto.ExperimentIdentifier(identifier="/L/P/E")),
    ], identifier_name="identifier")
    found = experiments.get_datasets()
    assert found is not None and list(found) == ["/L/P/E"] and found.entity == "dataSet"


# -- server information --------------------------------------------------------------


def test_server_information_reads_like_pybis_and_stays_a_dict():
    info = ServerInformation({
        "api-version": "3.7", "project-samples-enabled": "true",
        "enabled-technologies": "eln-lims, microscopy",
    })
    assert info.api_version == "3.7" and info.project_samples_enabled is True
    assert info.enabled_technologies == ["eln-lims", "microscopy"]
    assert info.is_version_greater_than(3, 6) and not info.is_version_greater_than(3, 7)
    assert info["api-version"] == "3.7"


# -- AFS trees -------------------------------------------------------------------------


class _Afs(AfsClient):
    def __init__(self, listing: list[File] | None = None, contents: dict[str, bytes] | None = None):
        self._max_chunk_size = 4
        self.calls: list[tuple[Any, ...]] = []
        self.listing = listing or []
        self.contents = contents or {}

    def create(self, owner: str, source: str, is_directory: bool = False) -> bool:
        self.calls.append(("create", source))
        return True

    def write(self, owner: str, source: str, data: bytes, offset: int = 0) -> bool:
        self.calls.append(("write", source, offset, data))
        return True

    def list(self, owner: str, source: str, recursively: bool = False) -> list[File]:
        return self.listing

    def read(self, owner: str, source: str, offset: int = 0, limit: int | None = None) -> bytes:
        return self.contents[source][offset:offset + (limit or 0)]


def test_upload_files_keeps_folder_structure_and_chunks(tmp_path: Path):
    (tmp_path / "d" / "empty").mkdir(parents=True)
    (tmp_path / "d" / "f.txt").write_bytes(b"abcdefghij")
    afs = _Afs()
    afs.upload_files("OWNER", "/up", [str(tmp_path / "d")])
    assert afs.calls == [
        ("write", "/up/d/f.txt", 0, b"abcd"),
        ("write", "/up/d/f.txt", 4, b"efgh"),
        ("write", "/up/d/f.txt", 8, b"ij"),
        ("create", "/up/d/empty"),
    ]


def test_download_files_reassembles_chunks(tmp_path: Path):
    afs = _Afs(
        listing=[File("O", "/d", "d", "true"), File("O", "/d/f.txt", "f.txt", "false", "10")],
        contents={"/d/f.txt": b"abcdefghij"},
    )
    afs.download_files("O", "/", tmp_path / "out")
    assert (tmp_path / "out" / "d" / "f.txt").read_bytes() == b"abcdefghij"


def test_download_files_refuses_paths_escaping_the_destination(tmp_path: Path):
    afs = _Afs(listing=[File("O", "/../evil", "evil", "false", "1")], contents={"/../evil": b"x"})
    with pytest.raises(LLPybisError, match="outside"):
        afs.download_files("O", "/", tmp_path / "out")

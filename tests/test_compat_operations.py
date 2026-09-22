"""Deletions, archiving, code generation and id coercion."""

from __future__ import annotations

import pytest

from llpybis._generated import dto
from llpybis.compat.facade import Openbis
from llpybis.compat.operations import OperationsMixin, _entity_kind, _text
from llpybis.serialization import serialize


class Recorder(OperationsMixin):
    """Captures what would be sent, so the payload can be asserted without a server."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple]] = []

        outer = self

        class _V3:
            def __getattr__(self, name: str):
                def record(*args):
                    outer.calls.append((name, args))
                    return []

                return record

        self._v3 = _V3()

    @property  # type: ignore[override]
    def v3(self):
        return self._v3


def test_request_archiving_flags_the_physical_data():
    """A request is an update of the data set's physical-data flag, not a call of its own."""
    recorder = Recorder()
    recorder.request_archiving("20260101-1")

    (name, (updates,)) = recorder.calls[0]
    assert name == "updateDataSets"
    wire = serialize(updates[0])
    assert wire["dataSetId"]["permId"] == "20260101-1"
    assert wire["physicalData"]["isModified"] is True
    assert wire["physicalData"]["value"]["archivingRequested"]["value"] is True


def test_revoking_sets_the_flag_false():
    recorder = Recorder()
    recorder.revoke_request_unarchiving(["a", "b"])
    (_, (updates,)) = recorder.calls[0]
    assert len(updates) == 2
    flag = serialize(updates[0])["physicalData"]["value"]["unarchivingRequested"]
    assert flag["value"] is False


def test_archiving_needs_at_least_one_id():
    with pytest.raises(Exception, match="at least one"):
        Recorder().request_archiving(None)


def test_archive_datasets_passes_remove_flag():
    recorder = Recorder()
    recorder.archive_datasets("X", remove_from_data_store=False)
    (name, (ids, options)) = recorder.calls[0]
    assert name == "archiveDataSets"
    assert serialize(ids[0])["permId"] == "X"
    assert options.getRemoveFromDataStore() is False


@pytest.mark.parametrize(
    "entity,expected",
    [("sample", "SAMPLE"), ("samples", "SAMPLE"), ("object", "SAMPLE"),
     ("experiment", "EXPERIMENT"), ("collection", "EXPERIMENT"), ("dataset", "DATA_SET")],
)
def test_entity_kind_accepts_pybis_spellings(entity: str, expected: str):
    assert _entity_kind(entity).name == expected


def test_id_coercion_picks_identifier_or_permid():
    """pybis takes either in the same argument, so the shape decides."""
    client = Openbis.__new__(Openbis)
    assert isinstance(client.sample_to_sample_id("/S/P/C"), dto.SampleIdentifier)
    assert isinstance(client.sample_to_sample_id("20260101-1"), dto.SamplePermId)
    assert isinstance(client.data_set_to_data_set_id("X"), dto.DataSetPermId)


def test_text_unwraps_nested_ids():
    assert _text(dto.SamplePermId(permId="P")) == "P"
    assert _text(dto.SampleIdentifier(identifier="/A/B")) == "/A/B"
    assert _text("plain") == "plain"


def test_unsupported_methods_explain_themselves():
    """They exist and say why, rather than being an AttributeError."""
    client = Openbis.__new__(Openbis)
    with pytest.raises(NotImplementedError, match="o.afs"):
        client.mount()
    with pytest.raises(NotImplementedError, match="JupyterHub"):
        client.save_token_on_behalf("/tmp")


def test_assign_role_needs_a_subject():
    from llpybis.errors import LLPybisError

    with pytest.raises(LLPybisError, match="person or a group"):
        Recorder().assign_role("ADMIN", space="X")


def test_assign_role_builds_a_creation():
    recorder = Recorder()
    recorder.assign_role("observer", person="alice", space="LAB")
    (name, (creations,)) = recorder.calls[0]
    assert name == "createRoleAssignments"
    wire = serialize(creations[0])
    assert wire["role"] == "OBSERVER"
    assert wire["userId"]["permId"] == "alice"
    assert wire["spaceId"]["permId"] == "LAB"


def test_wrapper_exposes_dto_getters():
    """A wrapped result must still answer getId()/getCode() like the DTO it stands in for."""
    from llpybis.compat.simple_entities import CLASSES

    deletion = CLASSES["deletion"](None, data={"id": "42", "reason": "why"})
    assert deletion.getId() == "42"
    assert deletion.getReason() == "why"

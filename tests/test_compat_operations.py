"""Deletions, archiving, code generation and id coercion."""

from __future__ import annotations

import pytest

from llpybis._generated import dto
from llpybis.compat.facade import Openbis
from llpybis.dto_base import text_of
from llpybis.compat.operations import OperationsMixin, _entity_kind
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
    assert text_of(dto.SamplePermId(permId="P")) == "P"
    assert text_of(dto.SampleIdentifier(identifier="/A/B")) == "/A/B"
    assert text_of("plain") == "plain"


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


class _FakeV3:
    """Records createX calls; searches always come back empty (so _reload no-ops)."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple]] = []

    def __getattr__(self, name: str):
        if name.startswith("search"):
            def search(criteria, fetch_options):
                class _Result:
                    def getObjects(self) -> list:
                        return []

                    def getTotalCount(self) -> int:
                        return 0

                return _Result()

            return search

        def record(*args):
            self.calls.append((name, args))
            return [dto.VocabularyPermId(permId="X")]

        return record


def _client() -> Openbis:
    client = Openbis.__new__(Openbis)
    client.v3 = _FakeV3()
    return client


def test_new_vocabulary_matches_pybis_positional_signature():
    """pybis: new_vocabulary(code, terms, managedInternally=False, chosenFromList=True)."""
    client = _client()
    voc = client.new_vocabulary("MY_VOC", [{"code": "A", "label": "Alpha"}])
    assert voc.code == "MY_VOC"
    assert voc.chosenFromList is True

    voc.save()
    ((method, args),) = client.v3.calls
    assert method == "createVocabularies"
    creation = args[0][0]
    assert creation.getCode() == "MY_VOC"
    (term,) = creation.getTerms()
    assert term.getCode() == "A" and term.getLabel() == "Alpha"


def test_new_vocabulary_with_no_terms_omits_the_terms_field():
    client = _client()
    voc = client.new_vocabulary("MY_VOC", [])
    voc.save()
    creation = client.v3.calls[0][1][0][0]
    assert creation.getTerms() is None


def test_new_vocabulary_rejects_wrong_argument_count():
    client = _client()
    with pytest.raises(TypeError):
        client.new_vocabulary("MY_VOC")
    with pytest.raises(TypeError):
        client.new_vocabulary("MY_VOC", [], 1, 2, 3)


def test_new_term_matches_pybis_positional_signature():
    """pybis: new_term(code, vocabularyCode, label=None, description=None); code uppercased."""
    client = _client()
    term = client.new_term("t1", "my_voc", label="L")
    assert term.code == "t1"
    assert term.vocabularyCode == "MY_VOC"

    term.save()
    ((method, args),) = client.v3.calls
    assert method == "createVocabularyTerms"
    creation = args[0][0]
    assert isinstance(creation.getVocabularyId(), dto.VocabularyPermId)
    assert creation.getVocabularyId().permId == "MY_VOC"


def test_new_term_requires_vocabulary_code():
    client = _client()
    with pytest.raises(TypeError):
        client.new_term("t1")


def test_new_plugin_matches_pybis_positional_signature():
    """pybis: new_plugin(name, pluginType, **kwargs)."""
    client = _client()
    plugin = client.new_plugin("p1", "DYNAMIC_PROPERTY", entityKind="SAMPLE")
    assert plugin.name == "p1"
    assert plugin.pluginType == "DYNAMIC_PROPERTY"
    assert plugin.entityKind == "SAMPLE"


def test_new_plugin_requires_plugin_type():
    client = _client()
    with pytest.raises(TypeError):
        client.new_plugin("p1")


def test_new_property_type_matches_pybis_positional_signature():
    """pybis: new_property_type(code, label, description, dataType, ..., vocabulary=None, ...)."""
    client = _client()
    pt = client.new_property_type("MY_PROP", "Label", "desc", "CONTROLLEDVOCABULARY", vocabulary="my_voc")
    assert pt.code == "MY_PROP" and pt.dataType == "CONTROLLEDVOCABULARY"

    pt.save()
    ((method, args),) = client.v3.calls
    assert method == "createPropertyTypes"
    creation = args[0][0]
    assert isinstance(creation.getVocabularyId(), dto.VocabularyPermId)
    assert creation.getVocabularyId().permId == "my_voc"


def test_new_property_type_requires_label_description_data_type():
    client = _client()
    with pytest.raises(TypeError):
        client.new_property_type("MY_PROP")
    with pytest.raises(TypeError):
        client.new_property_type("MY_PROP", "Label")

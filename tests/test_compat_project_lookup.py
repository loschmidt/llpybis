"""Projects, experiments and samples are found by permId as well as by code or identifier."""

from __future__ import annotations

import pytest

from llpybis.compat import Experiment, Project, Sample, search
from llpybis.compat.base import check_identifier
from llpybis.dto_base import is_code, is_identifier, is_perm_id
from llpybis.errors import LLPybisError
from llpybis.serialization import serialize

PERM_ID = "20240101120000123-45"


class FakeV3:
    def __init__(self) -> None:
        self.criteria = None

    def searchProjects(self, criteria, _fetch_options):
        self.criteria = criteria
        return []


class FakeClient:
    def __init__(self, found=()) -> None:
        self.v3 = FakeV3()
        self.found = list(found)
        self.searches: list[dict] = []

    def things(self, _entity, _result, *_args):
        return self.found

    def get_projects(self, **kwargs):
        self.searches.append(kwargs)
        return self.found

    def get_experiments(self, **kwargs):
        self.searches.append(kwargs)
        return self.found

    def get_samples(self, **kwargs):
        self.searches.append(kwargs)
        return self.found


def conditions(criteria) -> list[tuple[str, str]]:
    wire = serialize(criteria)
    return [
        (c["@type"].rsplit(".", 1)[-1], c["fieldValue"]["value"]) for c in wire["criteria"]
    ]


def test_project_criteria_match_the_perm_id():
    assert conditions(search.build_project_criteria(permId=PERM_ID)) == [
        ("PermIdSearchCriteria", PERM_ID)
    ]


def test_get_projects_forwards_perm_id_to_the_search():
    client = FakeClient()
    Project.search(client, permId=PERM_ID)
    assert conditions(client.v3.criteria) == [("PermIdSearchCriteria", PERM_ID)]


def test_get_projects_without_perm_id_adds_no_perm_id_condition():
    client = FakeClient()
    Project.search(client, space="SP", code="PR")
    names = [c["@type"].rsplit(".", 1)[-1] for c in serialize(client.v3.criteria)["criteria"]]
    assert sorted(names) == ["CodeSearchCriteria", "SpaceSearchCriteria"]


def test_get_project_by_perm_id_searches_by_perm_id_not_code():
    client = FakeClient(found=["the project"])
    assert Project.get_one(client, PERM_ID) == "the project"
    assert client.searches == [{"permId": PERM_ID}]


def test_get_project_by_identifier_still_searches_space_and_code():
    client = FakeClient(found=["the project"])
    Project.get_one(client, "/SP/PR")
    assert client.searches == [{"space": "SP", "code": "PR"}]


def test_get_project_by_bare_code_still_searches_by_code():
    client = FakeClient(found=["the project"])
    Project.get_one(client, "PR")
    assert client.searches == [{"code": "PR"}]


def test_get_project_by_unknown_perm_id_raises():
    with pytest.raises(LLPybisError, match="No such project"):
        Project.get_one(FakeClient(), PERM_ID)


@pytest.mark.parametrize("entity", [Experiment, Sample])
def test_get_experiment_and_sample_by_perm_id_search_by_perm_id(entity):
    client = FakeClient(found=["x"])
    entity.get_one(client, PERM_ID)
    assert client.searches[0]["permId"] == PERM_ID


@pytest.mark.parametrize("text", ["PR", "proj_1", "A1_b2"])
def test_codes_are_alphanumeric_and_underscore(text):
    assert is_code(text)


@pytest.mark.parametrize("text", ["", "/SP/PR", "SP/PR", "PR-1", "A.B", "C:D", PERM_ID, "a b", 5])
def test_anything_else_is_not_a_code(text):
    assert not is_code(text)


@pytest.mark.parametrize("text", [PERM_ID, "20240101120000123-4"])
def test_perm_ids_are_timestamp_dash_sequence(text):
    assert is_perm_id(text)


@pytest.mark.parametrize("text", ["PR", "2024-01-01", "2024010112000012-45", "/SP/PR", PERM_ID + "x", 5])
def test_anything_else_is_not_a_perm_id(text):
    assert not is_perm_id(text)


@pytest.mark.parametrize(
    "level,text",
    [
        ("project", "/SP/PR"),
        ("experiment", "/SP/PR/EX"),
        ("sample", "/OBJ"),
        ("sample", "/SP/OBJ"),
        ("sample", "/SP/PR/OBJ"),
        ("sample", "/SP/PR/BOX:WELL"),
        ("sample", "/SP/BOX:WELL"),
    ],
)
def test_well_formed_identifiers(level, text):
    assert is_identifier(text, level)
    assert is_identifier(text)


@pytest.mark.parametrize(
    "level,text",
    [
        ("project", "/PR"),
        ("project", "/SP/PR/EX"),
        ("experiment", "/SP/EX"),
        ("experiment", "/SP/PR/EX/Y"),
        ("sample", "/SP/PR/X/Y"),
        ("sample", "/SP/PR/"),
        ("sample", "//OBJ"),
        ("sample", "/SP/PR:X/OBJ"),
        ("sample", "/SP/PR/A:B:C"),
        ("sample", "/SP/P-R/OBJ"),
        ("project", "SP/PR"),
        ("project", PERM_ID),
    ],
)
def test_malformed_identifiers(level, text):
    assert not is_identifier(text, level)


def test_check_identifier_raises_on_a_malformed_identifier():
    with pytest.raises(LLPybisError, match="not a valid experiment identifier"):
        check_identifier("experiment", "/SP/EX")

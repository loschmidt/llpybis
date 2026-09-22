"""Caching the session token in ``~/.pybis/<hostname>.token``."""

from __future__ import annotations

import stat
from pathlib import Path

import pytest

from llpybis.compat import Openbis
from llpybis.compat.tokens import (
    delete_token,
    hostname_of,
    read_token,
    token_path_for,
    write_token,
)


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A throwaway home, so a test never touches the developer's real ~/.pybis."""
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
    return tmp_path


def test_path_matches_pybis_layout(home: Path):
    assert token_path_for("openbis.example.org") == home / ".pybis" / "openbis.example.org.token"


def test_hostname_comes_from_the_url():
    assert hostname_of("https://openbis.example.org:8443/x") == "openbis.example.org"
    assert hostname_of("not a url") is None


def test_write_then_read(home: Path):
    write_token("host", "tok-123")
    assert read_token("host") == "tok-123"


def test_token_file_is_private(home: Path):
    """It is a credential: nobody but the owner may read it."""
    path = write_token("host", "tok")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_missing_or_empty_reads_as_none(home: Path):
    assert read_token("absent") is None
    write_token("blank", "")
    assert read_token("blank") is None


def test_delete_is_forgiving(home: Path):
    write_token("host", "tok")
    delete_token("host")
    delete_token("host")  # already gone
    assert read_token("host") is None


def test_client_adopts_a_cached_token_on_construction(home: Path):
    """This is what lets a script skip login() when a valid token is cached."""
    write_token("localhost", "cached-token")
    assert Openbis("https://localhost:6500").token == "cached-token"


def test_an_explicit_token_wins_over_the_cache(home: Path):
    write_token("localhost", "cached-token")
    assert Openbis("https://localhost:6500", token="explicit").token == "explicit"


def test_no_cache_means_no_token(home: Path):
    assert Openbis("https://localhost:6500").token is None


def test_gen_token_path_needs_a_hostname(home: Path):
    client = Openbis("https://localhost:6500")
    assert client.gen_token_path().endswith("/.pybis/localhost.token")


def test_save_token_on_behalf_explains_why_it_is_absent():
    """It chowns the file to a user parsed out of the token - JupyterHub-specific and privileged."""
    client = Openbis.__new__(Openbis)
    with pytest.raises(NotImplementedError, match="JupyterHub"):
        client.save_token_on_behalf("/home/someone")


def test_plain_http_is_refused_without_the_opt_in(home: Path):
    """The session token would cross the network in the clear."""
    with pytest.raises(ValueError, match="always use https"):
        Openbis("http://localhost:6500")


def test_plain_http_is_allowed_when_opted_into(home: Path):
    client = Openbis(
        "http://localhost:6500",
        allow_http_but_do_not_use_this_in_production_and_only_within_safe_networks=True,
    )
    assert client.transport.base_url.startswith("http://")

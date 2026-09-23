"""Caching the session token in ``~/.pybis/<hostname>.token``.

pybis writes the token there when ``login(save_token=True)`` is used and reads it back when an
``Openbis`` is constructed, so an interactive session survives a restart without logging in again.
That behaviour is reproduced here, including the file mode: the token is a credential and the file
is created ``0600``.

``save_token_on_behalf`` is deliberately **not** ported. It exists for JupyterHub: it parses a
username out of the token string, resolves it with ``pwd.getpwnam`` and ``chown``s the file and
the ``~/.pybis`` directory to that user, which only makes sense in a privileged hub process. It
raises with that explanation rather than running privileged operations driven by a token's text.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

FOLDER_NAME = ".pybis"


def hostname_of(url: str) -> str | None:
    return urlparse(url).hostname


def token_path_for(hostname: str, os_home: str | None = None) -> Path:
    """``~/.pybis/<hostname>.token``, the same location pybis uses."""
    home = Path(os_home) if os_home else Path.home()
    return home / FOLDER_NAME / f"{hostname}.token"


def read_token(hostname: str, os_home: str | None = None) -> str | None:
    """The cached token, or ``None`` if there is none or it cannot be read."""
    path = token_path_for(hostname, os_home)
    try:
        token = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return token or None


def write_token(hostname: str, token: str, os_home: str | None = None) -> Path:
    """Cache the token, readable only by its owner."""
    path = token_path_for(hostname, os_home)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(token, encoding="utf-8")
    os.chmod(path, 0o600)
    return path


def delete_token(hostname: str, os_home: str | None = None) -> None:
    token_path_for(hostname, os_home).unlink(missing_ok=True)


class TokenFileMixin:
    """``gen_token_path`` and the save/load behaviour around ``login``."""

    transport: Any
    token: str | None

    @property
    def hostname(self) -> str | None:
        """Host the connection points at; the token file is named after it."""
        return hostname_of(self.transport.base_url)

    def gen_token_path(self, os_home: str | None = None) -> str:
        """Where the session token is cached: ``~/.pybis/<hostname>.token``.

        ``os_home`` overrides the home directory. Raises if the connection has no
        resolvable hostname.
        """
        host = self.hostname
        if host is None:
            raise ValueError("hostname needs to be set before retrieving the token path.")
        return str(token_path_for(host, os_home))

    def _load_cached_token(self) -> None:
        """Adopt a cached token, if one is there. Called during construction."""
        host = self.hostname
        if host is None:
            return
        cached = read_token(host)
        if cached:
            self.token = cached

    def _save_token_to_disk(self, os_home: str | None = None) -> str:
        host = self.hostname
        if host is None or not self.token:
            raise ValueError("Nothing to save: no hostname or no token")
        return str(write_token(host, self.token, os_home))

    def _delete_saved_token(self, os_home: str | None = None) -> None:
        host = self.hostname
        if host is not None:
            delete_token(host, os_home)

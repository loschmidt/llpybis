"""The openBIS V3 API: every wire DTO, and the facade types behind ``o.v3``.

One namespace for the typed API, mirroring the Java client. The DTOs are re-exported here, so
the names are reachable either way::

    from llpybis import v3

    criteria = v3.SampleSearchCriteria()
    criteria.withType().withCode().thatEquals("PROCESS")

    fetch = v3.SampleFetchOptions()
    fetch.withProperties()
    fetch.withParents()

    result = o.v3.searchSamples(criteria, fetch)

``v3.dto`` is the same set under an explicit name, for code that would rather say where a type
came from::

    from llpybis.v3 import dto
    creation = dto.SampleCreation()

:class:`ApplicationServerApi` is the type of ``o.v3`` and :class:`DataStoreServerApi` of
``o.dss`` — useful for annotating a function that takes one::

    def find(api: v3.ApplicationServerApi) -> None: ...

The DTOs come from :mod:`llpybis._generated.dto`, regenerated from the Java sources by
``./gradlew :llpybis:generate``. This package is the stable import path, so callers do not
depend on where the generator writes.
"""

from __future__ import annotations

from ._generated import dto
from ._generated.dto import *  # noqa: F401,F403
from ._generated.dto import __all__ as _DTO_ALL
from .client import ApplicationServerApi, DataStoreServerApi

__all__ = [*_DTO_ALL, "ApplicationServerApi", "DataStoreServerApi", "dto"]

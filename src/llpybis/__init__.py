"""llpybis — an openBIS V3 client generated from the Java DTOs.

The pybis-compatible names are re-exported here, so ``from llpybis import Openbis`` works the way
``from pybis import Openbis`` does.

The typed V3 API lives in :mod:`llpybis.v3` — every wire DTO plus the facade types::

    from llpybis import Openbis, v3

    o = Openbis(url); o.login(user, password)
    criteria = v3.SampleSearchCriteria()
    criteria.withType().withCode().thatEquals("PROCESS")
    o.v3.searchSamples(criteria, v3.SampleFetchOptions())
"""

from __future__ import annotations

import logging

from .afs import AfsClient, File
from .compat import (
    AttrHolder,
    Collection,
    CollectionType,
    DataSet,
    DataSetType,
    EntityType,
    Experiment,
    ExperimentType,
    Object,
    ObjectType,
    Openbis,
    OpenBisObject,
    Project,
    PropertyAssignment,
    PropertyHolder,
    Sample,
    SampleType,
    Space,
    Things,
)
from .errors import (
    ConnectionFailed,
    LLPybisError,
    NotFetchedException,
    NotLoggedIn,
    ServerError,
    TransactionError,
)

# requests (llpybis's HTTP layer) delegates connection/pool logging to urllib3, which emits a
# DEBUG line per request ("Starting new HTTPS connection", the request line, the response
# status) plus its own WARNING-level retry/certificate messages. That is noise for anyone using
# llpybis, not a diagnostic they asked for, so it is raised to ERROR here rather than left for
# every application to silence itself. Anyone who does want it back can lower the level again
# after importing llpybis.
logging.getLogger("urllib3").setLevel(logging.ERROR)

__all__ = [
    "AfsClient",
    "AttrHolder",
    "Collection",
    "CollectionType",
    "ConnectionFailed",
    "DataSet",
    "DataSetType",
    "EntityType",
    "Experiment",
    "ExperimentType",
    "File",
    "LLPybisError",
    "NotFetchedException",
    "NotLoggedIn",
    "Object",
    "ObjectType",
    "Openbis",
    "OpenBisObject",
    "Project",
    "PropertyAssignment",
    "PropertyHolder",
    "Sample",
    "SampleType",
    "ServerError",
    "Space",
    "Things",
    "TransactionError",
]


def __getattr__(name: str) -> object:
    """Names resolved on demand.

    Two groups: the entity classes built from the registry at import time (``Vocabulary``,
    ``Tag``, ``Person``, …), and the generated DTOs, so a caller can annotate with
    ``PropertyAssignment`` or any other wire type without importing anything else.
    :mod:`llpybis.v3` exposes the same DTOs as a namespace, which autocompletes.
    """
    from .compat.simple_entities import CLASSES

    for entity in CLASSES.values():
        if entity.__name__ == name:
            return entity

    from ._generated import dto

    generated = getattr(dto, name, None)
    if generated is not None:
        return generated
    raise AttributeError(f"module 'llpybis' has no attribute {name!r}")

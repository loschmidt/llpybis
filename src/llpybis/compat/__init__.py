"""pybis-compatible surface over the generated V3 client.

Existing pybis code keeps working as a drop-in, while the same objects also expose the typed
generated API. Documented pybis quirks are deliberately *not* reproduced — see the module
docstrings for which and why.
"""

from __future__ import annotations

from .attributes import AttrHolder
from .base import OpenBisObject
from .entity_types import (
    CollectionType,
    DataSetType,
    EntityType,
    ExperimentType,
    ObjectType,
    PropertyAssignment,
    SampleType,
)
from .entities import (
    Collection,
    DataSet,
    Experiment,
    Object,
    Project,
    Sample,
    Space,
)
from .facade import Openbis
from .properties import PropertyHolder, PropertyTypeInfo
from .things import Things

__all__ = [
    "AttrHolder",
    "Collection",
    "CollectionType",
    "DataSetType",
    "EntityType",
    "ExperimentType",
    "ObjectType",
    "SampleType",
    "DataSet",
    "Experiment",
    "Object",
    "OpenBisObject",
    "Openbis",
    "Project",
    "PropertyAssignment",
    "PropertyHolder",
    "PropertyTypeInfo",
    "Sample",
    "Space",
    "Things",
]

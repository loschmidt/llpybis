"""pybis-compatible surface over the generated V3 client.

Existing pybis code keeps working as a drop-in, while the same objects also expose the typed
generated API. Documented pybis quirks are deliberately *not* reproduced — see the module
docstrings for which and why.
"""

from __future__ import annotations

from .attributes import AttrHolder
from .base import OpenBisObject
from .properties import PropertyHolder, PropertyTypeInfo

__all__ = [
    "AttrHolder",
    "OpenBisObject",
    "PropertyHolder",
    "PropertyTypeInfo",
]

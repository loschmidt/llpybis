"""Turning recorded annotation edits into V3 ``RelationshipUpdate`` DTOs.

openBIS stores annotations on the parent<->child **edge**, not on either sample. A
``SampleUpdate`` therefore carries ``relationships``: one ``RelationshipUpdate`` per related
sample, each holding a ``parentAnnotations`` and a ``childAnnotations`` map that label the two
ends of that single edge. The server works out which sample is the parent.

Writing that by hand is about twenty-five lines of nested JSON per call site, which is why
callers ended up hand-building it (``schema_design/schema/data/x_database/obis.py``).
"""

from __future__ import annotations

from typing import Any

from .._generated import dto


def build_relationship_updates(
    pending: dict[Any, dict[str, dict[str, Any]]],
) -> dict[str, Any]:
    """Recorded annotation edits -> ``{related permId: RelationshipUpdate}``.

    ``set`` replaces the whole map for that side, ``add`` merges keys and ``remove`` drops them,
    matching the server's own handling of the action list.
    """
    updates: dict[str, Any] = {}
    for related, sides in pending.items():
        update = dto.RelationshipUpdate()
        for side, edit in sides.items():
            values = _build_map_values(edit)
            if values is None:
                continue
            if side == "parent":
                update.setParentAnnotations(values)
            else:
                update.setChildAnnotations(values)
        updates[str(related)] = update
    return updates


def _build_map_values(edit: dict[str, Any]) -> Any | None:
    values = dto.ListUpdateMapValues()
    touched = False

    if edit.get("set") is not None:
        # A set replaces the map, so it subsumes any add recorded for the same side.
        values.set([{k: v} for k, v in edit["set"].items()])
        touched = True
    elif edit.get("add"):
        for key, value in edit["add"].items():
            values.put(key, value)
        touched = True

    if edit.get("remove"):
        values.remove(list(edit["remove"]))
        touched = True

    return values if touched else None

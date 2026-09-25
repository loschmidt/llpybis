"""Installing a class's own methods onto ``Openbis`` as its pybis-facing surface.

Both :class:`llpybis.compat.simple_entities.Entity` (vocabularies, tags, ...: created purely from
attributes, so one generic ``get_one``/``search``/``new`` serves every subclass) and the richer
entities in :mod:`llpybis.compat.entities` (``Sample``, ``Experiment``, ...: each with its own
bespoke search criteria and constructor) declare their pybis-facing methods on the class itself
and register them the same way — a class knows what it needs on ``Openbis``, rather than that
knowledge living in a separate table an unrelated module reads.
"""

from __future__ import annotations

import inspect
from typing import Any


def unbind(method: Any) -> Any:
    """A classmethod accessed as ``Cls.method`` is already bound to ``Cls`` — installing it
    directly onto ``Openbis`` would call it with the ``Openbis`` instance as its second
    positional argument, ``cls`` never changing. Rewrap it so ``Openbis``'s ``self`` becomes the
    call's first argument, as every other instance method expects. A plain function (a
    ``staticmethod``) is already in that shape; only its *displayed* first parameter name is
    normalized to ``self``, so the stub reads like every other instance method.

    Either way the wrapper carries the original's real ``__signature__`` (parameter names,
    defaults, return type) rather than a generic ``*args, **kwargs`` — stubgen reads
    ``__signature__``, not the wrapper's own bytecode, so the installed method still documents
    each named argument and its concrete return type.
    """
    if not inspect.ismethod(method):
        signature = inspect.signature(method)
        params = list(signature.parameters.values())
        if not params:
            return method
        params[0] = params[0].replace(name="self")

        def passthrough(self: Any, *args: Any, **kwargs: Any) -> Any:
            return method(self, *args, **kwargs)

        passthrough.__name__ = method.__name__
        passthrough.__doc__ = method.__doc__
        passthrough.__signature__ = signature.replace(parameters=params)  # type: ignore[attr-defined]
        return passthrough

    owner, func = method.__self__, method.__func__

    def bound(self: Any, *args: Any, **kwargs: Any) -> Any:
        return func(owner, self, *args, **kwargs)

    bound.__name__ = func.__name__
    bound.__doc__ = func.__doc__
    signature = inspect.signature(func)
    params = list(signature.parameters.values())[1:]  # drop the classmethod's own ``client``
    if params:
        params[0] = params[0].replace(name="self")
    bound.__signature__ = signature.replace(parameters=params)  # type: ignore[attr-defined]
    return bound


def install(
    openbis_cls: type, methods: dict[str, Any], aliases: dict[str, str] | None = None
) -> list[str]:
    """Attach ``methods`` (already ``unbind()``-ed, ready to install as-is) onto ``Openbis``,
    deferring to a hand-written method already there (declared on ``Openbis`` itself or a mixin
    it inherits) — some entities need more than a generic class can provide, e.g. ``get_samples``.
    ``aliases`` additionally points a further name (``get_user``) at one just installed
    (``get_person``).
    """
    installed = []
    for name, method in methods.items():
        if hasattr(openbis_cls, name):
            continue
        setattr(openbis_cls, name, method)
        installed.append(name)
    for alias, target in (aliases or {}).items():
        if not hasattr(openbis_cls, alias) and hasattr(openbis_cls, target):
            setattr(openbis_cls, alias, getattr(openbis_cls, target))
            installed.append(alias)
    return installed

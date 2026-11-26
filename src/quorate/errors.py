"""The one exception a module raises on purpose."""

from __future__ import annotations


class SetupError(Exception):
    """Something the person can fix, said in plain words ("The disk chosen for apps is not there any more.").

    The engine prints it as "! <text>", marks the module as not done and carries on with the modules that do not
    need it. Anything else a module raises is a bug: the engine logs the traceback and says so in one line."""

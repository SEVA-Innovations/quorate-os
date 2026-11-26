"""What a setup module is (blueprint 3.2). One module per file in quorate/modules/; docs/decisions/core.md says how
to write one.

    from quorate.module import Module, SetupError

    class Share(Module):
        id = "share"                       # = file name (with "_" for "-": remote_access.py is "remote-access")
        title = "File share"
        order = 22                         # apply order (blueprint 3.2 lists the numbers)
        editions = CONSUMER                # where it exists (quorate.platform.ALL_EDITIONS by default)
        requires = ("storage",)            # applied first when both are chosen
        optional = True                    # the person can leave it off ...
        default_enabled = False            # ... and it starts off

        def schema(self, ctx): return {"summary": "...", "group": "Storage", "fields": [...]}
        def status(self, ctx): return {...}            # JSON-safe, never secrets
        def apply(self, ctx, choices): ...             # idempotent; ctx.say(...); raise SetupError("plain words")
        def disable(self, ctx): ...                    # an optional module was switched off
        def health(self, ctx): return {"ok": True, "detail": "", "services": [...]}   # for Quorate Heal
        def maintain(self, ctx): ...                   # upkeep, run by Quorate Heal once a day (renewals)
        def actions(self): return {"login": self.login}                 # quorate-setup action share login
        def providers(self, ctx): return {}            # {"identity": obj} to plug into ctx.identity
"""

from __future__ import annotations

from typing import Any, Callable

from quorate.errors import SetupError
from quorate.platform import ALL_EDITIONS

__all__ = ["Module", "SetupError"]


class Module:
    id: str = ""
    title: str = ""
    summary: str = ""              # one sentence; the schema may say it instead
    group: str = "Advanced"        # where the wizard shows it (quorate.schema.GROUPS)
    order: int = 50
    editions = ALL_EDITIONS
    requires: tuple = ()
    optional: bool = False
    default_enabled: bool = True   # for optional modules: on before the person chose

    def schema(self, ctx: Any) -> dict:
        """The form (blueprint 3.3): {"summary", "group", "fields": [...]}; the engine fills in id, title, optional
        and default_enabled (the schema may set default_enabled per edition)."""
        return {"fields": []}

    def status(self, ctx: Any) -> dict:
        """What the Control Center shows. JSON-safe. Never secrets. Must not change anything."""
        return {}

    def apply(self, ctx: Any, choices: dict) -> None:
        """Make the system match the choices (already checked against schema()). Idempotent: Apply is pressed
        again after every change. Say each step with ctx.say(); raise SetupError("plain words") to stop."""

    def disable(self, ctx: Any) -> None:
        """An optional module that was on is switched off: undo what apply() turned on (keep the person's data)."""

    def health(self, ctx: Any) -> dict | None:
        """For Quorate Heal (every 2 minutes, as root): {"ok": bool, "detail": str, "services": [{"name", "ok",
        "detail", "unit"?}], "public": {...}?}. A failed service with a "unit" is restarted by Heal (rate
        limited). "public" goes into /run/quorate/summary.json, which every user can read: nothing secret. Must be
        quick (seconds) and need no network. None: nothing to check."""
        return None

    def maintain(self, ctx: Any) -> None:
        """Upkeep Quorate Heal runs about once a day while the module is on (e.g. renew a certificate before it
        ends). Quiet unless it changes something; raise SetupError("plain words") on a problem."""

    def actions(self) -> dict[str, Callable[[Any, dict], dict]]:
        """Buttons in the form (field type "action"): name -> callable(ctx, payload) returning one JSON object."""
        return {}

    def providers(self, ctx: Any) -> dict[str, Any]:
        """Services this module provides to the others while it is enabled, e.g. {"identity": provider}."""
        return {}

    def __repr__(self) -> str:
        return f"<module {self.id}>"

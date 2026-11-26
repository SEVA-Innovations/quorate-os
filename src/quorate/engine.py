"""Module discovery, ordering, and the four things the Control Center asks for: schema, status, apply, action.

Discovery imports every file in quorate/modules/ (not starting with "_"), keeps the Module subclasses defined
there whose `editions` include this one, and orders them by `requires` first, then `order`, then id. A file that
fails to import is reported under "broken" and the others carry on.
"""

from __future__ import annotations

import fcntl
import importlib.util
import json
import sys
import time
import traceback
from pathlib import Path
from typing import Any, Iterable

from quorate import paths, schema as sch
from quorate.context import Context
from quorate.errors import SetupError
from quorate.module import Module

MODULES_DIR = Path(__file__).resolve().parent / "modules"


# ---------------------------------------------------------------------------------------------------- discovery
def load_modules(directory: Path = MODULES_DIR) -> tuple[list[Module], dict[str, str]]:
    """(every module, in no particular order; {file: error} for files that failed to import)."""
    found: list[Module] = []
    broken: dict[str, str] = {}
    for path in sorted(directory.glob("*.py")):
        if path.name.startswith("_"):
            continue
        name = f"quorate.modules.{path.stem}"
        try:
            if name in sys.modules:
                mod = sys.modules[name]
            else:
                spec = importlib.util.spec_from_file_location(name, path)
                assert spec and spec.loader
                mod = importlib.util.module_from_spec(spec)
                sys.modules[name] = mod
                spec.loader.exec_module(mod)
            classes = [obj for obj in vars(mod).values() if isinstance(obj, type) and issubclass(obj, Module)
                       and obj is not Module and obj.__module__ == name]
            if len(classes) != 1:
                raise ValueError(f"defines {len(classes)} Module classes (one per file)")
            module = classes[0]()
            if module.id.replace("-", "_") != path.stem:
                raise ValueError(f"id {module.id!r} does not match the file name")
            found.append(module)
        except Exception as exc:  # noqa: BLE001 - one broken module must not stop the others
            sys.modules.pop(name, None)
            broken[path.name] = f"{type(exc).__name__}: {exc}"
    return found, broken


def ordered(modules: Iterable[Module]) -> list[Module]:
    """By `requires` (a required module comes first), then `order`, then id. Unknown requirements are ignored
    (that module is not in this edition); a cycle is broken by `order`."""
    pending = sorted(modules, key=lambda m: (m.order, m.id))
    ids = {m.id for m in pending}
    done: list[Module] = []
    placed: set[str] = set()
    while pending:
        for m in pending:
            if all(r in placed or r not in ids for r in m.requires):
                break
        else:
            m = pending[0]
        pending.remove(m)
        done.append(m)
        placed.add(m.id)
    return done


def for_edition(modules: Iterable[Module], edition: str) -> list[Module]:
    return ordered(m for m in modules if edition in m.editions)


# ------------------------------------------------------------------------------------------------------- engine
class Engine:
    def __init__(self, ctx: Context, modules: list[Module] | None = None, broken: dict | None = None) -> None:
        self.ctx = ctx
        if modules is None:
            every, found_broken = load_modules()
            modules = every
            broken = {**found_broken, **(broken or {})}
        self.modules = for_edition(modules, ctx.edition)
        self.by_id = {m.id: m for m in self.modules}
        self.broken = dict(broken or {})
        self._schemas: dict[str, dict] = {}
        self._provided: dict[str, str] = {}          # provider kind -> the module that registered it
        self._register_providers()

    # -------------------------------------------------------------------------------------------- helpers
    def module(self, module_id: str) -> Module:
        module = self.by_id.get(module_id)
        if module is None:
            raise SetupError(f"There is no setup part called {module_id!r} in this edition.")
        return module

    def view(self, module: Module) -> Context:
        return self.ctx.scoped(module.id)

    def schema_of(self, module: Module) -> dict:
        if module.id not in self._schemas:
            body = module.schema(self.view(module)) or {}
            full = {"id": module.id, "title": module.title, "summary": module.summary, "group": module.group,
                    "optional": module.optional, "default_enabled": module.default_enabled, "order": module.order,
                    "requires": list(module.requires), "fields": []}
            full.update(body)
            full["id"], full["title"] = module.id, module.title
            self._schemas[module.id] = full
        return self._schemas[module.id]

    def enabled(self, module: Module) -> bool:
        if not module.optional:
            return True
        state = self.ctx.store.state(module.id)
        if "enabled" in state:
            return bool(state["enabled"])
        try:
            return bool(self.schema_of(module).get("default_enabled", module.default_enabled))
        except Exception:  # noqa: BLE001
            return bool(module.default_enabled)

    def _register_providers(self) -> None:
        for module in self.modules:
            if self.enabled(module):
                self._provide(module, self.view(module))

    def _provide(self, module: Module, view: Context) -> None:
        try:
            for kind, obj in (module.providers(view) or {}).items():
                self.ctx.provide(kind, obj)
                self._provided[kind] = module.id
        except Exception as exc:  # noqa: BLE001
            self.broken[f"{module.id}.providers"] = f"{type(exc).__name__}: {exc}"

    def _unprovide(self, module: Module) -> None:
        """A module switched off takes its providers with it (an app asking for single sign-on then keeps its own
        logins; the firewall falls back to the plain one)."""
        for kind in [k for k, owner in self._provided.items() if owner == module.id]:
            self.ctx.unprovide(kind)
            del self._provided[kind]

    # -------------------------------------------------------------------------------------------- schema
    def schema(self) -> dict:
        out = []
        for module in self.modules:
            try:
                s = dict(self.schema_of(module))
            except Exception as exc:  # noqa: BLE001
                s = {"id": module.id, "title": module.title, "error": f"{type(exc).__name__}: {exc}", "fields": []}
            s["enabled"] = self.enabled(module)
            s["values"] = self.ctx.store.config(module.id)
            out.append(s)
        return {"edition": self.ctx.edition, "groups": list(sch.GROUPS), "modules": out}

    # -------------------------------------------------------------------------------------------- status
    def status(self) -> dict:
        from quorate import __version__
        ctx = self.ctx
        modules: dict[str, Any] = {}
        state: dict[str, Any] = {}
        for module in self.modules:
            try:
                modules[module.id] = module.status(self.view(module)) or {}
            except Exception as exc:  # noqa: BLE001 - one module must not break the page
                modules[module.id] = {"error": f"{type(exc).__name__}: {exc}"}
            saved = ctx.store.state(module.id)
            state[module.id] = {"title": module.title, "enabled": self.enabled(module), "optional": module.optional,
                                "applied_at": saved.get("applied_at"), "ok": saved.get("ok"),
                                "error": saved.get("error")}
        return {
            "version": __version__,
            **ctx.platform.as_dict(),
            "hardware": ctx.hardware,
            "hostname": ctx.hostname(),
            "domain": ctx.domain,
            "done": ctx.exists(f"{paths.STATE_DIR}/setup-done"),
            "modules": modules,
            "state": state,
            "broken": self.broken,
            "health": ctx.read_json(paths.SUMMARY_JSON),
        }

    # -------------------------------------------------------------------------------------------- action
    def action(self, module_id: str, name: str, payload: dict | None) -> dict:
        module = self.module(module_id)
        actions = module.actions() or {}
        if name not in actions:
            raise SetupError(f"{module.title} has no action called {name!r}.")
        self.ctx.set_current_module(module.id)
        try:
            result = actions[name](self.view(module), payload or {})
        finally:
            self.ctx.set_current_module(None)
        return result if isinstance(result, dict) else {"result": result}

    # -------------------------------------------------------------------------------------------- apply
    def plan(self, request: dict, only: list[str] | None) -> list[Module]:
        if not only:
            return list(self.modules)
        wanted = set()
        for module_id in only:
            wanted.add(self.module(module_id).id)
        # A module needs the ones it requires: they come along when they were never set up.
        changed = True
        while changed:
            changed = False
            for module_id in list(wanted):
                for req in self.by_id[module_id].requires:
                    if req in self.by_id and req not in wanted and not self.ctx.store.state(req).get("applied_at"):
                        wanted.add(req)
                        changed = True
        return [m for m in self.modules if m.id in wanted]

    def apply(self, request: dict, only: list[str] | None = None) -> bool:
        """Apply the request {"user": ..., "modules": {id: choices}}; True when every module finished. Prints the
        streamed lines (» step, ! problem, · detail); the caller prints DONE or FAILED."""
        ctx = self.ctx
        ctx.user = str(request.get("user") or ctx.user or ctx.store.data.get("user") or "") or None
        given = request.get("modules") or {}
        if not isinstance(given, dict):
            raise SetupError("The request needs a 'modules' object.")
        unknown = [k for k in given if k not in self.by_id]
        for module_id in unknown:
            ctx.warn(f"Skipped {module_id}: not a setup part of this edition")
        plan = self.plan(request, only)
        failed: list[str] = []
        ctx.set_applying(True)
        try:
            return self._apply_plan(plan, given, failed, only)
        finally:
            ctx.set_applying(False)
            # R1-004: a change that could cut the server off (network, firewall) is kept or undone from here: its
            # countdown starts now that the whole apply is over, so the undo never fires in the middle of a setup
            from quorate.modules import _safechange
            _safechange.arm_waiting(ctx)

    def _apply_plan(self, plan: list[Module], given: dict, failed: list[str], only: list[str] | None) -> bool:
        ctx = self.ctx
        for module in plan:
            ctx.set_current_module(module.id)
            try:
                self._apply_one(module, given.get(module.id), failed)
            finally:
                ctx.set_current_module(None)
        commits = (("gateway", ctx.gateway.commit), ("firewall", getattr(ctx.firewall, "commit", None)),
                   ("identity", ctx.identity.commit),
                   # the compliance counts follow what the modules claim after this apply (R1-005)
                   ("compliance", getattr(ctx.provider("claims"), "commit", None)))
        for name, commit in [(n, c) for n, c in commits if c is not None]:
            try:
                commit()
            except SetupError as exc:
                ctx.warn(str(exc))
                failed.append(name)
            except Exception as exc:  # noqa: BLE001 - a bug: say so, still save what was done
                ctx.warn(f"The {name} step went wrong inside Quorate ({type(exc).__name__}: {exc}); the details "
                         f"are in {paths.SETUP_LOG}")
                for line in traceback.format_exception(type(exc), exc, exc.__traceback__):
                    ctx.log(line.rstrip())
                failed.append(name)
        ctx.store.data["applied_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        if ctx.user:
            ctx.store.data["user"] = ctx.user
        ctx.store.save()
        if not failed and (not only or self.all_set_up()):
            ctx.mkdir(paths.STATE_DIR)
            ctx.path(f"{paths.STATE_DIR}/setup-done").touch()
        return not failed

    def all_set_up(self) -> bool:
        """Every module that is on has been applied and its last apply worked (so a wizard that applies the parts
        one by one with --only also finishes the first setup)."""
        for module in self.modules:
            if not self.enabled(module):
                continue
            state = self.ctx.store.state(module.id)
            if not state.get("applied_at") or state.get("ok") is False:
                return False
        return True

    def _apply_one(self, module: Module, given: dict | None, failed: list[str]) -> None:
        ctx = self.ctx
        view = self.view(module)
        state = ctx.store.state(module.id)
        was_enabled = self.enabled(module)
        if given is not None and not isinstance(given, dict):
            ctx.warn(f"Skipped {module.title}: its choices must be an object")
            failed.append(module.id)
            return
        want = True if not module.optional else (bool(given["enabled"]) if given and "enabled" in given
                                                 else was_enabled)
        if not want:
            if state.get("enabled") or (was_enabled and state.get("applied_at")):
                ctx.say(f"{module.title}: switching off")
                try:
                    module.disable(view)
                except SetupError as exc:
                    ctx.warn(f"{module.title}: {exc}")
                    failed.append(module.id)
                    return
                except Exception as exc:  # noqa: BLE001
                    self._bug(module, exc)
                    failed.append(module.id)
                    return
                ctx.gateway.drop(module.id)
            self._unprovide(module)
            state.update(enabled=False, ok=True, error=None)
            return
        blocked = [r for r in module.requires if r in failed]
        if blocked:
            ctx.warn(f"Skipped {module.title}: {', '.join(self.by_id[r].title for r in blocked)} did not finish")
            failed.append(module.id)
            return
        saved = dict(ctx.store.config(module.id))
        choices = {**saved, **{k: v for k, v in (given or {}).items() if k != "enabled"}}
        ctx.say(module.title)
        try:
            form = self.schema_of(module)
            checked = sch.validate(form, choices)
            view._previous = saved
            view._config = sch.sanitize(form, checked)
            ctx.gateway.begin(module.id)
            module.apply(view, checked)
        except SetupError as exc:
            ctx.gateway.rollback(module.id)
            ctx.warn(f"{module.title}: {exc}")
            state.update(enabled=True, ok=False, error=str(exc))
            failed.append(module.id)
            return
        except Exception as exc:  # noqa: BLE001 - a bug in a module: say so, keep going
            ctx.gateway.rollback(module.id)
            self._bug(module, exc)
            state.update(enabled=True, ok=False, error=f"{type(exc).__name__}: {exc}")
            failed.append(module.id)
            return
        ctx.store.data["modules"][module.id] = sch.sanitize(form, view._config)
        state.update(enabled=True, ok=True, error=None, applied_at=time.strftime("%Y-%m-%d %H:%M:%S"))
        if module.optional and not was_enabled:
            self._provide(module, view)

    def _bug(self, module: Module, exc: Exception) -> None:
        self.ctx.warn(f"{module.title}: something went wrong inside Quorate ({type(exc).__name__}: {exc}); "
                      f"the details are in {paths.SETUP_LOG}")
        for line in traceback.format_exception(type(exc), exc, exc.__traceback__):
            for part in line.rstrip().splitlines():
                self.ctx.log(part)

    # -------------------------------------------------------------------------------------------- health
    def health(self) -> dict[str, dict]:
        """{module id: health dict} for every enabled module that has a health() check."""
        out = {}
        for module in self.modules:
            if not self.enabled(module) or not self.ctx.store.state(module.id).get("applied_at"):
                continue
            try:
                result = module.health(self.view(module))
            except Exception as exc:  # noqa: BLE001
                result = {"ok": False, "detail": f"the check failed: {type(exc).__name__}: {exc}", "services": []}
            if result is not None:
                result.setdefault("ok", True)
                result.setdefault("detail", "")
                result.setdefault("services", [])
                out[module.id] = result
        return out


    def maintain(self) -> list[str]:
        """Every enabled, set-up module's maintain(); the problems, as lines."""
        problems = []
        for module in self.modules:
            if not self.enabled(module) or not self.ctx.store.state(module.id).get("applied_at"):
                continue
            self.ctx.set_current_module(module.id)
            try:
                module.maintain(self.view(module))
            except SetupError as exc:
                problems.append(f"{module.title}: {exc}")
            except Exception as exc:  # noqa: BLE001
                problems.append(f"{module.title}: upkeep failed ({type(exc).__name__}: {exc})")
            finally:
                self.ctx.set_current_module(None)
        try:
            self.ctx.gateway.commit()
        except SetupError as exc:
            problems.append(str(exc))
        return problems


# --------------------------------------------------------------------------------------------------------- lock
class Lock:
    """One apply at a time (/run/quorate/setup.lock)."""

    def __init__(self, ctx: Context) -> None:
        self.path = ctx.path(paths.SETUP_LOCK)
        self.fh: Any = None

    def __enter__(self) -> Lock:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.fh = open(self.path, "w")
        try:
            fcntl.flock(self.fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.fh.close()
            raise SetupError("Another setup is running; wait for it to finish, then try again.") from None
        return self

    def __exit__(self, *exc: Any) -> None:
        if self.fh:
            fcntl.flock(self.fh, fcntl.LOCK_UN)
            self.fh.close()


def dumps(data: Any) -> str:
    return json.dumps(data, default=str)

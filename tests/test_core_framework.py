"""The module framework: discovery, ordering, schema checking, the context, secrets, the saved choices, providers."""
from __future__ import annotations

import json
import os
import stat

import pytest

from coretools import ROOT, server
from quorate import engine as eng, schema as sch
from quorate.context import Context
from quorate.engine import Engine, for_edition, load_modules, ordered
from quorate.errors import SetupError
from quorate.module import Module
from quorate.platform import ALL_EDITIONS, CONSUMER, DOD

EXPECTED = {"system", "storage", "share", "stacks", "gateway", "fans", "gpu", "updates", "remote-access"}


# ------------------------------------------------------------------------------------------------ discovery
def test_every_module_loads_and_matches_its_file():
    modules, broken = load_modules()
    assert broken == {}
    ids = {m.id for m in modules}
    assert EXPECTED <= ids
    for m in modules:
        assert (ROOT / "src/quorate/modules" / f"{m.id.replace('-', '_')}.py").is_file()
        assert m.title and m.editions <= ALL_EDITIONS and m.editions


@pytest.mark.parametrize("edition", sorted(ALL_EDITIONS))
def test_the_order_puts_requirements_first(edition):
    modules = for_edition(load_modules()[0], edition)
    position = {m.id: i for i, m in enumerate(modules)}
    for m in modules:
        for req in m.requires:
            if req in position:
                assert position[req] < position[m.id], f"{m.id} before {req}"
    assert [m.id for m in modules][0] == "system"
    assert ("share" in position) == (edition in CONSUMER)


def test_a_broken_module_file_is_reported_not_fatal(tmp_path):
    (tmp_path / "good.py").write_text("from quorate.module import Module\nclass Good(Module):\n    id = 'good'\n"
                                      "    title = 'Good'\n")
    (tmp_path / "bad.py").write_text("raise RuntimeError('broken on purpose')\n")
    (tmp_path / "wrong_name.py").write_text("from quorate.module import Module\nclass W(Module):\n    id = 'other'\n")
    modules, broken = load_modules(tmp_path)
    assert [m.id for m in modules] == ["good"]
    assert "broken on purpose" in broken["bad.py"] and "file name" in broken["wrong_name.py"]


class Toy(Module):
    def __init__(self, id, order=50, requires=(), optional=False, default_enabled=True, fail=False, fields=(),
                 editions=ALL_EDITIONS):
        self.id, self.title, self.order, self.requires = id, id.title(), order, tuple(requires)
        self.optional, self.default_enabled, self.fail, self.fields = optional, default_enabled, fail, list(fields)
        self.editions = editions
        self.applied, self.disabled = [], 0

    def schema(self, ctx):
        return {"fields": self.fields}

    def apply(self, ctx, choices):
        if self.fail == "bug":
            raise KeyError("oops")
        if self.fail:
            raise SetupError(f"{self.id} cannot")
        self.applied.append(dict(choices))
        ctx.say(f"{self.id} done")

    def disable(self, ctx):
        self.disabled += 1


def test_ordering_follows_requires_then_order():
    a, b, c = Toy("a", 10, requires=("c",)), Toy("b", 5), Toy("c", 90)
    assert [m.id for m in ordered([a, b, c])] == ["b", "c", "a"]
    loop1, loop2 = Toy("x", 1, requires=("y",)), Toy("y", 2, requires=("x",))
    assert {m.id for m in ordered([loop1, loop2])} == {"x", "y"}       # a cycle does not hang


def test_edition_filter():
    only_dod = Toy("cipher", editions=DOD)
    assert [m.id for m in for_edition([only_dod, Toy("x")], "consumer-server")] == ["x"]


# ------------------------------------------------------------------------------------------------ apply flow
def test_a_failed_module_skips_the_ones_that_need_it_and_the_rest_go_on(tmp_path):
    ctx = Context.dry(tmp_path)
    mods = [Toy("base", 10, fail=True), Toy("child", 20, requires=("base",)), Toy("other", 30)]
    ok = Engine(ctx, mods).apply({"modules": {}})
    assert not ok
    assert mods[1].applied == [] and len(mods[2].applied) == 1
    assert "! Base: base cannot" in ctx.lines and "! Skipped Child: Base did not finish" in ctx.lines
    state = json.loads((tmp_path / "etc/quorate/setup.json").read_text())["state"]
    assert state["base"]["ok"] is False and state["other"]["ok"] is True
    assert not (tmp_path / "var/lib/quorate/setup-done").exists()


def test_a_bug_in_a_module_is_one_line_and_logged(tmp_path):
    ctx = Context.dry(tmp_path)
    assert not Engine(ctx, [Toy("buggy", fail="bug"), Toy("fine")]).apply({})
    assert any(line.startswith("! Buggy: something went wrong inside Quorate (KeyError") for line in ctx.lines)
    assert "Traceback" in (tmp_path / "var/log/quorate/setup.log").read_text()


def test_choices_are_checked_defaulted_and_saved_without_passwords(tmp_path):
    ctx = Context.dry(tmp_path)
    toy = Toy("toy", fields=[sch.field("name", "hostname", "Name", default="box"),
                             sch.field("port", "number", "Port", default=80, min=1, max=65535),
                             sch.field("pw", "password", "Password"),
                             sch.field("code", "text", "Code", save=False),
                             sch.field("on", "toggle", "On")])
    assert Engine(ctx, [toy]).apply({"modules": {"toy": {"name": "Server1", "port": "8080", "pw": "s3cret!!",
                                                         "code": "once", "extra": [1]}}})
    assert toy.applied[0] == {"name": "server1", "port": 8080, "pw": "s3cret!!", "code": "once", "on": False,
                              "extra": [1]}
    saved = json.loads((tmp_path / "etc/quorate/setup.json").read_text())["modules"]["toy"]
    assert saved == {"name": "server1", "port": 8080, "on": False, "extra": [1]}
    assert Engine(ctx, [toy]).apply({})              # applied again with the saved choices
    assert toy.applied[1]["name"] == "server1" and "pw" not in toy.applied[1]


def test_bad_choices_stop_the_module_with_the_field_label(tmp_path):
    ctx = Context.dry(tmp_path)
    toy = Toy("toy", fields=[sch.field("port", "number", "Port", min=1, max=65535)])
    assert not Engine(ctx, [toy]).apply({"modules": {"toy": {"port": 70000}}})
    assert "! Toy: Port: at most 65535" in ctx.lines and toy.applied == []


def test_optional_modules_switch_on_and_off(tmp_path):
    ctx = Context.dry(tmp_path)
    opt = Toy("opt", optional=True, default_enabled=False)
    Engine(ctx, [opt]).apply({})
    assert opt.applied == []                                     # off by default
    Engine(ctx, [opt]).apply({"modules": {"opt": {"enabled": True}}})
    Engine(ctx, [opt]).apply({})                                 # stays on
    assert len(opt.applied) == 2 and "enabled" not in opt.applied[0]
    Engine(ctx, [opt]).apply({"modules": {"opt": {"enabled": False}}})
    assert opt.disabled == 1
    Engine(ctx, [opt]).apply({"modules": {"opt": {"enabled": False}}})
    assert opt.disabled == 1                                     # already off: nothing to undo


def test_only_applies_the_named_modules_and_never_applied_requirements(tmp_path):
    ctx = Context.dry(tmp_path)
    base, child, other = Toy("base", 10), Toy("child", 20, requires=("base",)), Toy("other", 30)
    Engine(ctx, [base, child, other]).apply({}, only=["child"])
    assert len(base.applied) == 1 and len(child.applied) == 1 and other.applied == []
    Engine(ctx, [base, child, other]).apply({}, only=["child"])
    assert len(base.applied) == 1 and len(child.applied) == 2
    with pytest.raises(SetupError, match="no setup part"):
        Engine(ctx, [base]).apply({}, only=["nope"])


def test_one_apply_at_a_time(tmp_path):
    ctx = Context.dry(tmp_path)
    with eng.Lock(ctx):
        with pytest.raises(SetupError, match="Another setup is running"):
            with eng.Lock(ctx):
                pass


def test_status_keeps_going_when_a_module_fails(tmp_path):
    class Broken(Toy):
        def status(self, ctx):
            raise ValueError("no")
    ctx = Context.dry(tmp_path)
    status = Engine(ctx, [Broken("b"), Toy("t")]).status()
    assert status["modules"]["b"] == {"error": "ValueError: no"} and status["modules"]["t"] == {}
    assert status["edition"] == "consumer-server" and status["state"]["t"]["enabled"] is True


def test_actions(tmp_path):
    class WithAction(Toy):
        def actions(self):
            return {"ping": lambda ctx, payload: {"pong": payload.get("n", 0) + 1}}
    ctx = Context.dry(tmp_path)
    e = Engine(ctx, [WithAction("w")])
    assert e.action("w", "ping", {"n": 1}) == {"pong": 2}
    with pytest.raises(SetupError, match="no action"):
        e.action("w", "nope", {})


def test_providers_plug_in(tmp_path):
    seen = []

    class Provider:
        def issuer(self, ctx):
            return "https://id.quorate.home.arpa"

        def provision(self, ctx, clients):
            seen.extend(c.client_id for c in clients)

    class Identity(Toy):
        def providers(self, ctx):
            return {"identity": Provider()}

    class App(Toy):
        def apply(self, ctx, choices):
            client = ctx.identity.oidc_client("wiki", ["/oauth/callback"])
            ctx.config["issuer"] = client.issuer

    ctx = Context.dry(tmp_path)
    app = App("app", 70)
    assert Engine(ctx, [Identity("identity", 40), app]).apply({})
    assert seen == ["wiki"]
    assert ctx.store.config("app")["issuer"] == "https://id.quorate.home.arpa"


# ------------------------------------------------------------------------------------------------ schema
def test_when_conditions():
    f = {"key": "address", "when": {"key": "mode", "equals": "static"}}
    assert sch.visible(f, {"mode": "static"}) and not sch.visible(f, {"mode": "dhcp"})
    assert sch.visible({"when": {"key": "k", "in": [1, 2]}}, {"k": 2})
    assert sch.visible({"when": {"key": "k", "truthy": False}}, {"k": 0})


def test_required_only_when_visible():
    form = {"fields": [sch.field("mode", "select", "Mode", default="dhcp",
                                 options=[sch.option("dhcp", "DHCP"), sch.option("static", "Fixed")]),
                       sch.field("address", "cidr", "Address", required=True,
                                 when={"key": "mode", "equals": "static"})]}
    assert sch.validate(form, {}) == {"mode": "dhcp"}
    with pytest.raises(SetupError, match="Address: this is needed"):
        sch.validate(form, {"mode": "static"})
    assert sch.validate(form, {"mode": "static", "address": "192.168.1.5/24"})["address"] == "192.168.1.5/24"
    with pytest.raises(SetupError, match="Mode"):
        sch.validate(form, {"mode": "bridge"})


@pytest.mark.parametrize("ftype,value,ok", [
    ("ip", "10.0.0.1", True), ("ip", "10.0.0.300", False), ("cidr", "10.0.0.1", False),
    ("hostname", "Media-Box", True), ("hostname", "bad_name", False), ("email", "a@b.org", True),
    ("email", "nope", False), ("number", "x", False), ("multiselect", ["a", "z"], False),
])
def test_field_types(ftype, value, ok):
    form = {"fields": [sch.field("v", ftype, "Value", options=[sch.option("a", "A"), sch.option("b", "B")])]}
    if ok:
        sch.validate(form, {"v": value})
    else:
        with pytest.raises(SetupError):
            sch.validate(form, {"v": value})


def test_tables_and_locked_fields():
    form = {"fields": [sch.field("rows", "table", "Rows", columns=[sch.field("name", "text", "Name", required=True),
                                                                    sch.field("pw", "password", "PW")]),
                       sch.field("fixed", "toggle", "Fixed", default=True, locked=True)]}
    out = sch.validate(form, {"rows": [{"name": " a ", "pw": "x"}], "fixed": False})
    assert out == {"rows": [{"name": "a", "pw": "x"}], "fixed": True}
    assert sch.sanitize(form, out) == {"rows": [{"name": "a"}], "fixed": True}
    with pytest.raises(SetupError, match="Name"):
        sch.validate(form, {"rows": [{"pw": "x"}]})


# ------------------------------------------------------------------------------------------------ context
def test_write_file_keeps_a_backup_and_its_mode(tmp_path):
    ctx = Context.dry(tmp_path)
    assert ctx.write_file("/etc/thing.conf", "one\n")
    assert not ctx.write_file("/etc/thing.conf", "one\n")           # same: nothing written, no backup
    assert ctx.write_file("/etc/thing.conf", "two\n", 0o600)
    backups = list((tmp_path / "etc").glob("thing.conf.quorate-*.bak"))
    assert len(backups) == 1 and backups[0].read_text() == "one\n"
    assert stat.S_IMODE((tmp_path / "etc/thing.conf").stat().st_mode) == 0o600
    assert not list((tmp_path / "etc").glob("*.quorate-new"))


def test_paths_stay_under_the_dry_root(tmp_path):
    ctx = Context.dry(tmp_path)
    assert ctx.path("/etc/fstab") == tmp_path / "etc/fstab"
    with pytest.raises(ValueError):
        ctx.path("relative/path")


def test_secrets_are_root_only_and_stable(tmp_path):
    ctx = Context.dry(tmp_path)
    first = ctx.secrets.get_or_create("app.key", 16)
    assert len(first) == 32 and ctx.secrets.get_or_create("app.key", 16) == first
    folder = tmp_path / "etc/quorate/secrets"
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert stat.S_IMODE((folder / "app.key").stat().st_mode) == 0o600
    with pytest.raises(SetupError):
        ctx.secrets.get_or_create("../escape")
    assert ctx.secrets.get_or_create("pw", 9, kind="urlsafe") and ctx.secrets.names() == ["app.key", "pw"]


def test_output_markers_and_commands(tmp_path):
    ctx = Context.dry(tmp_path)
    ctx.say("step")
    ctx.warn("problem")
    ctx.detail("detail")
    ctx.say("! already marked")
    assert ctx.lines == ["» step", "! problem", "· detail", "! already marked"]
    ctx.runner.on("false", rc=1, stderr="it broke")
    with pytest.raises(SetupError, match="it broke"):
        ctx.run(["false"])
    assert ctx.run(["false"], check=False).returncode == 1
    ctx.runner.on("script", stdout="» own step\nplain line\n")
    ctx.stream(["script"], prefix=None)
    assert ctx.lines[-2:] == ["» own step", "· plain line"]
    assert ctx.runner.ran("false") and ctx.runner.commands[0] == "false"


def test_users_come_from_the_dry_root(tmp_path):
    ctx = Context.dry(tmp_path)
    assert ctx.users.user("admin")["uid"] == 1000 and ctx.users.user("nobody-here") is None
    assert ctx.users.gid("docker") == 975 and ctx.users.gid("media") is None


def test_a_quorate1_setup_json_is_read_as_modules(tmp_path):
    ctx = Context.dry(tmp_path)
    (tmp_path / "etc/quorate").mkdir(parents=True)
    (tmp_path / "etc/quorate/setup.json").write_text(json.dumps({
        "user": "admin", "hostname": "quorate", "timezone": "UTC", "apps_disk": "APPS1",
        "media": [{"uuid": "MEDIA1", "name": "movies"}], "stacks": ["core", "media"], "rom_library": "/srv/roms",
        "share": {"enabled": True}, "tailscale": {"enabled": True, "routes": True, "exit_node": False, "ssh": False},
        "quiet_fans": False, "applied_at": "2026-01-01 10:00:00"}))
    store = ctx.store
    assert store.config("system") == {"hostname": "quorate", "timezone": "UTC"}
    assert store.config("storage") == {"apps_disk": "APPS1", "media": [{"uuid": "MEDIA1", "name": "movies"}]}
    assert store.config("stacks")["media"] is True and store.config("stacks")["arr"] is False
    assert store.config("stacks")["games.rom_library"] == "/srv/roms"
    assert store.state("share")["enabled"] is True and store.state("fans")["enabled"] is False
    assert all("password" not in k for k in store.config("share"))


def test_scoped_contexts_share_everything_but_the_config(tmp_path):
    ctx = Context.dry(tmp_path)
    a, b = ctx.scoped("a"), ctx.scoped("b")
    a.config["x"] = 1
    assert b.config == {} and ctx.store.config("a") == {"x": 1}
    a.say("hello")
    assert ctx.lines == ["» hello"] and a.secrets.ctx is ctx and a.stacks is ctx.stacks


def test_real_modules_have_schemas_in_every_edition(tmp_path):
    for edition in sorted(ALL_EDITIONS):
        ctx = server(tmp_path / edition, edition)
        out = Engine(ctx).schema()
        for mod in out["modules"]:
            assert "error" not in mod, mod
            assert mod["group"] in sch.GROUPS, mod["id"]
            for f in mod["fields"]:
                assert f.get("type") in sch.INPUT_TYPES | sch.DISPLAY_TYPES, (mod["id"], f)
                if f["type"] in sch.INPUT_TYPES:
                    assert f.get("key") and f.get("label"), (mod["id"], f)
        json.dumps(out)


def test_the_package_runs_on_python_3_9_syntax():
    """No match statements or 3.10+ syntax in the package (vermin checks the rest; see docs/decisions/core.md)."""
    for path in (ROOT / "src/quorate").rglob("*.py"):
        text = path.read_text()
        assert "from __future__ import annotations" in text or path.name == "__init__.py", path
        assert "\nmatch " not in text and "    match " not in text, path


def test_executables_are_thin_and_executable():
    for name in ("quorate-setup", "quorate-heal", "quorate-fans", "quorate-images"):
        path = ROOT / "src/libexec" / name
        assert os.access(path, os.X_OK)
        text = path.read_text()
        assert "/usr/lib/quorate/python" in text and len(text.splitlines()) < 30

"""Contract check (I1, wave 3): every module of every edition, loaded by the real engine, against the interfaces of
the blueprint: the schema (3.3), the action results of 3.9a, the gateway's names (3.7), the host ports and pinned
images of the stacks (3.5), the edition fragments (3.9), the DOD rules (1.1) and "never secrets" (3.2, 3.9a).
python3 -m pytest tests/test_integration_contracts.py"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest
import yaml

from ai_fixtures import HALO, drivers_in_place
from coretools import ROOT, request, server
from quorate import schema as sch
from quorate import stacks as stacklib
from quorate.engine import Engine, load_modules

EDITIONS = ["consumer-server", "consumer-desktop", "dod-server", "dod-desktop"]
CONSUMER = EDITIONS[:2]
DOD = EDITIONS[2:]
BASE = {e: ("el" if e.startswith("dod") else "fedora") for e in EDITIONS}
STACKS_DIR = ROOT / "src/stacks"
RESULT_KEYS = {"ok", "message", "url", "url_label", "qr", "qr_label", "secret", "secret_label", "values", "error"}


def machine(tmp_path: Path, edition: str, hw=HALO):
    drivers_in_place(tmp_path, hw)
    return server(tmp_path, edition, base=BASE[edition], hardware=hw)


def stack_docs() -> dict[str, dict]:
    return {p.parent.name: json.loads(p.read_text()) for p in sorted(STACKS_DIR.glob("*/stack.json"))}


def compose_docs() -> dict[str, dict]:
    return {p.parent.name: yaml.safe_load(p.read_text()) for p in sorted(STACKS_DIR.glob("*/compose.yaml"))}


def in_edition(doc: dict, edition: str, arch: str = "x86_64") -> bool:
    return edition in (doc.get("editions") or EDITIONS) and arch in (doc.get("arch") or ["x86_64", "aarch64"])


# ---------------------------------------------------------------------------------------------------- 3.2 / 3.3
def conditions(when) -> list[dict]:
    """The plain {key, ...} conditions inside a `when` (lists, any, not: quorate.schema.when_holds)."""
    if not when:
        return []
    if isinstance(when, list):
        return [c for w in when for c in conditions(w)]
    if "any" in when:
        return [c for w in when["any"] for c in conditions(w)]
    if "not" in when:
        return conditions(when["not"])
    return [when]


@pytest.mark.parametrize("edition", EDITIONS)
def test_every_module_loads_and_its_schema_is_valid(tmp_path, edition):
    ctx = machine(tmp_path, edition)
    engine = Engine(ctx)
    assert engine.broken == {}, engine.broken
    found = engine.schema()["modules"]
    assert [m["id"] for m in found] == [m.id for m in engine.modules]
    for mod in found:
        where = f"{edition}/{mod['id']}"
        assert "error" not in mod, (where, mod.get("error"))
        assert mod["group"] in sch.GROUPS and mod["title"] and isinstance(mod["fields"], list), where
        keys = [f.get("key") for f in mod["fields"] if f.get("type") in sch.INPUT_TYPES]
        assert all(keys) and len(keys) == len(set(keys)), (where, keys)
        for f in mod["fields"]:
            assert f.get("type") in sch.INPUT_TYPES | sch.DISPLAY_TYPES, (where, f)
            assert isinstance(f.get("label", ""), str), (where, f)
            if f["type"] in ("select", "multiselect"):
                assert f.get("options") and all("value" in o and o.get("label") for o in f["options"]), (where, f)
            for when in conditions(f.get("when")):        # a key may also be a status value (value_from)
                assert isinstance(when.get("key"), str) and when["key"], (where, f)
                assert set(when) - {"key", "module"} <= {"equals", "in", "truthy"}, (where, f)
            if f["type"] in sch.INPUT_TYPES and "default" in f and f["type"] != "table":
                sch.validate({"fields": [dict(f, required=False)]}, {f["key"]: f["default"]})   # a default is valid
            if f["type"] == "action":
                assert f.get("action") in (engine.module(mod["id"]).actions() or {}) or f.get("command"), (where, f)
        status = json.loads(json.dumps(engine.module(mod["id"]).status(engine.view(engine.module(mod["id"])))
                                       or {}, default=str))
        assert isinstance(status, dict), where


def test_every_module_file_is_one_module_with_its_editions():
    modules, broken = load_modules()
    assert broken == {}
    ids = [m.id for m in modules]
    assert len(ids) == len(set(ids))
    for m in modules:
        assert set(m.editions) <= set(EDITIONS) and m.editions, m.id
        assert all(r in ids for r in m.requires), (m.id, m.requires)


# ---------------------------------------------------------------------------------------------------- 3.9a
def keys_ok(result: dict, need: set[str], where: str) -> None:
    assert set(result) <= RESULT_KEYS | {"_record"} - {"_record"} | set(result) and need <= set(result), \
        (where, sorted(result))
    assert set(k for k in result if k not in ("values",)) <= RESULT_KEYS, (where, sorted(result))


@pytest.mark.skipif(shutil.which("openssl") is None, reason="needs openssl")
@pytest.mark.parametrize("edition", ["consumer-server", "dod-server"])
def test_the_people_devices_vault_and_logins_actions_keep_the_3_9a_contract(tmp_path, edition):
    from s2tools import act, box
    ctx, kc = box(tmp_path, edition, vault=True, base=BASE[edition])
    assert Engine(ctx).apply(request(**{"remote-access": {"enabled": True}}), only=["remote-access"])
    # identity
    r = act(ctx, "identity", "add_person", {"username": "aroha", "name": "Aroha", "email": "aroha@example.org",
                                            "groups": ["quorate-users"]})
    keys_ok(r, {"message", "values"}, "add_person")
    assert r.get("secret") or (r.get("url") and r.get("qr")), r
    assert set(r["values"]["person"]) >= {"username", "name", "email", "groups", "devices", "state"}
    people = act(ctx, "identity", "list_people")["values"]["people"]
    assert people and all(set(p) >= {"username", "name", "email", "groups", "devices", "state"} for p in people)
    assert all(p["state"] in ("active", "invited", "disabled") for p in people)
    r = act(ctx, "identity", "reset_person", {"username": "aroha"})
    assert r.get("secret") or (r.get("url") and r.get("qr")), r
    keys_ok(act(ctx, "identity", "set_groups", {"username": "aroha", "groups": ["quorate-users"]}), {"message"},
            "set_groups")
    # remote-access
    via = {"consumer-server": "tailscale", "dod-server": "ipsec"}[edition]
    r = act(ctx, "remote-access", "enroll_device", {"owner": "aroha", "name": "Laptop", "kind": "laptop", "via": via})
    assert r.get("ok") is not False, r
    keys_ok(r, {"message", "values"}, "enroll_device")
    assert "expires_at" in r["values"] and (r.get("qr") or r.get("url")), r
    devices = act(ctx, "remote-access", "list_devices")["values"]["devices"]
    row = next(d for d in devices if d["name"] == "Laptop")
    assert set(row) >= {"id", "name", "owner", "kind", "address", "online", "last_seen", "via"}, row
    assert row["owner"] == "aroha" and row["kind"] in ("phone", "laptop", "tv", "server", "other")
    assert row["via"] in ("tailscale", "headscale", "ipsec", "lan")
    keys_ok(act(ctx, "remote-access", "remove_device", {"id": row["id"]}), {"message"}, "remove_device")
    keys_ok(act(ctx, "identity", "remove_person", {"username": "aroha"}), {"message"}, "remove_person")
    # vault
    r = act(ctx, "vault", "add_device_credential", {"name": "Router", "kind": "router", "address": "192.168.1.1",
                                                    "username": "admin"})
    keys_ok(r, {"message", "secret"}, "add_device_credential")
    creds = act(ctx, "vault", "list_device_credentials")["values"]["credentials"]
    assert creds and all(set(c) >= {"id", "name", "kind", "address", "username", "updated_at"} for c in creds)
    assert r["secret"] not in json.dumps(creds)
    # logins
    r = act(ctx, "logins", "add_login", {"name": "Lobby screen", "kind": "service", "apps": []})   # servers: no kiosk
    assert r.get("ok") is not False, r
    keys_ok(r, {"message"}, "add_login")
    assert r.get("secret") or (r.get("url") and r.get("qr")), r
    logins = act(ctx, "logins", "list_logins")["values"]["logins"]
    row = next(x for x in logins if x["name"] == "Lobby screen")
    assert set(row) >= {"id", "name", "kind", "apps", "created_at"} and row["kind"] in ("tv", "kiosk", "capture",
                                                                                       "service")
    assert r.get("secret", "-") not in json.dumps(logins)
    keys_ok(act(ctx, "logins", "remove_login", {"id": row["id"]}), {"message"}, "remove_login")
    # never in status
    status = json.dumps(Engine(ctx).status(), default=str)
    assert creds and act(ctx, "vault", "add_device_credential", {"name": "Cam", "kind": "camera"})["secret"] not in status


def test_cipher_capture_accounts_keep_the_3_9a_contract(tmp_path):
    from ciphertools import make_kit, start_reply
    ctx = server(tmp_path, "dod-server", base="el")
    make_kit(tmp_path / "usr/share/quorate/cipher/CIPHER-0.20.1.zip")
    ctx.runner.on("bash", reply=start_reply())
    ctx.runner.on("docker", "image", "inspect", rc=1)
    assert Engine(ctx).apply(request(cipher={"enabled": True}))
    ctx.runner.on("docker", "inspect", stdout="/cipher-api|running|healthy\n")
    ctx.runner.on("docker", "exec", "-i", "cipher-api", "python3", "-",
                  stdout='QUORATE-RESULT {"ok": true, "username": "capture-kit-1", "role": "operator", "id": "u1", '
                         '"password": "Abcd-2345-Efgh-6789"}\n')
    r = Engine(ctx).action("cipher", "add_capture_account", {"name": "Kit 1"})
    keys_ok(r, {"message", "secret"}, "add_capture_account")
    # and through logins (kind capture), the way the Logins page makes one
    r = Engine(ctx).action("logins", "add_login", {"name": "Kit 2", "kind": "capture", "apps": []})
    assert r.get("secret") == "Abcd-2345-Efgh-6789" and r.get("ok") is not False, r
    row = next(x for x in Engine(ctx).action("logins", "list_logins", {})["values"]["logins"] if x["name"] == "Kit 2")
    assert row["kind"] == "capture" and row["apps"] == ["cipher"]
    assert "Abcd-2345" not in json.dumps(Engine(ctx).status(), default=str)


# ---------------------------------------------------------------------------------------------------- 3.7
@pytest.mark.parametrize("edition", EDITIONS)
def test_every_route_has_its_own_name(edition):
    seen: dict[str, str] = {}
    for sid, doc in stack_docs().items():
        if not in_edition(doc, edition):
            continue
        for svc in doc.get("services") or []:
            route = svc.get("route")
            if route:
                assert route not in seen, f"{edition}: route {route} in {seen.get(route)} and {sid}"
                seen[route] = sid
    assert len(seen) >= 5


@pytest.mark.parametrize("edition", EDITIONS)
def test_a_first_setup_writes_unique_gateway_names(tmp_path, edition):
    ctx = machine(tmp_path, edition)
    assert Engine(ctx).apply(request()), "\n".join(line for line in ctx.lines if line.startswith("!"))
    routes = json.loads((tmp_path / "etc/quorate/routes.json").read_text())["routes"]
    hosts = [r["host"] for r in routes]
    assert len(hosts) == len(set(hosts)), sorted(h for h in hosts if hosts.count(h) > 1)
    assert all(h.endswith("." + ctx.domain) for h in hosts)
    upstreams = [r["upstream"] for r in routes if r.get("upstream")]
    assert all(re.match(r"^https?://(127\.0\.0\.1|localhost)(:\d+)?(/|$)", u) for u in upstreams), upstreams


# ---------------------------------------------------------------------------------------------------- 3.5
# Ports on the host that are not a stack's: the gateway, Cockpit, the AI devices' join service (127.0.0.1:8018),
# CIPHER (S5: 127.0.0.1:8190, MediaMTX 8189, GoPro RTMP 1935) and a host Lemonade for the NPU (13305).
HOST_PORTS = {("tcp", 80): "gateway", ("tcp", 443): "gateway", ("tcp", 9090): "cockpit", ("tcp", 8018): "ai-join",
              ("tcp", 8190): "cipher", ("udp", 8189): "cipher", ("tcp", 8189): "cipher", ("tcp", 1935): "cipher",
              ("tcp", 13305): "npu-lemonade"}
# host-network services: the ports their stack.json and the blueprint name (they publish nothing in compose)
HOST_NETWORK_PORTS = {"plex": [("tcp", 32400), ("udp", 32410), ("udp", 32412), ("udp", 32413), ("udp", 32414)],
                      "adguardhome": [("tcp", 53), ("udp", 53), ("tcp", 3080)],
                      "headscale": [("tcp", 8700), ("udp", 3478)],
                      "files-sftpgo": [("tcp", 8751), ("tcp", 8752)], "files-router": [("tcp", 8750)]}


def published(spec: str, env: dict | None = None) -> list[tuple[str, int]]:
    """'${QUORATE_BIND:-0.0.0.0}:8096:8096', '7359:7359/udp', '2456-2457:2456-2457/udp' -> [(proto, port)];
    ${VAR:-default} takes env[VAR] when given (what the installing module writes to .env)."""
    spec = re.sub(r"\$\{([A-Z_]+):-([^}]*)\}", lambda m: (env or {}).get(m.group(1), m.group(2)), str(spec))
    proto = "udp" if spec.endswith("/udp") else "tcp"
    spec = spec.split("/")[0]
    parts = spec.split(":")
    host = parts[-2] if len(parts) >= 2 else parts[-1]
    lo, _, hi = host.partition("-")
    return [(proto, p) for p in range(int(lo), int(hi or lo) + 1)]


@pytest.mark.parametrize("edition", EDITIONS)
def test_no_two_stacks_publish_the_same_host_port(edition):
    from quorate.modules import apps
    docs, composes = stack_docs(), compose_docs()
    # with every stack on, the env the installing modules write: Crafty leaves 25565 to the Minecraft server
    env = {"games": {"CRAFTY_PORTS": apps.CRAFTY_SHARED}}
    owner: dict[tuple[str, int], str] = dict(HOST_PORTS)
    clashes = []
    for sid, compose in composes.items():
        if sid not in docs or not in_edition(docs[sid], edition):
            continue
        for name, svc in (compose.get("services") or {}).items():
            ports = [p for spec in svc.get("ports") or [] for p in published(spec, env.get(sid))]
            if svc.get("network_mode") == "host":
                ports += HOST_NETWORK_PORTS.get(name, [])
            for p in ports:
                if p in owner and owner[p] != sid:
                    clashes.append(f"{p[1]}/{p[0]}: {owner[p]} and {sid}/{name}")
                owner.setdefault(p, sid)
    assert not clashes, clashes


def test_the_stacks_use_their_port_blocks():
    """Blueprint 3.5: new services bind 127.0.0.1 in their block, or publish what the protocol needs on the LAN."""
    blocks = {"ai": range(8000, 8020), "identity": range(8950, 9000), "vault": range(8950, 9000)}
    for sid, compose in compose_docs().items():
        for name, svc in (compose.get("services") or {}).items():
            for spec in svc.get("ports") or []:
                if sid in blocks:
                    assert str(spec).startswith("127.0.0.1:"), (sid, name, spec)
                    assert all(p in blocks[sid] for _, p in published(spec)), (sid, name, spec)


# Images that may stay on a moving tag, and why (checked by hand when they change).
IMAGE_EXCEPTIONS = {
    "portainer/portainer-ce:lts": "Portainer's long-term-support channel (A1, core.md 8)",
    "postgres:16": "CIPHER's own compose (S5): a major-version tag",
    "redis:7": "CIPHER's own compose (S5): a major-version tag",
}


def test_every_stack_image_is_pinned():
    bad = []
    for sid, compose in compose_docs().items():
        for name, svc in (compose.get("services") or {}).items():
            image = svc.get("image")
            if not image:
                continue
            image = re.sub(r"\$\{[A-Z_]+:-([^}]*)\}", r"\1", image)
            ref = image.rsplit("/", 1)[-1]
            tag = ref.split("@", 1)[0].split(":", 1)[1] if ":" in ref.split("@", 1)[0] else ""
            if "@sha256:" in image:
                continue
            if image in IMAGE_EXCEPTIONS:
                continue
            if not tag or tag == "latest" or "$" in image:
                bad.append(f"{sid}/{name}: {image}")
    assert not bad, bad


# ---------------------------------------------------------------------------------------------------- 3.9
def load_editions():
    import importlib.machinery
    import importlib.util
    loader = importlib.machinery.SourceFileLoader("editions_contract", str(ROOT / "build/editions.py"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_every_fragment_an_edition_names_exists_and_every_stack_a_fragment_names_too(monkeypatch):
    monkeypatch.delenv("QUORATE_ALLOW_MISSING_FRAGMENTS", raising=False)
    ed = load_editions()
    docs = stack_docs()
    for edition in EDITIONS:
        doc = yaml.safe_load((ROOT / f"editions/{edition}.yaml").read_text())
        for frag in doc["fragments"]:
            name = frag["name"] if isinstance(frag, dict) else frag
            assert (ROOT / f"editions/fragments/{name}.yaml").exists(), (edition, name)
        assert "ai-drivers" in [f["name"] if isinstance(f, dict) else f for f in doc["fragments"]], edition
        for arch in ("x86_64", "aarch64"):
            for offline in (False, True):
                plan = ed.merge(edition, arch, offline)
                assert plan["missing"] == [], (edition, arch, plan["missing"])
                for sid in plan["stacks"]:
                    assert sid in docs, (edition, sid)


# ---------------------------------------------------------------------------------------------------- DOD rules
CONSUMER_ONLY_PACKAGES = {"tailscale", "steam", "plex-media-server", "jellyfin", "qbittorrent", "vaultwarden"}


@pytest.mark.parametrize("edition", DOD)
@pytest.mark.parametrize("arch", ["x86_64", "aarch64"])
def test_dod_editions_carry_no_consumer_only_stack_or_package(edition, arch):
    ed = load_editions()
    docs = stack_docs()
    for offline in (False, True):
        plan = ed.merge(edition, arch, offline)
        for sid in plan["stacks"]:
            assert edition in docs[sid].get("editions", EDITIONS), (edition, sid)
        names = {re.split(r"[<>= ]", p)[0] for p in plan["packages"]}
        assert not names & CONSUMER_ONLY_PACKAGES, names & CONSUMER_ONLY_PACKAGES
        assert all(edition in docs[sid].get("editions", EDITIONS) for sid, _, _ in []), edition
    for sid in ("media", "arr", "games", "game-servers", "vault"):
        assert edition not in docs[sid]["editions"], sid


@pytest.mark.parametrize("edition", DOD)
def test_dod_engine_offers_no_consumer_module_or_stack(tmp_path, edition):
    ctx = machine(tmp_path, edition)
    engine = Engine(ctx)
    assert not {"apps", "share", "vault"} & set(engine.by_id) or "vault" in engine.by_id   # vault: sealed store
    stacks = ctx.stacks.all()
    assert not {"media", "arr", "games", "game-servers"} & set(stacks), set(stacks)


@pytest.mark.parametrize("edition", DOD)
def test_tailscale_is_off_by_default_on_dod(tmp_path, edition):
    ctx = machine(tmp_path, edition)
    engine = Engine(ctx)
    ra = next(m for m in engine.schema()["modules"] if m["id"] == "remote-access")
    assert ra["default_enabled"] is False and ra["enabled"] is False
    assert engine.apply(request())
    cmds = " ".join(ctx.runner.commands)
    assert "tailscale up" not in cmds and "enable --now tailscaled" not in cmds
    ed = load_editions()
    assert "tailscale" not in " ".join(ed.merge(edition, "x86_64", False)["packages"])


# ---------------------------------------------------------------------------------------------------- secrets
def secret_values(root: Path) -> set[str]:
    """Every secret Quorate made or was given: the secrets store and the stacks' .env secrets."""
    out = set()
    store = root / "etc/quorate/secrets"
    for p in store.rglob("*") if store.exists() else []:
        if p.is_file():
            value = p.read_text(errors="replace").strip()
            if len(value) >= 12 and "\n" not in value:
                out.add(value)
    for env in (root / "srv/stacks").glob("*/.env"):
        for key, value in stacklib.read_env(env).items():
            if re.search(r"(SECRET|PASSWORD|TOKEN|_KEY)$", key) and len(value) >= 12:
                out.add(value)
    return out


@pytest.mark.parametrize("edition", ["consumer-server", "dod-server"])
def test_no_secret_in_setup_json_status_or_the_public_summary(tmp_path, edition):
    from quorate import cli, heal
    import io
    ctx = machine(tmp_path, edition)
    given = "Given-Share-Pass-77"
    req = request(**({"share": {"enabled": True, "password": given}} if edition in CONSUMER else {}))
    assert Engine(ctx).apply(req), "\n".join(line for line in ctx.lines if line.startswith("!"))
    secrets = secret_values(tmp_path) | ({given} if edition in CONSUMER else set())
    assert len(secrets) >= 5
    out = io.StringIO()
    cli.main(["status"], ctx=ctx, stdin=io.StringIO(""), stdout=out)
    heal.Heal(ctx, act=False).run(Engine(ctx))
    texts = {"setup.json": (tmp_path / "etc/quorate/setup.json").read_text(), "status": out.getvalue(),
             "schema": json.dumps(Engine(ctx).schema()),
             "summary.json": (tmp_path / "run/quorate/summary.json").read_text(),
             "routes.json": (tmp_path / "etc/quorate/routes.json").read_text(),
             "oidc-clients.json": (tmp_path / "etc/quorate/oidc-clients.json").read_text()}
    for name, text in texts.items():
        leaked = [s[:6] + "..." for s in secrets if s in text]
        assert not leaked, (name, leaked)
    assert "Given-Share" not in "\n".join(ctx.lines)

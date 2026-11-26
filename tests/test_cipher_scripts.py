"""CIPHER's own scripts, run for real against a temporary copy of the CIPHER kit, with a fake `docker` and `curl` on
PATH (nothing is built, started or downloaded). They show that CIPHER takes what the cipher module writes: the web
front door on 127.0.0.1:8190, the first administrator in the browser with a setup code, no self-repair cron entry,
docker-compose.user.yml - and that the setup code never reaches Quorate's output or log.

Needs the CIPHER kit (QUORATE_CIPHER_KIT, default /opt/quorate-dev/pkg/CIPHER-0.20.1.zip); skipped without it. The kit
is proprietary: it is only read, never copied into the repository."""
from __future__ import annotations

import os
import re
import stat
import shutil

import pytest

from ciphertools import REAL_KIT, fake_bin, fake_calls
from quorate.context import Context
from quorate.modules import _cipher_kit as kit
from quorate.modules.cipher import Cipher
from quorate.runner import Runner

pytestmark = pytest.mark.skipif(not REAL_KIT.is_file() or shutil.which("bash") is None,
                                reason="needs the CIPHER kit (QUORATE_CIPHER_KIT) and bash")


@pytest.fixture
def installed(tmp_path, monkeypatch):
    ctx = Context.dry(tmp_path / "root", edition="dod-server", base="el")
    k = kit.Kit.open(REAL_KIT)
    root = ctx.path(kit.CIPHER_DIR)
    assert k.install(root) > 100
    mod = Cipher()
    view = ctx.scoped("cipher")
    choices = {"live_video": False, "gopro": False, "gopro_cidrs": [], "ai": "own", "gpu": "auto",
               "folder": kit.CIPHER_DIR}
    mod.write_env(view, kit.CIPHER_DIR, choices, "cpu", None, None, {})
    mod.write_user_compose(view, kit.CIPHER_DIR, live_video=False)
    bin_dir = fake_bin(tmp_path / "bin")
    log = tmp_path / "fake.log"
    monkeypatch.setenv("FAKE_LOG", str(log))
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setenv("CIPHER_HEALTH_POLL_SECONDS", "1")
    monkeypatch.setenv("CIPHER_BUILD_RETRY_SECONDS", "0")
    view.runner = Runner()                    # only run_cipher runs for real here: CIPHER's script and the fakes
    return view, view, mod, root, log


def test_cipher_starts_behind_the_gateway_with_the_setup_code_hidden(installed, tmp_path):
    ctx, view, mod, root, log = installed
    rc = mod.run_cipher(view, kit.CIPHER_DIR, ["start"])
    output = "\n".join(ctx.lines)
    assert rc == 0, output[-3000:]
    env = (root / ".env").read_text()
    code = kit.env_get(env, "CIPHER_SETUP_CODE")
    assert re.fullmatch(r"[A-Za-z0-9]{4}(-[A-Za-z0-9]{4}){3}", code), "gen-secrets.sh made a setup code (browser mode)"
    assert kit.env_get(env, "INITIAL_ADMIN_PASSWORD") == ""             # no password made: the browser asks
    assert kit.env_get(env, "CIPHER_HTTP_PORT") == "127.0.0.1:8190"     # kept by CIPHER's own secrets step
    assert kit.env_get(env, "CIPHER_SELF_REPAIR_CRON") == "0"
    assert stat.S_IMODE((root / ".env").stat().st_mode) == 0o600
    assert stat.S_IMODE((root / "PASSWORDS.txt").stat().st_mode) == 0o600
    # the code: in CIPHER's own files (root only), never in what Quorate shows or logs
    assert code in (root / "PASSWORDS.txt").read_text()
    assert code not in output and not kit.PASSPHRASE.search(output)
    assert "Setup code:  (hidden: shown in the Control Center)" in output
    for name in ("var/log/quorate/setup.log",):
        f = tmp_path / "root" / name
        assert not f.exists() or code not in f.read_text()
    # CIPHER used Quorate's additions and its loopback port, and nothing for a GPU
    calls = fake_calls(log)
    compose = [c for c in calls if c[:2] == ["docker", "compose"]]
    assert compose and all("docker-compose.user.yml" in c for c in compose if "-f" in c)
    assert not any("docker-compose.local.gpu.yml" in c for c in compose)
    assert any("build" in c for c in compose) and any("up" in c and "-d" in c for c in compose)
    assert any("http://127.0.0.1:8190/api/health" in " ".join(c) for c in calls)
    assert "http://localhost:8190/" in output                           # CIPHER's own sign-in box
    assert not any(c[:1] == ["sudo"] or "apt-get" in c for c in calls)


def test_cipher_password_box_and_down_need_no_internet(installed):
    ctx, view, mod, root, log = installed
    assert mod.run_cipher(view, kit.CIPHER_DIR, ["start"]) == 0
    code = kit.env_get((root / ".env").read_text(), "CIPHER_SETUP_CODE")
    assert mod.run_cipher(view, kit.CIPHER_DIR, ["down"]) == 0
    assert any(c[:2] == ["docker", "compose"] and "down" in c for c in fake_calls(log))
    assert code not in "\n".join(ctx.lines)

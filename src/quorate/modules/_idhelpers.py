"""Small helpers shared by the identity, vault and logins modules (S2): passwords that are easy to read out,
calling another module's action, the CA bundle containers trust, and Keycloak's connection."""

from __future__ import annotations

import re
import secrets
import string
import time
from typing import Any

from quorate.errors import SetupError

READABLE = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789"      # no 0/O, 1/l/I
DEVICE_SYMBOLS = "-_.!@#%+="                                                 # safe in device web forms
USERNAME = re.compile(r"^[a-z][a-z0-9._-]{1,31}$")
RESERVED = {"root", "bin", "daemon", "adm", "lp", "sync", "shutdown", "halt", "mail", "operator", "games", "ftp",
            "nobody", "quorate", "keycloak", "docker", "sssd", "polkitd", "systemd", "cockpit", "sddm", "admin-quorate"}
CA_CERT = "/etc/pki/quorate/quorate-ca.crt"
CA_BUNDLE = "/etc/pki/quorate/ca-bundle.crt"
SYSTEM_BUNDLES = ("/etc/pki/tls/certs/ca-bundle.crt", "/etc/ssl/certs/ca-certificates.crt")


# chpasswd with an explicit method and cost: crypt SHA-512 (FIPS-approved hash; yescrypt is not) with 100 000 rounds,
# the compliance module's SHA_CRYPT_MIN_ROUNDS. Without -c, chpasswd goes through PAM, and after the DOD compliance
# apply that took minutes of CPU on AlmaLinux 10 (I2's live test); with -c it hashes itself in well under a second.
PASSWORD_METHOD = "SHA512"
PASSWORD_ROUNDS = 100000
CHPASSWD = ("chpasswd", "--crypt-method", PASSWORD_METHOD, "--sha-rounds", str(PASSWORD_ROUNDS))


def set_system_password(ctx: Any, username: str, password: str, *, timeout: int = 60) -> None:
    """A Linux account's password (people's OS accounts, kiosk screens): on stdin only, never on the command line,
    never hanging (SetupError in plain words when it does not work)."""
    if not re.match(r"^[a-z_][a-z0-9_-]{0,31}\$?$", username or ""):
        raise SetupError(f"{username!r} is not a Linux user name.")
    if not password or "\n" in password or ":" in username:
        raise SetupError("That password cannot be set.")
    proc = ctx.run(list(CHPASSWD), input=f"{username}:{password}\n", check=False, timeout=timeout)
    if proc.returncode != 0:
        why = "it took too long" if proc.returncode == 124 else ((proc.stderr or proc.stdout or "").strip()[-200:]
                                                                 or f"exit {proc.returncode}")
        raise SetupError(f"The password for {username} could not be set ({why}).")


# R1-009: the system-use notice on the single sign-on page (every app's sign-in). The compliance module writes the
# chosen notice to NOTICE; the identity module puts it on Keycloak's sign-in pages (the realm's displayNameHtml, which
# every login page of the realm shows above the form) and records here what it put there, so the compliance check
# can say 3.1.9 is met on the web sign-in without asking Keycloak.
NOTICE = "/etc/quorate/notice.txt"
LOGIN_NOTICE_MARK = "/var/lib/quorate/identity/login-notice.json"
REALM_TITLE = "Quorate"


def notice_digest(text: str) -> str:
    import hashlib
    t = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    t = "\n".join(line.rstrip() for line in t.split("\n")).strip("\n") + "\n"
    return hashlib.sha256(t.encode()).hexdigest()


def notice_html(text: str) -> str:
    """The notice as the sign-in page's heading: escaped text, paragraphs and line breaks only (Keycloak sanitizes
    it again)."""
    import html as _html
    paras = [p.strip() for p in re.split(r"\n\s*\n", (text or "").strip()) if p.strip()]
    body = "".join("<p>" + "<br>".join(_html.escape(line) for line in p.split("\n")) + "</p>" for p in paras)
    return f"<div class=\"quorate-notice\"><strong>{REALM_TITLE}</strong>{body}</div>"


def login_notice_settings(ctx: Any) -> dict:
    """The realm settings that show the chosen notice before every sign-in (none chosen: the plain title)."""
    text = ctx.read_file(NOTICE) or ""
    return {"displayNameHtml": notice_html(text) if text.strip() else REALM_TITLE}


def record_login_notice(ctx: Any) -> None:
    text = ctx.read_file(NOTICE) or ""
    if text.strip():
        ctx.mkdir("/var/lib/quorate/identity", 0o755)
        ctx.write_json(LOGIN_NOTICE_MARK, {"sha256": notice_digest(text), "at": time.strftime("%Y-%m-%dT%H:%M:%S")},
                       mode=0o644)
    else:
        ctx.remove(LOGIN_NOTICE_MARK)


def one_time_password() -> str:
    """Four groups of four from letters and digits that cannot be mixed up, e.g. "Kx7m-Qp4t-Wn9h-Rc3v": about 92
    bits, and it meets every Quorate password policy (15+ characters, upper, lower, digit, special)."""
    while True:
        text = "-".join("".join(secrets.choice(READABLE) for _ in range(4)) for _ in range(4))
        if any(c.isupper() for c in text) and any(c.islower() for c in text) and any(c.isdigit() for c in text):
            return text


def device_password(length: int = 24, symbols: bool = True) -> str:
    """A strong unique admin password for a device: letters, digits and (unless the device refuses them) a few
    symbols every web form takes; at least one of each kind."""
    length = max(12, min(64, int(length or 24)))
    alphabet = string.ascii_letters + string.digits + (DEVICE_SYMBOLS if symbols else "")
    while True:
        pw = "".join(secrets.choice(alphabet) for _ in range(length))
        kinds = [any(c.islower() for c in pw), any(c.isupper() for c in pw), any(c.isdigit() for c in pw)]
        if symbols:
            kinds.append(any(c in DEVICE_SYMBOLS for c in pw))
        if all(kinds) and pw[0].isalnum():
            return pw


def check_username(name: str) -> str:
    name = (name or "").strip().lower()
    if not USERNAME.match(name):
        raise SetupError("User name: 2-32 lower-case letters, digits, '.', '_' or '-', starting with a letter "
                         "(it is also the sign-in name and, on a desktop, the computer account).")
    if name in RESERVED or name.startswith(("service-account-", "kiosk-", "svc-", "tv-", "quorate")):
        raise SetupError(f"User name: {name!r} is kept for the system; choose another.")
    return name


def clean_name(text: str, limit: int = 80) -> str:
    """A display name without characters that break /etc/passwd or a log line."""
    return re.sub(r"[:\n\r\t\x00,=\\]", " ", str(text or "")).strip()[:limit]


def call_action(ctx: Any, module_id: str, name: str, payload: dict) -> dict:
    """Another module's action, through the engine (SetupError when that module or action is not there)."""
    from quorate.engine import Engine
    engine = Engine(ctx.scoped(None))
    return engine.action(module_id, name, payload)


def has_action(ctx: Any, module_id: str, name: str) -> bool:
    try:
        from quorate.engine import Engine
        module = Engine(ctx.scoped(None)).by_id.get(module_id)
        return bool(module and name in (module.actions() or {}))
    except Exception:  # noqa: BLE001
        return False


def write_ca_bundle(ctx: Any) -> bool:
    """The public certificate authorities a container trusts: the system's and this server's own (so apps can
    reach https://auth.<domain>). 0644, made again on every apply. True when it changed."""
    if not ctx.exists(CA_CERT) and ctx.gateway.enabled and ctx.which("openssl"):
        ctx.gateway.ca.ensure(ctx.gateway.domains, ctx.hostname())   # the gateway would make it at the end anyway
    parts = []
    for path in SYSTEM_BUNDLES:
        text = ctx.read_file(path)
        if text:
            parts.append(text.strip())
            break
    own = ctx.read_file(CA_CERT)
    if own:
        parts.append("# Quorate: this server's own certificate authority\n" + own.strip())
    ctx.mkdir("/etc/pki/quorate", 0o755)
    return ctx.write_file(CA_BUNDLE, "\n".join(parts) + "\n", 0o644, backup=False)


def wait_until(check, seconds: float, step: float = 3.0, dry: bool = False) -> bool:
    """check() until it is true or the time is up (once in a dry run)."""
    end = time.time() + seconds
    while True:
        if check():
            return True
        if dry or time.time() >= end:
            return False
        time.sleep(step)


def quiet(fn):
    """An action that may call ctx.say() deep down (the CLI prints one JSON object for an action, so lines on
    stdout would break it): its lines go to the setup log only."""
    def run(ctx: Any, payload: dict) -> dict:
        ctx._out = lambda line: None          # this module's view only (ctx.scoped copies are separate)
        return fn(ctx, payload)
    run.__name__ = getattr(fn, "__name__", "action")
    run.__doc__ = getattr(fn, "__doc__", None)
    return run


def quiet_actions(mapping: dict) -> dict:
    return {name: quiet(fn) for name, fn in mapping.items()}

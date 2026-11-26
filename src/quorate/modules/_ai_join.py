"""The AI worker join service (S7): one-time join codes, the workers' certificate authority, the worker registry and
the small HTTPS API (behind the gateway, https://ai-join.<domain>) that AI worker devices join and report to.

Standard library only and importable on its own: the ai-devices module uses its functions, and
quorate-ai-join.service runs it as   python3 -I .../quorate/modules/_ai_join.py --state DIR --listen 127.0.0.1:8018
(it listens on loopback only; host nginx terminates TLS with the gateway's certificate).

API (JSON in and out, at most 64 KiB a request):
  GET  /v1/info                       public: server name, the domain, what this Quorate allows (no secrets)
  GET  /v1/setup/linux | /windows | /windows.cmd    the generic worker setup (server address and CA, no secret)
  POST /v1/join                       {code, name, csr, os, hardware, runtime, fips, port} -> {worker_id, certificate,
                                      worker_ca, token, router_name, heartbeat_url, heartbeat_seconds}
  POST /v1/workers/<id>/heartbeat     Authorization: Bearer <token>; {state, runtime, models, load, cert_not_after}
                                      -> {ok, renew}; 410 when the worker was removed
  POST /v1/workers/<id>/renew         Bearer; {csr} -> {certificate}
  POST /v1/workers/<id>/leave         Bearer -> {ok}

A join code (QJ-XXXXXX-XXXX-XXXX-XXXX-XXXX) is a token id and an 80-bit secret; only SHA-256(id:secret) is kept. It
works once, until it expires, and five wrong secrets for one id end it. Worker certificates come from the workers'
own CA (ECDSA P-384, name-constrained to workers.<domain> and private addresses): they are trusted only by the AI
router and the workers, never by browsers. The CA key never leaves /etc/quorate/ai-devices (0700).
"""

from __future__ import annotations

import fcntl
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

ALPHABET = "ABCDEFGHJKMNPQRSTVWXYZ23456789"          # no I, L, O, U, 0, 1
CODE = re.compile(r"^QJ([A-Z2-9]{6})([A-Z2-9]{16})$")
WORKER_ID = re.compile(r"^w[a-z0-9]{10}$")
MAX_BODY = 64 * 1024
MAX_BAD = 5
LEAF_DAYS = 397
RENEW_DAYS = 30
HEARTBEAT = 30
CA_DAYS = 3650
PRIVATE_NETS = ("10.0.0.0/255.0.0.0", "172.16.0.0/255.240.0.0", "192.168.0.0/255.255.0.0", "100.64.0.0/255.192.0.0")
FILES = {"tokens": "tokens.json", "workers": "workers.json", "join": "join.json", "ca_key": "ca.key",
         "ca_crt": "ca.crt", "router_key": "router.key", "router_crt": "router.crt"}


class JoinError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


# ------------------------------------------------------------------------------------------------- join codes
def new_code() -> tuple[str, str, str]:
    """(token id, secret, code as people type it)."""
    token_id = "".join(secrets.choice(ALPHABET) for _ in range(6))
    secret = "".join(secrets.choice(ALPHABET) for _ in range(16))
    groups = "-".join(secret[i:i + 4] for i in range(0, 16, 4))
    return token_id, secret, f"QJ-{token_id}-{groups}"


def parse_code(code: str) -> tuple[str, str] | None:
    flat = re.sub(r"[\s-]", "", str(code or "")).upper()
    m = CODE.match(flat)
    return (m.group(1), m.group(2)) if m else None


def secret_hash(token_id: str, secret: str) -> str:
    return hashlib.sha256(f"{token_id}:{secret}".encode()).hexdigest()


def bearer_hash(worker_id: str, token: str) -> str:
    return hashlib.sha256(f"worker:{worker_id}:{token}".encode()).hexdigest()


def is_lan(address: str, networks: list[str] | None = None) -> bool:
    """A private (LAN, VPN) address, and inside `networks` when those are given."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if ip.is_loopback or ip.is_multicast or ip.is_unspecified or ip.is_link_local:
        return False
    if networks:
        return any(ip in ipaddress.ip_network(n, strict=False) for n in networks)
    return ip.is_private or ip in ipaddress.ip_network("100.64.0.0/10")


# ------------------------------------------------------------------------------------------------- the store
def _atomic(path: Path, text: str, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


class Store:
    """tokens.json and workers.json in the state folder, changed under one file lock (the service and the
    quorate-setup actions may both write)."""

    def __init__(self, state: str | Path, now: Callable[[], float] = time.time) -> None:
        self.dir = Path(state)
        self.now = now
        self._local = threading.Lock()

    def path(self, name: str) -> Path:
        return self.dir / FILES[name]

    def read(self, name: str, default: Any) -> Any:
        try:
            data = json.loads(self.path(name).read_text())
        except (OSError, ValueError):
            return default
        return data if isinstance(data, type(default)) else default

    def write(self, name: str, data: Any) -> None:
        _atomic(self.path(name), json.dumps(data, indent=2, sort_keys=True) + "\n", 0o600)

    def locked(self):
        store = self

        class _Lock:
            def __enter__(self):
                store._local.acquire()
                store.dir.mkdir(parents=True, exist_ok=True)
                self.fh = open(store.dir / ".lock", "w")
                fcntl.flock(self.fh, fcntl.LOCK_EX)
                return store

            def __exit__(self, *exc):
                fcntl.flock(self.fh, fcntl.LOCK_UN)
                self.fh.close()
                store._local.release()
        return _Lock()

    # ---------------------------------------------------------------------------------------- tokens
    def add_token(self, name: str, os_name: str, minutes: int, by: str = "") -> tuple[dict, str]:
        token_id, secret, code = new_code()
        now = self.now()
        entry = {"id": token_id, "name": name, "os": os_name, "hash": secret_hash(token_id, secret),
                 "created": int(now), "expires": int(now + minutes * 60), "by": by, "bad": 0, "used": None}
        with self.locked():
            tokens = self.read("tokens", {})
            for tid in [t for t, v in tokens.items() if v.get("used") or v.get("expires", 0) < now - 86400]:
                tokens.pop(tid)                                   # used or long expired: keep the file small
            tokens[token_id] = entry
            self.write("tokens", tokens)
        return {k: v for k, v in entry.items() if k != "hash"}, code

    def pending_tokens(self) -> list[dict]:
        now = self.now()
        return [{k: v for k, v in t.items() if k not in ("hash",)} for t in self.read("tokens", {}).values()
                if not t.get("used") and t.get("expires", 0) > now and t.get("bad", 0) < MAX_BAD]

    def cancel_token(self, token_id: str) -> bool:
        with self.locked():
            tokens = self.read("tokens", {})
            found = tokens.pop(token_id, None) is not None
            self.write("tokens", tokens)
        return found

    def redeem(self, code: str) -> dict:
        """The token for a join code, marked used (it works once). JoinError(401) for every bad case alike."""
        parsed = parse_code(code)
        invalid = JoinError("This join code is not valid (wrong, already used or expired). Make a new one in the "
                            "Control Center: AI hardware > Add an AI device.", 401)
        if not parsed:
            raise invalid
        token_id, secret = parsed
        with self.locked():
            tokens = self.read("tokens", {})
            tok = tokens.get(token_id)
            if not tok or tok.get("used") or tok.get("expires", 0) <= self.now() or tok.get("bad", 0) >= MAX_BAD:
                raise invalid
            if not hmac.compare_digest(tok.get("hash", ""), secret_hash(token_id, secret)):
                tok["bad"] = tok.get("bad", 0) + 1
                self.write("tokens", tokens)
                raise invalid
            tok["used"] = int(self.now())
            self.write("tokens", tokens)
        return dict(tok)

    # ---------------------------------------------------------------------------------------- workers
    def workers(self) -> dict:
        return self.read("workers", {})

    def save_worker(self, worker: dict) -> None:
        with self.locked():
            workers = self.read("workers", {})
            workers[worker["id"]] = worker
            self.write("workers", workers)

    def remove_worker(self, worker_id: str) -> dict | None:
        with self.locked():
            workers = self.read("workers", {})
            gone = workers.pop(worker_id, None)
            self.write("workers", workers)
        return gone

    def authenticate(self, worker_id: str, token: str) -> dict:
        worker = self.workers().get(worker_id)
        if not worker:
            raise JoinError("This AI device was removed from the Quorate.", 410)
        if not token or not hmac.compare_digest(worker.get("token_hash", ""), bearer_hash(worker_id, token)):
            raise JoinError("Not this device's key.", 401)
        return worker


# ------------------------------------------------------------------------------------------------------- the CA
def openssl(*args: str, run: Callable = subprocess.run, input: bytes | None = None) -> subprocess.CompletedProcess:
    return run(["openssl", *args], capture_output=True, input=input, timeout=60)


def ensure_ca(state: str | Path, domain: str, run: Callable = subprocess.run) -> bool:
    """The workers' CA (made once) and the AI router's client certificate. True when something was made."""
    state = Path(state)
    state.mkdir(parents=True, exist_ok=True)
    os.chmod(state, 0o700)
    key, crt = state / FILES["ca_key"], state / FILES["ca_crt"]
    made = False
    meta = state / "ca.json"
    want = f"workers.{domain}"
    old = {}
    try:
        old = json.loads(meta.read_text())
    except (OSError, ValueError):
        pass
    if not (key.is_file() and crt.is_file()) or old.get("permitted") != want:
        for path in (key, crt, state / FILES["router_key"], state / FILES["router_crt"]):
            if path.exists():
                path.replace(path.with_name(path.name + f".old-{int(time.time())}"))
        permitted = ", ".join([f"permitted;DNS:{want}"] + [f"permitted;IP:{n}" for n in PRIVATE_NETS])
        cnf = state / "ca.cnf"
        cnf.write_text("[req]\ndistinguished_name = dn\nprompt = no\n[dn]\nO = Quorate\nCN = Quorate AI workers CA\n"
                       "[v3_ca]\nbasicConstraints = critical, CA:TRUE, pathlen:0\nkeyUsage = critical, keyCertSign, "
                       f"cRLSign\nsubjectKeyIdentifier = hash\nnameConstraints = critical, {permitted}\n")
        for args in (["genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-384", "-pkeyopt",
                      "ec_param_enc:named_curve", "-out", str(key)],
                     ["req", "-x509", "-new", "-key", str(key), "-sha384", "-days", str(CA_DAYS), "-config", str(cnf),
                      "-extensions", "v3_ca", "-set_serial", "0x" + secrets.token_hex(16), "-out", str(crt)]):
            proc = openssl(*args, run=run)
            if proc.returncode != 0:
                raise JoinError(f"Could not make the AI workers' certificate authority ({_tail(proc)})", 500)
        cnf.unlink()
        os.chmod(key, 0o600)
        os.chmod(crt, 0o644)
        _atomic(meta, json.dumps({"permitted": want, "created": time.strftime("%Y-%m-%d")}) + "\n", 0o600)
        made = True
    if not (state / FILES["router_crt"]).is_file():
        _issue(state, f"router.{want}", None, "clientAuth", run=run, key_out=state / FILES["router_key"])
        made = True
    return made


def _tail(proc: Any) -> str:
    text = proc.stderr or proc.stdout or b""
    if isinstance(text, bytes):
        text = text.decode(errors="replace")
    return " / ".join(text.strip().splitlines()[-2:]) or f"exit {proc.returncode}"


def check_csr(csr_pem: str, run: Callable = subprocess.run) -> None:
    """A self-signed, well-formed CSR with an ECDSA P-256/P-384 or RSA >= 3072 key (FIPS-approved sizes)."""
    if not isinstance(csr_pem, str) or "BEGIN CERTIFICATE REQUEST" not in csr_pem or len(csr_pem) > 16384:
        raise JoinError("The device sent no certificate request.")
    proc = openssl("req", "-noout", "-verify", "-text", run=run, input=csr_pem.encode())
    text = (proc.stdout or b"").decode(errors="replace") + (proc.stderr or b"").decode(errors="replace")
    if proc.returncode != 0:
        raise JoinError("The device's certificate request is damaged.")
    if re.search(r"NIST CURVE: P-(256|384)|ASN1 OID: (prime256v1|secp384r1)", text):
        return
    m = re.search(r"Public-Key: \((\d+) bit\)", text)
    if "rsaEncryption" in text and m and int(m.group(1)) >= 3072:
        return
    raise JoinError("The device's key is not ECDSA P-256/P-384 or RSA 3072+.")


def _ip_in_constraints(address: str | None) -> bool:
    """R1-016: an IP SAN only for an address the CA's name constraints permit (the IPv4 private ranges). An IPv6
    worker's certificate carries its DNS name only (the router checks that name and connects to the stored address);
    with its IPv6 address in it, every verification would fail and the worker would join but never serve."""
    if not address:
        return False
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    return ip.version == 4 and any(ip in ipaddress.ip_network(n, strict=False)
                                   for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10"))


def _issue(state: Path, name: str, address: str | None, usage: str, *, run: Callable = subprocess.run,
           csr_pem: str | None = None, key_out: Path | None = None, days: int = LEAF_DAYS) -> str:
    """Sign a certificate with the workers' CA: from csr_pem, or (key_out) a new key made here (the router's)."""
    with tempfile.TemporaryDirectory(prefix="quorate-join-") as tmp:
        t = Path(tmp)
        if csr_pem is None:
            assert key_out is not None
            proc = openssl("genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256", "-pkeyopt",
                           "ec_param_enc:named_curve", "-out", str(key_out), run=run)
            if proc.returncode != 0:
                raise JoinError(f"Could not make a key ({_tail(proc)})", 500)
            os.chmod(key_out, 0o600)
            proc = openssl("req", "-new", "-key", str(key_out), "-subj", f"/O=Quorate/CN={name}", "-out",
                           str(t / "req.csr"), run=run)
            if proc.returncode != 0:
                raise JoinError(f"Could not make a request ({_tail(proc)})", 500)
        else:
            (t / "req.csr").write_text(csr_pem)
        sans = [f"DNS:{name}"] + ([f"IP:{address}"] if _ip_in_constraints(address) else [])
        (t / "ext.cnf").write_text("[v3]\nbasicConstraints = critical, CA:FALSE\nkeyUsage = critical, digitalSignature\n"
                                   f"extendedKeyUsage = {usage}\nsubjectAltName = {', '.join(sans)}\n"
                                   "subjectKeyIdentifier = hash\nauthorityKeyIdentifier = keyid:always\n")
        out = t / "cert.pem"
        proc = openssl("x509", "-req", "-in", str(t / "req.csr"), "-CA", str(state / FILES["ca_crt"]), "-CAkey",
                       str(state / FILES["ca_key"]), "-set_serial", "0x" + secrets.token_hex(16), "-days", str(days),
                       "-sha384", "-extfile", str(t / "ext.cnf"), "-extensions", "v3", "-subj",
                       f"/O=Quorate/CN={name}", "-out", str(out), run=run)
        if proc.returncode != 0:
            raise JoinError(f"Could not sign the device's certificate ({_tail(proc)})", 500)
        pem = out.read_text()
    if key_out is not None:
        (state / FILES["router_crt"]).write_text(pem)
        os.chmod(state / FILES["router_crt"], 0o644)
    return pem


def cert_info(pem: str, run: Callable = subprocess.run) -> dict:
    proc = openssl("x509", "-noout", "-serial", "-enddate", "-fingerprint", "-sha256", run=run, input=pem.encode())
    out = {}
    for line in (proc.stdout or b"").decode(errors="replace").splitlines():
        key, _, value = line.partition("=")
        key = key.strip().lower()
        if key == "serial":
            out["serial"] = value.strip()
        elif key == "notafter":
            out["not_after"] = value.strip()
        elif "fingerprint" in key:
            out["sha256"] = value.strip().replace(":", "").lower()
    return out


# ------------------------------------------------------------------------------------------------- the API
class Service:
    """The join API's logic (the HTTP handler only parses and answers). Tested without sockets."""

    def __init__(self, state: str | Path, setup_dir: str | Path | None = None, run: Callable = subprocess.run,
                 now: Callable[[], float] = time.time) -> None:
        self.state = Path(state)
        self.store = Store(state, now)
        self.setup_dir = Path(setup_dir) if setup_dir else None
        self.run = run
        self.now = now
        self.attempts: dict[str, list[float]] = {}

    @property
    def config(self) -> dict:
        return self.store.read("join", {})

    def rate_ok(self, client: str, limit: int = 20, window: float = 600) -> bool:
        now = self.now()
        hits = [t for t in self.attempts.get(client, []) if t > now - window]
        hits.append(now)
        self.attempts[client] = hits
        return len(hits) <= limit

    def info(self) -> dict:
        c = self.config
        return {"quorate": True, "domain": c.get("domain"), "server": c.get("server_name"), "dod": c.get("dod", False),
                "fips_required": c.get("fips_required", False), "allow_online": c.get("allow_online", True),
                "allow_windows": c.get("allow_windows", True), "heartbeat_seconds": c.get("heartbeat", HEARTBEAT),
                "runtimes": c.get("runtimes", {})}

    def join(self, body: dict, client: str) -> dict:
        c = self.config
        if not self.rate_ok(client):
            raise JoinError("Too many tries from this address; wait ten minutes.", 429)
        if not is_lan(client, c.get("lan_networks") or None):
            raise JoinError("AI devices join from the local network (or the VPN) only.", 403)
        os_name = str((body.get("os") or {}).get("family") or "").lower()
        if os_name not in ("linux", "windows"):
            raise JoinError("The device must say whether it is Linux or Windows.")
        if os_name == "windows" and not c.get("allow_windows", True):
            raise JoinError("This Quorate takes Linux AI devices only (Windows devices are off in the DOD editions "
                            "unless the administrator allows them).", 403)
        if c.get("fips_required") and not body.get("fips"):
            raise JoinError("This Quorate needs AI devices in FIPS mode (fips=1); this one is not.", 403)
        check_csr(body.get("csr", ""), run=self.run)
        tok = self.store.redeem(body.get("code", ""))           # after the checks a person can fix: the code works once
        if tok.get("os") and tok["os"] != os_name:
            raise JoinError(f"This join code is for a {tok['os'].title()} device.", 403)
        worker_id = "w" + "".join(secrets.choice("abcdefghjkmnpqrstvwxyz23456789") for _ in range(10))
        name = f"{worker_id}.workers.{c.get('domain', 'quorate.home.arpa')}"
        pem = _issue(self.state, name, client, "serverAuth, clientAuth", run=self.run, csr_pem=body["csr"])
        token = secrets.token_urlsafe(32)
        port = int(body.get("port") or c.get("worker_port") or 8443)
        if not 1024 <= port <= 65535:
            raise JoinError("The device's port must be 1024-65535.")
        hw = body.get("hardware") if isinstance(body.get("hardware"), dict) else {}
        runtime = body.get("runtime") if isinstance(body.get("runtime"), dict) else {}
        worker = {"id": worker_id, "name": str(tok.get("name") or body.get("name") or worker_id)[:60],
                  "server_name": name, "address": client, "port": port, "os": _clean(body.get("os")),
                  "hardware": _clean(hw), "runtime": _clean(runtime), "fips": bool(body.get("fips")),
                  "joined_at": int(self.now()), "last_seen": int(self.now()), "state": "joined",
                  "token_hash": bearer_hash(worker_id, token), "cert": cert_info(pem, run=self.run),
                  "joined_with": tok["id"], "models": _models(runtime)}
        self.store.save_worker(worker)
        return {"worker_id": worker_id, "server_name": name, "certificate": pem,
                "worker_ca": (self.state / FILES["ca_crt"]).read_text(), "token": token,
                "router_name": f"router.workers.{c.get('domain', 'quorate.home.arpa')}",
                "heartbeat_url": f"/v1/workers/{worker_id}/heartbeat",
                "heartbeat_seconds": c.get("heartbeat", HEARTBEAT), "dod": c.get("dod", False)}

    def heartbeat(self, worker_id: str, token: str, body: dict, client: str) -> dict:
        worker = self.store.authenticate(worker_id, token)
        runtime = body.get("runtime") if isinstance(body.get("runtime"), dict) else worker.get("runtime", {})
        worker.update(last_seen=int(self.now()), state=str(body.get("state") or "ready")[:20],
                      runtime=_clean(runtime), models=_models(runtime), load=_clean(body.get("load") or {}))
        if is_lan(client, self.config.get("lan_networks") or None) and client != worker.get("address"):
            worker["address_seen"] = client
        self.store.save_worker(worker)
        not_after = (worker.get("cert") or {}).get("not_after")
        renew = False
        if not_after:
            try:
                renew = time.mktime(time.strptime(not_after, "%b %d %H:%M:%S %Y %Z")) - self.now() < RENEW_DAYS * 86400
            except ValueError:
                renew = False
        return {"ok": True, "renew": renew, "heartbeat_seconds": self.config.get("heartbeat", HEARTBEAT)}

    def renew(self, worker_id: str, token: str, body: dict) -> dict:
        worker = self.store.authenticate(worker_id, token)
        check_csr(body.get("csr", ""), run=self.run)
        pem = _issue(self.state, worker["server_name"], worker["address"], "serverAuth, clientAuth", run=self.run,
                     csr_pem=body["csr"])
        worker["cert"] = cert_info(pem, run=self.run)
        self.store.save_worker(worker)
        return {"certificate": pem}

    def leave(self, worker_id: str, token: str) -> dict:
        self.store.authenticate(worker_id, token)
        self.store.remove_worker(worker_id)
        return {"ok": True}

    def setup_file(self, which: str) -> tuple[str, bytes] | None:
        """The generic setup (no secret) as the ai-devices module wrote it: setup/<file> in the state folder."""
        names = {"linux": "quorate-ai-worker.sh", "windows": "quorate-ai-worker.ps1",
                 "windows.cmd": "quorate-ai-worker.cmd"}
        name = names.get(which)
        if not name:
            return None
        path = self.state / "setup" / name
        try:
            return name, path.read_bytes()
        except OSError:
            return None


def _clean(value: Any, depth: int = 0) -> Any:
    """What a device reports, kept small and JSON-plain (it is shown in the Control Center)."""
    if depth > 4:
        return None
    if isinstance(value, dict):
        return {str(k)[:40]: _clean(v, depth + 1) for k, v in list(value.items())[:40]}
    if isinstance(value, list):
        return [_clean(v, depth + 1) for v in value[:64]]
    if isinstance(value, str):
        return value[:200]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return str(value)[:200]


def _models(runtime: dict) -> list[str]:
    models = runtime.get("models") if isinstance(runtime, dict) else []
    out = []
    for m in models or []:
        name = m.get("id") if isinstance(m, dict) else m
        if isinstance(name, str) and re.fullmatch(r"[\w./:@+-]{1,120}", name):
            out.append(name)
    return out[:64]


class Handler(BaseHTTPRequestHandler):
    service: Service
    server_version = "QuorateJoin/1"
    sys_version = ""

    def log_message(self, fmt: str, *args: Any) -> None:     # no request lines (the URLs carry ids)
        pass

    def client(self) -> str:
        # Only nginx on this machine talks to the service (it listens on loopback): X-Real-IP is the device's address.
        return (self.headers.get("X-Real-IP") or self.client_address[0]).strip()

    def answer(self, status: int, data: Any, ctype: str = "application/json", name: str | None = None) -> None:
        body = data if isinstance(data, bytes) else (json.dumps(data) + "\n").encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if name:
            self.send_header("Content-Disposition", f'attachment; filename="{name}"')
        self.end_headers()
        self.wfile.write(body)

    def body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            raise JoinError("Request too large.", 413)
        try:
            data = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            raise JoinError("The request is not JSON.") from None
        if not isinstance(data, dict):
            raise JoinError("The request must be a JSON object.")
        return data

    def bearer(self) -> str:
        auth = self.headers.get("Authorization") or ""
        return auth[7:].strip() if auth.startswith("Bearer ") else ""

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        try:
            if path == "/v1/info":
                return self.answer(200, self.service.info())
            m = re.fullmatch(r"/v1/setup/(linux|windows|windows\.cmd)", path)
            if m:
                found = self.service.setup_file(m.group(1))
                if not found:
                    raise JoinError("No setup for that system on this Quorate.", 404)
                return self.answer(200, found[1], "application/octet-stream", found[0])
            raise JoinError("Not found.", 404)
        except JoinError as exc:
            self.answer(exc.status, {"error": str(exc)})

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        try:
            if path == "/v1/join":
                return self.answer(200, self.service.join(self.body(), self.client()))
            m = re.fullmatch(r"/v1/workers/(w[a-z0-9]{10})/(heartbeat|renew|leave)", path)
            if not m:
                raise JoinError("Not found.", 404)
            wid, what = m.groups()
            if what == "heartbeat":
                return self.answer(200, self.service.heartbeat(wid, self.bearer(), self.body(), self.client()))
            if what == "renew":
                return self.answer(200, self.service.renew(wid, self.bearer(), self.body()))
            return self.answer(200, self.service.leave(wid, self.bearer()))
        except JoinError as exc:
            self.answer(exc.status, {"error": str(exc)})
        except Exception as exc:  # noqa: BLE001 - one line for the device, nothing about the inside
            print(f"quorate-ai-join: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
            self.answer(500, {"error": "The Quorate could not do that; its log says why."})


def serve(state: str, listen: str, setup_dir: str | None = None) -> ThreadingHTTPServer:
    host, _, port = listen.rpartition(":")
    if host not in ("127.0.0.1", "::1", "localhost"):
        raise SystemExit("quorate-ai-join listens on loopback only (the gateway forwards to it)")
    handler = type("H", (Handler,), {"service": Service(state, setup_dir)})
    return ThreadingHTTPServer((host, int(port)), handler)


def main(argv: list[str]) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="quorate-ai-join")
    ap.add_argument("--state", default="/etc/quorate/ai-devices")
    ap.add_argument("--listen", default="127.0.0.1:8018")
    args = ap.parse_args(argv)
    httpd = serve(args.state, args.listen)
    print(f"quorate-ai-join: listening on {args.listen}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

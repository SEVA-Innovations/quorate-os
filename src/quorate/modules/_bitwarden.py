"""Vaultwarden through the Bitwarden API, as Quorate's own member of it: register and sign in, the "Quorate"
organisation with its "Devices" collection, device logins in it, and the administrators as members.

Bitwarden encrypts on the client, so this file does what the Bitwarden apps do (docs/decisions/identity.md, vault):
  master key   PBKDF2-SHA256(password, salt=email, iterations)  or Argon2id (salt=SHA-256(email))
  stretched    HKDF-Expand(master key, "enc" | "mac")            -> AES-256 key + HMAC-SHA256 key
  EncString 2  "2." b64(iv) "|" b64(AES-256-CBC(PKCS#7)) "|" b64(HMAC-SHA256(iv + ciphertext))
  EncString 4  "4." b64(RSA-OAEP-SHA1(public key, data))        (organisation keys for members)
It needs python3-cryptography (Fedora and EL both ship it; the identity fragment installs it on consumer editions).
Vaultwarden is not in the DOD editions (its cryptography is not FIPS-validated): they use the sealed store.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import time
import urllib.parse
import uuid
from typing import Any

from quorate.errors import SetupError
from quorate.modules._keycloak import urllib_transport, Unreachable

KDF_PBKDF2, KDF_ARGON2ID = 0, 1
ITERATIONS = 600000
DEVICE_TYPE = 25          # "Linux CLI" in Bitwarden's device types
CLIENT_VERSION = "2025.12.0"   # the web vault Vaultwarden 1.37 ships; it wants a client version header
ORG_ADMIN, ORG_USER = 1, 2
INVITED, ACCEPTED, CONFIRMED = 0, 1, 2


class VaultError(SetupError):
    def __init__(self, message: str, status: int = 0) -> None:
        super().__init__(message)
        self.status = status


def _crypto() -> Any:
    try:
        from cryptography.hazmat.primitives import hashes, hmac, padding, serialization
        from cryptography.hazmat.primitives.asymmetric import padding as apad, rsa
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        from cryptography.hazmat.primitives.kdf.hkdf import HKDFExpand
        from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    except ImportError:
        raise SetupError("The device vault needs python3-cryptography (dnf install python3-cryptography).") from None

    class C:
        pass
    c = C()
    c.hashes, c.hmac, c.padding, c.serialization = hashes, hmac, padding, serialization
    c.apad, c.rsa, c.Cipher, c.algorithms, c.modes = apad, rsa, Cipher, algorithms, modes
    c.HKDFExpand, c.PBKDF2HMAC = HKDFExpand, PBKDF2HMAC
    return c


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def unb64(text: str) -> bytes:
    return base64.b64decode(text)


# ---------------------------------------------------------------------------------------------- keys and strings
class SymKey:
    """A Bitwarden symmetric key: 32 bytes AES-256 + 32 bytes HMAC-SHA256."""

    def __init__(self, raw: bytes) -> None:
        if len(raw) != 64:
            raise VaultError("A vault key has the wrong length.")
        self.raw = raw
        self.enc, self.mac = raw[:32], raw[32:]

    @classmethod
    def new(cls) -> SymKey:
        return cls(os.urandom(64))


def master_key(password: str, email: str, kdf: int = KDF_PBKDF2, iterations: int = ITERATIONS,
               memory: int | None = None, parallelism: int | None = None) -> bytes:
    c = _crypto()
    salt = email.strip().lower().encode()
    if kdf == KDF_PBKDF2:
        return c.PBKDF2HMAC(c.hashes.SHA256(), 32, salt, iterations).derive(password.encode())
    if kdf == KDF_ARGON2ID:
        try:
            from cryptography.hazmat.primitives.kdf.argon2 import Argon2id
        except ImportError:
            raise VaultError("This account uses Argon2id, which this python3-cryptography cannot do.") from None
        return Argon2id(salt=hashlib.sha256(salt).digest(), length=32, iterations=iterations, lanes=parallelism or 4,
                        memory_cost=(memory or 64) * 1024).derive(password.encode())
    raise VaultError(f"Unknown key derivation {kdf}.")


def master_password_hash(mkey: bytes, password: str) -> str:
    c = _crypto()
    return b64(c.PBKDF2HMAC(c.hashes.SHA256(), 32, password.encode(), 1).derive(mkey))


def stretch(mkey: bytes) -> SymKey:
    c = _crypto()
    enc = c.HKDFExpand(c.hashes.SHA256(), 32, b"enc").derive(mkey)
    mac = c.HKDFExpand(c.hashes.SHA256(), 32, b"mac").derive(mkey)
    return SymKey(enc + mac)


def encrypt(key: SymKey, data: bytes | str) -> str:
    """EncString type 2 (AES-256-CBC + HMAC-SHA256)."""
    c = _crypto()
    if isinstance(data, str):
        data = data.encode()
    iv = os.urandom(16)
    padder = c.padding.PKCS7(128).padder()
    padded = padder.update(data) + padder.finalize()
    enc = c.Cipher(c.algorithms.AES(key.enc), c.modes.CBC(iv)).encryptor()
    ct = enc.update(padded) + enc.finalize()
    mac = c.hmac.HMAC(key.mac, c.hashes.SHA256())
    mac.update(iv + ct)
    return f"2.{b64(iv)}|{b64(ct)}|{b64(mac.finalize())}"


def decrypt(key: SymKey, text: str) -> bytes:
    c = _crypto()
    kind, _, rest = (text or "").partition(".")
    if kind != "2":
        raise VaultError(f"Unexpected encryption type {kind!r} in the vault.")
    iv, ct, mac = (unb64(p) for p in rest.split("|"))
    check = c.hmac.HMAC(key.mac, c.hashes.SHA256())
    check.update(iv + ct)
    try:
        check.verify(mac)
    except Exception:  # noqa: BLE001 - cryptography's InvalidSignature
        raise VaultError("A vault item failed its integrity check (wrong key or damaged).") from None
    dec = c.Cipher(c.algorithms.AES(key.enc), c.modes.CBC(iv)).decryptor()
    padded = dec.update(ct) + dec.finalize()
    unpad = c.padding.PKCS7(128).unpadder()
    return unpad.update(padded) + unpad.finalize()


def rsa_keypair() -> tuple[bytes, bytes]:
    """(public key SPKI DER, private key PKCS#8 DER), RSA 2048 as Bitwarden uses."""
    c = _crypto()
    priv = c.rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pub = priv.public_key().public_bytes(c.serialization.Encoding.DER,
                                         c.serialization.PublicFormat.SubjectPublicKeyInfo)
    der = priv.private_bytes(c.serialization.Encoding.DER, c.serialization.PrivateFormat.PKCS8,
                             c.serialization.NoEncryption())
    return pub, der


def _oaep(c: Any) -> Any:
    return c.apad.OAEP(mgf=c.apad.MGF1(algorithm=c.hashes.SHA1()), algorithm=c.hashes.SHA1(), label=None)


def rsa_encrypt(public_der: bytes, data: bytes) -> str:
    """EncString type 4: RSA-OAEP-SHA1 (how Bitwarden shares organisation keys)."""
    c = _crypto()
    pub = c.serialization.load_der_public_key(public_der)
    return "4." + b64(pub.encrypt(data, _oaep(c)))


def rsa_decrypt(private_der: bytes, text: str) -> bytes:
    c = _crypto()
    kind, _, rest = (text or "").partition(".")
    if kind not in ("3", "4"):
        raise VaultError(f"Unexpected key type {kind!r} for an organisation key.")
    priv = c.serialization.load_der_private_key(private_der, password=None)
    return priv.decrypt(unb64(rest.split("|")[0]), _oaep(c))


def admin_token_hash(token: str) -> str | None:
    """An Argon2id PHC string for Vaultwarden's ADMIN_TOKEN (its "hash" preset), or None when this
    python3-cryptography cannot do Argon2 (then the token is given as it is; Vaultwarden warns in its log)."""
    try:
        from cryptography.hazmat.primitives.kdf.argon2 import Argon2id
    except ImportError:
        return None
    salt = os.urandom(32)
    try:
        digest = Argon2id(salt=salt, length=32, iterations=3, lanes=4, memory_cost=65540).derive(token.encode())
    except Exception:  # noqa: BLE001 - an OpenSSL without Argon2
        return None
    enc = lambda b: base64.b64encode(b).decode().rstrip("=")  # noqa: E731
    return f"$argon2id$v=19$m=65540,t=3,p=4${enc(salt)}${enc(digest)}"


# ---------------------------------------------------------------------------------------------------- the client
class Vaultwarden:
    def __init__(self, base: str, email: str, password: str, *, device_id: str | None = None,
                 transport: Any = None, timeout: float = 30) -> None:
        self.base = base.rstrip("/")
        self.email = email.lower()
        self._password = password
        self.device_id = device_id or str(uuid.uuid4())
        self.transport = transport or urllib_transport
        self.timeout = timeout
        self._token: str | None = None
        self.user_key: SymKey | None = None
        self.private_key: bytes | None = None
        self._admin_cookie: str | None = None
        self.user_id: str | None = None

    # ------------------------------------------------------------------------------------------ plumbing
    def http(self, method: str, path: str, *, body: Any = None, form: dict | None = None, auth: bool = True,
             headers: dict | None = None, ok: tuple = (200, 204)) -> tuple[Any, dict]:
        h = {"Accept": "application/json", "Bitwarden-Client-Name": "cli", "Bitwarden-Client-Version": CLIENT_VERSION,
             **(headers or {})}
        data = None
        if form is not None:
            data = urllib.parse.urlencode(form).encode()
            h["Content-Type"] = "application/x-www-form-urlencoded"
        elif body is not None:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        if auth:
            h["Authorization"] = f"Bearer {self.token()}"
        try:
            status, rh, raw = self.transport(method, self.base + path, h, data, self.timeout)
        except Unreachable:
            raise VaultError(f"The vault (Vaultwarden) does not answer at {self.base}.") from None
        if status not in ok:
            msg = ""
            try:
                parsed = json.loads(raw or b"{}")
                msg = (parsed.get("message") or parsed.get("error_description") or parsed.get("Message")
                       or (parsed.get("errorModel") or {}).get("message") or "")
            except (ValueError, AttributeError):
                pass
            raise VaultError(f"The vault refused {method} {path.split('?')[0]} (HTTP {status}"
                             f"{': ' + msg if msg else ''})", status)
        try:
            return (json.loads(raw) if raw else None), rh
        except ValueError:
            return raw.decode(errors="replace"), rh

    def alive(self) -> bool:
        try:
            status, _, _ = self.transport("GET", self.base + "/alive", {}, None, 5)
        except Unreachable:
            return False
        return status == 200

    # ------------------------------------------------------------------------------------------ the admin panel
    def admin_login(self, admin_token: str) -> None:
        status, headers, _ = self.transport(
            "POST", self.base + "/admin", {"Content-Type": "application/x-www-form-urlencoded"},
            urllib.parse.urlencode({"token": admin_token}).encode(), self.timeout)
        cookie = next((v for k, v in headers.items() if k.lower() == "set-cookie" and "VW_ADMIN=" in v), "")
        if status not in (200, 303) or not cookie:
            raise VaultError("Quorate could not open the vault's admin panel with its admin token.", status)
        self._admin_cookie = cookie.split(";", 1)[0]

    def admin_invite(self, email: str) -> None:
        self.http("POST", "/admin/invite", body={"email": email}, auth=False, headers={"Cookie": self._admin_cookie},
                  ok=(200, 204, 409))

    # ------------------------------------------------------------------------------------------ the account
    def prelogin(self) -> dict:
        for path in ("/identity/accounts/prelogin", "/api/accounts/prelogin"):
            try:
                data, _ = self.http("POST", path, body={"email": self.email}, auth=False)
                return {k[0].lower() + k[1:]: v for k, v in (data or {}).items()}
            except VaultError as exc:
                if exc.status != 404:
                    raise
        raise VaultError("The vault has no prelogin endpoint (unexpected Vaultwarden version).")

    def register(self, name: str = "Quorate") -> None:
        """Make this account (it must have been invited when sign-ups are closed): PBKDF2 600 000."""
        mkey = master_key(self._password, self.email, KDF_PBKDF2, ITERATIONS)
        stretched = stretch(mkey)
        user_key = SymKey.new()
        pub, priv = rsa_keypair()
        keys = {"publicKey": b64(pub), "encryptedPrivateKey": encrypt(user_key, priv)}
        common = {"email": self.email, "masterPasswordHash": master_password_hash(mkey, self._password),
                  "masterPasswordHint": None, "kdf": KDF_PBKDF2, "kdfIterations": ITERATIONS}
        # Vaultwarden 1.35+ (Bitwarden's newer flow): ask for the e-mail check, which answers with the token
        # itself when the vault sends no mail; then finish. Older Vaultwardens took /api/accounts/register.
        try:
            token, _ = self.http("POST", "/identity/accounts/register/send-verification-email", auth=False,
                                 body={"email": self.email, "name": name, "receiveMarketingEmails": False})
        except VaultError as exc:
            if exc.status not in (404, 405):
                raise
            self.http("POST", "/api/accounts/register", auth=False, body={
                **common, "name": name, "key": encrypt(stretched, user_key.raw), "keys": keys})
            return
        if not isinstance(token, str) or not token:
            raise VaultError("The vault wants to e-mail a check before it makes Quorate's account; turn its mail off "
                             "or make the account by hand.")
        self.http("POST", "/identity/accounts/register/finish", auth=False, body={
            **common, "emailVerificationToken": token, "userSymmetricKey": encrypt(stretched, user_key.raw),
            "userAsymmetricKeys": keys})

    def login(self) -> None:
        pre = self.prelogin()
        kdf = int(pre.get("kdf", KDF_PBKDF2))
        mkey = master_key(self._password, self.email, kdf, int(pre.get("kdfIterations", ITERATIONS)),
                          pre.get("kdfMemory"), pre.get("kdfParallelism"))
        form = {"grant_type": "password", "username": self.email, "password": master_password_hash(mkey, self._password),
                "scope": "api offline_access", "client_id": "cli", "deviceType": str(DEVICE_TYPE),
                "deviceIdentifier": self.device_id, "deviceName": "quorate"}
        data, _ = self.http("POST", "/identity/connect/token", form=form, auth=False, ok=(200,))
        data = {k.lower(): v for k, v in (data or {}).items()}
        self._token = data["access_token"]
        try:
            claims = data["access_token"].split(".")[1]
            self.user_id = json.loads(base64.urlsafe_b64decode(claims + "=" * (-len(claims) % 4))).get("sub")
        except (IndexError, ValueError):
            self.user_id = None
        self._expires = time.time() + int(data.get("expires_in", 3600)) - 60
        self.user_key = SymKey(decrypt(stretch(mkey), data["key"]))
        self.private_key = decrypt(self.user_key, data["privatekey"])

    def token(self) -> str:
        if not self._token or time.time() > getattr(self, "_expires", 0):
            self.login()
        return self._token or ""

    def ensure_account(self, admin_token: str) -> bool:
        """Sign in; the first time, invite and register the account. True when it was made now."""
        try:
            self.login()
            return False
        except VaultError as exc:
            if exc.status not in (400, 401):
                raise
        self.admin_login(admin_token)
        self.admin_invite(self.email)
        self.register()
        self.login()
        return True

    # ------------------------------------------------------------------------------------------ organisation
    def sync(self) -> dict:
        data, _ = self.http("GET", "/api/sync?excludeDomains=true")
        return data or {}

    def org_key(self, org: dict) -> SymKey:
        assert self.private_key is not None
        return SymKey(rsa_decrypt(self.private_key, org["key"]))

    def ensure_org(self, name: str = "Quorate", collection: str = "Devices") -> dict:
        """{"org", "collection", "key"}: the organisation Quorate owns and its collection, made the first time."""
        self.token()
        sync = self.sync()
        org = next((o for o in (sync.get("profile") or {}).get("organizations", [])
                    if o.get("name") == name and o.get("type") == 0), None)
        if org is None:
            key = SymKey.new()
            pub, priv = rsa_keypair()
            assert self.user_key is not None
            mine, _ = self.http("GET", "/api/accounts/profile")
            my_pub, _ = self.http("GET", f"/api/users/{mine['id']}/public-key")
            made, _ = self.http("POST", "/api/organizations", body={
                "name": name, "billingEmail": self.email, "planType": 0,
                "key": rsa_encrypt(unb64(my_pub["publicKey"]), key.raw),
                "keys": {"publicKey": b64(pub), "encryptedPrivateKey": encrypt(key, priv)},
                "collectionName": encrypt(key, collection)})
            org_id = made["id"]
        else:
            org_id = org["id"]
            key = self.org_key(org)
        colls, _ = self.http("GET", f"/api/organizations/{org_id}/collections")
        found = None
        for row in (colls or {}).get("data", []):
            try:
                if decrypt(key, row["name"]).decode() == collection:
                    found = row["id"]
            except VaultError:
                continue
        if found is None:
            row, _ = self.http("POST", f"/api/organizations/{org_id}/collections",
                               body={"name": encrypt(key, collection), "groups": [], "users": []})
            found = row["id"]
        return {"org": org_id, "collection": found, "key": key}

    # ------------------------------------------------------------------------------------------ items
    def add_login(self, org: dict, *, name: str, username: str, password: str, uri: str = "",
                  notes: str = "") -> str:
        key = org["key"]
        self.token()
        cipher = {"type": 1, "organizationId": org["org"], "encryptedFor": self.user_id, "name": encrypt(key, name),
                  "notes": encrypt(key, notes) if notes else None, "favorite": False, "reprompt": 0,
                  "login": {"username": encrypt(key, username) if username else None,
                            "password": encrypt(key, password),
                            "uris": [{"uri": encrypt(key, uri), "match": None}] if uri else [], "totp": None},
                  "fields": []}
        made, _ = self.http("POST", "/api/ciphers/create", body={"cipher": cipher, "collectionIds": [org["collection"]]})
        return made["id"]

    def get_login(self, org: dict, cipher_id: str) -> dict:
        data, _ = self.http("GET", f"/api/ciphers/{cipher_id}")
        key = org["key"]
        login = data.get("login") or {}
        return {"name": decrypt(key, data["name"]).decode(),
                "username": decrypt(key, login["username"]).decode() if login.get("username") else "",
                "password": decrypt(key, login["password"]).decode() if login.get("password") else ""}

    def update_password(self, org: dict, cipher_id: str, password: str) -> None:
        data, _ = self.http("GET", f"/api/ciphers/{cipher_id}")
        data["login"]["password"] = encrypt(org["key"], password)
        body = {k: data.get(k) for k in ("type", "organizationId", "name", "notes", "favorite", "reprompt", "login",
                                          "fields")}
        body["fields"] = body["fields"] or []
        body["lastKnownRevisionDate"] = data.get("revisionDate")
        body["encryptedFor"] = self.user_id
        self.http("PUT", f"/api/ciphers/{cipher_id}", body=body)

    def delete_login(self, cipher_id: str) -> None:
        self.http("PUT", f"/api/ciphers/{cipher_id}/delete", ok=(200, 204, 404))

    # ------------------------------------------------------------------------------------------ members
    def members(self, org: dict) -> list[dict]:
        data, _ = self.http("GET", f"/api/organizations/{org['org']}/users")
        return [{k[0].lower() + k[1:]: v for k, v in row.items()} for row in (data or {}).get("data", [])]

    def invite(self, org: dict, email: str, admin: bool = True) -> None:
        self.http("POST", f"/api/organizations/{org['org']}/users/invite", body={
            "emails": [email.lower()], "type": ORG_ADMIN if admin else ORG_USER, "accessAll": False,
            "collections": [{"id": org["collection"], "readOnly": False, "hidePasswords": False, "manage": True}],
            "groups": [], "permissions": {}})

    def confirm(self, org: dict, member: dict) -> None:
        pub, _ = self.http("GET", f"/api/users/{member['userId']}/public-key")
        key = rsa_encrypt(unb64(pub["publicKey"]), org["key"].raw)
        self.http("POST", f"/api/organizations/{org['org']}/users/{member['id']}/confirm", body={"key": key})

    def remove_member(self, org: dict, member: dict) -> None:
        self.http("DELETE", f"/api/organizations/{org['org']}/users/{member['id']}", ok=(200, 204, 404))

    def sync_members(self, org: dict, admins: list[str]) -> dict:
        """Administrators (emails) become admins of the organisation: invited, then confirmed (Quorate shares the
        organisation key with them) once they have made their vault. Others Quorate invited are removed."""
        want = {e.lower() for e in admins if e}
        done = {"invited": [], "confirmed": [], "removed": []}
        rows = self.members(org)
        have = {m.get("email", "").lower(): m for m in rows}
        for email in sorted(want - set(have)):
            self.invite(org, email)
            done["invited"].append(email)
        for email, member in have.items():
            if email == self.email:
                continue
            if email not in want:
                self.remove_member(org, member)
                done["removed"].append(email)
            elif member.get("status") == ACCEPTED:
                self.confirm(org, member)
                done["confirmed"].append(email)
        return done


# ============================================================================================ in memory
class MemoryVaultwarden:
    """The part of Vaultwarden's API the client above uses, in memory (a transport for tests and dry runs). It
    keeps what clients send (encrypted strings it cannot read, like the real server) and checks the master
    password hash, so the client's real cryptography is exercised end to end."""

    def __init__(self, admin_token: str = "") -> None:
        self.admin_token = admin_token
        self.users: dict[str, dict] = {}         # email -> user
        self.orgs: dict[str, dict] = {}
        self.ciphers: dict[str, dict] = {}
        self.calls: list[tuple[str, str]] = []
        self.down = False

    def _user_by_token(self, headers: dict) -> dict | None:
        token = (headers.get("Authorization") or "")[7:]
        return next((u for u in self.users.values() if token and token in u.get("tokens", ())), None)

    def __call__(self, method: str, url: str, headers: dict, body: bytes | None, timeout: float):
        if self.down:
            raise Unreachable("the vault does not answer (test)")
        path = urllib.parse.urlsplit(url).path
        self.calls.append((method, path))
        data: Any = None
        if body:
            try:
                data = json.loads(body)
            except ValueError:
                data = dict(urllib.parse.parse_qsl(body.decode()))
        out = self.route(method, path, data, headers)
        status, payload = out[0], out[1]
        rheaders = out[2] if len(out) > 2 else {}
        raw = b"" if payload is None else (payload.encode() if isinstance(payload, str) else json.dumps(payload).encode())
        return status, rheaders, raw

    def route(self, method, path, data, headers):   # noqa: C901 - one table of the API
        if path == "/alive":
            return 200, "now"
        if path == "/admin" and method == "POST":
            if data.get("token") != self.admin_token:
                return 401, None
            return 200, "ok", {"Set-Cookie": "VW_ADMIN=cookie; Path=/admin"}
        if path == "/admin/invite":
            if "VW_ADMIN=cookie" not in (headers.get("Cookie") or ""):
                return 401, None
            if data["email"] in self.users:
                return 409, {"message": "User already exists"}
            self.users[data["email"]] = {"id": str(uuid.uuid4()), "email": data["email"], "status": "invited"}
            return 200, {"email": data["email"]}
        if path == "/identity/accounts/prelogin":
            user = self.users.get(data["email"], {})
            return 200, {"kdf": user.get("kdf", 0), "kdfIterations": user.get("kdfIterations", ITERATIONS)}
        if path == "/identity/accounts/register/send-verification-email":
            return 200, f"verify:{data['email']}"
        if path == "/identity/accounts/register/finish":
            user = self.users.get(data["email"])
            if not user or user.get("status") != "invited" or data["emailVerificationToken"] != f"verify:{data['email']}":
                return 400, {"message": "Registration not allowed or user already exists"}
            user.update(status="active", hash=data["masterPasswordHash"], key=data["userSymmetricKey"],
                        publicKey=data["userAsymmetricKeys"]["publicKey"],
                        privateKey=data["userAsymmetricKeys"]["encryptedPrivateKey"], kdf=data["kdf"],
                        kdfIterations=data["kdfIterations"])
            for org in self.orgs.values():
                for m in org["members"].values():
                    if m["email"] == data["email"] and m["status"] == INVITED:
                        m.update(status=ACCEPTED, userId=user["id"])
            return 200, None
        if path == "/identity/connect/token":
            user = self.users.get(data.get("username"))
            if not user or user.get("hash") != data.get("password"):
                return 400, {"error": "invalid_grant", "error_description": "Username or password is incorrect."}
            claims = base64.urlsafe_b64encode(json.dumps({"sub": user["id"]}).encode()).decode().rstrip("=")
            token = f"h.{claims}.s{uuid.uuid4().hex}"
            user.setdefault("tokens", []).append(token)
            return 200, {"access_token": token, "expires_in": 7200, "Key": user["key"],
                         "PrivateKey": user["privateKey"]}
        me = self._user_by_token(headers)
        if me is None:
            return 401, None
        parts = [p for p in path.split("/") if p][1:]       # after "api"
        if parts == ["sync"]:
            orgs = [{"id": oid, "name": o["name"], "type": m["type"], "key": m["key"]}
                    for oid, o in self.orgs.items() for m in o["members"].values()
                    if m.get("userId") == me["id"] and m["status"] == CONFIRMED]
            mine = {o["id"] for o in orgs}
            return 200, {"profile": {"id": me["id"], "email": me["email"], "organizations": orgs},
                         "ciphers": [c for c in self.ciphers.values() if c["organizationId"] in mine]}
        if parts == ["accounts", "profile"]:
            return 200, {"id": me["id"], "email": me["email"]}
        if len(parts) == 3 and parts[0] == "users" and parts[2] == "public-key":
            user = next((u for u in self.users.values() if u["id"] == parts[1]), None)
            return (200, {"publicKey": user["publicKey"]}) if user else (404, None)
        if parts == ["organizations"] and method == "POST":
            oid, cid = str(uuid.uuid4()), str(uuid.uuid4())
            self.orgs[oid] = {"name": data["name"], "collections": {cid: data["collectionName"]},
                              "members": {str(uuid.uuid4()): {"userId": me["id"], "email": me["email"], "type": 0,
                                                             "status": CONFIRMED, "key": data["key"]}}}
            return 200, {"id": oid}
        if len(parts) >= 3 and parts[0] == "organizations":
            org = self.orgs.get(parts[1])
            if org is None:
                return 404, None
            if parts[2] == "collections":
                if method == "GET":
                    return 200, {"data": [{"id": k, "name": v} for k, v in org["collections"].items()]}
                cid = str(uuid.uuid4())
                org["collections"][cid] = data["name"]
                return 200, {"id": cid}
            if parts[2] == "users" and len(parts) == 3:
                return 200, {"data": [{"id": mid, **{k: m[k] for k in ("email", "status", "type")},
                                       "userId": m.get("userId")} for mid, m in org["members"].items()]}
            if parts[2:] == ["users", "invite"]:
                for email in data["emails"]:
                    user = self.users.get(email)
                    active = bool(user and user.get("status") == "active")
                    org["members"][str(uuid.uuid4())] = {"email": email, "type": data["type"], "key": None,
                                                         "status": ACCEPTED if active else INVITED,
                                                         "userId": user["id"] if active else None}
                return 200, None
            if len(parts) == 5 and parts[2] == "users" and parts[4] == "confirm":
                org["members"][parts[3]].update(status=CONFIRMED, key=data["key"])
                return 200, None
            if len(parts) == 4 and parts[2] == "users" and method == "DELETE":
                org["members"].pop(parts[3], None)
                return 200, None
        if parts == ["ciphers", "create"]:
            if not data["cipher"].get("encryptedFor"):
                return 422, None
            cid = str(uuid.uuid4())
            self.ciphers[cid] = {**data["cipher"], "id": cid, "collectionIds": data["collectionIds"],
                                 "revisionDate": "2026-11-26T00:00:00Z"}
            return 200, {"id": cid}
        if len(parts) >= 2 and parts[0] == "ciphers":
            cipher = self.ciphers.get(parts[1])
            if cipher is None:
                return 404, None
            if len(parts) == 3 and parts[2] == "delete":
                cipher["deletedDate"] = "now"
                return 200, None
            if method == "GET":
                return 200, cipher
            if method == "PUT":
                cipher.update({k: v for k, v in data.items() if k != "lastKnownRevisionDate"})
                return 200, cipher
        return 404, None

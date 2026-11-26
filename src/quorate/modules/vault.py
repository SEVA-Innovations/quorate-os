"""Device vault: a unique, strong admin password for every router, camera, switch and printer, kept encrypted.

Consumer editions: Vaultwarden (https://vault.<domain>), a Bitwarden-compatible password manager. Every person
signs in with their single sign-on account and keeps their own passwords; Quorate is itself a member that owns the
organisation "Quorate" with the collection "Devices", puts the device passwords there, and shares it with the
administrators (it invites them and, once they have made their vault, confirms them with the organisation key).

DOD editions: Vaultwarden's cryptography is not FIPS-validated, so it is not offered. Device passwords go to a sealed
store that the system's OpenSSL keeps (CMS, AES-256-GCM, RSA-OAEP-SHA-256; quorate/modules/_sealed.py): shown once
when made, revealed again only on an administrator's explicit request, each time written to the audit log.
"""

from __future__ import annotations

import json
import re
import secrets
import time

from quorate.module import Module, SetupError
from quorate.modules import _idhelpers as h
from quorate.modules._sealed import SealedStore
from quorate.platform import ALL_EDITIONS
from quorate.schema import field, info, option, warning

STATE_DIR = "/var/lib/quorate/vault"
INDEX = f"{STATE_DIR}/devices.json"
VW_STATE = f"{STATE_DIR}/vaultwarden.json"
BASE = "http://127.0.0.1:8960"
ROUTE = "vault"
TOKEN = "vault.admin-token"
TOKEN_HASH = "vault.admin-token-hash"
SERVICE_PW_NAME = "vault.service-password"
KINDS = {"router": "Router", "camera": "Camera", "switch": "Switch", "printer": "Printer", "nas": "Storage (NAS)",
         "other": "Other device"}
DEFAULT_USERS = {"router": "admin", "camera": "quorate", "switch": "admin", "printer": "admin", "nas": "admin",
                 "other": "admin"}


_DRY: dict = {}


def service_email(ctx) -> str:
    return f"quorate-vault@{ctx.domain}"


def audit(ctx, what: str, item: str, **extra) -> None:
    line = json.dumps({"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "by": ctx.user or "", "action": what,
                       "credential": item, **extra}, sort_keys=True)
    try:
        log = ctx.path("/var/log/quorate/vault.log")
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a") as fh:
            fh.write(line + "\n")
        log.chmod(0o600)
    except OSError:
        pass
    ctx.run(["logger", "-t", "quorate-vault", line], check=False, timeout=10)


class Vault(Module):
    id = "vault"
    title = "Device vault"
    summary = "A strong, different admin password for every router, camera, switch and printer, kept encrypted."
    group = "People"
    order = 45
    editions = ALL_EDITIONS
    requires = ("gateway",)
    optional = True
    default_enabled = True

    # ------------------------------------------------------------------------------------------ the index
    def index(self, ctx) -> dict:
        data = ctx.read_json(INDEX, {}) or {}
        data.setdefault("credentials", {})
        return data

    def save_index(self, ctx, data: dict) -> None:
        ctx.mkdir(STATE_DIR, 0o700)
        ctx.write_json(INDEX, data, mode=0o600)

    def backend(self, ctx) -> str:
        return "sealed" if ctx.is_dod else "vaultwarden"

    # ------------------------------------------------------------------------------------------ schema
    def schema(self, ctx):
        if ctx.is_dod:
            fields = [
                info("Device passwords are sealed on this server with its FIPS-mode OpenSSL (AES-256-GCM, the key "
                     "wrapped with RSA-OAEP). Only administrators can see one again, and every look is logged."),
                warning("Vaultwarden is not offered in the DOD editions: its cryptography is not FIPS-validated.",
                        level="info"),
                {"key": "recovery", "type": "secret_reveal", "action": "recovery_key", "label": "Recovery key",
                 "help": "Opens a backup of the vault on another server if this one is lost. Making a new one "
                         "replaces the old one."},
            ]
        else:
            fields = [
                info(f"Everyone signs in at https://{ctx.fqdn(ROUTE)} with their single sign-on account and keeps "
                     "their own passwords. Device passwords Quorate makes go to the Devices collection, shared "
                     "with the administrators."),
                field("devices_for", "select", "Who sees the device passwords", default="admins",
                      options=[option("admins", "Administrators"),
                               option("family", "Administrators and Family")]),
                {"key": "admin_token", "type": "secret_reveal", "action": "admin_token",
                 "label": "Vault admin panel token", "help": f"For https://{ctx.fqdn(ROUTE)}/admin (rarely needed)."},
            ]
        return {"summary": ("A sealed store for the admin passwords of your routers, cameras, switches and printers."
                            if ctx.is_dod else "A password manager for everyone, and a shared Devices collection for "
                            "the admin passwords of your routers, cameras, switches and printers."),
                "fields": fields}

    def status(self, ctx):
        data = self.index(ctx)
        out = {"backend": self.backend(ctx), "credentials": len(data["credentials"]),
               "kinds": {k: sum(1 for c in data["credentials"].values() if c.get("kind") == k) for k in KINDS}}
        if not ctx.is_dod:
            vw = ctx.read_json(VW_STATE, {}) or {}
            out.update(url=f"https://{ctx.fqdn(ROUTE)}", members=vw.get("members", {}), ready=bool(vw.get("org")),
                       links=[{"name": "Vault", "url": f"https://{ctx.fqdn(ROUTE)}",
                               "about": "Everyone's passwords and the Devices collection"}])
        else:
            out.update(ready=SealedStore(ctx).ready(), escrow=ctx.exists("/var/lib/quorate/vault/escrow.p8"))
        return out

    # ------------------------------------------------------------------------------------------ apply
    def apply(self, ctx, choices):
        ctx.mkdir(STATE_DIR, 0o700)
        if ctx.is_dod:
            if SealedStore(ctx).ensure_key():
                ctx.say("Made the device vault's key (RSA 3072, with this server's OpenSSL)")
            ctx.say(f"Device vault: sealed store, {len(self.index(ctx)['credentials'])} device passwords")
            return
        token = ctx.secrets.get_or_create(TOKEN, 32, "urlsafe")
        hashed = ctx.secrets.get(TOKEN_HASH)
        if not hashed:
            from quorate.modules._bitwarden import admin_token_hash
            hashed = admin_token_hash(token)
            if hashed:
                ctx.secrets.set(TOKEN_HASH, hashed)
            else:
                ctx.warn("This server's python3-cryptography cannot do Argon2, so the vault's admin token is kept as "
                         "it is (Vaultwarden says so in its log).")
                hashed = token
        h.write_ca_bundle(ctx)
        ctx.stacks.install("vault", env={"VW_ADMIN_TOKEN": hashed})
        if ctx.stacks.up("vault") != 0:
            raise SetupError("The vault did not start (docker compose failed); its log is in Dozzle.")
        client = ctx.identity.get("vaultwarden")                 # asked for by stack.json "oidc" (install)
        if not (client and client.ready):
            ctx.detail("The vault signs people in with its own master passwords until Accounts is on.")
        try:
            org = self.vaultwarden_org(ctx, wait=True)
            done = self.sync_members(ctx, org, choices.get("devices_for") or "admins")
        except SetupError as exc:
            ctx.warn(f"The vault runs, but Quorate could not set up its Devices collection yet: {exc}")
            return
        extra = ""
        if done.get("invited") or done.get("confirmed"):
            extra = f" ({len(done.get('invited', []))} invited, {len(done.get('confirmed', []))} confirmed)"
        ctx.say(f"Vault: https://{ctx.fqdn(ROUTE)}; the Devices collection is shared with the administrators{extra}")

    def disable(self, ctx):
        if not ctx.is_dod:
            ctx.stacks.down("vault")
        ctx.say("Device vault off (everything in it is kept)")

    # ------------------------------------------------------------------------------------------ Vaultwarden
    def client(self, ctx):
        from quorate.modules._bitwarden import Vaultwarden
        state = ctx.read_json(VW_STATE, {}) or {}
        device = state.get("device") or str(__import__("uuid").uuid4())
        if state.get("device") != device:
            self._save_vw(ctx, {**state, "device": device})
        transport = getattr(ctx, "vault_transport", None)
        if transport is None and ctx.dry_run:              # a dry run: a vault in memory (this process only)
            from quorate.modules._bitwarden import MemoryVaultwarden
            transport = _DRY.setdefault(str(ctx.root), MemoryVaultwarden(ctx.secrets.get_or_create(TOKEN, 32,
                                                                                                    "urlsafe")))
        return Vaultwarden(BASE, service_email(ctx), ctx.secrets.get_or_create(SERVICE_PW_NAME, 32, "urlsafe"),
                           device_id=device, transport=transport)

    def _save_vw(self, ctx, data: dict) -> None:
        ctx.mkdir(STATE_DIR, 0o700)
        ctx.write_json(VW_STATE, data, mode=0o600)

    def vaultwarden_org(self, ctx, wait: bool = False) -> dict:
        vw = self.client(ctx)
        if wait and not h.wait_until(vw.alive, 120, dry=ctx.dry_run):
            raise SetupError("the vault does not answer yet")
        if vw.ensure_account(ctx.secrets.get_or_create(TOKEN, 32, "urlsafe")):
            ctx.say(f"Made Quorate's own vault account ({service_email(ctx)})")
        org = vw.ensure_org("Quorate", "Devices")
        state = ctx.read_json(VW_STATE, {}) or {}
        if state.get("org") != org["org"] or state.get("collection") != org["collection"]:
            self._save_vw(ctx, {**state, "org": org["org"], "collection": org["collection"]})
        org["client"] = vw
        return org

    def sharing_emails(self, ctx, who: str) -> list[str]:
        """The emails of the people who see the Devices collection (from single sign-on)."""
        try:
            from quorate.modules.identity import connect
            kc = connect(ctx)
        except SetupError:
            return []
        groups = kc.groups()
        wanted = ["quorate-admins"] + (["family"] if who == "family" else [])
        emails = []
        for g in wanted:
            for member in kc.group_members(groups.get(g, "")) if g in groups else []:
                if member.get("email") and member.get("enabled", True):
                    emails.append(member["email"].lower())
        return sorted(set(emails))

    def sync_members(self, ctx, org: dict, who: str = "admins") -> dict:
        emails = self.sharing_emails(ctx, who)
        if not emails:
            return {}
        done = org["client"].sync_members(org, emails)
        state = ctx.read_json(VW_STATE, {}) or {}
        members = {m.get("email"): {0: "invited", 1: "accepted", 2: "confirmed"}.get(m.get("status"), "?")
                   for m in org["client"].members(org) if m.get("email") != service_email(ctx)}
        if state.get("members") != members:
            self._save_vw(ctx, {**state, "members": members, "changed_at": time.strftime("%Y-%m-%d %H:%M:%S")})
        return done

    def health(self, ctx):
        if ctx.is_dod:
            ok = SealedStore(ctx).ready()
            return {"ok": ok, "detail": "" if ok else "the device vault has no key", "services": [],
                    "public": {"credentials": len(self.index(ctx)["credentials"])}}
        state = ctx.stacks.states().get("vault", {})
        ok = bool(state.get("running")) if state.get("containers") else True
        return {"ok": ok, "detail": "" if ok else "the vault (Vaultwarden) is not running",
                "services": [{"name": "Vault (Vaultwarden)", "ok": ok}],
                "public": {"credentials": len(self.index(ctx)["credentials"]), "url": f"https://{ctx.fqdn(ROUTE)}"}}

    def maintain(self, ctx):
        """Daily: administrators who made their vault since yesterday get the Devices collection."""
        if ctx.is_dod or ctx.dry_run:
            return
        org = self.vaultwarden_org(ctx)
        self.sync_members(ctx, org, ctx.config.get("devices_for") or "admins")

    # ------------------------------------------------------------------------------------------ actions
    def actions(self):
        return h.quiet_actions({"list_device_credentials": self.list_device_credentials,
                "add_device_credential": self.add_device_credential,
                "rotate_device_credential": self.rotate_device_credential,
                "remove_device_credential": self.remove_device_credential,
                "reveal_device_credential": self.reveal_device_credential,
                "share_devices": self.share_devices, "admin_token": self.admin_token,
                "recovery_key": self.recovery_key})

    def _on(self, ctx) -> None:
        state = ctx.store.state("vault")
        if not (state.get("enabled") and state.get("applied_at")):
            raise SetupError("The device vault is not set up yet: turn it on in Setup and press Apply.")

    def list_device_credentials(self, ctx, payload):
        data = self.index(ctx)
        rows = [{"id": cid, **{k: c.get(k) for k in ("name", "kind", "address", "username", "updated_at")},
                 "onvif": c.get("onvif", "")}
                for cid, c in sorted(data["credentials"].items(), key=lambda kv: (kv[1].get("name") or "").lower())]
        values = {"credentials": rows, "backend": self.backend(ctx), "kinds": KINDS}
        if not ctx.is_dod:
            values["vault_url"] = f"https://{ctx.fqdn(ROUTE)}"
        return {"values": values}

    def _check(self, payload) -> dict:
        name = h.clean_name(payload.get("name") or "", 60)
        if not name:
            raise SetupError("Name: say which device this is, e.g. \"Living room router\".")
        kind = payload.get("kind") or "other"
        if kind not in KINDS:
            raise SetupError(f"Kind: one of {', '.join(KINDS)}.")
        address = str(payload.get("address") or "").strip()
        if address and not re.match(r"^[A-Za-z0-9.:/\[\]_%-]{1,200}$", address):
            raise SetupError("Address: an IP address, a name or a URL.")
        username = h.clean_name(payload.get("username") or DEFAULT_USERS[kind], 64).replace(" ", "")
        return {"name": name, "kind": kind, "address": address, "username": username,
                "notes": h.clean_name(payload.get("notes") or "", 500)}

    def _store(self, ctx, cid: str, rec: dict, password: str, existing: dict | None = None) -> dict:
        """Put the password in the vault; the index entry (no secret in it)."""
        if ctx.is_dod:
            SealedStore(ctx).seal(cid, json.dumps({"username": rec["username"], "password": password}))
            return {}
        org = self.vaultwarden_org(ctx)
        uri = rec["address"] if re.match(r"^https?://", rec["address"]) else (
            f"http://{rec['address']}" if rec["address"] else "")
        if existing and existing.get("cipher"):
            org["client"].update_password(org, existing["cipher"], password)
            return {"cipher": existing["cipher"]}
        notes = f"{KINDS[rec['kind']]}. Made by Quorate {time.strftime('%Y-%m-%d')}." + (
            f" {rec['notes']}" if rec["notes"] else "")
        cipher = org["client"].add_login(org, name=rec["name"], username=rec["username"], password=password, uri=uri,
                                         notes=notes)
        return {"cipher": cipher}

    def add_device_credential(self, ctx, payload):
        self._on(ctx)
        rec = self._check(payload)
        data = self.index(ctx)
        if any(c.get("name", "").lower() == rec["name"].lower() for c in data["credentials"].values()):
            raise SetupError(f"There is already a device called {rec['name']}: rotate its password instead.")
        password = h.device_password(int(payload.get("length") or 24), payload.get("symbols", True) is not False)
        cid = re.sub(r"[^a-z0-9]+", "-", rec["name"].lower()).strip("-")[:40] or "device"
        cid = f"{cid}-{secrets.token_hex(3)}"
        onvif_done = ""
        onvif = payload.get("onvif") or {}
        if rec["kind"] == "camera" and onvif.get("current_password"):
            onvif_done = self._onvif(ctx, rec, onvif, password)
        extra = self._store(ctx, cid, rec, password)
        data["credentials"][cid] = {**{k: rec[k] for k in ("name", "kind", "address", "username")}, **extra,
                                    "onvif": onvif_done, "updated_at": time.strftime("%Y-%m-%d %H:%M"),
                                    "created_at": time.strftime("%Y-%m-%d %H:%M")}
        self.save_index(ctx, data)
        audit(ctx, "add", cid, kind=rec["kind"], name=rec["name"])
        return self._made(ctx, cid, rec, password, onvif_done, "made")

    def _made(self, ctx, cid: str, rec: dict, password: str, onvif_done: str, verb: str) -> dict:
        where = "the Devices collection of the vault" if not ctx.is_dod else "the sealed device vault"
        if onvif_done:
            step = (f"The camera now has the account {rec['username']} ({onvif_done}). Switch its old admin "
                    "account off on the camera's own page once you have checked this one.")
        else:
            step = (f"Set it as the {rec['username']} password on the device's own admin page"
                    + (f" ({rec['address']})" if rec["address"] else "") + ".")
        result = {"ok": True, "message": f"A new password for {rec['name']} is {verb} and kept in {where}. {step}",
                  "secret": password, "secret_label": f"{rec['name']}: {rec['username']}",
                  "values": {"credential": {"id": cid, **{k: rec[k] for k in ("name", "kind", "address", "username")},
                                            "updated_at": time.strftime("%Y-%m-%d %H:%M")}}}
        if not ctx.is_dod:
            result.update(url=f"https://{ctx.fqdn(ROUTE)}", url_label="Open the vault")
        return result

    def _onvif(self, ctx, rec: dict, onvif: dict, password: str) -> str:
        from quorate.modules._onvif import Camera, device_url
        https = bool(onvif.get("https")) or rec["address"].startswith("https://")
        if ctx.is_dod and not https:
            raise SetupError("ONVIF over http:// would send the new password unencrypted, which the DOD editions "
                             "do not do: use the camera's https address, or set the password by hand.")
        url = device_url(rec["address"], https)
        camera = Camera(url, transport=getattr(ctx, "camera_transport", None))
        if ctx.dry_run and getattr(ctx, "camera_transport", None) is None:
            return "dry run"
        how = camera.set_account(str(onvif.get("current_username") or "admin"), str(onvif["current_password"]),
                                 rec["username"], password)
        audit(ctx, "onvif", rec["name"], url=url, how=how)
        return how

    def _item(self, ctx, payload) -> tuple[str, dict, dict]:
        data = self.index(ctx)
        cid = str(payload.get("id") or "")
        if cid not in data["credentials"]:
            raise SetupError("That device is not in the vault.")
        return cid, data["credentials"][cid], data

    def rotate_device_credential(self, ctx, payload):
        self._on(ctx)
        cid, rec, data = self._item(ctx, payload)
        full = {**rec, "notes": ""}
        password = h.device_password(int(payload.get("length") or 24), payload.get("symbols", True) is not False)
        onvif_done = ""
        onvif = payload.get("onvif") or {}
        if rec.get("kind") == "camera" and onvif.get("current_password"):
            onvif_done = self._onvif(ctx, full, onvif, password)
        extra = self._store(ctx, cid, full, password, existing=rec)
        rec.update(extra, updated_at=time.strftime("%Y-%m-%d %H:%M"), onvif=onvif_done or rec.get("onvif", ""))
        self.save_index(ctx, data)
        audit(ctx, "rotate", cid)
        return self._made(ctx, cid, full, password, onvif_done, "made (the old one no longer counts)")

    def remove_device_credential(self, ctx, payload):
        self._on(ctx)
        cid, rec, data = self._item(ctx, payload)
        if ctx.is_dod:
            SealedStore(ctx).remove(cid)
        elif rec.get("cipher"):
            org = self.vaultwarden_org(ctx)
            org["client"].delete_login(rec["cipher"])
        del data["credentials"][cid]
        self.save_index(ctx, data)
        audit(ctx, "remove", cid)
        where = "It is in the vault's trash for 30 days." if not ctx.is_dod else "Its sealed file is gone."
        return {"ok": True, "message": f"{rec.get('name')} was taken out of the device vault. {where}"}

    def reveal_device_credential(self, ctx, payload):
        """DOD: an administrator's explicit, logged look at one password. Consumer editions open the vault."""
        self._on(ctx)
        cid, rec, _ = self._item(ctx, payload)
        if not ctx.is_dod:
            return {"ok": True, "message": "Device passwords are in the vault's Devices collection.",
                    "url": f"https://{ctx.fqdn(ROUTE)}", "url_label": "Open the vault"}
        plain = SealedStore(ctx).unseal(cid)
        try:
            password = json.loads(plain).get("password", "")
        except ValueError:
            password = ""
        audit(ctx, "reveal", cid, name=rec.get("name"))
        return {"ok": True, "secret": password, "secret_label": f"{rec.get('name')}: {rec.get('username')}",
                "message": "This look was written to the audit log."}

    def share_devices(self, ctx, payload):
        """Consumer: invite administrators who are not members yet, confirm the ones who made their vault."""
        self._on(ctx)
        if ctx.is_dod:
            return {"ok": True, "message": "Only administrators see the sealed device vault, in the Control Center."}
        org = self.vaultwarden_org(ctx)
        done = self.sync_members(ctx, org, ctx.config.get("devices_for") or "admins")
        return {"ok": True, "message": f"Devices collection: {len(done.get('invited', []))} invited, "
                                       f"{len(done.get('confirmed', []))} confirmed, {len(done.get('removed', []))} "
                                       "removed."}

    def admin_token(self, ctx, payload):
        if ctx.is_dod:
            raise SetupError("There is no vault admin panel in the DOD editions.")
        audit(ctx, "admin_token", "vaultwarden")
        return {"ok": True, "secret": ctx.secrets.get_or_create(TOKEN, 32, "urlsafe"),
                "secret_label": "Vault admin panel token", "url": f"https://{ctx.fqdn(ROUTE)}/admin",
                "url_label": "Open the admin panel"}

    def recovery_key(self, ctx, payload):
        if not ctx.is_dod:
            raise SetupError("The vault's own recovery is your master password (and the vault's backups).")
        self._on(ctx)
        passphrase = h.one_time_password() + "-" + h.one_time_password()
        SealedStore(ctx).escrow(passphrase)
        audit(ctx, "recovery_key", "sealed")
        return {"ok": True, "secret": passphrase, "secret_label": "Device vault recovery key",
                "message": "Keep it offline (printed, in a safe). With a backup of /var/lib/quorate/vault it opens "
                           "the device vault on a new server; a new key replaces this one."}

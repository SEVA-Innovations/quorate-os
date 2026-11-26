"""Logins for things, not people (blueprint 3.9a): a TV, a kiosk screen, a CIPHER capture station, an automation.

  tv       a Jellyfin account that can only watch (no settings, no deleting, no admin); Plex needs plex.tv for its
           managed users, so Quorate says what to do there
  kiosk    desktop editions: a locked-down computer account whose session is one app full screen (Firefox in a
           kiosk compositor); consumer editions may sign it in by themselves, DOD editions never do (the notice
           and consent come first, docs/decisions/desktop-dod.md)
  capture  a CIPHER capture station: the cipher module's add_capture_account (S5), through the engine
  service  an API token for automation: a Keycloak client with its own secret (OAuth 2 client credentials)
"""

from __future__ import annotations

import json
import re
import secrets
import time

from quorate.module import Module, SetupError
from quorate.modules import _idhelpers as h
from quorate.schema import field, info, option

STATE_DIR = "/var/lib/quorate/logins"
INDEX = f"{STATE_DIR}/logins.json"
JELLYFIN_KEY = "logins.jellyfin-api-key"
SESSION_SRC = "/usr/share/quorate/identity/quorate-kiosk.desktop"
SESSION = "/usr/share/wayland-sessions/quorate-kiosk.desktop"
AUTOLOGIN = "/etc/sddm.conf.d/20-quorate-kiosk.conf"
KINDS = {"tv": "TV", "kiosk": "Kiosk screen", "capture": "CIPHER capture station", "service": "Service (API token)"}
TV_POLICY = {"IsAdministrator": False, "IsHidden": False, "IsDisabled": False, "EnableUserPreferenceAccess": False,
             "EnableRemoteControlOfOtherUsers": False, "EnableSharedDeviceControl": False, "EnableRemoteAccess": True,
             "EnableLiveTvManagement": False, "EnableLiveTvAccess": True, "EnableMediaPlayback": True,
             "EnableAudioPlaybackTranscoding": True, "EnableVideoPlaybackTranscoding": True,
             "EnablePlaybackRemuxing": True, "EnableContentDeletion": False, "EnableContentDeletionFromFolders": [],
             "EnableContentDownloading": False, "EnableSyncTranscoding": False, "EnableMediaConversion": False,
             "EnableSubtitleManagement": False, "EnableLyricManagement": False, "EnableCollectionManagement": False,
             "EnablePublicSharing": False, "EnableAllDevices": True, "EnableAllChannels": True,
             "EnableAllFolders": True, "ForceRemoteSourceTranscoding": False}


def slug(name: str, limit: int = 24) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")[:limit].strip("-")
    if not s:
        raise SetupError("Name: say what it is, e.g. \"Living room TV\".")
    return s


class Jellyfin:
    """The few Jellyfin API calls a TV login needs (an API key from Dashboard > API Keys)."""

    def __init__(self, base: str, key: str, transport=None, timeout: float = 20) -> None:
        from quorate.modules._keycloak import urllib_transport
        self.base = base.rstrip("/")
        self.key = key
        self.transport = transport or urllib_transport
        self.timeout = timeout

    def call(self, method: str, path: str, body=None, ok=(200, 204)):
        headers = {"Accept": "application/json",
                   "Authorization": f'MediaBrowser Client="Quorate", Device="Quorate Setup", DeviceId="quorate-setup", '
                                    f'Version="2.0", Token="{self.key}"'}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        try:
            status, _, raw = self.transport(method, self.base + path, headers, data, self.timeout)
        except SetupError:
            raise SetupError(f"Jellyfin does not answer at {self.base}.") from None
        if status == 401:
            raise SetupError("Jellyfin did not accept Quorate's API key: make a new one in Jellyfin (Dashboard > "
                             "API Keys) and put it in Setup > Logins.")
        if status not in ok:
            raise SetupError(f"Jellyfin refused {method} {path} (HTTP {status}).")
        return json.loads(raw) if raw else None

    def find(self, name: str):
        return next((u for u in self.call("GET", "/Users") or [] if u.get("Name", "").lower() == name.lower()), None)

    def add_viewer(self, name: str, password: str, rating: str | None = None) -> str:
        if self.find(name):
            raise SetupError(f"Jellyfin already has an account called {name}.")
        user = self.call("POST", "/Users/New", {"Name": name, "Password": password})
        policy = {**(user.get("Policy") or {}), **TV_POLICY}
        if rating:
            policy["MaxParentalRating"] = rating
        self.call("POST", f"/Users/{user['Id']}/Policy", policy)
        return user["Id"]

    def set_password(self, user_id: str, password: str) -> None:
        self.call("POST", f"/Users/{user_id}/Password", {"ResetPassword": True})
        self.call("POST", f"/Users/{user_id}/Password", {"CurrentPw": "", "NewPw": password})

    def remove(self, user_id: str) -> None:
        self.call("DELETE", f"/Users/{user_id}", ok=(200, 204, 404))


class Logins(Module):
    id = "logins"
    title = "Logins for things"
    summary = "Accounts for things, not people: a TV, a kiosk screen, a CIPHER capture station, an automation."
    group = "People"
    order = 46
    optional = True
    default_enabled = True

    def index(self, ctx) -> dict:
        data = ctx.read_json(INDEX, {}) or {}
        data.setdefault("logins", {})
        return data

    def save(self, ctx, data: dict) -> None:
        ctx.mkdir(STATE_DIR, 0o700)
        ctx.write_json(INDEX, data, mode=0o600)

    def kinds(self, ctx) -> list[str]:
        out = []
        if not ctx.is_dod:
            out.append("tv")
        if ctx.is_desktop:
            out.append("kiosk")
        out += ["capture", "service"]
        return out

    # ------------------------------------------------------------------------------------------ schema
    def schema(self, ctx):
        fields = [info("A login for a thing has only the rights it needs, and you can take it away at any time "
                       "without touching anyone's own sign-in.")]
        if not ctx.is_dod:
            fields += [
                field("jellyfin_url", "text", "Jellyfin for TV logins", default="http://127.0.0.1:8096",
                      monospace=True, width="half"),
                field("jellyfin_key", "password", "Jellyfin API key", width="half",
                      has_value=ctx.secrets.exists(JELLYFIN_KEY),
                      help="Jellyfin > Dashboard > API Keys > +. Leave it empty to keep the one set before."),
            ]
        if ctx.is_desktop:
            fields.append(info("Kiosk screens never sign in by themselves in the DOD editions: the notice and "
                               "consent come first." if ctx.is_dod else
                               "A kiosk screen can sign in by itself when the computer starts (one per computer)."))
        return {"fields": fields}

    def status(self, ctx):
        data = self.index(ctx)
        return {"logins": len(data["logins"]), "kinds": self.kinds(ctx),
                "by_kind": {k: sum(1 for x in data["logins"].values() if x.get("kind") == k) for k in KINDS},
                "jellyfin_key": ctx.secrets.exists(JELLYFIN_KEY)}

    def apply(self, ctx, choices):
        if choices.get("jellyfin_key"):
            ctx.secrets.set(JELLYFIN_KEY, choices["jellyfin_key"].strip())
            ctx.say("Saved Jellyfin's API key for TV logins")
        ctx.say(f"Logins for things: {len(self.index(ctx)['logins'])}")

    # ------------------------------------------------------------------------------------------ actions
    def actions(self):
        return h.quiet_actions({"list_logins": self.list_logins, "add_login": self.add_login,
                                "remove_login": self.remove_login, "reset_login": self.reset_login})

    def list_logins(self, ctx, payload):
        rows = [{"id": lid, **{k: x.get(k) for k in ("name", "kind", "apps", "created_at")},
                 "username": x.get("username", ""), "detail": x.get("detail", "")}
                for lid, x in sorted(self.index(ctx)["logins"].items(), key=lambda kv: kv[1].get("name", "").lower())]
        return {"values": {"logins": rows, "kinds": {k: KINDS[k] for k in self.kinds(ctx)},
                           "capture_ready": h.has_action(ctx, "cipher", "add_capture_account"),
                           "jellyfin_key": ctx.secrets.exists(JELLYFIN_KEY)}}

    def add_login(self, ctx, payload):
        name = h.clean_name(payload.get("name") or "", 60)
        kind = payload.get("kind") or ""
        if kind not in self.kinds(ctx):
            raise SetupError(f"Kind: one of {', '.join(self.kinds(ctx))} on this edition.")
        apps = [str(a) for a in (payload.get("apps") or []) if a]
        data = self.index(ctx)
        base = slug(name)
        if any(x.get("slug") == base and x.get("kind") == kind for x in data["logins"].values()):
            raise SetupError(f"There is already a {KINDS[kind].lower()} login called {name}.")
        lid = f"{kind}-{base}-{secrets.token_hex(2)}"
        result = getattr(self, f"_add_{kind}")(ctx, name, base, apps, payload)
        if result.get("ok") is False:
            return result
        record = result.pop("_record")
        data["logins"][lid] = {"name": name, "kind": kind, "slug": base, "apps": record.pop("apps", apps),
                               "created_at": time.strftime("%Y-%m-%d %H:%M"), **record}
        self.save(ctx, data)
        h_audit(ctx, "add_login", lid, kind=kind)
        result["values"] = {"login": {"id": lid, "name": name, "kind": kind, "apps": data["logins"][lid]["apps"],
                                      "created_at": data["logins"][lid]["created_at"]}}
        return result

    def remove_login(self, ctx, payload):
        data = self.index(ctx)
        lid = str(payload.get("id") or "")
        rec = data["logins"].get(lid)
        if rec is None:
            raise SetupError("That login is not there any more.")
        message = getattr(self, f"_remove_{rec['kind']}")(ctx, rec)
        del data["logins"][lid]
        self.save(ctx, data)
        h_audit(ctx, "remove_login", lid, kind=rec["kind"])
        return {"ok": True, "message": message}

    def reset_login(self, ctx, payload):
        data = self.index(ctx)
        lid = str(payload.get("id") or "")
        rec = data["logins"].get(lid)
        if rec is None:
            raise SetupError("That login is not there any more.")
        kind = rec["kind"]
        if kind == "capture":
            return {"ok": False, "message": "Make a new capture account in CIPHER (or remove this one and add it "
                                            "again)."}
        if kind == "tv":
            password = h.device_password(16, symbols=False)
            self.jellyfin(ctx).set_password(rec["ref"], password)
        elif kind == "kiosk":
            password = h.one_time_password()
            h.set_system_password(ctx, rec["username"], password)
        else:
            from quorate.modules.identity import connect
            password = secrets.token_urlsafe(32)
            connect(ctx).ensure_client({"clientId": rec["username"], "secret": password})
        h_audit(ctx, "reset_login", lid, kind=kind)
        return {"ok": True, "message": f"A new {'secret' if kind == 'service' else 'password'} for {rec['name']}: "
                                       "the old one no longer works.",
                "secret": password, "secret_label": f"{rec['name']} ({rec['username']})"}

    # ------------------------------------------------------------------------------------------ tv
    def jellyfin(self, ctx) -> Jellyfin:
        key = ctx.secrets.get(JELLYFIN_KEY)
        if not key:
            raise SetupError("TV logins need Jellyfin's API key: make one in Jellyfin (Dashboard > API Keys) and "
                             "put it in Setup > Logins for things.")
        url = ctx.module_config("logins").get("jellyfin_url") or "http://127.0.0.1:8096"
        return Jellyfin(url, key, transport=getattr(ctx, "jellyfin_transport", None))

    def _add_tv(self, ctx, name, base, apps, payload):
        apps = apps or ["jellyfin"]
        username = f"tv-{base}"[:32]
        password = h.device_password(16, symbols=False)       # typed with a TV remote: letters and digits
        notes = []
        record = {"apps": apps, "username": username}
        if "jellyfin" in apps:
            if ctx.dry_run and getattr(ctx, "jellyfin_transport", None) is None:
                record["ref"] = "dry-run"
            else:
                record["ref"] = self.jellyfin(ctx).add_viewer(username, password, payload.get("rating") or None)
        if "plex" in apps:
            notes.append("Plex: TV accounts are Plex Home users made on plex.tv (Plex > Settings > Plex Home), which "
                         "Quorate cannot do for you.")
        from quorate.net import lan
        address = lan(ctx).get("address") or ctx.hostname()
        server = f"http://{address}:8096"
        record["detail"] = f"Jellyfin user {username}"
        return {"ok": True, "_record": record,
                "message": f"On the TV, open Jellyfin, add the server {server} and sign in as {username} with the "
                           "password below. It can only watch: no settings, no deleting. " + " ".join(notes),
                "secret": password, "secret_label": f"Jellyfin password for {username}",
                "qr": server, "qr_label": "The server address for the TV"}

    def _remove_tv(self, ctx, rec) -> str:
        if rec.get("ref") and rec["ref"] != "dry-run":
            self.jellyfin(ctx).remove(rec["ref"])
        return f"{rec['name']} was signed out of Jellyfin for good (its account is gone)."

    # ------------------------------------------------------------------------------------------ kiosk
    def _add_kiosk(self, ctx, name, base, apps, payload):
        username = f"kiosk-{base}"[:32].rstrip("-")
        if ctx.users.user(username):
            raise SetupError(f"This computer already has an account called {username}.")
        url = str(payload.get("url") or "").strip()
        if not url and apps:
            url = f"https://{ctx.fqdn(apps[0])}"
        if not url:
            url = f"https://{ctx.fqdn('homepage')}"
        if not re.match(r"^https?://[^\s'\"<>]+$", url):
            raise SetupError("What it shows: a web address (https://...).")
        autologin = bool(payload.get("autologin", True)) and not ctx.is_dod
        ctx.run(["useradd", "--create-home", "--comment", h.clean_name(f"Kiosk: {name}"), "--shell", "/bin/bash",
                 username])
        user = ctx.users.user(username) or {"home": f"/home/{username}", "uid": 0, "gid": 0}
        home = user["home"]
        ctx.mkdir(f"{home}/.config", 0o700, owner=(user["uid"], user["gid"]))
        ctx.write_file(f"{home}/.config/quorate-kiosk.conf", f"# Made by Quorate Setup (Logins)\nURL={url}\n",
                       0o644, backup=False, owner=(user["uid"], user["gid"]))
        session = ctx.read_file(SESSION_SRC)
        if session:
            ctx.write_file(SESSION, session, 0o644, backup=False)
        password = None
        if autologin:
            ctx.run(["passwd", "--lock", username], check=False)
            ctx.write_file(AUTOLOGIN, "# Made by Quorate Setup (Logins): this kiosk screen signs in by itself.\n"
                                      f"[Autologin]\nUser={username}\nSession=quorate-kiosk\nRelogin=true\n",
                           0o644)
        else:
            password = h.one_time_password()
            h.set_system_password(ctx, username, password)
        record = {"apps": apps, "username": username, "url": url, "autologin": autologin,
                  "detail": f"{username}, shows {url}"}
        message = (f"{name} is a kiosk account ({username}) that shows {url} full screen. "
                   + ("It signs in by itself when this computer starts." if autologin else
                      "Pick it on the sign-in screen with the password below.")
                   + (" A shared screen does not say who is using it: use it for displays, not for CUI work."
                      if ctx.is_dod else ""))
        out = {"ok": True, "_record": record, "message": message}
        if password:
            out.update(secret=password, secret_label=f"Password for {username}")
        return out

    def _remove_kiosk(self, ctx, rec) -> str:
        username = rec["username"]
        if (ctx.read_file(AUTOLOGIN) or "").find(f"User={username}\n") >= 0:
            ctx.remove(AUTOLOGIN, backup=True)
        ctx.run(["loginctl", "terminate-user", username], check=False)
        ctx.run(["userdel", "--remove", username], check=False)
        if not any(x.get("kind") == "kiosk" and x.get("username") != username
                   for x in self.index(ctx)["logins"].values()):
            ctx.remove(SESSION)
        return f"The kiosk account {username} is gone (and its files)."

    # ------------------------------------------------------------------------------------------ capture
    def _add_capture(self, ctx, name, base, apps, payload):
        if not h.has_action(ctx, "cipher", "add_capture_account"):
            return {"ok": False, "message": "CIPHER is not on this server yet (or cannot make capture accounts): "
                                            "turn CIPHER on in Setup first."}
        try:
            got = h.call_action(ctx, "cipher", "add_capture_account", {"name": name}) or {}
        except SetupError as exc:
            return {"ok": False, "message": f"CIPHER could not make the capture account: {exc}"}
        if got.get("ok") is False:
            return got
        values = got.get("values") or {}
        account = values.get("account") if isinstance(values.get("account"), dict) else values   # S5: values.account
        out = {k: got[k] for k in ("message", "secret", "secret_label", "url", "url_label", "qr", "qr_label") if k in got}
        out.setdefault("message", f"{name} can capture into CIPHER now.")
        out["ok"] = True
        username = str(account.get("username") or account.get("id") or base)
        out["_record"] = {"apps": ["cipher"], "username": username,
                          "ref": account.get("id") or account.get("username") or name, "detail": "CIPHER capture"}
        return out

    def _remove_capture(self, ctx, rec) -> str:
        if h.has_action(ctx, "cipher", "remove_capture_account"):
            try:
                got = h.call_action(ctx, "cipher", "remove_capture_account",
                                    {"id": rec.get("ref"), "username": rec.get("username"),
                                     "name": rec.get("name")}) or {}
                return got.get("message") or f"{rec['name']} cannot capture into CIPHER any more."
            except SetupError as exc:
                return f"Removed here, but CIPHER said: {exc}. Remove the capture account in CIPHER too."
        return f"Removed here: also remove the capture account {rec.get('username')} in CIPHER's own settings."

    # ------------------------------------------------------------------------------------------ service
    def _add_service(self, ctx, name, base, apps, payload):
        from quorate import identity as registry
        from quorate.modules.identity import REALM, connect
        kc = connect(ctx)
        client_id = f"svc-{base}"[:40]
        if kc.find_client(client_id):
            raise SetupError(f"There is already a service called {client_id}.")
        groups = [g for g in (payload.get("groups") or []) if g]
        bad = [g for g in groups if g not in registry.groups(ctx.is_dod)]
        if bad or "quorate-admins" in groups:
            raise SetupError("Groups: a service cannot be an administrator" if "quorate-admins" in groups else
                             f"Unknown group: {', '.join(bad)}")
        secret = secrets.token_urlsafe(32)
        cid = kc.ensure_client({"clientId": client_id, "name": f"Service: {name}", "enabled": True,
                                "protocol": "openid-connect", "publicClient": False, "secret": secret,
                                "clientAuthenticatorType": "client-secret", "serviceAccountsEnabled": True,
                                "standardFlowEnabled": False, "directAccessGrantsEnabled": False,
                                "implicitFlowEnabled": False,
                                "attributes": {"quorate.managed": "true", "quorate.kind": "service",
                                               "access.token.lifespan": "900"}})
        if groups:
            have = kc.ensure_groups(registry.groups(ctx.is_dod))
            user = kc.service_account_user(cid)
            for g in groups:
                kc.join(user["id"], have[g])
        token_url = f"https://{ctx.fqdn('auth')}/realms/{REALM}/protocol/openid-connect/token"
        return {"ok": True, "_record": {"apps": apps, "username": client_id, "groups": groups,
                                        "detail": f"client {client_id}"},
                "message": f"{name} gets tokens from {token_url} with client id {client_id} and the secret below "
                           "(OAuth 2 client credentials; each token lasts 15 minutes).",
                "secret": secret, "secret_label": f"Client secret for {client_id}",
                "url": token_url, "url_label": "Token address"}

    def _remove_service(self, ctx, rec) -> str:
        from quorate.modules.identity import connect
        try:
            connect(ctx).delete_client(rec["username"])
        except SetupError:
            pass
        return f"{rec['name']} cannot get tokens any more (client {rec['username']} is gone)."


def h_audit(ctx, what: str, item: str, **extra) -> None:
    line = json.dumps({"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "by": ctx.user or "", "action": what,
                       "login": item, **extra}, sort_keys=True)
    try:
        log = ctx.path("/var/log/quorate/accounts.log")
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a") as fh:
            fh.write(line + "\n")
        log.chmod(0o600)
    except OSError:
        pass
    ctx.run(["logger", "-t", "quorate-logins", line], check=False, timeout=10)


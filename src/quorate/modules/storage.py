"""Drives: an apps disk for /srv and (consumer editions) media drives under /mnt/media, plus a RAM folder for
transcoding. Never formats anything: it mounts filesystems that are already there (Cockpit > Storage formats) and
writes only its own block in /etc/fstab, keeping a copy of the file it changes."""

from __future__ import annotations

import json
import os
import re

from quorate import paths
from quorate.module import Module, SetupError
from quorate.schema import field, info, option
from quorate.util import safe_name

MEDIA_ROOT = "/mnt/media"
RAMCACHE = "/mnt/ramcache"
FSTAB = "/etc/fstab"
FSTAB_BEGIN = "# BEGIN quorate (made by Quorate Setup - change it in Cockpit > Quorate)"
FSTAB_END = "# END quorate"
MOUNTABLE = {"ntfs", "ntfs3", "exfat", "vfat", "ext4", "xfs", "btrfs"}
LINUX_FS = ("xfs", "ext4", "btrfs")
SYSTEM_MOUNTS = {"/", "/boot", "/boot/efi", "/home", "/var", "/usr", "[SWAP]"}
SRV_DROPIN = "/etc/systemd/system/docker.service.d/quorate-srv.conf"
RAMCACHE_TMPFILES = "/etc/tmpfiles.d/quorate-ramcache.conf"
RAMCACHE_APPS = ("plex", "jellyfin", "tdarr")
SRV_FOLDERS = ("appdata", "stacks", "backups")


# --------------------------------------------------------------------------------------------------- decisions
def pick_disks(tree: list[dict]) -> list[dict]:
    """Filesystems that can be used for apps or media: not the system's own, not swap, with a UUID."""
    out: list[dict] = []
    system_parents: set[str] = set()

    def walk(node: dict, disk: dict | None) -> None:
        disk = node if node.get("type") == "disk" else disk
        mounts = [m for m in (node.get("mountpoints") or []) if m]
        if any(m in SYSTEM_MOUNTS for m in mounts) and disk:
            system_parents.add(disk.get("path") or "")
        for child in node.get("children") or []:
            walk(child, disk)
        fstype = (node.get("fstype") or "").lower()
        if fstype in MOUNTABLE and node.get("uuid"):
            out.append({
                "path": node.get("path"), "uuid": node.get("uuid"), "fstype": fstype, "label": node.get("label") or "",
                "size": int(node.get("size") or 0), "mountpoints": mounts,
                "disk": (disk or {}).get("path"), "model": ((disk or {}).get("model") or "").strip(),
                "usb": (disk or {}).get("tran") == "usb",
            })

    for node in tree:
        walk(node, None)
    for item in out:
        on_system = item["disk"] in system_parents
        used_by_system = any(m in SYSTEM_MOUNTS or m.startswith(("/boot", "/usr", "/var")) for m in item["mountpoints"])
        ours = any(m.startswith(("/mnt/", "/srv")) for m in item["mountpoints"])
        item["system"] = bool(used_by_system or (on_system and item["fstype"] in ("vfat", "xfs", "ext4", "btrfs")
                                                  and not ours))
    return [d for d in out if not d["system"]]


def mount_options(fstype: str, uid: int, gid: int, *, hardened: bool = False) -> tuple[str, str]:
    """(fstab type, options). Every mount is nofail with a short device timeout: a missing or unplugged drive never
    stops the server from starting. DOD editions add nodev,nosuid (NIST SP 800-171 3.4.6, least functionality)."""
    tail = "nofail,x-systemd.device-timeout=15s"
    if hardened:
        tail = "nodev,nosuid," + tail
    if fstype in ("ntfs", "ntfs3"):
        return "ntfs3", f"uid={uid},gid={gid},umask=002,noatime,windows_names,{tail}"
    if fstype in ("exfat", "vfat"):
        return fstype, f"uid={uid},gid={gid},umask=002,noatime,{tail}"
    return fstype, f"defaults,noatime,{tail}"


def ramcache_size(mem_bytes: int) -> int:
    """GiB of RAM for transcoding: 40 % of the memory, at most 24, at least 1."""
    return max(1, min(24, int(mem_bytes * 0.4 / 1024 ** 3)))


def fstab_block(apps: dict | None, media: list[dict], uid: int, gid: int, ram_gib: int | None,
                *, hardened: bool = False) -> str:
    lines = [FSTAB_BEGIN]
    if apps:
        t, o = mount_options(apps["fstype"], uid, gid, hardened=hardened)
        lines.append(f"UUID={apps['uuid']}  /srv  {t}  {o}  0 2")
    for m in media:
        t, o = mount_options(m["fstype"], uid, gid, hardened=hardened)
        lines.append(f"UUID={m['uuid']}  {MEDIA_ROOT}/{m['name']}  {t}  {o}  0 0")
    if ram_gib:
        lines.append(f"tmpfs  {RAMCACHE}  tmpfs  size={ram_gib}G,mode=0775,uid={uid},gid={gid},nosuid,nodev  0 0")
    lines.append(FSTAB_END)
    return "\n".join(lines) + "\n"


def replace_block(text: str, block: str) -> str:
    """The fstab with its Quorate block replaced (or added at the end)."""
    pattern = re.compile(re.escape(FSTAB_BEGIN) + r".*?" + re.escape(FSTAB_END) + r"\n?", re.S)
    if pattern.search(text):
        return pattern.sub(lambda _m: block, text, count=1)
    if text and not text.endswith("\n"):
        text += "\n"
    return text + block


def disks(ctx) -> list[dict]:
    proc = ctx.run(["lsblk", "-J", "-b", "-o", "NAME,PATH,SIZE,FSTYPE,LABEL,UUID,MOUNTPOINTS,TYPE,MODEL,PKNAME,TRAN"],
                   check=False)
    try:
        tree = json.loads(proc.stdout or "{}").get("blockdevices", [])
    except ValueError:
        tree = []
    return pick_disks(tree)


def _size(n: int) -> str:
    units = ["B", "KB", "MB", "GB", "TB", "PB"]
    value, i = float(n), 0
    while value >= 1000 and i < len(units) - 1:
        value, i = value / 1000, i + 1
    return f"{value:.1f} {units[i]}" if value < 10 and i else f"{value:.0f} {units[i]}"


def _disk_label(d: dict) -> str:
    return f"{d['label'] or d['path']} - {_size(d['size'])} {d['fstype'].upper()}" + (" (USB)" if d["usb"] else "")


# ---------------------------------------------------------------------------------------------------- module
class Storage(Module):
    id = "storage"
    title = "Drives"
    summary = "Where apps keep their settings, and the drives with your media. Nothing is ever formatted."
    group = "Storage"
    order = 20
    requires = ("system",)

    def media_drives(self, ctx) -> bool:
        return not ctx.is_dod

    def schema(self, ctx):
        found = disks(ctx)
        apps = [option("", "Keep apps and settings on the system disk")] + \
            [option(d["uuid"], _disk_label(d)) for d in found if d["fstype"] in LINUX_FS]
        fields = [
            info("Drives are never formatted here: format a new drive in Cockpit > Storage first. Every drive is "
                 "mounted with 'nofail', so an unplugged drive never stops the server from starting."),
            field("apps_disk", "select", "Disk for apps and their settings (/srv)", options=apps, default="",
                  strict=False, help="A Linux filesystem (XFS, ext4 or Btrfs). Choose it before the apps first start."),
        ]
        if self.media_drives(ctx):
            fields.append(field("media", "table", "Media drives", default=[],
                                help="They appear as /mnt/media/<name> on the server and /data/<name> in every app.",
                                columns=[
                                    field("uuid", "select", "Drive", required=True, strict=False,
                                          options=[option(d["uuid"], _disk_label(d)) for d in found]),
                                    field("name", "text", "Name", max_length=32,
                                          help="Lower-case letters, digits, - and _ (anything else becomes -)."),
                                ]))
        return {"fields": fields}

    def status(self, ctx):
        return {"disks": disks(ctx), "fstab_block": FSTAB_BEGIN in (ctx.read_file(FSTAB) or ""),
                "apps_disk": ctx.config.get("apps_disk") or "", "media": ctx.config.get("media") or []}

    def apply(self, ctx, choices):
        user = ctx.users.user(ctx.user or "")
        if user is None:
            raise SetupError("The administrator account is not known (sign in to Cockpit as that account).")
        uid = user["uid"]
        gid = ctx.users.gid("media")
        gid = 13000 if gid is None else gid
        known = {d["uuid"]: d for d in disks(ctx)}
        apps = None
        if choices.get("apps_disk"):
            apps = known.get(choices["apps_disk"])
            if apps is None:
                raise SetupError("The disk chosen for apps is not there any more.")
            if apps["fstype"] not in LINUX_FS:
                raise SetupError("Apps and databases need a Linux filesystem (XFS, ext4 or Btrfs): format that disk "
                                 "in Cockpit > Storage first.")
            appdata = ctx.path(paths.APPDATA)
            if "/srv" not in apps["mountpoints"] and appdata.is_dir() and any(appdata.glob("*/*")):
                raise SetupError("Apps already keep their settings in /srv: a disk for apps can only be chosen before "
                                 "the apps are started.")
        media, names = [], set()
        for item in (choices.get("media") or []) if self.media_drives(ctx) else []:
            disk = known.get(item.get("uuid"))
            if disk is None:
                raise SetupError(f"A media drive ({item.get('uuid')}) is not there any more.")
            name = safe_name(item.get("name") or "") or f"disk{len(media) + 1}"
            if name in names:
                raise SetupError(f"Two media drives are both called {name}.")
            names.add(name)
            media.append({**disk, "name": name})
        mem = int((ctx.hardware.get("memory_gb") or 1) * 1024 ** 3)
        ram = ramcache_size(mem) if self.media_drives(ctx) else None
        block = fstab_block(apps, media, uid, gid, ram, hardened=ctx.is_dod)
        current = ctx.read_file(FSTAB) or ""
        new = replace_block(current, block)
        if new != current:
            ctx.write_file(FSTAB, new, 0o644)
            ctx.say("Saved the drives in /etc/fstab (a copy of the old one is next to it)")
        if apps:
            # Apps keep their settings on that disk: if it is missing, Docker waits rather than starting the apps on
            # an empty /srv (they would set themselves up from scratch there).
            ctx.write_file(SRV_DROPIN, "# Made by Quorate Setup: the apps disk is mounted on /srv.\n[Unit]\n"
                                       "RequiresMountsFor=/srv\n", backup=False)
        else:
            ctx.remove(SRV_DROPIN)
        ctx.run(["systemctl", "daemon-reload"], check=False)
        targets = (["/srv"] if apps else []) + [f"{MEDIA_ROOT}/{m['name']}" for m in media] + \
            ([RAMCACHE] if ram else [])
        for target in targets:
            ctx.mkdir(target)
            if ctx.run(["findmnt", "-n", target], check=False).returncode == 0:
                continue
            proc = ctx.run(["mount", target], check=False, timeout=60)
            if proc.returncode != 0:
                hint = ""
                if "ntfs" in proc.stderr.lower() or "dirty" in proc.stderr.lower():
                    hint = (" (an NTFS drive that Windows did not shut down cleanly: run ntfsfix -d on it, or check it "
                            "in Windows, then Apply again)")
                ctx.warn(f"{target} did not mount: {proc.stderr.strip()[-200:]}{hint}")
            else:
                ctx.say(f"Mounted {target}")
        for m in media:
            root = ctx.path(f"{MEDIA_ROOT}/{m['name']}")
            if m["fstype"] in LINUX_FS and root.is_mount():
                st = root.stat()
                if st.st_uid == 0 and st.st_gid == 0:
                    ctx.chown(f"{MEDIA_ROOT}/{m['name']}", uid, gid)
                    os.chmod(root, 0o2775)
        self.make_dirs(ctx, uid, gid, ram is not None)
        ctx.config["media"] = [{"uuid": m["uuid"], "name": m["name"]} for m in media]
        ctx.config["apps_disk"] = apps["uuid"] if apps else ""

    def make_dirs(self, ctx, uid: int, gid: int, ramcache: bool) -> None:
        for sub in SRV_FOLDERS:
            ctx.mkdir(f"/srv/{sub}")
        for sub in ("appdata", "backups"):
            ctx.chown(f"/srv/{sub}", uid, gid)
            os.chmod(ctx.path(f"/srv/{sub}"), 0o2775)
        if not ramcache:
            return
        ctx.mkdir(MEDIA_ROOT)
        # Transcodes in RAM: the folders come back after every restart (tmpfs is empty then).
        ctx.write_file(RAMCACHE_TMPFILES,
                       "# Made by Quorate Setup: transcode folders in RAM, made again at every start.\n"
                       + "".join(f"d {RAMCACHE}/{app} 0775 {uid} {gid} -\n" for app in RAMCACHE_APPS), backup=False)
        ctx.run(["systemd-tmpfiles", "--create", RAMCACHE_TMPFILES], check=False)

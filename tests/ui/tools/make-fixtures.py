#!/usr/bin/python3
"""Write tests/ui/fixtures/{status,schema}-<edition>.json: realistic samples of `quorate-setup status` and
`quorate-setup schema` (blueprint 3.3 / 3.4) for the four editions. Every field type appears; the modules are the
ones the blueprint lists. Wave-2 agents may copy and extend these. Run:  python3 tests/ui/tools/make-fixtures.py
"""

from __future__ import annotations

import json
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "fixtures"
CONSUMER = ["consumer-server", "consumer-desktop"]
DOD = ["dod-server", "dod-desktop"]

TIMEZONES = ["UTC", "America/New_York", "America/Chicago", "America/Denver", "America/Los_Angeles", "Europe/London",
             "Europe/Berlin", "Asia/Tokyo", "Australia/Sydney", "Pacific/Auckland"]


def opt(value, label, help=None, **kw):
    o = {"value": value, "label": label}
    if help:
        o["help"] = help
    o.update(kw)
    return o


# ------------------------------------------------------------------------------------------------ modules
def m_system(ed):
    return {"id": "system", "title": "This server", "group": "Basics", "order": 10, "optional": False,
            "summary": "Its name on your network and its clock.",
            "fields": [
                {"key": "hostname", "type": "hostname", "label": "Name on the network", "single_label": True,
                 "required": True, "value": "quorate" if ed in CONSUMER else "q-field-01",
                 "help": "Lower-case letters, digits and hyphens. Phones and laptops find it by this name."},
                {"key": "timezone", "type": "select", "label": "Time zone", "style": "dropdown",
                 "value": "Pacific/Auckland" if ed in CONSUMER else "America/New_York",
                 "options": [opt(t, t.replace("_", " ")) for t in TIMEZONES]},
                {"key": "owner", "type": "info", "label": "Who owns the files",
                 "text": "Apps and files belong to jim (the administrator you made in the installer) and the group media."},
            ]}


def m_storage(ed):
    disks = [
        {"uuid": "6E1C-55AA", "drive": "Movies", "detail": "WD Red 14 TB · SATA", "size": "14 TB", "fstype": "NTFS", "use": True, "name": "movies"},
        {"uuid": "c0ffee00-1", "drive": "Samsung 990 PRO", "detail": "NVMe", "size": "2 TB", "fstype": "XFS", "use": False, "name": "fast"},
        {"uuid": "BEEF-0042", "drive": "Backup", "detail": "Seagate 8 TB · USB", "size": "8 TB", "fstype": "exFAT", "use": True, "name": "backup"},
    ]
    return {"id": "storage", "title": "Drives", "group": "Storage", "order": 20, "optional": False,
            "summary": "Where apps keep their settings, and which drives hold your files.",
            "fields": [
                {"key": "apps_disk", "type": "select", "label": "Apps and settings", "value": "c0ffee00-1", "style": "cards",
                 "options": [opt("", "System disk", "Keep everything on the disk Quorate is installed on.", icon="hard-drive"),
                             opt("c0ffee00-1", "Samsung 990 PRO (2 TB)", "Fast NVMe, XFS. Recommended for apps.", icon="zap", badge="Fastest")]},
                {"key": "media", "type": "table", "label": "Drives for files and media", "fixed_rows": True,
                 "help": "Ticked drives appear as /mnt/media/<name> and inside every app as /data/<name>.",
                 "columns": [{"key": "drive", "label": "Drive", "type": "info"},
                             {"key": "size", "label": "Size", "type": "info"},
                             {"key": "fstype", "label": "Format", "type": "info"},
                             {"key": "use", "label": "Use", "type": "toggle"},
                             {"key": "name", "label": "Name", "type": "text", "pattern": "[a-z0-9_-]{1,32}",
                              "pattern_message": "Lower-case letters, digits, - and _.",
                              "when": {"key": "use", "truthy": True}}],
                 "value": disks},
                {"key": "never_format", "type": "info", "icon": "shield-check", "label": "Your data is safe",
                 "text": "Quorate never formats a drive. To use a brand-new disk, format it in Cockpit > Storage first, then come back."},
            ]}


def m_share(ed):
    return {"id": "share", "title": "File share", "group": "Storage", "order": 25, "optional": True,
            "default_enabled": False,
            "summary": "Share the media drives with Windows and Mac computers as \\\\quorate\\media.",
            "fields": [
                {"key": "password", "type": "password", "label": "Share password", "min_length": 8, "confirm": True,
                 "generate": True, "required": True, "has_value": ed == "consumer-desktop",
                 "help": "People type this on their computer the first time."},
                {"key": "workgroup", "type": "text", "label": "Workgroup", "default": "WORKGROUP", "width": "half"},
                {"key": "guest", "type": "toggle", "label": "Let guests read without a password", "default": False},
            ]}


def m_files(ed):
    return {"id": "files", "title": "File services", "group": "Storage", "order": 55, "optional": False,
            "summary": "Shared folders for each team, signed in with each person's own account (Kerberos).",
            "fields": [
                {"key": "shares", "type": "table", "label": "Shared folders", "add_label": "Add a folder", "min_rows": 1,
                 "columns": [{"key": "name", "label": "Name", "type": "text", "pattern": "[A-Za-z0-9_-]{1,40}"},
                             {"key": "path", "label": "Folder", "type": "text"},
                             {"key": "group", "label": "Who can open it", "type": "select",
                              "options": [opt("cui-users", "CUI users"), opt("cipher-analysts", "CIPHER analysts"),
                                          opt("quorate-users", "Everyone")]},
                             {"key": "cui", "label": "CUI", "type": "toggle"}],
                 "value": [{"name": "Programs", "path": "/srv/files/programs", "group": "cui-users", "cui": True},
                           {"name": "Common", "path": "/srv/files/common", "group": "quorate-users", "cui": False}]},
                {"key": "smb_encrypt", "type": "toggle", "label": "Require encryption (SMB 3, AES)", "default": True, "readonly": True,
                 "help": "Always on in DOD editions."},
            ]}


def m_gateway(ed):
    domain = "quorate.home.arpa" if ed in CONSUMER else "quorate.internal"
    return {"id": "gateway", "title": "Addresses and certificates", "group": "Connect", "order": 30, "optional": False,
            "summary": "Every app gets its own address under one domain, with HTTPS from this server's own certificate authority.",
            "fields": [
                {"key": "domain", "type": "hostname", "label": "Domain", "value": domain, "required": True,
                 "help": f"Apps open at <app>.{domain}. Keep the default unless you own a domain you want to use."},
                {"key": "ca", "type": "qr", "label": "Trust this server on your devices",
                 "value": "http://192.168.68.10/quorate-ca.crt",
                 "help": "Scan on a phone, or open on a laptop, and install the certificate once. Then every app opens without warnings."},
            ]}


def m_network(ed):
    f = [
        {"key": "mode", "type": "select", "label": "How this server joins your network", "default": "dhcp",
         "options": [opt("dhcp", "Automatic (DHCP)"), opt("static", "Fixed address")]},
        {"key": "address", "type": "cidr", "label": "Address", "when": {"key": "mode", "equals": "static"},
         "required": True, "placeholder": "192.168.68.10/22"},
        {"key": "gateway", "type": "ip", "label": "Router", "when": {"key": "mode", "equals": "static"},
         "required": True, "version": 4, "placeholder": "192.168.68.1"},
        {"key": "dns", "type": "list", "label": "DNS servers", "item_type": "ip", "when": {"key": "mode", "in": ["static"]},
         "value": ["192.168.68.1"], "add_label": "Add a DNS server"},
        {"key": "router", "type": "toggle", "label": "Let this server be the router",
         "help": "It hands out addresses (DHCP) and routes traffic for the whole network.", "default": False},
        {"key": "router_warning", "type": "warning", "level": "danger", "label": "This can take your network offline",
         "when": {"key": "router", "truthy": True},
         "text": "Turn off DHCP on your current router first, and keep a cable to this server. You can undo this from Setup at any time."},
    ]
    if ed in DOD:
        f.insert(4, {"key": "profile", "type": "select", "label": "Routing profile", "default": "nist",
                     "options": [opt("nist", "NIST SP 800-171 boundary", "Deny by default; only listed services pass."),
                                 opt("open", "Internal network", "For a lab network that is already protected.")]})
    return {"id": "network", "title": "Network", "group": "Connect", "order": 35, "optional": True, "default_enabled": False,
            "summary": "Fixed address, DNS and, if you want, routing for the whole network. Off: the server keeps what the installer set.",
            "fields": f}


def m_remote(ed):
    if ed in DOD:
        return {"id": "remote-access", "title": "Remote access", "group": "Connect", "order": 50, "optional": True,
                "default_enabled": False,
                "summary": "Reach this server from outside the site. IPsec is FIPS-approved; use it for CUI.",
                "fields": [
                    {"key": "method", "type": "select", "label": "Method", "default": "ipsec",
                     "options": [opt("ipsec", "IPsec (libreswan, FIPS)", "For CUI. Uses the system's FIPS-validated crypto.", icon="shield-check"),
                                 opt("tailscale", "Tailscale (WireGuard)", "Administration only. Not FIPS-approved.", icon="waypoints")]},
                    {"key": "fips_warning", "type": "warning", "label": "Not for CUI",
                     "when": {"key": "method", "equals": "tailscale"},
                     "text": "WireGuard is not FIPS-approved. Use Tailscale only to administer this server, never to move CUI."},
                    {"key": "peer", "type": "hostname", "label": "Remote gateway", "when": {"key": "method", "equals": "ipsec"},
                     "placeholder": "vpn.example.mil", "required": True},
                    {"key": "remote_subnets", "type": "list", "label": "Remote networks", "item_type": "cidr",
                     "when": {"key": "method", "equals": "ipsec"}, "value": ["10.20.0.0/16"]},
                    {"key": "psk", "type": "password", "label": "Pre-shared key", "min_length": 24, "generate": True,
                     "when": {"key": "method", "equals": "ipsec"}, "help": "Or use certificates from the identity step."},
                ]}
    return {"id": "remote-access", "title": "Remote access", "group": "Connect", "order": 50, "optional": True,
            "default_enabled": True, "recommended": True,
            "summary": "Reach this server from your phone and laptop anywhere, privately. Nothing is opened to the internet.",
            "fields": [
                {"key": "provider", "type": "select", "label": "Service", "default": "tailscale",
                 "options": [opt("tailscale", "Tailscale", "Easiest. Sign in with your account.", icon="waypoints"),
                             opt("headscale", "Headscale on this server", "Self-hosted. No outside account.", icon="server")]},
                {"key": "routes", "type": "toggle", "label": "Share my home network (192.168.68.0/22)", "default": True,
                 "help": "Reach your other devices, like the printer, through this server."},
                {"key": "exit_node", "type": "toggle", "label": "Offer this server as an exit node", "default": False},
                {"key": "ssh", "type": "toggle", "label": "Tailscale SSH", "default": False},
                {"key": "login", "type": "action", "action": "login", "label": "Connect to Tailscale", "icon": "link",
                 "when": {"key": "provider", "equals": "tailscale"}, "payload_keys": ["ssh"],
                 "help": "Opens a sign-in link. Scan the code with your phone to sign in there."},
                {"key": "login_qr", "type": "qr", "label": "Sign in on your phone", "value_from": "auth_url",
                 "when": {"key": "auth_url", "truthy": True}, "help": "The link works for 10 minutes."},
            ]}


def m_firewall(ed):
    return {"id": "firewall", "title": "Firewall", "group": "Security", "order": 36, "optional": True,
            "default_enabled": ed in DOD,
            "summary": "Only the services you use are reachable, and only from the networks you choose.",
            "fields": [
                {"key": "profile", "type": "select", "label": "Profile", "default": "home" if ed in CONSUMER else "strict",
                 "options": [opt("home", "Home", "Your apps from your home network and remote access."),
                             opt("strict", "Strict", "Only the Control Center and the gateway; everything else by rule.")]},
                {"key": "trusted", "type": "list", "label": "Trusted networks", "item_type": "cidr",
                 "value": ["192.168.68.0/22"], "add_label": "Add a network"},
            ]}


def m_identity(ed):
    groups = ([opt("quorate-admins", "Administrators"), opt("quorate-users", "Everyone"), opt("family", "Family"),
               opt("media", "Media"), opt("guests", "Guests")] if ed in CONSUMER else
              [opt("quorate-admins", "Administrators"), opt("quorate-users", "Users"), opt("cipher-operators", "CIPHER operators"),
               opt("cipher-analysts", "CIPHER analysts"), opt("cui-users", "CUI users"), opt("auditors", "Auditors")])
    people = ([{"name": "Jim", "email": "jim@example.com", "group": "quorate-admins"},
               {"name": "Aroha", "email": "aroha@example.com", "group": "family"}] if ed in CONSUMER else
              [{"name": "J. Rivera", "email": "j.rivera@example.mil", "group": "quorate-admins"},
               {"name": "S. Patel", "email": "s.patel@example.mil", "group": "cipher-analysts"},
               {"name": "A. Chen", "email": "a.chen@example.mil", "group": "auditors"}])
    f = [
        {"key": "admin_email", "type": "email", "label": "Your email", "required": True,
         "value": people[0]["email"], "help": "For sign-in and account recovery. It stays on this server."},
        {"key": "people", "type": "table", "label": "People", "add_label": "Add a person",
         "help": "Each person gets one sign-in for every app. They choose their own password on first sign-in.",
         "columns": [{"key": "name", "label": "Name", "type": "text"},
                     {"key": "email", "label": "Email", "type": "email"},
                     {"key": "group", "label": "Group", "type": "select", "options": groups}],
         "value": people},
    ]
    if ed in DOD:
        f.insert(1, {"key": "cac", "type": "toggle", "label": "Smart cards (CAC / PIV)", "default": True,
                     "help": "People sign in with their card and PIN. Passwords stay as a fallback for administrators."})
    return {"id": "identity", "title": "Accounts", "group": "People", "order": 40, "optional": False,
            "summary": "One sign-in per person for every app (single sign-on).", "fields": f}


def m_vault(ed):
    return {"id": "vault", "title": "Device vault", "group": "People", "order": 45, "optional": True, "default_enabled": True,
            "summary": "Keeps the admin passwords of your devices and this server's keys, encrypted.",
            "fields": [
                {"key": "recovery", "type": "secret_reveal", "action": "recovery_key", "label": "Recovery key",
                 "help": "Opens the vault if every administrator loses access."},
                {"key": "auto_lock", "type": "number", "label": "Lock after", "unit": "minutes", "min": 1, "max": 240,
                 "default": 15, "width": "half"},
            ]}


def m_logins(ed):
    return {"id": "logins", "title": "Service and kiosk logins", "group": "People", "order": 46, "optional": True,
            "default_enabled": False,
            "summary": "Accounts for things, not people: a TV, a wall tablet, a backup job.",
            "fields": [
                {"key": "logins", "type": "table", "label": "Logins", "add_label": "Add a login",
                 "columns": [{"key": "name", "label": "Name", "type": "text", "placeholder": "living-room-tv"},
                             {"key": "kind", "label": "Kind", "type": "select",
                              "options": [opt("kiosk", "Kiosk"), opt("service", "Service")]},
                             {"key": "apps", "label": "Apps", "type": "text", "placeholder": "jellyfin"}],
                 "value": []},
            ]}


def m_stacks(ed):
    return {"id": "stacks", "title": "Apps", "group": "Apps", "order": 70, "optional": False,
            "summary": "Each app runs in its own container and gets its own address.",
            "fields": [
                {"key": "stacks", "type": "multiselect", "label": "What to run", "required": True,
                 "value": ["media", "arr", "monitoring", "network"],
                 "options": [opt("media", "Media", "Plex, Jellyfin, Seerr and Tdarr.", icon="film"),
                             opt("arr", "Library and downloads", "Sonarr, Radarr, Prowlarr, Bazarr, qBittorrent, SABnzbd.", icon="download"),
                             opt("monitoring", "Monitoring", "Uptime Kuma, Scrutiny, Filebrowser, Duplicati.", icon="activity"),
                             opt("games", "Games", "RomM and Crafty.", icon="gamepad-2"),
                             opt("network", "Private DNS", "AdGuard Home blocks ads for the whole network.", icon="shield"),
                             opt("game-servers", "Game servers", "Valheim, Palworld and Minecraft.", icon="server")]},
                {"key": "plex_claim", "type": "text", "label": "Plex claim code", "when": {"key": "stacks", "equals": "media"},
                 "placeholder": "claim-xxxxxxxxxxxxxxxxxxxx", "pattern": "claim-[A-Za-z0-9_-]{10,}",
                 "pattern_message": "Claim codes start with claim-.", "monospace": True,
                 "help": "Optional. Links Plex to your account at once. Get one at plex.tv/claim (it lasts 4 minutes)."},
                {"key": "rom_library", "type": "text", "label": "ROM library folder", "when": {"key": "stacks", "equals": "games"},
                 "placeholder": "/mnt/media/<drive>/roms", "monospace": True},
                {"key": "minecraft_eula", "type": "toggle", "label": "I accept the Minecraft EULA", "required": True,
                 "when": {"key": "stacks", "equals": "game-servers"}, "required_message": "The Minecraft server needs this."},
                {"key": "valheim_password", "type": "password", "label": "Valheim server password", "min_length": 5,
                 "when": {"key": "stacks", "equals": "game-servers"}, "width": "half"},
                {"key": "palworld_password", "type": "password", "label": "Palworld server password",
                 "when": {"key": "stacks", "equals": "game-servers"}, "placeholder": "Empty: no password", "width": "half"},
            ]}


def m_ai(ed, machine):
    halo = machine in ("395", "495")
    mem = {"395": 128, "495": 192}.get(machine, 64)
    return {"id": "ai", "title": "AI models and agents", "group": "AI", "order": 60, "optional": False,
            "summary": "A model server, a chat app and agent services, tuned to this machine and started now.",
            "fields": [
                {"key": "detected", "type": "info", "icon": "cpu", "label": "Tuned for this machine",
                 "text": (f"AMD Ryzen AI Max+ {machine} with {mem} GB unified memory, Radeon {'8065S' if machine == '495' else '8060S'} (gfx1151) and an XDNA 2 NPU. "
                          "Models run on the GPU with ROCm; speech can run on the NPU.") if halo else "CPU only: small models."},
                {"key": "gpu_memory_gb", "type": "number", "label": "Memory for the GPU", "unit": "GB", "min": 16,
                 "max": 160 if machine == "495" else 112, "step": 8, "default": 96 if machine == "395" else 144, "width": "half",
                 "help": "The rest stays for apps and the system."},
                {"key": "models", "type": "multiselect", "label": "Models to load", "required": True,
                 "value": ["llama-3.3-70b", "qwen3-32b", "nomic-embed"],
                 "options": [opt("llama-3.3-70b", "Llama 3.3 70B", "General chat and writing. 40 GB.", icon="bot", badge="Recommended"),
                             opt("qwen3-32b", "Qwen3 32B", "Reasoning and code. 20 GB.", icon="brain"),
                             opt("gpt-oss-20b", "gpt-oss 20B", "Fast tool use for agents. 13 GB.", icon="zap"),
                             opt("whisper-large-v3", "Whisper large-v3", "Speech to text. 3 GB.", icon="mic"),
                             opt("nomic-embed", "Nomic Embed", "Search across your documents. 0.3 GB.", icon="search")]},
                {"key": "agents", "type": "toggle", "label": "Start the agent services", "default": True,
                 "help": "Agents can read files you share with them and use the tools you allow."},
                {"key": "npu_speech", "type": "toggle", "label": "Use the NPU for speech", "default": halo,
                 "when": {"key": "agents", "truthy": True}},
                {"key": "offline", "type": "toggle", "label": "Never download models", "default": ed in DOD,
                 "help": "Use only the models on the offline image."},
            ]}


def m_cipher(ed):
    dod = ed in DOD
    return {"id": "cipher", "title": "CIPHER", "group": "Apps", "order": 65, "optional": not dod,
            "default_enabled": dod,
            "summary": "Offline capture and AI analysis of audio and video. Everything stays on this server.",
            "fields": [
                {"key": "sources", "type": "multiselect", "label": "Capture from", "style": "chips", "required": True,
                 "value": ["usb-audio", "rtsp"],
                 "options": [opt("usb-audio", "USB microphones"), opt("rtsp", "Network cameras (RTSP)"),
                             opt("hdmi", "HDMI capture"), opt("files", "Uploaded files")]},
                {"key": "retention_days", "type": "number", "label": "Keep recordings for", "unit": "days", "min": 1,
                 "max": 3650, "default": 90, "width": "half"},
                {"key": "store", "type": "text", "label": "Storage folder", "default": "/srv/cipher", "monospace": True, "width": "half"},
                {"key": "marking", "type": "select", "label": "Mark new recordings as", "default": "CUI" if dod else "UNCLASSIFIED",
                 "options": [opt("UNCLASSIFIED", "UNCLASSIFIED"), opt("CUI", "CUI")], "when": {"key": "retention_days", "truthy": True}},
            ]}


def m_compliance(ed):
    return {"id": "compliance", "title": "Compliance", "group": "Security", "order": 80, "optional": False,
            "summary": "Hardening for NIST SP 800-171 / CMMC Level 2, with evidence you can hand to an assessor.",
            "fields": [
                {"key": "classification", "type": "select", "label": "Highest level of information on this server",
                 "default": "CUI",
                 "options": [opt("UNCLASSIFIED", "UNCLASSIFIED", "Public or internal information only."),
                             opt("CUI", "CUI", "Controlled Unclassified Information, handled under NIST SP 800-171.")]},
                {"key": "not_accredited", "type": "warning", "level": "info", "label": "Not for classified information",
                 "text": "Quorate is not accredited for classified information. Use it only for UNCLASSIFIED and CUI."},
                {"key": "fips", "type": "info", "icon": "shield-check", "label": "FIPS mode is on",
                 "text": "Set by the installer (fips=1). The system crypto policy is FIPS; SELinux is enforcing."},
                {"key": "scap_profile", "type": "select", "label": "Hardening profile", "default": "cui", "style": "dropdown",
                 "options": [opt("cui", "DISA / NIST CUI (OpenSCAP)"), opt("cis_l2", "CIS Level 2 Server"),
                             opt("stig", "DISA STIG")]},
                {"key": "usbguard", "type": "toggle", "label": "Block unknown USB devices (USBGuard)", "default": True},
                {"key": "aide", "type": "toggle", "label": "Check system files for changes every day (AIDE)", "default": True},
                {"key": "audit_days", "type": "number", "label": "Keep audit logs for", "unit": "days", "min": 90,
                 "max": 3650, "default": 365, "width": "half"},
                {"key": "evidence", "type": "action", "action": "evidence", "label": "Make an evidence report",
                 "icon": "file-text", "help": "A report of every control Quorate covers, and the ones your organisation owns."},
            ]}


def m_gpu(ed, nvidia):
    if nvidia:
        f = [{"key": "gpus", "type": "info", "icon": "cpu", "label": "Graphics",
              "text": "NVIDIA GeForce RTX 4070 [10de:2786]. The driver is not installed yet."},
             {"key": "secure_boot", "type": "warning", "label": "Secure Boot is on",
              "text": "After the install the computer asks you once, on its own screen, to enrol the driver key (choose Enroll MOK)."},
             {"key": "install_nvidia", "type": "action", "action": "install_nvidia", "label": "Install the NVIDIA driver",
              "icon": "download", "confirm": "This downloads the driver from RPM Fusion and builds it for this kernel. It takes a few minutes and needs a restart.",
              "help": "Plex, Jellyfin and the AI apps use the card once it is in."}]
    else:
        f = [{"key": "gpus", "type": "info", "icon": "cpu", "label": "Graphics",
              "text": "AMD Radeon 8060S (gfx1151). Ready: apps get /dev/dri and ROCm."}]
    return {"id": "gpu", "title": "Graphics", "group": "Advanced", "order": 15, "optional": False,
            "summary": "Hardware video and AI acceleration for the apps.", "fields": f}


def m_fans(ed):
    return {"id": "fans", "title": "Quiet fans", "group": "Advanced", "order": 17, "optional": True, "default_enabled": False,
            "summary": "Slows the case fans when the server is cool; full speed from 75 °C.",
            "fields": [
                {"key": "readings", "type": "info", "label": "Fans found", "text": "Fan 1 (nct6798): 900 RPM · Fan 2: 1 120 RPM"},
                {"key": "full_speed_at", "type": "number", "label": "Full speed at", "unit": "°C", "min": 55, "max": 90,
                 "default": 75, "width": "half"},
            ]}


def m_updates(ed):
    f = [
        {"key": "schedule", "type": "select", "label": "Install updates", "default": "weekly", "style": "dropdown",
         "options": [opt("nightly", "Every night"), opt("weekly", "Every Sunday"), opt("manual", "Only when I say")]},
        {"key": "time", "type": "text", "label": "At", "default": "04:00", "pattern": "([01][0-9]|2[0-3]):[0-5][0-9]",
         "pattern_message": "Use 24-hour time, like 04:00.", "width": "half", "when": {"key": "schedule", "in": ["nightly", "weekly"]}},
        {"key": "reboot", "type": "toggle", "label": "Restart by itself when an update needs it", "default": True},
    ]
    if ed in DOD:
        f.append({"key": "repo", "type": "text", "label": "Update source", "default": "file:///srv/repo/quorate",
                  "monospace": True, "help": "Offline: a folder or a site mirror. Leave as is for the image's own repository."})
    return {"id": "updates", "title": "Updates", "group": "Advanced", "order": 90, "optional": False,
            "summary": "Keeps the system and apps up to date on a schedule.", "fields": f}


def schema(ed):
    machine = {"consumer-server": "395", "consumer-desktop": "none", "dod-server": "395", "dod-desktop": "495"}[ed]
    mods = [m_system(ed), m_storage(ed)]
    if ed in CONSUMER:
        mods += [m_share(ed), m_gateway(ed), m_network(ed), m_remote(ed), m_firewall(ed), m_identity(ed), m_vault(ed),
                 m_logins(ed), m_stacks(ed), m_cipher(ed), m_ai(ed, machine), m_gpu(ed, ed == "consumer-desktop"),
                 m_fans(ed), m_updates(ed)]
    else:
        mods += [m_files(ed), m_gateway(ed), m_network(ed), m_remote(ed), m_firewall(ed), m_identity(ed), m_vault(ed),
                 m_logins(ed), m_cipher(ed), m_ai(ed, machine), m_compliance(ed), m_gpu(ed, False), m_fans(ed),
                 m_updates(ed)]
    return {"modules": mods}


# ------------------------------------------------------------------------------------------------ status
def hardware(ed):
    if ed == "consumer-desktop":
        return {"profile": "nvidia", "cpu_model": "AMD Ryzen 7 7700", "machine": "AMD Ryzen 7 7700",
                "gpus": [{"name": "NVIDIA GeForce RTX 4070", "vendor": "nvidia", "driver": None}], "gfx": None,
                "npu": False, "memory_gb": 64, "unified_memory": False, "gpu_memory_gb": 12}
    if ed == "dod-desktop":
        return {"profile": "amd-halo", "cpu_model": "AMD Ryzen AI Max+ PRO 495", "machine": "Ryzen AI Max+ PRO 495",
                "gpus": [{"name": "Radeon 8065S", "vendor": "amd"}], "gfx": "gfx1151", "npu": True, "memory_gb": 192,
                "unified_memory": True, "gpu_memory_gb": 160}
    return {"profile": "amd-halo", "cpu_model": "AMD Ryzen AI Max+ 395", "machine": "Ryzen AI Max+ 395",
            "gpus": [{"name": "Radeon 8060S", "vendor": "amd"}], "gfx": "gfx1151", "npu": True, "memory_gb": 128,
            "unified_memory": True, "gpu_memory_gb": 96}


def svc(name, route, about, domain, state="running", icon=None):
    s = {"name": name, "url": f"https://{route}.{domain}", "about": about, "state": state}
    if icon:
        s["icon"] = icon
    return s


def status(ed):
    dod = ed in DOD
    domain = "quorate.internal" if dod else "quorate.home.arpa"
    host = "q-field-01" if dod else "quorate"
    if dod:
        stacks = [
            {"id": "core", "title": "Front door", "state": "running", "services": [
                svc("Homepage", "home", "Dashboard for everything", domain)]},
            {"id": "cipher", "title": "CIPHER", "state": "running", "services": [
                svc("CIPHER", "cipher", "Capture and analysis", domain, icon="audio-lines")]},
            {"id": "ai", "title": "AI", "state": "running", "services": [
                svc("Open WebUI", "chat", "Chat with the local models", domain, icon="bot"),
                svc("Agents", "agents", "Agent services", domain, icon="sparkles")]},
            {"id": "files", "title": "Files", "state": "running", "services": [
                svc("File shares", "files", "SMB 3 with Kerberos", domain, icon="folder-open")]},
            {"id": "monitoring", "title": "Monitoring", "state": "partial", "services": [
                svc("Grafana", "metrics", "Metrics and audit dashboards", domain),
                svc("Scrutiny", "disks", "Disk health (SMART)", domain, state="unhealthy")]},
        ]
    else:
        stacks = [
            {"id": "core", "title": "Front door", "state": "running", "services": [
                svc("Homepage", "home", "Dashboard for everything", domain),
                svc("Dockge", "dockge", "Edit stacks in the browser", domain),
                svc("Dozzle", "logs", "Live container logs", domain)]},
            {"id": "media", "title": "Media", "state": "running", "services": [
                svc("Plex", "plex", "Primary media server", domain), svc("Jellyfin", "jellyfin", "Second media server", domain),
                svc("Seerr", "requests", "Requests: hand this one to friends", domain), svc("Tdarr", "tdarr", "Bulk re-encoding", domain)]},
            {"id": "arr", "title": "Library and downloads", "state": "partial", "services": [
                svc("Sonarr", "sonarr", "TV", domain), svc("Radarr", "radarr", "Movies", domain),
                svc("Prowlarr", "prowlarr", "Indexers", domain), svc("qBittorrent", "torrents", "Downloads", domain, state="restarting")]},
            {"id": "ai", "title": "AI", "state": "running", "services": [
                svc("Open WebUI", "chat", "Chat with the local models", domain, icon="bot")]},
            {"id": "monitoring", "title": "Monitoring", "state": "running", "services": [
                svc("Uptime Kuma", "status", "Alerts when a service drops", domain),
                svc("Scrutiny", "disks", "Disk health (SMART)", domain), svc("Duplicati", "backups", "Backups of every app's settings", domain)]},
        ]
    modules = {
        "system": {"hostname": host, "timezone": "Pacific/Auckland" if not dod else "America/New_York",
                   "heal_log": ["2026-11-24 03:12 restarted qbittorrent (unhealthy for 6 minutes)",
                                "2026-11-24 04:00 updates: 14 packages, no restart needed",
                                "2026-11-25 02:41 remounted /mnt/media/backup (USB drive came back)",
                                "2026-11-25 09:30 cleared 3.1 GB of old container images"]},
        "storage": {"apps_disk": "c0ffee00-1", "disks": [
            {"name": "movies", "size": 14e12, "used": 9.8e12, "fstype": "ntfs3", "mount": "/mnt/media/movies"},
            {"name": "fast", "size": 2e12, "used": 0.41e12, "fstype": "xfs", "mount": "/srv"},
            {"name": "backup", "size": 8e12, "used": 2.2e12, "fstype": "exfat", "mount": "/mnt/media/backup"}]},
        "gateway": {"domain": domain, "ca_url": "http://192.168.68.10/quorate-ca.crt", "routes": 14},
        "stacks": {"stacks": stacks},
        "identity": {"people": 3 if dod else 2, "sso": True},
        "vault": {"enabled": True, "sealed": False},
        "logins": {"enabled": False},
        "network": {"enabled": False, "address": "192.168.68.10/22", "gateway": "192.168.68.1"},
        "firewall": {"enabled": dod, "profile": "strict" if dod else "home"},
        "ai": {"state": "ready", "model": "Llama 3.3 70B", "models": ["Llama 3.3 70B", "Qwen3 32B", "Nomic Embed"],
               "backend": "rocm" if ed != "consumer-desktop" else "cuda"},
        "cipher": {"enabled": dod, "state": "running" if dod else "off"},
        "gpu": {"vendor": "amd" if ed != "consumer-desktop" else "nvidia", "driver": ed != "consumer-desktop"},
        "fans": {"enabled": False, "fans": [{"label": "Fan 1", "name": "nct6798", "rpm": 900}]},
        "updates": {"schedule": "weekly", "pending": 3},
    }
    if dod:
        modules["remote-access"] = {"enabled": False, "method": "ipsec"}
        modules["files"] = {"shares": 2}
        modules["compliance"] = {"classification": "CUI", "fips": True, "selinux": "enforcing",
                                 "controls": {"met": 98, "total": 110, "organisation": 12},
                                 "last_scan": "2026-11-25T06:00:00Z"}
    else:
        modules["remote-access"] = {"enabled": True, "provider": "tailscale",
                                    "tailscale": {"state": "Running", "ips": ["100.101.12.7"], "name": "quorate"}}
        modules["share"] = {"enabled": True, "path": "\\\\quorate\\media"}
    return {"version": "2.0.0", "edition": ed, "base": "el" if dod else "fedora", "arch": "x86_64",
            "hostname": host, "hardware": hardware(ed), "done": True,
            "health": {"state": "degraded", "issues": ["Scrutiny: unhealthy"]} if dod else
                      {"state": "degraded", "issues": ["qBittorrent: restarting"]},
            "classification": "CUI" if dod else None, "modules": modules}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for ed in CONSUMER + DOD:
        for kind, data in (("status", status(ed)), ("schema", schema(ed))):
            if kind == "status" and data.get("classification") is None:
                data.pop("classification")
            (OUT / f"{kind}-{ed}.json").write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n")
    print(f"wrote {len(list(OUT.glob('*.json')))} fixtures to {OUT}")


if __name__ == "__main__":
    main()

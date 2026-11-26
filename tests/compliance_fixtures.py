"""Shared set-up for S4's tests (compliance and files): a dry-run DOD machine that looks hardened (FIPS on, SELinux
enforcing, auditd and USBGuard running, encrypted disks...), or a fresh one. No root, no network."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from coretools import request, server  # noqa: E402,F401

USB_POLICY = ('allow id 1d6b:0002 serial "0000:00:14.0" name "xHCI Host Controller" with-interface 09:00:00\n'
              'allow id 046d:c31c serial "" name "USB Keyboard" with-interface { 03:01:01 03:00:00 }\n')
USB_LIST = ('1: allow id 1d6b:0002 serial "0000:00:14.0" name "xHCI Host Controller" with-interface 09:00:00\n'
            '2: allow id 046d:c31c serial "" name "USB Keyboard" with-interface { 03:01:01 03:00:00 }\n'
            '3: allow id 076b:3031 serial "" name "OMNIKEY 3x21" with-interface 0b:00:00\n'
            '4: block id 0781:5583 serial "4C530001" name "Ultra Fit" with-interface 08:06:50\n')
AUDIT_LOADED = "\n".join([
    "-w /etc/quorate/classification.json -p wa -k quorate-marking",
    "-w /etc/quorate/notice.txt -p wa -k quorate-notice",
    "-w /etc/quorate/secrets -p rwa -k quorate-secrets",
    "-a always,exit -F arch=b64 -F path=/etc/passwd -F perm=wa -F key=identity",
    "-a always,exit -F arch=b64 -S chmod,fchmod -F auid>=1000 -F auid!=-1 -F key=perm_mod",
    "-a always,exit -F arch=b64 -S unlink,unlinkat -F auid>=1000 -F auid!=-1 -F key=delete",
    "-a always,exit -F path=/usr/bin/sudo -F perm=x -F auid>=1000 -F auid!=-1 -F key=privileged",
]) + "\n"
LSBLK_LUKS = {"blockdevices": [{"name": "nvme0n1", "type": "disk", "children": [
    {"name": "nvme0n1p1", "type": "part", "fstype": "vfat", "mountpoints": ["/boot/efi"]},
    {"name": "nvme0n1p2", "type": "part", "fstype": "xfs", "mountpoints": ["/boot"]},
    {"name": "nvme0n1p3", "type": "part", "fstype": "crypto_LUKS", "mountpoints": [None], "children": [
        {"name": "luks-1", "type": "crypt", "fstype": "xfs", "mountpoints": ["/"]}]}]}]}
ACTIVE = ("auditd", "usbguard", "chronyd", "sshd", "fapolicyd", "firewalld", "docker", "smb")


def dod(tmp_path: Path, edition: str = "dod-server", hardened: bool = True, fips: bool = True,
        os_version: str = "10.3", tuxcare: bool = False):
    """A dry-run DOD machine. hardened=True: the services run and the disks are encrypted (what a finished
    install looks like); the files Quorate writes are not there until the test applies the module."""
    ctx = server(tmp_path, edition, base="el")
    ctx.platform.os_release.update({"ID": "almalinux", "VERSION_ID": os_version,
                                    "PRETTY_NAME": f"Quorate 2.0 (AlmaLinux OS {os_version} base)"})
    (tmp_path / "proc/sys/crypto").mkdir(parents=True, exist_ok=True)
    (tmp_path / "proc/sys/crypto/fips_enabled").write_text("1\n" if fips else "0\n")
    (tmp_path / "proc/sys/kernel").mkdir(parents=True, exist_ok=True)
    (tmp_path / "proc/sys/kernel/osrelease").write_text("6.12.0-124.el10.x86_64\n")
    (tmp_path / "proc/cmdline").write_text("BOOT_IMAGE=/vmlinuz root=/dev/mapper/luks-1 fips=1 quiet\n" if fips else
                                           "BOOT_IMAGE=/vmlinuz root=/dev/mapper/luks-1 quiet\n")
    (tmp_path / "etc/crypto-policies/state").mkdir(parents=True, exist_ok=True)
    (tmp_path / "etc/crypto-policies/state/current").write_text("FIPS\n" if fips else "DEFAULT\n")
    (tmp_path / "etc/shadow").write_text("root:!locked::0:99999:7:::\nadmin:$6$abc$def:20000:0:99999:7:::\n")
    (tmp_path / "etc/group").write_text("root:x:0:\nwheel:x:10:admin\nadmin:x:1000:\ndocker:x:975:\n"
                                        "media:x:13000:admin\ncui-users:x:2001:admin,alice\nauditors:x:2002:\n")
    (tmp_path / "etc/passwd").write_text("root:x:0:0:root:/root:/bin/bash\nadmin:x:1000:1000:Admin:/home/admin:"
                                         "/bin/bash\nalice:x:1001:1001:Alice:/home/alice:/bin/bash\n")
    (tmp_path / "etc/audit").mkdir(parents=True, exist_ok=True)
    (tmp_path / "etc/audit/auditd.conf").write_text("local_events = yes\nlog_file = /var/log/audit/audit.log\n"
                                                    "space_left = 75\nspace_left_action = SYSLOG\n")
    (tmp_path / "etc/login.defs").write_text("PASS_MAX_DAYS\t99999\nENCRYPT_METHOD YESCRYPT\nUMASK 022\n")
    (tmp_path / "etc/pam.d").mkdir(parents=True, exist_ok=True)
    (tmp_path / "etc/pam.d/system-auth").write_text("auth required pam_faillock.so preauth\n"
                                                    "password requisite pam_pwhistory.so use_authtok\n")
    (tmp_path / "etc/xdg").mkdir(parents=True, exist_ok=True)
    (tmp_path / "etc/xdg/kscreenlockerrc").write_text("[Daemon][$i]\nAutolock=true\nTimeout=15\nLockGrace=0\n")
    (tmp_path / "etc/nginx/conf.d").mkdir(parents=True, exist_ok=True)
    (tmp_path / "etc/nginx/conf.d/quorate.conf").write_text("ssl_protocols TLSv1.2 TLSv1.3;\n"
                                                           "ssl_ciphers ECDHE-ECDSA-AES256-GCM-SHA384;\n")
    (tmp_path / "etc/dnf").mkdir(parents=True, exist_ok=True)
    (tmp_path / "etc/dnf/automatic.conf").write_text("[commands]\napply_updates = yes\n")
    samples = tmp_path / "usr/share/audit-rules"
    samples.mkdir(parents=True, exist_ok=True)
    (samples / "30-stig.rules").write_text("-a always,exit -F arch=b64 -F path=/etc/passwd -F perm=wa -F key=identity\n")
    (samples / "43-module-load.rules").write_text("-a always,exit -F arch=b64 -S init_module -F key=module-load\n")
    branding = tmp_path / "usr/share/cockpit/branding/quorate"
    branding.mkdir(parents=True, exist_ok=True)
    for level in ("CUI", "UNCLASSIFIED"):
        (branding / f"quorate-classification-{level}.css").write_text(f"/* {level} */ :root{{--q-class:'{level}'}}\n")
    ssg = tmp_path / "usr/share/xml/scap/ssg/content"
    ssg.mkdir(parents=True, exist_ok=True)
    (ssg / "ssg-almalinux10-ds.xml").write_text(
        '<ds:data-stream-collection>\n<xccdf-1.2:Profile id="xccdf_org.ssgproject.content_profile_cis">\n'
        '<xccdf-1.2:Profile id="xccdf_org.ssgproject.content_profile_stig">\n'
        '<xccdf-1.2:Profile id="xccdf_org.ssgproject.content_profile_stig_gui">\n</ds:data-stream-collection>\n')
    r = ctx.runner
    r.on("authselect", "current", stdout="local\nwith-faillock\nwith-pwhistory\n")
    r.on("usbguard", "generate-policy", stdout=USB_POLICY)
    r.on("usbguard", "list-devices", stdout=USB_LIST)
    r.on("rpm", "-q", "tuxcare-fips-release", rc=0 if tuxcare else 1)
    r.on("nmcli", "-t", "-f", "TYPE,STATE", "device", stdout="ethernet:connected\nloopback:connected (externally)\n")
    if hardened:
        for unit in ACTIVE:
            r.on("systemctl", "is-active", unit, stdout="active\n")
        r.on("systemctl", "is-enabled", "usbguard", stdout="enabled\n")
        r.on("systemctl", "is-enabled", "dnf-automatic.timer", stdout="enabled\n")
        r.on("getenforce", stdout="Enforcing\n")
        r.on("auditctl", "-l", stdout=AUDIT_LOADED)
        r.on("auditctl", "-s", stdout="enabled 2\nfailure 1\npid 812\n")
        r.on("firewall-cmd", "--state", stdout="running\n")
        r.on("firewall-cmd", "--get-default-zone", stdout="public\n")
        r.on("chronyc", stdout="MS Name/IP address  Stratum\n^* 10.0.0.1  1  6  377  12  +3us\n")
        r.on("lsblk", "-J", "-o", "NAME,TYPE,FSTYPE,MOUNTPOINTS", stdout=json.dumps(LSBLK_LUKS))
        r.on("find", "/usr", stdout="/usr/bin/sudo\n/usr/bin/passwd\n/usr/bin/su\n")
    else:
        r.on("getenforce", stdout="Permissive\n")
    return ctx


def apply_compliance(ctx, **choices):
    from quorate.engine import Engine
    engine = Engine(ctx)
    ok = engine.apply(request(compliance=choices), only=["compliance"])
    return engine, ok


def module(engine, module_id: str = "compliance"):
    return engine.by_id[module_id]

"""Sleep and USB devices (H1, package quorate-hardware): who may put the machine to sleep, which USB4/Thunderbolt
devices are authorized by themselves, the fix for the AMD APU USB controller that dies after sleep, and the hardware
report. The work is done by quorate-hardware's programs (they also run in the installer and the initramfs, where
this engine is not); this module writes their settings (/etc/quorate/hardware.conf), shows what they found and
makes the report. docs/decisions/hardware.md."""

from __future__ import annotations

import json
import re

from quorate.module import Module, SetupError
from quorate.schema import info, warning

CONF = "/etc/quorate/hardware.conf"
LIBEXEC = "/usr/libexec/quorate"
POWER = f"{LIBEXEC}/quorate-hw-power"
XHCI = f"{LIBEXEC}/quorate-xhci"
REPORT = f"{LIBEXEC}/quorate-hw-report"
KEYS = {"usb4": "USB4_AUTHORIZE", "usb4_allow": "USB4_ALLOW", "sleep": "SLEEP", "xhci": "XHCI_RESUME_FIX"}
USB4 = ("auto", "all", "protected", "manual")
SLEEP = ("auto", "allow", "never")
XHCI_MODES = ("auto", "on", "recover", "off")
UID = re.compile(r"^[A-Za-z0-9-]{1,64}$")
HEADER = ("# Quorate hardware settings (package quorate-hardware), written by the Control Center (Setup > Advanced >\n"
          "# Sleep and USB devices). docs/decisions/hardware.md says what each setting does.\n")


def parse(text: str) -> dict[str, str]:
    out = {"USB4_AUTHORIZE": "auto", "USB4_ALLOW": "", "SLEEP": "auto", "XHCI_RESUME_FIX": "auto"}
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.split("#", 1)[0].strip().strip("\"'")
        if key.strip() in out:
            out[key.strip()] = value or ("" if key.strip() == "USB4_ALLOW" else "auto")
    return out


def render(text: str, values: dict[str, str]) -> str:
    """The file with these KEY=value lines set (comments and other lines kept; missing keys added)."""
    lines = (text or HEADER).splitlines()
    seen = set()
    out = []
    for line in lines:
        key = line.split("=", 1)[0].strip() if "=" in line and not line.lstrip().startswith("#") else ""
        if key in values:
            if key in seen:
                continue
            seen.add(key)
            out.append(f"{key}={values[key]}")
        else:
            out.append(line)
    for key, value in values.items():
        if key not in seen:
            out.append(f"{key}={value}")
    return "\n".join(out).rstrip("\n") + "\n"


class Hardware(Module):
    id = "hardware"
    title = "Sleep and USB devices"
    summary = "When this machine may sleep, which USB4 and Thunderbolt devices work by themselves, and a hardware report."
    group = "Advanced"
    order = 16

    # ------------------------------------------------------------------------------------------------ helpers
    def managed(self, ctx) -> bool:
        """quorate-hardware is installed (not on the DGX OS layer, whose hardware is NVIDIA's)."""
        return ctx.base in ("fedora", "el") and ctx.exists(POWER)

    def settings(self, ctx) -> dict[str, str]:
        return parse(ctx.read_file(CONF, "") or "")

    def tools_status(self, ctx) -> dict:
        if not ctx.exists(XHCI):
            return {}
        proc = ctx.run([XHCI, "status", "--json"], check=False, timeout=30)
        try:
            data = json.loads(proc.stdout or "{}")
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    @staticmethod
    def default_usb4(ctx) -> str:
        return "protected" if ctx.is_dod else "all"

    # ------------------------------------------------------------------------------------------------ the form
    def schema(self, ctx):
        if not self.managed(ctx):
            return {"fields": [info("This machine's sleep and USB devices are managed by its own system "
                                    "(DGX OS) or quorate-hardware is not installed.")]}
        found = self.tools_status(ctx)
        default = self.default_usb4(ctx)
        now = self.settings(ctx)             # the form starts from the file, so Apply keeps what is set there
        fields = [
            {"key": "usb4", "type": "select", "label": "USB4 and Thunderbolt devices",
             "default": now["USB4_AUTHORIZE"] if now["USB4_AUTHORIZE"] in USB4 else "auto",
             "options": [
                 {"value": "auto", "label": "Quorate's default: " + ("only with DMA protection" if default ==
                                                                      "protected" else "every device")},
                 {"value": "all", "label": "Every device, when it is plugged in"},
                 {"value": "protected", "label": "Only when the computer's DMA protection (IOMMU) is on"},
                 {"value": "manual", "label": "Only when an administrator allows it (boltctl)"}],
             "help": "Docks and USB4 drives connect through a PCIe tunnel that must be allowed before they work. "
                     "With DMA protection a device cannot read the computer's memory by itself."},
            {"key": "usb4_allow", "type": "text", "label": "Always allow these USB4 devices (ids)",
             "default": now["USB4_ALLOW"],
             "max_length": 1000, "pattern": r"[A-Za-z0-9 -]*",
             "error": "USB4 device ids: letters, digits and '-', separated by spaces",
             "help": "Ids as 'boltctl list' or the journal shows them, e.g. the USB4 drive this system starts from."},
        ]
        if ctx.is_desktop:
            fields.append({"key": "sleep", "type": "select", "label": "Sleep",
                           "default": now["SLEEP"] if now["SLEEP"] in SLEEP else "auto", "options": [
                {"value": "auto", "label": "Quorate's default: sleep allowed"},
                {"value": "allow", "label": "Allowed (lid, sleep button, the desktop's power settings)"},
                {"value": "never", "label": "Never: this machine stays awake like a server"}],
                "help": "This desktop is also the server: while it sleeps, its apps and shares are offline."})
        else:
            fields.append(info("This server never sleeps: closing a lid or a sleep button does nothing, and suspend "
                               "and hibernate are off."))
        affected = [x for x in found.get("xhci") or [] if x.get("affected")]
        if affected:
            names = ", ".join(x["addr"] for x in affected)
            fixed = all(x.get("kernel_fix") for x in affected)
            fields.append({"key": "xhci", "type": "select", "label": "USB after sleep (AMD Ryzen AI Max)",
                           "default": now["XHCI_RESUME_FIX"] if now["XHCI_RESUME_FIX"] in XHCI_MODES else "auto",
                           "options": [
                               {"value": "auto", "label": "Quorate's default: " + (
                                   "restart a USB controller that died" if fixed else
                                   "legacy interrupts, and restart a USB controller that died")},
                               {"value": "on", "label": "Legacy interrupts, and restart a controller that died"},
                               {"value": "recover", "label": "Only restart a controller that died after sleep"},
                               {"value": "off", "label": "Do nothing"}],
                           "help": f"The USB controller inside the GPU ({names}) can stop after sleep and take the "
                                   f"keyboard, mouse and USB drives with it. "
                                   + ("This kernel already orders it after the GPU." if fixed else
                                      "This kernel does not have the fix yet.")})
            vram = [g for g in found.get("gpus") or [] if (g.get("vram_mib") or 0) > 1024]
            if vram:
                fields.append(warning("The firmware reserves more than 1 GB for the GPU. Set the BIOS's iGPU memory "
                                      "(UMA) to its smallest value: the USB problem after sleep is much more "
                                      "likely with a large reservation, and Quorate's memory tuning gives the GPU "
                                      "the memory instead."))
        fields.append({"key": "report", "type": "action", "action": "report", "label": "Make a hardware report",
                       "icon": "file-text",
                       "help": "Kernel, firmware, processor, GPU, USB and USB4 devices and the last resume, in one "
                               "text file without serial numbers, to send with a problem report."})
        return {"fields": fields}

    # ------------------------------------------------------------------------------------------------ status
    def status(self, ctx):
        if not self.managed(ctx):
            return {"managed": False}
        s = self.settings(ctx)
        found = self.tools_status(ctx)
        domains = found.get("usb4") or []
        out = {"managed": True, "settings": s, "usb4_policy": found.get("usb4_policy") or (
            s["USB4_AUTHORIZE"] if s["USB4_AUTHORIZE"] in USB4[1:] else self.default_usb4(ctx)),
            "usb4": domains, "sleep": found.get("sleep") or ctx.read_file("/run/quorate/hardware/sleep", "") or "",
            "xhci": found.get("xhci") or [], "events": (found.get("events") or [])[-10:],
            "reports": found.get("reports") or []}
        if ctx.is_dod:
            out["controls"] = self.controls(out)
        return out

    @staticmethod
    def controls(st: dict) -> list[dict]:
        """NIST SP 800-171 3.8.7/3.8.8: USBGuard does not see PCIe-tunnelled USB4/Thunderbolt storage, so the USB4
        policy is part of controlling removable media (docs/decisions/compliance.md, H1 note)."""
        if not st.get("usb4"):
            return []
        policy = st.get("usb4_policy")
        allow = (st.get("settings") or {}).get("USB4_ALLOW") or ""
        if policy == "manual":
            state, detail = "met", ("USB4/Thunderbolt devices (PCIe tunnels, which USBGuard does not see) are never "
                                    "authorized by themselves: an administrator allows each one (boltctl)"
                                    + (f"; always allowed: {allow}" if allow else "") + ".")
        elif policy == "protected":
            state, detail = "partial", ("USB4/Thunderbolt devices are authorized by themselves when the kernel's DMA "
                                        "protection is on; USBGuard does not control PCIe-tunnelled storage such as "
                                        "USB4 NVMe drives. To control them, set Setup > Sleep and USB devices > "
                                        "USB4 to 'Only when an administrator allows it'.")
        else:
            state, detail = "not_met", ("Every USB4/Thunderbolt device is authorized when plugged in, USB4 storage "
                                        "included, and USBGuard does not see PCIe-tunnelled devices.")
        return [{"id": rid, "state": state, "title": "USB4 and Thunderbolt devices", "detail": detail,
                 "evidence": f"{CONF} (USB4_AUTHORIZE), journalctl -t quorate-usb4"} for rid in ("3.8.7", "3.8.8")]

    # ------------------------------------------------------------------------------------------------ apply
    def apply(self, ctx, choices):
        if not self.managed(ctx):
            ctx.detail("quorate-hardware is not on this machine: nothing to set")
            return
        old = self.settings(ctx)
        new = dict(old)
        usb4 = choices.get("usb4") or old["USB4_AUTHORIZE"]
        if usb4 not in USB4:
            raise SetupError(f"USB4 and Thunderbolt devices: {usb4!r} is not one of {', '.join(USB4)}")
        new["USB4_AUTHORIZE"] = usb4
        allow = " ".join(str(choices.get("usb4_allow", old["USB4_ALLOW"]) or "").split())
        if any(not UID.match(x) for x in allow.split()):
            raise SetupError("USB4 device ids: letters, digits and '-', separated by spaces")
        new["USB4_ALLOW"] = allow
        if ctx.is_desktop:
            sleep = choices.get("sleep") or old["SLEEP"]
            if sleep not in SLEEP:
                raise SetupError(f"Sleep: {sleep!r} is not one of {', '.join(SLEEP)}")
            new["SLEEP"] = sleep
        xhci = choices.get("xhci") or old["XHCI_RESUME_FIX"]
        if xhci not in XHCI_MODES:
            raise SetupError(f"USB after sleep: {xhci!r} is not one of {', '.join(XHCI_MODES)}")
        new["XHCI_RESUME_FIX"] = xhci
        text = ctx.read_file(CONF, "") or ""
        if ctx.write_file(CONF, render(text, new)):
            ctx.say("Saved the hardware settings")
        ctx.run([POWER, "apply", "--reload"], check=False, timeout=60)
        if ctx.is_desktop:
            ctx.say("Sleep: " + {"never": "never (this machine stays awake)", "allow": "allowed"}.get(
                new["SLEEP"], "allowed (Quorate's default)"))
        else:
            ctx.say("Sleep: never (a server stays awake)")
        policy = usb4 if usb4 != "auto" else self.default_usb4(ctx)
        ctx.say("USB4 and Thunderbolt: " + {"all": "every device is authorized when plugged in",
                                             "protected": "devices are authorized when DMA protection is on",
                                             "manual": "an administrator authorizes each device"}[policy])
        found = self.tools_status(ctx)
        if (new["USB4_AUTHORIZE"], new["USB4_ALLOW"]) != (old["USB4_AUTHORIZE"], old["USB4_ALLOW"]) \
                and found.get("usb4"):
            # devices plugged in now follow the new policy; the initramfs carries it for a USB4 start disk
            ctx.run(["udevadm", "trigger", "--subsystem-match=thunderbolt", "--action=add"], check=False, timeout=60)
            ctx.say("Rebuilding the start-up image (initramfs) so a USB4 start disk follows the new setting")
            ctx.run(["dracut", "-f"], check=False, timeout=900)
        if (new["XHCI_RESUME_FIX"], new["SLEEP"]) != (old["XHCI_RESUME_FIX"], old["SLEEP"]) and ctx.exists(XHCI):
            ctx.run([XHCI, "boot"], check=False, timeout=120)
            ctx.detail("USB after sleep: " + new["XHCI_RESUME_FIX"] + " (a USB controller that changes mode restarts: "
                       "the keyboard and mouse on it pause for a second)")

    # ------------------------------------------------------------------------------------------------ actions
    def actions(self):
        return {"report": self.report}

    def report(self, ctx, payload):
        if not ctx.exists(REPORT):
            raise SetupError("quorate-hardware is not installed, so there is no hardware report here.")
        proc = ctx.run([REPORT, "--quiet"], check=True, timeout=180)
        path = (proc.stdout or "").strip().splitlines()[-1:] or [""]
        path = path[0] or "/var/log/quorate/hardware/"
        return {"message": f"Hardware report saved: {path}. Download it with Cockpit > Files (or copy it to a USB "
                           f"drive) and send it with your problem report. It has no serial numbers or passwords.",
                "values": {"path": path}}

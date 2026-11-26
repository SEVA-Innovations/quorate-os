"""Quiet fans: a gentle temperature curve on the motherboard's fan headers (the quorate-fans command and the fans
module; moved here from src/libexec/quorate-fans, same behaviour).

  quorate-fans channels      JSON list of the fan headers this board exposes (chip, header, RPM, duty)
  quorate-fans on            find the sensors chip, save a curve to /etc/quorate/fans.json, start quorate-fans.service
  quorate-fans off           stop it and hand the fans back to the BIOS
  quorate-fans restore       hand every header back to the mode the BIOS had (the service's ExecStopPost)
  quorate-fans run           the service itself (every 5 s: read the hottest CPU/disk temperature, set the duty)

Safety: a fan is never set below its floor; a header whose fan stops at the floor gets a higher floor; if a temperature
cannot be read, or the service stops or crashes, every header goes back to the mode the BIOS had (automatic).
GPU fans (amdgpu, nouveau, nvidia) are never touched.
"""

from __future__ import annotations

import json
import os
import signal
import sys
import time
from pathlib import Path
from typing import Any, Callable

from quorate.runner import Runner

SKIP_CHIPS = {"amdgpu", "nouveau", "nvidia", "radeon", "i915", "xe", "nvme", "drivetemp", "acpitz", "iwlwifi_1"}
CPU_CHIPS = {"k10temp": ("Tctl", "Tdie"), "coretemp": ("Package id 0",), "zenpower": ("Tdie", "Tctl")}
DEFAULT_CURVE = {"low_c": 45, "high_c": 75, "floor_pct": 30, "hysteresis_c": 3, "disk_high_c": 50}


def read(path: Path) -> str | None:
    try:
        return path.read_text().strip()
    except OSError:
        return None


def write(path: Path, value: int | str) -> bool:
    try:
        path.write_text(f"{value}\n")
        return True
    except OSError:
        return False


def duty_for(cpu: float | None, disk: float | None, curve: dict, last: float | None) -> float:
    """Duty in % for the temperatures: linear from floor at low_c to 100 at high_c; disks pull it up when they are
    near disk_high_c. Falls only after the temperature has dropped hysteresis_c below the point that set it."""
    if cpu is None:
        return 100.0
    floor = curve["floor_pct"]

    def curve_at(t: float) -> float:
        if t <= curve["low_c"]:
            return floor
        if t >= curve["high_c"]:
            return 100.0
        return floor + (100 - floor) * (t - curve["low_c"]) / (curve["high_c"] - curve["low_c"])

    want = curve_at(cpu)
    if disk is not None:
        disk_high = curve["disk_high_c"]
        if disk >= disk_high:
            want = 100.0
        elif disk >= disk_high - 8:
            want = max(want, floor + (100 - floor) * (disk - (disk_high - 8)) / 8)
    if last is not None and want < last:
        hold = curve_at(cpu + curve["hysteresis_c"])
        want = max(want, min(last, hold))
    return round(max(floor, min(100.0, want)), 1)


class Fans:
    """The fan headers of the machine under `root` (tests use a folder with sys/class/hwmon)."""

    def __init__(self, root: str | Path = "/", runner: Any = None,
                 say: Callable[[str], None] | None = None) -> None:
        self.root = Path(root)
        self.runner = runner or Runner()
        self.say = say or (lambda text: print(text, flush=True))
        self.hwmon = self.root / "sys/class/hwmon"
        self.config = self.root / "etc/quorate/fans.json"
        self.state = self.root / "run/quorate-fans.json"
        self.bios = self.root / "var/lib/quorate/fans-bios.json"

    def chips(self) -> list[Path]:
        return sorted(p for p in self.hwmon.glob("hwmon*") if p.is_dir()) if self.hwmon.exists() else []

    @staticmethod
    def chip_id(chip: Path) -> str:
        """A name for the chip that survives a restart (hwmonN numbers do not): its driver and device path."""
        try:
            dev = os.path.realpath(chip / "device")
        except OSError:
            dev = ""
        return f"{read(chip / 'name') or 'unknown'}@{dev}"

    def channels(self) -> list[dict]:
        out = []
        for chip in self.chips():
            name = read(chip / "name") or ""
            if name in SKIP_CHIPS:
                continue
            for pwm in sorted(chip.glob("pwm[0-9]")):
                n = pwm.name[3:]
                enable = chip / f"pwm{n}_enable"
                rpm = read(chip / f"fan{n}_input")
                out.append({
                    "chip": self.chip_id(chip), "name": name, "header": f"pwm{n}",
                    "label": read(chip / f"fan{n}_label") or f"Fan {n}",
                    "rpm": int(rpm) if rpm and rpm.isdigit() else None,
                    "duty_pct": round(int(read(pwm) or 0) * 100 / 255),
                    "enable": read(enable), "writable": os.access(pwm, os.W_OK) and os.access(enable, os.W_OK),
                })
        return out

    def find_chip(self, cid: str) -> Path | None:
        for chip in self.chips():
            if self.chip_id(chip) == cid:
                return chip
        return None

    def temps(self) -> tuple[float | None, float | None]:
        """(hottest CPU °C, hottest disk °C)."""
        cpu, disk = None, None
        for chip in self.chips():
            name = read(chip / "name") or ""
            for inp in chip.glob("temp*_input"):
                raw = read(inp)
                if not raw or not raw.lstrip("-").isdigit():
                    continue
                value = int(raw) / 1000
                label = read(inp.with_name(inp.name.replace("_input", "_label"))) or ""
                if name in CPU_CHIPS and (label in CPU_CHIPS[name] or not label):
                    cpu = value if cpu is None else max(cpu, value)
                elif name in ("drivetemp", "nvme"):
                    disk = value if disk is None else max(disk, value)
        return cpu, disk

    # ---------------------------------------------------------------------------------------------- commands
    def detect(self) -> None:
        """Load the board's sensors driver (sensors-detect --auto saves the modules for every start)."""
        if any(c["writable"] for c in self.channels()):
            return
        if self.runner.which("sensors-detect"):
            self.runner.run(["sensors-detect", "--auto"], timeout=300)
            conf = self.root / "etc/sysconfig/lm_sensors"
            for line in (read(conf) or "").splitlines():
                if line.startswith("HWMON_MODULES="):
                    for mod in line.split("=", 1)[1].strip('"').split():
                        self.runner.run(["modprobe", mod])
            self.runner.run(["systemctl", "enable", "lm_sensors"])

    def on(self) -> int:
        self.say("» Looking for the motherboard's fan controller")
        self.detect()
        found = [c for c in self.channels() if c["writable"]]
        if not found:
            self.say("! This board's fan headers cannot be controlled from Linux (no supported sensors chip). The "
                     "fans stay as the BIOS sets them: choose a quiet or silent fan profile in the BIOS instead.")
            return 1
        cfg = json.loads(read(self.config) or "{}") if self.config.exists() else {}
        curve = {**DEFAULT_CURVE, **(cfg.get("curve") or {})}
        known = {(c["chip"], c["header"]): c for c in cfg.get("channels", [])}
        chans = []
        for c in found:
            old = known.get((c["chip"], c["header"]), {})
            # Headers with no fan reading (nothing plugged in, or a pump on a header the chip cannot read) are left
            # alone.
            control = old.get("control", c["rpm"] not in (None, 0))
            chans.append({"chip": c["chip"], "header": c["header"], "label": c["label"], "control": control,
                          "floor_pct": old.get("floor_pct", curve["floor_pct"])})
        self.config.parent.mkdir(parents=True, exist_ok=True)
        self.config.write_text(json.dumps({"curve": curve, "channels": chans}, indent=2) + "\n")
        for c in chans:
            self.say(f"· {c['label']} ({c['header']} on {c['chip'].split('@')[0]}): "
                     f"{'quiet curve' if c['control'] else 'left to the BIOS'}")
        self.runner.run(["systemctl", "enable", "--now", "quorate-fans.service"])
        self.runner.run(["systemctl", "restart", "quorate-fans.service"])
        self.say(f"» Quiet fans on: {curve['floor_pct']} % up to {curve['low_c']} °C, full speed at "
                 f"{curve['high_c']} °C (edit /etc/quorate/fans.json to change it)")
        return 0

    def off(self) -> int:
        self.runner.run(["systemctl", "disable", "--now", "quorate-fans.service"])
        self.say("» Quiet fans off: the BIOS controls the fans again")
        return 0

    def controlled_channels(self, cfg: dict) -> list[dict]:
        out = []
        for c in cfg.get("channels", []):
            chip = self.find_chip(c["chip"]) if c.get("control") else None
            if chip is None:
                continue
            n = c["header"][3:]
            out.append({**c, "pwm": chip / f"pwm{n}", "enable": chip / f"pwm{n}_enable", "fan": chip / f"fan{n}_input"})
        return out

    def bios_modes(self, chans: list[dict]) -> dict:
        """The automatic mode each header had before Quorate took it over, kept on disk so that a crash (or a kill)
        can still hand the fans back: ExecStopPost runs 'quorate-fans restore'."""
        try:
            saved = json.loads(self.bios.read_text())
        except (OSError, ValueError):
            saved = {}
        for c in chans:
            key = f"{c['chip']}|{c['header']}"
            now = read(c["enable"])
            if key not in saved and now and now != "1":
                saved[key] = now
        self.bios.parent.mkdir(parents=True, exist_ok=True)
        self.bios.write_text(json.dumps(saved))
        return saved

    def restore(self) -> int:
        cfg = json.loads(read(self.config) or "{}")
        chans = self.controlled_channels(cfg)
        try:
            saved = json.loads(self.bios.read_text())
        except (OSError, ValueError):
            saved = {}
        for c in chans:
            mode = saved.get(f"{c['chip']}|{c['header']}")
            if not (mode and write(c["enable"], mode)):
                if not (write(c["enable"], 5) or write(c["enable"], 2)):   # chip's automatic modes
                    write(c["pwm"], 255)                                    # no automatic mode: full speed
        return 0

    def run(self) -> int:
        cfg = json.loads(read(self.config) or "{}")
        curve = {**DEFAULT_CURVE, **(cfg.get("curve") or {})}
        controlled = self.controlled_channels(cfg)
        if not controlled:
            print("no fan headers to control", file=sys.stderr)
            return 0
        self.bios_modes(controlled)

        def stop(*_args: Any) -> None:
            self.restore()
            sys.exit(0)

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        for c in controlled:
            if not write(c["enable"], 1):
                print(f"{c['header']}: manual control refused by the driver", file=sys.stderr)
        last: float | None = None
        stalls: dict[str, int] = {}
        try:
            while True:
                cpu, disk = self.temps()
                duty = duty_for(cpu, disk, curve, last)
                last = duty
                for c in controlled:
                    pct = max(duty, c["floor_pct"])
                    write(c["pwm"], round(pct * 255 / 100))
                    rpm = read(c["fan"])
                    if rpm == "0" and pct < 100:
                        stalls[c["header"]] = stalls.get(c["header"], 0) + 1
                        if stalls[c["header"]] >= 3:          # the fan stopped at this duty: raise its floor
                            c["floor_pct"] = min(100, c["floor_pct"] + 10)
                            stalls[c["header"]] = 0
                            print(f"{c['header']} stalled at {pct} %: floor now {c['floor_pct']} %", file=sys.stderr)
                    else:
                        stalls[c["header"]] = 0
                self.state.parent.mkdir(parents=True, exist_ok=True)
                self.state.write_text(json.dumps({"cpu_c": cpu, "disk_c": disk, "duty_pct": duty, "at": time.time()}))
                time.sleep(5)
        finally:
            self.restore()


def main(argv: list[str]) -> int:
    fans = Fans()
    cmd = argv[0] if argv else ""
    if cmd == "channels":
        print(json.dumps(fans.channels()))
        return 0
    if cmd == "on":
        return fans.on()
    if cmd == "off":
        return fans.off()
    if cmd == "run":
        return fans.run()
    if cmd == "restore":
        return fans.restore()
    print(__doc__)
    return 2

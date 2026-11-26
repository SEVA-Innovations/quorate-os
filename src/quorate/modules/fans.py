"""Quiet fans: a temperature curve on the motherboard's fan headers (quorate.fans does the work; the curve runs as
quorate-fans.service, and the BIOS gets the fans back whenever it stops)."""

from __future__ import annotations

import json

from quorate.fans import DEFAULT_CURVE, Fans as FanControl
from quorate.module import Module
from quorate.schema import info


class Fans(Module):
    id = "fans"
    title = "Quiet fans"
    summary = "A gentle fan curve on the motherboard's fan headers instead of the BIOS's."
    group = "Advanced"
    order = 85
    optional = True
    default_enabled = False

    def control(self, ctx) -> FanControl:
        return FanControl(ctx.root, ctx.runner, ctx.say)

    def schema(self, ctx):
        c = DEFAULT_CURVE
        return {"fields": [info(f"{c['floor_pct']} % until {c['low_c']} °C, full speed at {c['high_c']} °C; disks "
                                f"over {c['disk_high_c']} °C force full speed. Off, the BIOS controls the fans.")]}

    def status(self, ctx):
        try:
            channels = self.control(ctx).channels()
        except OSError:
            channels = []
        try:
            now = json.loads(ctx.read_file("/run/quorate-fans.json") or "null")
        except ValueError:
            now = None
        return {"channels": channels, "now": now}

    def apply(self, ctx, choices):
        if self.control(ctx).on() != 0:
            ctx.warn("The fan curve could not be set (see above); the fans stay as the BIOS sets them")

    def disable(self, ctx):
        self.control(ctx).off()

    def health(self, ctx):
        if not ctx.exists("/etc/quorate/fans.json"):
            return None
        ok = ctx.unit_active("quorate-fans.service")
        return {"ok": ok, "detail": "" if ok else "the fan curve is not running (the BIOS has the fans)",
                "services": [{"name": "Quiet fans", "ok": ok, "unit": "quorate-fans.service"}]}

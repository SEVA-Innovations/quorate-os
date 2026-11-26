#!/usr/bin/python3
"""Make tests/ui/ai/fixtures.json from the real ai / ai-models modules in the dry run: a 128 GB Strix Halo (consumer)
and the same machine as a DOD server, with models, keys, a download running and an AI pack on a USB drive. The jsdom
test and the screenshots (tests/ui/ai/screenshots.py) use it, so the page is tested against what the modules say.

  python3 tests/ui/ai/make-fixtures.py
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests"), str(ROOT / "tests/ui")]

from ai_fixtures import HALO, make_pack  # noqa: E402
from coretools import request  # noqa: E402
from real_machine import machine  # noqa: E402

from quorate.engine import Engine  # noqa: E402
from quorate.modules._ai import catalogue, store, work  # noqa: E402

RUNNING = ["ai", "ai-lemonade", "ai-search"]


def docker_ps(projects):
    return "\n".join(json.dumps({"Labels": f"com.docker.compose.project={p},com.docker.compose.service=x",
                                 "State": "running", "Status": "Up 3 hours (healthy)", "Names": p}) for p in projects)


def realistic(result: dict, scan: dict) -> dict:
    pk = result["values"]["pack"]
    shown = scan["values"]["packs"][0]
    for m, real in zip(pk["models"], shown["models"]):
        m.update(name=real["name"], title=real["title"], quant=real["quant"], size=real["size"],
                 need_gb=catalogue.need_gb(real["size"], m["kind"]))
    pk.update(title=shown["title"], publisher=shown["publisher"], size=shown["size"])
    return result


def build(edition: str) -> dict:
    # U6: the real detection of a 128 GB Strix Halo whose GPU/NPU drivers S7's plan wants are installed (a set-up
    # machine), so S3's runtime choice is what such a machine really gets
    ctx = machine(Path(tempfile.mkdtemp(prefix=f"ai-fx-{edition}-")), edition, "strix", drivers_ready=True)
    tmp = ctx.root
    assert Engine(ctx).apply(request(ai={"enabled": True}))
    dod = edition.startswith("dod")
    ctx.runner.on("docker", "ps", stdout=docker_ps(["ai", "ai-lemonade"] + ([] if dod else ["ai-search"])))
    picks = ["gpt-oss-120b-gguf", "qwen3.6-35b-a3b", "qwen3-embedding-0.6b"] if not dod else ["gpt-oss-20b-gguf",
                                                                                           "qwen3-embedding-0.6b"]
    for cid in picks:
        e = catalogue.entry(cid)
        store.register(ctx, {"name": e["name"], "title": e["title"], "format": e["format"], "kind": e["kind"],
                             "quant": e["quant"], "files": [{"path": f"gguf/{e['name']}/{e['file']}", "sha256": e["sha256"],
                                                             "size": e["size"]}],
                             "size": e["size"], "sha256": e["sha256"], "license": e["license"], "ctx": e["ctx"],
                             "source": ("usb:field-kit@2026.11.1" if dod else f"hf://{e['repo']}@{e['revision']}"),
                             "added_by": "jim"})
        if dod:
            store.provenance(ctx, {"action": "import", "who": "jim", "model": e["name"], "source": "usb:field-kit@2026.11.1",
                                   "signature": "valid", "files": [{"sha256": e["sha256"]}]})
    ctx.store.config("ai")["default_model"] = picks[0]
    store.make_key(ctx, owner="jim", label="Laptop", by="jim")
    store.make_key(ctx, owner="sam", label="Home Assistant", by="jim")
    store.service_key(ctx, "cipher")
    work.sync(ctx, start=False)
    jobs = store.Jobs(ctx)
    for j in jobs.all():
        ctx.remove(jobs._path(j["id"]))
    if not dod:
        job = jobs.create("hf", "Download Qwen3.8 27B", {"spec": {}}, "jim")
        jobs.update(job, "» Downloading Qwen3.8 27B (19.4 GB, Q4_K_M)", state="running", total_bytes=19403684480,
                    done_bytes=8312000000, progress=0.428, started_at=store.stamp())
    usage = {k["id"]: {"requests": n, "last_used": "2026-11-26T08:41:00Z"} for k, n in zip(store.keys(ctx), (812, 64, 3, 0))}
    ctx.write_json(f"{store.ROUTER_DIR}/state/usage.json", usage)
    pack_dir = tmp / "run/media/jim/FIELDKIT"
    make_pack(pack_dir, pack_id="field-kit-2026-11")
    (tmp / "proc").mkdir(exist_ok=True)
    (tmp / "proc/mounts").write_text("/dev/sdc1 /run/media/jim/FIELDKIT exfat ro 0 0\n")
    scan = Engine(ctx).action("ai-models", "scan_usb", {})
    for pk in scan["values"]["packs"]:              # the test pack's files are tiny; show what a real kit carries
        pk.update(title="Field kit: chat, analysis and search", publisher="SEVA field kits", size=13_385_000_000,
                  models=[dict(pk["models"][0], name="gpt-oss-20b", title="gpt-oss 20B", quant="MXFP4", size=12109566624),
                          dict(pk["models"][1], name="qwen3-embedding-0.6b", title="Qwen3 Embedding 0.6B", quant="Q8_0",
                               size=639150592)],
                  signature="valid" if dod else "unsigned", signed=dod)
    offers = json.loads((tmp / "run/quorate/ai-usb.json").read_text())
    for pk in offers["packs"]:
        pk.update(title="Field kit: chat, analysis and search", size=13_385_000_000, signed=dod)
    ctx.write_json(store.USB_OFFERS, offers)
    status = Engine(ctx).status()
    mods = {k: status["modules"][k] for k in ("ai", "ai-models")}
    mods["ai"]["runtimes"][0]["running"] = True
    states = {k: status["state"][k] for k in ("ai", "ai-models")}
    eng = Engine(ctx)
    actions = {
        "scan_usb": scan,
        "inspect_pack": realistic(eng.action("ai-models", "inspect_pack", {"path": "/run/media/jim/FIELDKIT"}), scan),
        "catalogue": eng.action("ai-models", "catalogue", {}),
        "jobs": {"ok": True, "values": {"jobs": mods["ai"]["jobs"]}},
        "create_key": {"ok": True, "message": "A key for jim. Copy it now: Quorate keeps only a fingerprint of it.",
                       "secret": "qai-9c1F2kS8xQ-example-only-not-a-real-key-Zt", "secret_label": "API key (Phone)",
                       "values": {"base_url": mods["ai"]["endpoint"]["url"]}},
        "hf_plan": {"ok": True, "message": "Q4_K_M: the best balance of quality and speed that fits.", "values": {"plan": {
            "ok": True, "repo": "ggml-org/Qwen3.8-27B-GGUF", "revision": "c1869413dece09109e55b7dcc2c77ef382b0d0bd",
            "license": "apache-2.0", "gated": False, "kind": "chat", "format": "gguf", "quant": "Q4_K_M",
            "files": [{"path": "Qwen3.8-27B-Q4_K_M.gguf", "size": 19403684480}], "size": 19403684480,
            "need_gb": catalogue.need_gb(19403684480), "fits": True, "budget_gb": mods["ai"]["plan"]["budget_gb"],
            "runtime": "lemonade", "runtime_title": "Lemonade Server", "name": "qwen3.8-27b",
            "why": "Q4_K_M: the best balance of quality and speed that fits.", "warnings": [],
            "options": [{"quant": "Q4_K_M", "size": 19403684480, "need_gb": 23.0, "fits": True},
                        {"quant": "Q8_0", "size": 28595763840, "need_gb": 32.9, "fits": True},
                        {"quant": "BF16", "size": 53808282240, "need_gb": 60.1, "fits": True}]}}},
        "add_from_hf": {"ok": True, "message": "Downloading Qwen3.8-27B-GGUF (Q4_K_M, 19.4 GB).", "values": {"job": None}},
    }
    return {"modules": mods, "state": states, "actions": actions}


def main() -> int:
    out = {"consumer-server": build("consumer-server"), "dod-server": build("dod-server")}
    text = json.dumps(out, indent=1, sort_keys=True)
    # paths of the dry-run root are not interesting in a fixture
    import re
    text = re.sub(r"/tmp/ai-fx-[a-z-]+[a-z0-9_]+", "", text)
    (HERE / "fixtures.json").write_text(text + "\n")
    print(f"wrote {HERE / 'fixtures.json'} ({len(text) // 1024} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

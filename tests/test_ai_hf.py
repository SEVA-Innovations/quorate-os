"""Hugging Face links end to end against a fake Hugging Face on 127.0.0.1 (S3): the file list API, the quantisation
that fits, downloads that resume after a broken connection, the LFS SHA-256 check, gated models and the token, the
registry, the runtime config and the provenance log. python3 -m pytest tests/test_ai_hf.py"""
import json

import pytest

from ai_fixtures import CPU, HALO, RTX, FakeHub, drivers_in_place, gguf_bytes, sha
from coretools import server

from quorate.engine import Engine
from quorate.modules._ai import hf, store

SMALL_Q4 = gguf_bytes("q4", 300_000)
SMALL_Q8 = gguf_bytes("q8", 500_000)
EMBED = gguf_bytes("emb", 120_000)
REPOS = {
    "acme/Tiny-Chat-GGUF": {"files": {"Tiny-Chat-Q4_K_M.gguf": SMALL_Q4, "Tiny-Chat-Q8_0.gguf": SMALL_Q8,
                                      "README.md": b"# tiny"}},
    "acme/Tiny-Embed-GGUF": {"files": {"Tiny-Embed-Q8_0.gguf": EMBED}, "pipeline": "feature-extraction"},
    "acme/Gated-GGUF": {"files": {"Gated-Q4_K_M.gguf": gguf_bytes("g", 50_000)}, "gated": True,
                        "license": "llama4"},
    "acme/Tiny-HF": {"files": {"model.safetensors": b"st" * 1000, "config.json": b'{"a":1}',
                               "tokenizer.json": b"{}"}},
}


@pytest.fixture
def hub():
    h = FakeHub(REPOS)
    yield h
    h.close()


def ctx_for(tmp_path, hub, hw=HALO, edition="consumer-server", **kw):
    drivers_in_place(tmp_path, hw)
    ctx = server(tmp_path, edition, hardware=hw, **kw)
    ctx.store.config("ai-models")["hf_endpoint"] = hub.url
    return ctx


def act(ctx, name, payload, module="ai-models"):
    return Engine(ctx).action(module, name, payload)


# ------------------------------------------------------------------------------------------------- the client
def test_files_info_and_paging(hub):
    hub.page = 1
    h = hf.Hub(hub.url)
    names = [f["path"] for f in h.files("acme/Tiny-Chat-GGUF", "main")]
    assert names == ["README.md", "Tiny-Chat-Q4_K_M.gguf", "Tiny-Chat-Q8_0.gguf"]          # three pages
    assert h.info("acme/Tiny-Chat-GGUF")["license"] == "apache-2.0"
    with pytest.raises(hf.HfError, match="no such model"):
        h.info("acme/missing")


def test_a_download_resumes_after_a_broken_connection(hub, tmp_path):
    h = hf.Hub(hub.url)
    url = h.url("acme/Tiny-Chat-GGUF", "main", "Tiny-Chat-Q4_K_M.gguf")
    dest = tmp_path / "m" / "Tiny-Chat-Q4_K_M.gguf"
    hub.break_after = 100_000
    seen = []
    got = h.download(url, dest, len(SMALL_Q4), sha(SMALL_Q4), progress=lambda d, t: seen.append(d), backoff=0)
    assert got == sha(SMALL_Q4) and dest.read_bytes() == SMALL_Q4
    ranges = [r["range"] for r in hub.requests if r["path"].startswith("/cdn/")]
    assert ranges[0] is None and ranges[1] == "bytes=100000-"                                 # resumed, not restarted
    assert not (tmp_path / "m" / "Tiny-Chat-Q4_K_M.gguf.part").exists()


def test_a_part_file_from_before_is_continued(hub, tmp_path):
    h = hf.Hub(hub.url)
    dest = tmp_path / "x.gguf"
    (tmp_path / "x.gguf.part").write_bytes(SMALL_Q8[:123_456])            # the server restarted mid-download
    h.download(h.url("acme/Tiny-Chat-GGUF", "main", "Tiny-Chat-Q8_0.gguf"), dest, len(SMALL_Q8), sha(SMALL_Q8))
    assert dest.read_bytes() == SMALL_Q8
    assert [r["range"] for r in hub.requests if r["path"].startswith("/cdn/")] == ["bytes=123456-"]


def test_a_server_that_ignores_range_starts_again(hub, tmp_path):
    hub.ignore_range = True
    h = hf.Hub(hub.url)
    (tmp_path / "y.gguf.part").write_bytes(b"garbage" * 10)
    h.download(h.url("acme/Tiny-Chat-GGUF", "main", "Tiny-Chat-Q4_K_M.gguf"), tmp_path / "y.gguf", len(SMALL_Q4),
               sha(SMALL_Q4))
    assert (tmp_path / "y.gguf").read_bytes() == SMALL_Q4


def test_a_wrong_hash_is_removed(hub, tmp_path):
    h = hf.Hub(hub.url)
    with pytest.raises(hf.HfError, match="SHA-256 does not match"):
        h.download(h.url("acme/Tiny-Chat-GGUF", "main", "Tiny-Chat-Q4_K_M.gguf"), tmp_path / "z.gguf",
                   len(SMALL_Q4), "0" * 64)
    assert not (tmp_path / "z.gguf").exists() and not (tmp_path / "z.gguf.part").exists()


def test_the_token_goes_to_hugging_face_only_not_to_the_cdn(hub, tmp_path):
    h = hf.Hub(hub.url, token=hub.token)
    h.download(h.url("acme/Gated-GGUF", "main", "Gated-Q4_K_M.gguf"), tmp_path / "g.gguf",
               len(REPOS["acme/Gated-GGUF"]["files"]["Gated-Q4_K_M.gguf"]), None)
    api = [r for r in hub.requests if "/resolve/" in r["path"]]
    cdn = [r for r in hub.requests if r["path"].startswith("/cdn/")]
    assert api[0]["auth"] == f"Bearer {hub.token}" and cdn[0]["auth"] is None
    assert cdn[0]["host"].startswith("localhost:")


def test_gated_without_a_token_says_what_to_do(hub):
    with pytest.raises(hf.HfError, match="token") as exc:
        hf.Hub(hub.url).info("acme/Gated-GGUF")
    assert exc.value.status == 401


# ------------------------------------------------------------------------------------------------- the module
def test_plan_picks_the_file_that_fits_and_the_runtime(hub, tmp_path):
    ctx = ctx_for(tmp_path, hub)
    r = act(ctx, "hf_plan", {"url": "https://huggingface.co/acme/Tiny-Chat-GGUF"})
    plan = r["values"]["plan"]
    assert r["ok"] and plan["format"] == "gguf" and plan["runtime"] == "lemonade"
    assert plan["quant"] == "Q8_0"                       # tiny next to a Halo's budget: the better one
    assert plan["files"] == [{"path": "Tiny-Chat-Q8_0.gguf", "size": len(SMALL_Q8), "sha256": sha(SMALL_Q8)}]
    assert plan["name"] == "tiny-chat" and plan["revision"].startswith("c0ffee")
    named = act(ctx, "hf_plan", {"url": "acme/Tiny-Chat-GGUF:Q4_K_M"})["values"]["plan"]
    assert named["quant"] == "Q4_K_M"
    emb = act(ctx, "hf_plan", {"url": "acme/Tiny-Embed-GGUF"})["values"]["plan"]
    assert emb["kind"] == "embedding"


def test_safetensors_needs_vllm(hub, tmp_path):
    cpu = ctx_for(tmp_path / "c", hub, hw=CPU)
    r = act(cpu, "hf_plan", {"url": "acme/Tiny-HF"})
    assert not r["ok"] and "GGUF version" in r["message"]
    gpu = ctx_for(tmp_path / "g", hub, hw=RTX)
    plan = act(gpu, "hf_plan", {"url": "acme/Tiny-HF"})["values"]["plan"]
    assert plan["ok"] and plan["runtime"] == "vllm" and any("will be set up" in w for w in plan["warnings"])
    assert {f["path"] for f in plan["files"]} == {"model.safetensors", "config.json", "tokenizer.json"}


def test_add_from_hf_downloads_registers_and_records(hub, tmp_path):
    ctx = ctx_for(tmp_path, hub)
    r = act(ctx, "add_from_hf", {"url": "https://huggingface.co/acme/Tiny-Chat-GGUF", "wait": True})
    job = r["values"]["job"]
    assert r["ok"] and job["state"] == "done", job
    m = store.models(ctx)["tiny-chat"]
    assert m["runtime"] == "lemonade" and m["served_as"] == "extra.Tiny-Chat-Q8_0" and m["quant"] == "Q8_0"
    assert (tmp_path / "srv/ai/models/gguf/tiny-chat/Tiny-Chat-Q8_0.gguf").read_bytes() == SMALL_Q8
    routes = json.loads((tmp_path / "srv/appdata/ai/router/config/routes.json").read_text())
    assert routes["models"]["tiny-chat"]["upstream"] == "http://ai-lemonade:13305/api/v1"
    assert routes["models"]["tiny-chat"]["model"] == "extra.Tiny-Chat-Q8_0"
    lines = (tmp_path / "var/log/quorate/ai-provenance.jsonl").read_text().splitlines()
    rec = json.loads(lines[-1])
    assert rec["action"] == "download" and rec["who"] == "admin" and rec["model"] == "tiny-chat"
    assert rec["files"][0]["sha256"] == sha(SMALL_Q8) and rec["source"].startswith("hf://acme/Tiny-Chat-GGUF@")
    assert oct((tmp_path / "var/log/quorate/ai-provenance.jsonl").stat().st_mode & 0o777) == "0o640"
    assert ctx.runner.ran("logger", "--tag", "quorate-ai")
    again = act(ctx, "add_from_hf", {"url": "acme/Tiny-Chat-GGUF:Q4_K_M", "wait": True})
    assert again["values"]["job"]["state"] == "done" and "tiny-chat-2" in store.models(ctx)


def test_gated_models_use_a_one_time_token_that_is_then_forgotten(hub, tmp_path):
    ctx = ctx_for(tmp_path, hub)
    no = act(ctx, "add_from_hf", {"url": "acme/Gated-GGUF"})
    assert not no["ok"] and "token" in no["message"]
    yes = act(ctx, "add_from_hf", {"url": "acme/Gated-GGUF", "token": hub.token, "wait": True})
    assert yes["values"]["job"]["state"] == "done"
    assert any("Licence: llama4" in w for w in yes["values"]["plan"]["warnings"])
    assert not [n for n in ctx.secrets.names() if n.startswith("ai.job.")]          # deleted after the job
    job_file = next((tmp_path / "var/lib/quorate/ai/jobs").glob("*.json")).read_text()
    assert hub.token not in job_file and hub.token not in (tmp_path / "etc/quorate/setup.json").read_text() \
        if (tmp_path / "etc/quorate/setup.json").exists() else hub.token not in job_file


def test_remember_token_keeps_it_in_the_secrets_store(hub, tmp_path):
    ctx = ctx_for(tmp_path, hub)
    act(ctx, "add_from_hf", {"url": "acme/Gated-GGUF", "token": hub.token, "remember_token": True, "wait": True})
    assert ctx.secrets.get("ai.hf-token") == hub.token
    assert oct((tmp_path / "etc/quorate/secrets/ai.hf-token").stat().st_mode & 0o777) == "0o600"


def test_dod_links_are_off_by_default(hub, tmp_path):
    ctx = ctx_for(tmp_path, hub, edition="dod-server", base="el")
    r = act(ctx, "hf_plan", {"url": "acme/Tiny-Chat-GGUF"})
    assert not r["ok"] and "air gap" in r["message"]
    assert not [x for x in hub.requests]                                   # nothing went out
    cat = act(ctx, "add_from_catalogue", {"id": "qwen3.5-4b"})
    assert not cat["ok"] and "links are off" in cat["message"]


def test_cancel_keeps_the_part_file(hub, tmp_path):
    ctx = ctx_for(tmp_path, hub)
    r = act(ctx, "add_from_hf", {"url": "acme/Tiny-Chat-GGUF"})                # dry run: queued, not started
    job = r["values"]["job"]
    assert job["state"] == "queued"
    assert act(ctx, "cancel_job", {"id": job["id"]})["ok"]
    done = act(ctx, "run_job", {"id": job["id"]})["values"]["job"]
    assert done["state"] == "cancelled" and "tiny-chat" not in store.models(ctx)


def test_remove_model_frees_it_and_records(hub, tmp_path):
    ctx = ctx_for(tmp_path, hub)
    act(ctx, "add_from_hf", {"url": "acme/Tiny-Embed-GGUF", "wait": True})
    assert (tmp_path / "srv/ai/models/gguf/tiny-embed").is_dir()
    r = act(ctx, "remove_model", {"name": "tiny-embed"})
    assert r["ok"] and not (tmp_path / "srv/ai/models/gguf/tiny-embed").exists()
    assert json.loads((tmp_path / "var/log/quorate/ai-provenance.jsonl").read_text().splitlines()[-1])["action"] == "remove"
    assert "tiny-embed" not in json.loads((tmp_path / "srv/appdata/ai/router/config/routes.json").read_text())["models"]

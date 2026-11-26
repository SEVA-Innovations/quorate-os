"""Shared pieces of the AI tests (tests/test_ai_*.py, owner S3): hardware profiles of the target machines, a fake
Hugging Face (API + CDN on another host name, Range requests, a connection that breaks, gated models) and an AI
pack builder. No real downloads: everything is served from 127.0.0.1."""
from __future__ import annotations

import hashlib
import json
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT / "src", ROOT / "tests"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

HALO = {"profile": "amd-halo", "machine": "Ryzen AI Max+ 395", "codename": "Strix Halo", "arch": "x86_64",
        "cpu_model": "AMD RYZEN AI MAX+ 395 w/ Radeon 8060S", "cpu_cores": 32, "memory_gb": 123.4,
        "unified_memory": True, "gpu_memory_gb": 123.0,
        "gpus": [{"pci": "0000:c5:00.0", "id": "1002:1586", "vendor": "amd", "name": "Radeon 8060S", "driver": "amdgpu",
                  "gfx": "gfx1151", "vram_gb": 0.5, "gtt_gb": 122.5, "integrated": True}],
        "gfx": "gfx1151", "npu": True, "npu_name": "XDNA 2", "npu_driver": True, "nvidia_driver": False,
        "kfd": True, "dri": True}
GORGON = dict(HALO, machine="Ryzen AI Max+ PRO 495", codename="Gorgon Halo", memory_gb=187.0, gpu_memory_gb=160.0)
HALO_64 = dict(HALO, memory_gb=60.0, gpu_memory_gb=60.0)
HALO_NO_DRIVER = dict(HALO, dri=False, kfd=False, gpus=[dict(HALO["gpus"][0], driver="")])
GB10 = {"profile": "nvidia-gb10", "machine": "NVIDIA DGX Spark", "codename": "GB10", "arch": "aarch64",
        "cpu_model": "Arm (20 cores)", "cpu_cores": 20, "memory_gb": 119.7, "unified_memory": True,
        "gpu_memory_gb": 119.7, "gpus": [{"pci": "000f:01:00.0", "id": "10de:2e12", "vendor": "nvidia",
                                          "name": "NVIDIA GB10", "driver": "nvidia", "gfx": None}],
        "gfx": None, "npu": False, "nvidia_driver": True, "kfd": False, "dri": True}
RTX = {"profile": "nvidia", "machine": "Workstation", "arch": "x86_64", "cpu_model": "AMD Ryzen 9 9950X",
       "memory_gb": 64.0, "unified_memory": False, "gpu_memory_gb": 24.0,
       "gpus": [{"vendor": "nvidia", "name": "NVIDIA GeForce RTX 4090", "id": "10de:2684", "gfx": None}],
       "gfx": None, "npu": False, "nvidia_driver": True, "kfd": False, "dri": True}
RTX_SMALL = dict(RTX, gpu_memory_gb=8.0, gpus=[dict(RTX["gpus"][0], name="NVIDIA GeForce RTX 4060")])
RTX_NO_DRIVER = dict(RTX, nvidia_driver=False)
CPU = {"profile": "cpu", "machine": "Mini PC", "arch": "x86_64", "cpu_model": "Intel N100", "memory_gb": 16.0,
       "unified_memory": False, "gpu_memory_gb": None, "gpus": [], "gfx": None, "npu": False, "nvidia_driver": False,
       "kfd": False, "dri": False}
CPU_BIG = dict(CPU, memory_gb=64.0, cpu_model="AMD EPYC 4464P")


def drivers_in_place(root: Path, hw: dict) -> None:
    """The files a machine whose AI drivers are in place has, where S7's scan (ai_drivers.scan) looks for them: an
    NVIDIA machine with its driver loaded also has Docker's NVIDIA runtime (DGX OS and S6's GB10 installer set it up;
    the ai-drivers module does it elsewhere). AMD needs nothing more than the profile's amdgpu driver and /dev/dri.
    The ai module chooses among what the drivers make possible (docs/decisions/integration.md)."""
    if hw.get("profile") in ("nvidia", "nvidia-gb10") and hw.get("nvidia_driver"):
        daemon = root / "etc/docker/daemon.json"
        daemon.parent.mkdir(parents=True, exist_ok=True)
        daemon.write_text('{"runtimes": {"nvidia": {"path": "nvidia-container-runtime", "runtimeArgs": []}}}\n')


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ------------------------------------------------------------------------------------------------ fake Hugging Face
class FakeHub:
    """A Hugging Face stand-in: repos {repo: {"files": {path: bytes}, "gated": bool, "pipeline": str}}.

    API at http://127.0.0.1:<port>, files redirect to a "CDN" at http://localhost:<port>/cdn/<sha> (another host
    name, so the token must not follow). break_after: the CDN cuts the first response after that many bytes."""

    def __init__(self, repos: dict, token: str = "hf_testtoken123", page: int = 0) -> None:
        self.repos = repos
        self.token = token
        self.page = page                         # >0: the tree API pages its answer
        self.break_after: int | None = None
        self.ignore_range = False
        self.requests: list[dict] = []
        self.blobs = {sha(data): data for r in repos.values() for data in r["files"].values()}
        hub = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def send(self, code, body=b"", ctype="application/json", headers=None):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):  # noqa: N802
                u = urllib.parse.urlsplit(self.path)
                hub.requests.append({"path": u.path, "host": self.headers.get("Host"),
                                     "auth": self.headers.get("Authorization"), "range": self.headers.get("Range")})
                parts = [urllib.parse.unquote(p) for p in u.path.strip("/").split("/")]
                if parts[:2] == ["api", "models"] and len(parts) >= 4:
                    repo = f"{parts[2]}/{parts[3]}"
                    r = hub.repos.get(repo)
                    if r is None:
                        return self.send(404, b'{"error":"not found"}')
                    if r.get("gated") and self.headers.get("Authorization") != f"Bearer {hub.token}":
                        return self.send(401, b'{"error":"gated"}')
                    if len(parts) == 4 or parts[4] == "revision":
                        return self.send(200, json.dumps({"id": repo, "sha": "c0ffee" * 6 + "abcd",
                                                          "gated": "manual" if r.get("gated") else False,
                                                          "pipeline_tag": r.get("pipeline", "text-generation"),
                                                          "cardData": {"license": r.get("license", "apache-2.0")},
                                                          "tags": []}).encode())
                    if parts[4] == "tree":
                        items = [{"type": "file", "path": p, "size": len(d),
                                  **({"lfs": {"oid": sha(d), "size": len(d)}} if not p.endswith(".json") else {})}
                                 for p, d in sorted(r["files"].items())]
                        q = urllib.parse.parse_qs(u.query)
                        start = int(q.get("cursor", ["0"])[0])
                        headers = {}
                        if hub.page:
                            chunk = items[start:start + hub.page]
                            if start + hub.page < len(items):
                                nxt = f"http://127.0.0.1:{hub.port}{u.path}?recursive=true&cursor={start + hub.page}"
                                headers["Link"] = f'<{nxt}>; rel="next"'
                            items = chunk
                        return self.send(200, json.dumps(items).encode(), headers=headers)
                if len(parts) >= 5 and parts[2] == "resolve":
                    repo = f"{parts[0]}/{parts[1]}"
                    r = hub.repos.get(repo)
                    path = "/".join(parts[4:])
                    if r is None or path not in r["files"]:
                        return self.send(404, b"no")
                    if r.get("gated") and self.headers.get("Authorization") != f"Bearer {hub.token}":
                        return self.send(401, b"gated")
                    data = r["files"][path]
                    return self.send(302, b"", headers={"Location": f"http://localhost:{hub.port}/cdn/{sha(data)}",
                                                        "X-Linked-Etag": f'"{sha(data)}"',
                                                        "X-Linked-Size": str(len(data))})
                if len(parts) == 2 and parts[0] == "cdn":
                    data = hub.blobs.get(parts[1])
                    if data is None:
                        return self.send(404, b"gone")
                    start = 0
                    rng = self.headers.get("Range")
                    if rng and not hub.ignore_range and rng.startswith("bytes="):
                        start = int(rng[6:].split("-")[0])
                    body = data[start:]
                    code = 206 if start else 200
                    self.send_response(code)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Length", str(len(body)))
                    if code == 206:
                        self.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
                    self.end_headers()
                    if hub.break_after is not None:
                        cut, hub.break_after = hub.break_after, None
                        self.wfile.write(body[:cut])
                        self.wfile.flush()
                        self.close_connection = True
                        return None
                    self.wfile.write(body)
                    return None
                return self.send(404, b"?")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def gguf_bytes(tag: str, size: int = 4096) -> bytes:
    """Bytes that look like a (tiny) GGUF file."""
    head = b"GGUF" + tag.encode()
    return (head * (size // len(head) + 1))[:size]


# ------------------------------------------------------------------------------------------------ AI packs
def make_pack(folder: Path, *, models: list[tuple[str, bytes]] | None = None, agents: list[dict] | None = None,
              pack_id: str = "field-kit", tamper: dict | None = None) -> Path:
    """A pack folder with quorate-ai-pack.json; models [(name, bytes)] as GGUF files under models/."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "models").mkdir(exist_ok=True)
    entries = []
    for name, data in models or [("tiny-chat", gguf_bytes("chat")), ("tiny-embed", gguf_bytes("embed", 2048))]:
        rel = f"models/{name}-Q4_K_M.gguf"
        (folder / rel).write_bytes(data)
        entries.append({"name": name, "title": name.replace("-", " ").title(),
                        "kind": "embedding" if "embed" in name else "chat", "format": "gguf", "source": rel,
                        "sha256": sha(data), "size": len(data), "license": "apache-2.0",
                        "runtime": {"prefer": ["lemonade", "llamacpp-cuda", "llamacpp"], "ctx": 8192}})
    entries[0]["default"] = True
    doc = {"format": "quorate-ai-pack/1", "id": pack_id, "title": "Field kit", "version": "2026.11.1",
           "created": "2026-11-26T09:00:00Z", "publisher": "Test publisher", "models": entries,
           "agents": agents if agents is not None else [
               {"id": "field-analyst", "name": "Field analyst", "model": entries[0]["name"],
                "instructions": "Summarise field reports.", "tools": ["files"]}]}
    for key, value in (tamper or {}).items():
        doc[key] = value
    (folder / "quorate-ai-pack.json").write_text(json.dumps(doc, indent=2))
    return folder / "quorate-ai-pack.json"

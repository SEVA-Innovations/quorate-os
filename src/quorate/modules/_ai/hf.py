"""Hugging Face, with the standard library only: links, the model and file-list API, and downloads that resume.

  parse_link("https://huggingface.co/ggml-org/gpt-oss-20b-GGUF")      {"repo", "revision", "path", "quant"}
  hub = Hub(endpoint="https://huggingface.co", token=None)
  hub.info(repo, revision)            the model's card data: gated, licence, pipeline, commit sha
  hub.files(repo, revision)           [{"path", "size", "sha256" (LFS files) | None}]
  hub.download(url, dest, size, sha256, progress=cb, cancelled=cb)

Downloads go to <dest>.part with HTTP Range requests, so a broken connection (or a restart of the server) carries
on where it stopped; the SHA-256 of the whole file is checked against the LFS hash before the file gets its name.
Hugging Face answers a file URL with a redirect to its CDN on another host: the token is sent to huggingface.co
(or the configured endpoint) only, never to the host a redirect points to. Tests point `endpoint` at a local server.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

HF = "https://huggingface.co"
REPO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}/[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$")
REVISION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")
USER_AGENT = "quorate-ai/2.0 (+offline-first home server)"


class HfError(Exception):
    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class Cancelled(Exception):
    pass


def parse_link(text: str) -> dict:
    """A Hugging Face model link in any usual form -> {"repo", "revision", "path", "quant"}.

    https://huggingface.co/org/repo[/tree/<rev>[/dir] | /blob/<rev>/<file> | /resolve/<rev>/<file>], hf.co/...,
    hf://org/repo[/file], org/repo, org/repo:Q4_K_M (Ollama/llama.cpp style quantisation), org/repo@<rev>."""
    raw = (text or "").strip()
    if not raw:
        raise HfError("Paste a Hugging Face link, for example https://huggingface.co/ggml-org/gpt-oss-20b-GGUF")
    quant = None
    rest = raw
    if rest.startswith("hf://"):
        rest = rest[5:]
    else:
        m = re.match(r"^(?:https?://)?(?:www\.)?(?:huggingface\.co|hf\.co)/(.*)$", rest)
        if m:
            rest = m.group(1)
        elif re.match(r"^[a-z]+://", rest):
            raise HfError("That is not a Hugging Face link (it must start with https://huggingface.co/).")
    rest = rest.split("?", 1)[0].split("#", 1)[0].strip("/")
    if rest.startswith(("datasets/", "spaces/")):
        raise HfError("That link is a dataset or a Space, not a model.")
    parts = rest.split("/")
    if len(parts) < 2:
        raise HfError("A model link has an owner and a name, like ggml-org/gpt-oss-20b-GGUF.")
    owner, name = parts[0], parts[1]
    revision, path = "main", None
    if ":" in name:
        name, quant = name.split(":", 1)
    if "@" in name:
        name, revision = name.split("@", 1)
    if len(parts) > 2:
        if parts[2] in ("tree", "blob", "resolve") and len(parts) >= 4:
            revision = urllib.parse.unquote(parts[3])
            sub = "/".join(parts[4:])
            path = urllib.parse.unquote(sub) if sub and parts[2] != "tree" else None
            if parts[2] == "tree" and sub:
                path = None
        else:
            path = urllib.parse.unquote("/".join(parts[2:]))
    repo = f"{owner}/{name}"
    if not REPO.match(repo):
        raise HfError(f"{repo!r} is not a Hugging Face model name.")
    if not REVISION.match(revision):
        raise HfError(f"{revision!r} is not a branch or commit.")
    if path and (".." in path.split("/") or path.startswith("/")):
        raise HfError("That file path is not allowed.")
    if quant and not re.match(r"^[A-Za-z0-9_]{2,16}$", quant):
        raise HfError(f"{quant!r} is not a quantisation name.")
    return {"repo": repo, "revision": revision, "path": path, "quant": quant}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        return None


class Hub:
    def __init__(self, endpoint: str | None = None, token: str | None = None, timeout: float = 30.0) -> None:
        self.endpoint = (endpoint or os.environ.get("HF_ENDPOINT") or HF).rstrip("/")
        self.token = token or None
        self.timeout = timeout
        self._opener = urllib.request.build_opener(_NoRedirect)
        self._home = urllib.parse.urlsplit(self.endpoint).netloc

    # ------------------------------------------------------------------------------------------------ http
    def _open(self, url: str, headers: dict | None = None, method: str = "GET") -> Any:
        """Open a URL, following up to 8 redirects by hand (the token only goes to the endpoint's own host)."""
        for _ in range(8):
            host = urllib.parse.urlsplit(url).netloc
            h = {"User-Agent": USER_AGENT, **(headers or {})}
            if self.token and host == self._home:
                h["Authorization"] = f"Bearer {self.token}"
            req = urllib.request.Request(url, headers=h, method=method)
            try:
                return self._opener.open(req, timeout=self.timeout)
            except urllib.error.HTTPError as exc:
                if exc.code in (301, 302, 303, 307, 308) and exc.headers.get("Location"):
                    url = urllib.parse.urljoin(url, exc.headers["Location"])
                    exc.close()
                    continue
                raise self._error(exc) from None
            except (urllib.error.URLError, socket.timeout, ConnectionError, http.client.HTTPException) as exc:
                reason = getattr(exc, "reason", exc)
                raise HfError(f"Hugging Face could not be reached ({reason}). Is this server online?") from None
        raise HfError("Too many redirects from Hugging Face.")

    def _error(self, exc: urllib.error.HTTPError) -> HfError:
        code = exc.code
        try:
            body = exc.read(2000).decode("utf-8", "replace")
        except OSError:
            body = ""
        exc.close()
        if code == 401:
            return HfError("This model is private or gated: add a Hugging Face access token (read access) and accept "
                           "the model's licence on its page first.", code)
        if code == 403:
            return HfError("Hugging Face refused the download: accept the model's licence on its page with the account "
                           "the token belongs to, then try again.", code)
        if code == 404:
            return HfError("Hugging Face has no such model, revision or file.", code)
        if code == 416:
            return HfError("The download could not resume (the file changed on Hugging Face).", code)
        if code == 429:
            return HfError("Hugging Face is limiting downloads right now: try again in a few minutes.", code)
        detail = re.sub(r"\s+", " ", body)[:160]
        return HfError(f"Hugging Face answered {code}{': ' + detail if detail else ''}", code)

    def _json(self, path: str) -> tuple[Any, Any]:
        resp = self._open(self.endpoint + path, {"Accept": "application/json"})
        with resp:
            data = resp.read()
            headers = resp.headers
        try:
            return json.loads(data.decode("utf-8")), headers
        except ValueError:
            raise HfError("Hugging Face sent something that is not JSON.") from None

    # ------------------------------------------------------------------------------------------------ api
    def info(self, repo: str, revision: str = "main") -> dict:
        rev = "" if revision in ("", "main") else f"/revision/{urllib.parse.quote(revision, safe='')}"
        data, _ = self._json(f"/api/models/{repo}{rev}")
        if not isinstance(data, dict):
            raise HfError("Hugging Face sent an unexpected answer about the model.")
        card = data.get("cardData") or {}
        return {"repo": data.get("id") or repo, "sha": data.get("sha"), "gated": data.get("gated") or False,
                "private": bool(data.get("private")), "license": card.get("license") or _license_tag(data),
                "pipeline": data.get("pipeline_tag"), "tags": list(data.get("tags") or [])[:40],
                "library": data.get("library_name")}

    def files(self, repo: str, revision: str = "main") -> list[dict]:
        """Every file of the repository at that revision (the API pages long lists with a Link header)."""
        out: list[dict] = []
        path = f"/api/models/{repo}/tree/{urllib.parse.quote(revision, safe='')}?recursive=true&expand=false"
        for _ in range(50):
            data, headers = self._json(path)
            if not isinstance(data, list):
                raise HfError("Hugging Face sent an unexpected file list.")
            for f in data:
                if f.get("type") != "file":
                    continue
                lfs = f.get("lfs") or {}
                out.append({"path": f.get("path", ""), "size": int(lfs.get("size") or f.get("size") or 0),
                            "sha256": lfs.get("oid") if lfs else None})
            nxt = _next_link(headers.get("Link") if headers else None)
            if not nxt:
                break
            split = urllib.parse.urlsplit(nxt)
            path = split.path + (f"?{split.query}" if split.query else "")
        return out

    def url(self, repo: str, revision: str, path: str) -> str:
        return f"{self.endpoint}/{repo}/resolve/{urllib.parse.quote(revision, safe='')}/{urllib.parse.quote(path)}"

    # ------------------------------------------------------------------------------------------------ download
    def download(self, url: str, dest: Path, size: int, sha256: str | None, *,
                 progress: Callable[[int, int], None] | None = None, cancelled: Callable[[], bool] | None = None,
                 chunk: int = 1 << 20, retries: int = 5, backoff: float = 2.0) -> str:
        """Download (resuming <dest>.part) and check; the file's SHA-256. Raises HfError, Cancelled."""
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_name(dest.name + ".part")
        if dest.is_symlink() or part.is_symlink():          # never write through a link (R1-001)
            raise HfError(f"{dest.name}: a symbolic link is in the way; nothing was downloaded.")
        digest = hashlib.sha256()
        have = part.stat().st_size if part.exists() else 0
        if size and have > size:
            part.unlink()
            have = 0
        if have:
            with part.open("rb") as fh:
                for block in iter(lambda: fh.read(chunk), b""):
                    digest.update(block)
        failures = 0
        while not size or have < size:
            if cancelled and cancelled():
                raise Cancelled()
            headers = {"Range": f"bytes={have}-"} if have else {}
            try:
                resp = self._open(url, headers)
                with resp:
                    status = getattr(resp, "status", 200)
                    if have and status == 200:            # the server ignored the Range: start again
                        have, digest = 0, hashlib.sha256()
                        part.write_bytes(b"")
                    elif status == 206:
                        start = _range_start(resp.headers.get("Content-Range"))
                        if start is not None and start != have:
                            raise HfError("The download could not resume where it stopped.")
                    if not size:
                        size = int(resp.headers.get("Content-Length") or 0) + have
                    with part.open("ab") as out:
                        while True:
                            if cancelled and cancelled():
                                raise Cancelled()
                            block = resp.read(chunk)
                            if not block:
                                break
                            out.write(block)
                            digest.update(block)
                            have += len(block)
                            if progress:
                                progress(have, size)
                if size and have < size:
                    raise ConnectionError("the connection closed early")
                if not size:
                    break
            except Cancelled:
                raise
            except HfError as exc:
                if exc.status in (401, 403, 404, 416):
                    raise
                failures += 1
                if failures > retries:
                    raise
                time.sleep(min(backoff * failures, 30))
            except (OSError, http.client.HTTPException) as exc:
                failures += 1
                if failures > retries:
                    raise HfError(f"The download kept breaking off ({exc}); it carries on from {have} bytes when "
                                  "started again.") from None
                time.sleep(min(backoff * failures, 30))
        if size and have != size:
            raise HfError(f"The file is {have} bytes, not the {size} Hugging Face announced.")
        got = digest.hexdigest()
        if sha256 and got != sha256.lower():
            part.unlink()
            raise HfError(f"The downloaded file's SHA-256 does not match Hugging Face's ({got[:12]}... instead of "
                          f"{sha256[:12]}...): it was removed.")
        os.replace(part, dest)
        return got


def _license_tag(data: dict) -> str | None:
    for tag in data.get("tags") or []:
        if isinstance(tag, str) and tag.startswith("license:"):
            return tag.split(":", 1)[1]
    return None


def _next_link(header: str | None) -> str | None:
    if not header:
        return None
    for part in header.split(","):
        m = re.match(r'\s*<([^>]+)>\s*;\s*rel="?next"?', part)
        if m:
            return m.group(1)
    return None


def _range_start(header: str | None) -> int | None:
    m = re.match(r"bytes (\d+)-", header or "")
    return int(m.group(1)) if m else None

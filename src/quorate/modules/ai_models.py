"""AI models (blueprint 1.3; owner S3): bring models and agents to this machine - from a USB drive with a Quorate
AI pack, from a Hugging Face link, or from Quorate's catalogue - checked byte for byte, and recorded.

  USB      a udev rule notices a USB drive with a filesystem and runs `quorate-setup action ai-models scan_usb`
           a few seconds later (after a desktop has mounted it); the Control Center scans again when the AI page
           opens. A drive that is not mounted can be opened read-only (nosuid, nodev, noexec) from the page.
  import_pack {path}             checks the manifest, the signature (when there is one; policy in the form), every
                                 file's SHA-256 while copying to /srv/ai/models, registers the models with the right
                                 runtime and creates the agents - as a background job the page follows
  hf_plan {url, quant?}          what a Hugging Face link would bring here: the file that fits, its runtime
  add_from_hf {url, quant?, token?, remember_token?}     downloads it (resumable, LFS SHA-256 checked), as a job
  catalogue / add_from_catalogue {id}                    Quorate's curated models with pinned revisions and hashes
  list_models / remove_model {name} / jobs / job {id} / cancel_job {id} / provenance {limit}
  add_trusted_key {name, pem} / remove_trusted_key {name}   publisher keys for signed packs

DOD editions: Hugging Face links are off by default (air gap). Every import and download is one line in
/var/log/quorate/ai-provenance.jsonl and in the journal (who, when, source, hashes, signature).
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from quorate.module import Module, SetupError
from quorate.modules._ai import catalogue, hf, pack, quant, runtimes, store, work
from quorate.modules._ai.work import friendly
from quorate.schema import field, info, option, warning

UDEV_RULE = "/etc/udev/rules.d/90-quorate-ai-usb.rules"
SCAN_UNIT = "/etc/systemd/system/quorate-ai-usb-scan.service"
USB_MOUNTS = "/run/quorate/ai-usb"
MOUNT_ROOTS = ("/run/media", "/media", "/mnt", USB_MOUNTS)
RULE = ("# Made by Quorate Setup (AI models): when a USB drive with a filesystem appears, look for a Quorate AI pack\n"
        "# on it a few seconds later (the Control Center offers to import it). Removed when the setting is off.\n"
        'ACTION=="add", SUBSYSTEM=="block", ENV{ID_BUS}=="usb", ENV{ID_FS_USAGE}=="filesystem", TAG+="systemd", '
        'ENV{SYSTEMD_WANTS}+="quorate-ai-usb-scan.service"\n')
UNIT = ("# Made by Quorate Setup (AI models)\n[Unit]\nDescription=Quorate: look for an AI pack on USB drives\n"
        "After=local-fs.target\n\n[Service]\nType=oneshot\nExecStartPre=/usr/bin/sleep 4\n"
        "ExecStart=/usr/libexec/quorate/quorate-setup action ai-models scan_usb\nStandardInput=null\n"
        "StandardOutput=null\nNice=10\n")
PEM = re.compile(r"^-----BEGIN PUBLIC KEY-----\n[A-Za-z0-9+/=\n]+-----END PUBLIC KEY-----\n?$")


class AiModels(Module):
    id = "ai-models"
    title = "AI models"
    summary = "Models and agents from a USB drive, a Hugging Face link or the catalogue - checked and recorded."
    group = "AI"
    order = 61
    requires = ("ai",)

    # ---------------------------------------------------------------------------------------------- schema
    def schema(self, ctx):
        fields = []
        if ctx.is_dod:
            fields.append(warning("DOD: models come on USB AI packs. Hugging Face links reach the internet; leave "
                                  "them off on an air-gapped server. Every import is recorded "
                                  f"({store.PROVENANCE}).", level="info"))
        fields += [
            field("allow_links", "toggle", "Allow Hugging Face links", default=not ctx.is_dod,
                  help="Paste a model link on the AI page and Quorate downloads the right file for this machine."),
            field("hf_token", "password", "Hugging Face token", when={"key": "allow_links", "truthy": True},
                  help="Only for gated or private models (read access). Kept in this server's secrets store.",
                  has_value=ctx.secrets.exists("ai.hf-token")),
            field("hf_endpoint", "text", "Hugging Face address", default="", placeholder=hf.HF,
                  pattern=r"https://[A-Za-z0-9.-]+(:\d+)?(/[A-Za-z0-9._/-]*)?", when={"key": "allow_links", "truthy": True},
                  error="Hugging Face address: an https:// address", help="Empty: huggingface.co. An internal mirror "
                  "works too."),
            field("usb", "toggle", "Notice AI packs on USB drives", default=True,
                  help="Looks for quorate-ai-pack.json when a USB drive appears; nothing is imported without you."),
            field("signatures", "select", "Signed packs", default="required" if ctx.is_dod else "checked", options=[
                option("checked", "Check signatures when a pack has one",
                       help="An unsigned pack is imported only after you confirm it on the AI page (its checksums "
                            "are always checked); a signature that does not match a trusted key is refused."),
                option("required", "Only signed packs from a trusted publisher",
                       help="Add the publisher's public key first (AI page > Add a model > USB).")]),
        ]
        if ctx.is_dod:
            fields.append(warning("DOD: keep \"Only signed packs\" unless your organisation decides otherwise; an "
                                  "unsigned pack is anyone's files.", key="signatures_dod", level="info",
                                  when={"key": "signatures", "equals": "checked"}))
        keys = pack.trusted_keys(ctx.path(store.TRUSTED_KEYS))
        if keys:
            fields.append(info("Trusted publishers: " + ", ".join(k.stem for k in keys)))
        return {"fields": fields, "icon": "package"}

    def status(self, ctx):
        keys = [{"name": k.stem, "id": pack.key_id(k)} for k in pack.trusted_keys(ctx.path(store.TRUSTED_KEYS))]
        return {"links_allowed": work.links_allowed(ctx), "signatures": work.pack_policy(ctx),
                "token": ctx.secrets.exists("ai.hf-token"), "trusted_keys": keys,
                "usb": ctx.read_json(store.USB_OFFERS, {}) or {}, "provenance": store.provenance_tail(ctx, 8),
                "hf_endpoint": work.hf_endpoint(ctx)}

    def apply(self, ctx, choices):
        token = choices.get("hf_token")
        if token:
            if not re.match(r"^[A-Za-z0-9_-]{8,200}$", token):
                raise SetupError("Hugging Face token: that does not look like a token (hf_...).")
            ctx.secrets.set("ai.hf-token", token)
            ctx.detail("Hugging Face token saved in the secrets store")
        if not choices.get("allow_links", not ctx.is_dod) and ctx.secrets.exists("ai.hf-token") and ctx.is_dod:
            ctx.secrets.delete("ai.hf-token")
        if choices.get("usb", True):
            changed = ctx.write_file(UDEV_RULE, RULE, 0o644, backup=False)
            changed |= ctx.write_file(SCAN_UNIT, UNIT, 0o644, backup=False)
            if changed:
                ctx.systemctl("daemon-reload")
                ctx.run(["udevadm", "control", "--reload-rules"], check=False, timeout=30)
            ctx.detail("USB drives with an AI pack are noticed")
        else:
            if ctx.remove(UDEV_RULE) | ctx.remove(SCAN_UNIT):
                ctx.systemctl("daemon-reload")
                ctx.run(["udevadm", "control", "--reload-rules"], check=False, timeout=30)
        ctx.mkdir(store.TRUSTED_KEYS, 0o755)
        ctx.say("AI models: Hugging Face links " + ("on" if choices.get("allow_links", not ctx.is_dod) else "off") +
                f"; packs: {'signed only' if work.pack_policy(ctx) == 'required' else 'signatures checked'}")

    # ---------------------------------------------------------------------------------------------- actions
    def actions(self):
        return friendly({"scan_usb": self.scan_usb, "inspect_pack": self.inspect_pack, "import_pack": self.import_pack,
                "mount_usb": self.mount_usb, "unmount_usb": self.unmount_usb, "hf_plan": self.hf_plan,
                "add_from_hf": self.add_from_hf, "catalogue": self.catalogue, "add_from_catalogue": self.add_from_catalogue,
                "list_models": self.list_models, "remove_model": self.remove_model, "jobs": self.jobs, "job": self.job,
                "cancel_job": self.cancel_job, "run_job": self.run_job, "provenance": self.provenance,
                "add_trusted_key": self.add_trusted_key, "remove_trusted_key": self.remove_trusted_key})

    # USB -----------------------------------------------------------------------------------------------------
    def mount_points(self, ctx) -> list[str]:
        text = ctx.read_file("/proc/mounts") or ""
        out = []
        for line in text.splitlines():
            parts = line.split()
            if len(parts) < 2:
                continue
            mp = parts[1].replace("\\040", " ")
            if any(mp == r or mp.startswith(r + "/") for r in MOUNT_ROOTS) and mp not in out:
                out.append(mp)
        return out

    def drives(self, ctx) -> list[dict]:
        """USB partitions with a filesystem that are not mounted (the page can open them read-only)."""
        import json
        proc = ctx.run(["lsblk", "-J", "-o", "NAME,PATH,TRAN,RM,HOTPLUG,FSTYPE,LABEL,SIZE,MOUNTPOINTS"], check=False,
                       timeout=20)
        try:
            tree = json.loads(proc.stdout or "{}").get("blockdevices") or []
        except ValueError:
            return []
        out = []

        def walk(dev, usb):
            usb = usb or dev.get("tran") == "usb" or str(dev.get("hotplug")) in ("1", "True", "true")
            mounts = [m for m in dev.get("mountpoints") or [] if m]
            if usb and dev.get("fstype") and dev["fstype"] not in ("swap", "crypto_LUKS", "LVM2_member") and not mounts:
                out.append({"device": dev.get("path"), "label": dev.get("label") or dev.get("name"),
                            "size": dev.get("size"), "fstype": dev.get("fstype")})
            for child in dev.get("children") or []:
                walk(child, usb)

        for dev in tree:
            walk(dev, False)
        return out

    def scan_usb(self, ctx, payload):
        roots = [ctx.path(m) for m in self.mount_points(ctx)] + [ctx.path(store.PACK_ON_IMAGE)]
        found = []
        for manifest in pack.find_packs(roots):
            shown = "/" + str(manifest.relative_to(ctx.root)) if str(ctx.root) != "/" else str(manifest)
            try:
                doc = pack.load(manifest)
                summary = pack.summary(doc, manifest.parent)
                sig = pack.verify_signature(ctx, manifest, ctx.path(store.TRUSTED_KEYS))
                found.append({"path": shown, **summary, "signature": sig["state"], "signature_detail": sig["detail"],
                              "on_image": shown.startswith(store.PACK_ON_IMAGE)})
            except pack.PackError as exc:
                found.append({"path": shown, "error": str(exc), "problems": exc.problems[:8]})
        offers = {"scanned_at": store.stamp(), "packs": found, "drives": self.drives(ctx)}
        ctx.mkdir("/run/quorate", 0o755)
        ctx.write_json(store.USB_OFFERS, {**offers, "packs": [{k: p.get(k) for k in (
            "path", "id", "title", "size", "signed", "signature", "error", "on_image")} for p in found]}, mode=0o644)
        n = len([p for p in found if not p.get("error")])
        return {"ok": True, "message": f"{n} AI pack{'s' if n != 1 else ''} found." if n else "No AI pack found.",
                "values": offers}

    def inspect_pack(self, ctx, payload):
        path = self._pack_path(ctx, payload)
        doc = pack.load(ctx.path(path))
        sig = pack.verify_signature(ctx, ctx.path(path), ctx.path(store.TRUSTED_KEYS))
        summary = pack.summary(doc, ctx.path(path).parent)
        plan = work.current_plan(ctx, assume_safetensors=True)
        for m in summary["models"]:
            src = next(x for x in doc["models"] if x["name"] == m["name"])
            m["runtime"] = runtimes.runtime_for(m["format"], plan, (src.get("runtime") or {}).get("prefer"))
            m["need_gb"] = catalogue.need_gb(m["size"], m["kind"])
            m["fits"] = m["need_gb"] <= plan["budget_gb"]
            m["here"] = m["name"] in store.models(ctx)
        return {"ok": True, "values": {"pack": {**summary, "path": path, "signature": sig}}}

    def _pack_path(self, ctx, payload) -> str:
        path = str(payload.get("path") or "")
        if not path.startswith("/") or ".." in path.split("/"):
            raise SetupError("Give the full path of the pack's quorate-ai-pack.json (or its folder).")
        if not path.endswith(pack.MANIFEST):
            path = path.rstrip("/") + "/" + pack.MANIFEST
        allowed = MOUNT_ROOTS + (store.PACK_ON_IMAGE, "/srv", "/home", "/var/tmp")
        if not any(path.startswith(r + "/") for r in allowed):
            raise SetupError("AI packs are read from USB drives, /srv or /home.")
        if not ctx.path(path).is_file():
            raise SetupError(f"There is no {pack.MANIFEST} at {path}.")
        return path

    def import_pack(self, ctx, payload):
        """{path, confirm_unsigned?}: an unsigned pack (or one from an unknown publisher) is imported only with
        confirm_unsigned true, and never when the policy is "required" (the DOD default)."""
        path = self._pack_path(ctx, payload)
        doc = pack.load(ctx.path(path))
        sig = pack.verify_signature(ctx, ctx.path(path), ctx.path(store.TRUSTED_KEYS))
        confirmed = payload.get("confirm_unsigned") is True
        try:
            work.pack_gate(ctx, ctx.path(path), sig, confirmed)
        except pack.PackError as exc:
            return {"ok": False, "message": str(exc),
                    "values": {"signature": sig, "policy": work.pack_policy(ctx),
                               "needs_confirm": sig["state"] in ("unsigned", "untrusted")
                               and work.pack_policy(ctx) != "required"}}
        job = work.enqueue(ctx, "pack", f"Import {doc.get('title') or doc['id']}",
                           {"path": str(ctx.path(path)), "confirmed_unsigned": confirmed},
                           wait=bool(payload.get("wait")))
        return {"ok": job["state"] != "failed", "message": job.get("error") or f"Importing {doc.get('title') or doc['id']}.",
                "values": {"job": job}}

    def mount_usb(self, ctx, payload):
        device = str(payload.get("device") or "")
        drive = next((d for d in self.drives(ctx) if d["device"] == device), None)
        if drive is None:
            raise SetupError("That drive is not an unmounted USB drive any more.")
        label = re.sub(r"[^A-Za-z0-9._-]+", "-", drive.get("label") or Path(device).name).strip("-") or "usb"
        target = f"{USB_MOUNTS}/{label}"
        ctx.mkdir(target, 0o755)
        proc = ctx.run(["mount", "-o", "ro,nosuid,nodev,noexec", device, str(ctx.path(target))], check=False,
                       timeout=60)
        if proc.returncode != 0:
            raise SetupError(f"The drive could not be opened: {(proc.stderr or proc.stdout).strip()[-200:]}")
        result = self.scan_usb(ctx, {})
        result["message"] = f"Opened {drive.get('label')} read-only. " + result["message"]
        return result

    def unmount_usb(self, ctx, payload):
        path = str(payload.get("path") or "")
        if not path.startswith(USB_MOUNTS + "/"):
            raise SetupError("Only drives Quorate opened are closed here; use Cockpit's Storage for the others.")
        proc = ctx.run(["umount", path], check=False, timeout=60)
        if proc.returncode != 0:
            raise SetupError("The drive is still in use (an import may be running).")
        return {"ok": True, "message": "The drive can be unplugged."}

    # Hugging Face --------------------------------------------------------------------------------------------
    def hf_plan(self, ctx, payload):
        try:
            result = work.hf_plan(ctx, str(payload.get("url") or ""), quant_wanted=payload.get("quant") or None,
                                  token=payload.get("token") or None)
        except hf.HfError as exc:
            return {"ok": False, "message": str(exc)}
        return {"ok": result["ok"], "message": result["why"], "values": {"plan": result}}

    def add_from_hf(self, ctx, payload):
        token = payload.get("token") or None
        try:
            result = work.hf_plan(ctx, str(payload.get("url") or ""), quant_wanted=payload.get("quant") or None,
                                  token=token)
        except hf.HfError as exc:
            return {"ok": False, "message": str(exc)}
        if not result["ok"]:
            return {"ok": False, "message": result["why"], "values": {"plan": result}}
        if not result["fits"] and not payload.get("anyway"):
            return {"ok": False, "message": f"It needs about {result['need_gb']} GB and this machine has "
                                            f"{result['budget_gb']} GB for models.", "values": {"plan": result}}
        spec = work.spec_from_plan(result, title=payload.get("title") or None)
        if payload.get("name") and store.NAME.match(str(payload["name"])):
            spec["name"] = store.free_name(ctx, str(payload["name"]))
        job_payload: dict = {"spec": spec, "link": result["link"]}
        if token:
            if payload.get("remember_token"):
                ctx.secrets.set("ai.hf-token", token)
            else:
                import uuid
                name = f"ai.job.{uuid.uuid4().hex[:10]}.token"
                ctx.secrets.set(name, token)
                job_payload["token_secret"] = name
        job = work.enqueue(ctx, "hf", f"Download {spec['title']}", job_payload, wait=bool(payload.get("wait")))
        return {"ok": job["state"] != "failed", "message": job.get("error") or
                f"Downloading {spec['title']} ({result.get('quant') or result['format']}, "
                f"{(result['size'] or 0) / 1000 ** 3:.1f} GB).", "values": {"job": job, "plan": result}}

    def catalogue(self, ctx, payload):
        plan = work.current_plan(ctx)
        could = work.current_plan(ctx, assume_safetensors=True)
        have = {m.get("catalogue") for m in store.models(ctx).values()}
        starter = set(catalogue.starter(ctx.hardware.get("profile") or "cpu", plan["budget_gb"], could))
        out = []
        for e in catalogue.CATALOGUE:
            rt = runtimes.runtime_for(e["format"], could)
            need = catalogue.need_gb(e["size"], e["kind"])
            out.append({k: e.get(k) for k in ("id", "name", "title", "kind", "format", "repo", "size", "quant",
                                              "license", "about")} |
                       {"need_gb": need, "fits": need <= plan["budget_gb"], "runtime": rt,
                        "runtime_title": runtimes.RUNTIMES[rt]["title"] if rt else None, "here": e["id"] in have,
                        "recommended": e["id"] in starter})
        out.sort(key=lambda x: (not x["recommended"], x["runtime"] is None, not x["fits"], -x["size"]))
        return {"ok": True, "values": {"catalogue": out, "budget_gb": plan["budget_gb"],
                                       "links_allowed": work.links_allowed(ctx)}}

    def add_from_catalogue(self, ctx, payload):
        entry = catalogue.entry(str(payload.get("id") or ""))
        if entry is None:
            raise SetupError("There is no such model in the catalogue.")
        if not work.links_allowed(ctx):
            raise SetupError("The catalogue downloads from Hugging Face, and links are off on this server.")
        could = work.current_plan(ctx, assume_safetensors=True)
        if runtimes.runtime_for(entry["format"], could) is None:
            raise SetupError(f"{entry['title']} needs a {entry['format']} model server this machine does not have.")
        spec = work.spec_from_catalogue(entry)
        spec["name"] = store.free_name(ctx, spec["name"]) if spec["name"] in store.models(ctx) and \
            store.models(ctx)[spec["name"]].get("catalogue") != entry["id"] else spec["name"]
        job = work.enqueue(ctx, "hf", f"Download {entry['title']}", {"spec": spec}, wait=bool(payload.get("wait")))
        return {"ok": job["state"] != "failed", "message": job.get("error") or f"Downloading {entry['title']}.",
                "values": {"job": job}}

    # models and jobs -----------------------------------------------------------------------------------------
    def list_models(self, ctx, payload):
        return {"ok": True, "values": {"models": list(store.models(ctx).values())}}

    def remove_model(self, ctx, payload):
        name = str(payload.get("name") or "")
        m = store.models(ctx).get(name)
        if m is None:
            raise SetupError("There is no such model.")
        folder = store.model_dir(m.get("format", ""), name)
        real = ctx.path(folder)
        if real.is_dir() and real.parent.parent == ctx.path(store.MODELS_DIR):
            import shutil
            shutil.rmtree(real)
        store.unregister(ctx, name)
        store.provenance(ctx, {"action": "remove", "who": ctx.user, "model": name, "source": m.get("source"),
                               "files": m.get("files")})
        for key in ("default_model", "embedding_model", "vllm_model"):
            if ctx.store.config("ai").get(key) == name:
                ctx.store.config("ai").pop(key, None)
                ctx.store.save()
        work.sync(ctx, restart={m.get("runtime")} - {None})
        return {"ok": True, "message": f"{m.get('title') or name} was removed ({(m.get('size') or 0) / 1000 ** 3:.1f} GB "
                                       "freed)."}

    def jobs(self, ctx, payload):
        return {"ok": True, "values": {"jobs": [store.Jobs.public(j) for j in store.Jobs(ctx).all()[:20]]}}

    def job(self, ctx, payload):
        j = store.Jobs(ctx).get(str(payload.get("id") or ""))
        if j is None:
            raise SetupError("There is no such job.")
        return {"ok": True, "values": {"job": store.Jobs.public(j, lines=200)}}

    def cancel_job(self, ctx, payload):
        jobs = store.Jobs(ctx)
        j = jobs.get(str(payload.get("id") or ""))
        if j is None:
            raise SetupError("There is no such job.")
        if j["state"] not in ("queued", "running"):
            return {"ok": True, "message": "It had already finished."}
        jobs.update(j, "» Cancelling...", cancel=True)
        return {"ok": True, "message": "Cancelling; a download keeps what it has to resume later."}

    def run_job(self, ctx, payload):
        job_id = str(payload.get("id") or os.environ.get("QUORATE_AI_JOB") or "")
        if not job_id:
            raise SetupError("run_job needs a job id.")
        return {"ok": True, "values": {"job": store.Jobs.public(work.run_job(ctx, job_id))}}

    def provenance(self, ctx, payload):
        return {"ok": True, "values": {"records": store.provenance_tail(ctx, int(payload.get("limit") or 50))}}

    # trusted publisher keys ----------------------------------------------------------------------------------
    def add_trusted_key(self, ctx, payload):
        name = re.sub(r"[^a-z0-9._-]+", "-", str(payload.get("name") or "").lower()).strip("-.")[:48]
        pem = str(payload.get("pem") or "").replace("\r\n", "\n").strip() + "\n"
        if not name or not PEM.match(pem):
            raise SetupError("Paste the publisher's public key (-----BEGIN PUBLIC KEY----- ...) and give it a name.")
        ctx.mkdir(store.TRUSTED_KEYS, 0o755)
        path = f"{store.TRUSTED_KEYS}/{name}.pem"
        ctx.write_file(path, pem, 0o644, backup=False)
        text = ctx.run(["openssl", "pkey", "-pubin", "-in", str(ctx.path(path)), "-noout", "-text"], check=False,
                       timeout=30)
        out = (text.stdout or "") + (text.stderr or "")
        if text.returncode != 0 or not re.search(r"(Public-Key: \((256|384|521|3072|4096) bit\))|ASN1 OID: secp(256|384)r1",
                                                  out):
            if not ctx.dry_run:
                ctx.remove(path)
                raise SetupError("That key is not an ECDSA P-256/P-384 or RSA (3072 bits or more) public key.")
        kid = pack.key_id(ctx.path(path))
        store.provenance(ctx, {"action": "trust_key", "who": ctx.user, "key": name, "key_id": kid})
        return {"ok": True, "message": f"Packs signed by {name} can now be checked ({kid[:23]}...)."}

    def remove_trusted_key(self, ctx, payload):
        name = str(payload.get("name") or "")
        if not re.match(r"^[a-z0-9._-]{1,48}$", name) or not ctx.remove(f"{store.TRUSTED_KEYS}/{name}.pem"):
            raise SetupError("There is no such key.")
        store.provenance(ctx, {"action": "untrust_key", "who": ctx.user, "key": name})
        return {"ok": True, "message": f"{name} is no longer trusted."}

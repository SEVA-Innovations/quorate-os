/* AI hardware (S7): what this machine has for AI, which drivers and runtimes are in place, installing the rest
 * (online or from a driver pack, with live progress), the unified-memory share of the Halo boxes, and the other
 * machines that work for this Quorate as AI devices ("Add an AI device": a join code, a QR code, the setup).
 * Data: status.modules["ai-drivers"] and status.modules["ai-devices"] (docs/decisions/ai-drivers.md). */
import {
    html, useState, useEffect, useMemo, useRef, PageHeader, Card, Button, Badge, Pill, StatTile, Notice, EmptyState,
    KeyValue, Modal, ProgressLog, QR, Icon, Section, cx, copyText, gpuName, nominalGb,
} from "../ui/index.js";

export const id = "ai-hardware";
export const title = "AI hardware";
export const icon = "cpu";
export const order = 42;
export const group = "AI";
export const editions = "*";

/* The page's own stylesheet (Cockpit's CSP allows 'self'; no inline styles). */
function useStyles() {
    useEffect(() => {
        if (document.getElementById("q-aihw-css")) return;
        const link = document.createElement("link");
        link.id = "q-aihw-css";
        link.rel = "stylesheet";
        link.href = new URL("./ai-hardware.css", import.meta.url).href;
        document.head.appendChild(link);
    }, []);
}

export const STATES = {
    ready: ["success", "Ready"], missing: ["warning", "To install"], update: ["warning", "Update"],
    blocked: ["danger", "Blocked"], manual: ["neutral", "From the system"], "not-needed": ["neutral", "Off"],
};
export const SUPPORT = {
    official: ["success", "Supported"], distribution: ["info", "Distribution"], community: ["warning", "Community build"],
    experimental: ["warning", "Experimental"],
};
export const SOURCES = {
    fedora: "Fedora", baseos: "AlmaLinux", appstream: "AlmaLinux", epel: "EPEL 10", "amd-rocm": "AMD ROCm 10.2",
    rpmfusion: "RPM Fusion", "almalinux-nvidia": "AlmaLinux NVIDIA", cuda: "NVIDIA CUDA", "nvidia-ctk": "NVIDIA",
    kernel: "In the kernel", pack: "Driver pack", system: "The system",
};
const ICONS = { amdgpu: "monitor", vulkan: "layers", rocm: "zap", "npu-firmware": "package", "npu-driver": "brain",
    xrt: "blocks", "gpu-access": "users", "unified-memory": "memory-stick", "nvidia-driver": "monitor",
    "nvidia-container-toolkit": "container" };
const ENGINES = { lemonade: "Lemonade", vllm: "vLLM", "llama.cpp": "llama.cpp" };
const MEMORY = [
    { value: "kernel", label: "Kernel default", help: "About half the memory." },
    { value: "balanced", label: "Balanced", help: "Up to 75 % for the GPU." },
    { value: "ai", label: "AI first", help: "All but what the system needs." },
];

/** GB the GPU may use for a preset (the same rule as the server: 10 % and at least 8 GB stay with the system). */
export function memoryTarget(preset, total, codename) {
    if (preset === "kernel" || !total) return Math.floor((total || 0) / 2);
    const t = Math.floor(total);
    let target = preset === "balanced" ? Math.floor(t * 0.75) : t - Math.max(8, Math.ceil(t / 10));
    if (codename === "Gorgon Halo") target = Math.min(target, 160);
    return Math.max(target, Math.floor(t / 2));
}

export function summarize(plan) {
    const comps = (plan && plan.components) || [];
    const ready = comps.filter((c) => c.state === "ready").length;
    const needed = comps.filter((c) => c.needed && c.state !== "not-needed").length;
    return { ready, needed, todo: (plan && plan.todo) || [], blocked: (plan && plan.blocked) || [] };
}

function since(ts) {
    if (!ts) return "never";
    const s = Math.max(0, Math.round(Date.now() / 1000 - ts));
    if (s < 90) return "just now";
    if (s < 3600) return `${Math.round(s / 60)} min ago`;
    if (s < 86400) return `${Math.round(s / 3600)} h ago`;
    return `${Math.round(s / 86400)} days ago`;
}

function download(name, b64) {
    const raw = atob(b64);
    const bytes = new Uint8Array(raw.length);
    for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
    const url = URL.createObjectURL(new Blob([bytes], { type: "application/octet-stream" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
}

/* ------------------------------------------------------------------------------------------- pieces */
function Seg({ options, value, onChange, label }) {
    return html`<div class="q-seg q-seg--field q-aihw-seg" role="radiogroup" aria-label=${label}>
      ${options.map((o) => html`<button type="button" key=${o.value} role="radio" aria-checked=${value === o.value ? "true" : "false"}
          class=${cx("q-seg__opt", value === o.value && "is-on")} disabled=${o.disabled} title=${o.help}
          onClick=${() => onChange(o.value)}>${o.icon && html`<${Icon} name=${o.icon} size=${15}/>`}${o.label}</button>`)}
    </div>`;
}

function Copyable({ text, label }) {
    const [done, setDone] = useState(false);
    return html`<div class="q-aihw-copy">
      <code class="q-mono">${text}</code>
      <button type="button" class="q-btn q-btn--ghost q-btn--sm" aria-label=${`Copy ${label || ""}`}
          onClick=${async () => { if (await copyText(text)) { setDone(true); setTimeout(() => setDone(false), 1600); } }}>
        <${Icon} name=${done ? "check" : "copy"} size=${15}/><span class="q-btn__label">${done ? "Copied" : "Copy"}</span></button>
    </div>`;
}

function Component({ c, open, onToggle }) {
    const [tone, label] = STATES[c.state] || ["neutral", c.state];
    const support = SUPPORT[c.support];
    return html`<li class=${cx("q-aihw-comp", `is-${c.state}`, !c.needed && "is-off")}>
      <span class="q-aihw-comp__icon"><${Icon} name=${ICONS[c.id] || "package"} size=${18}/></span>
      <div class="q-aihw-comp__main">
        <div class="q-aihw-comp__top">
          <p class="q-aihw-comp__title">${c.title}</p>
          <${Pill} tone=${tone}>${label}</${Pill}>
        </div>
        <p class="q-aihw-comp__what">${c.what}</p>
        <div class="q-aihw-comp__meta">
          ${c.repo && html`<${Badge} icon=${c.repo === "pack" ? "hard-drive-download" : c.repo === "kernel" ? "cpu" : "package"}>
            ${SOURCES[c.repo] || c.repo}</${Badge}>`}
          ${support && html`<${Badge} tone=${support[0]}>${support[1]}</${Badge}>`}
          ${c.restart && c.state !== "ready" && html`<${Badge} icon="rotate-ccw">Restart after</${Badge}>`}
          ${c.target_gb && html`<${Badge} tone="accent">${c.target_gb} GB for the GPU</${Badge}>`}
          ${(c.notes || []).length > 0 && html`<button type="button" class="q-aihw-more" aria-expanded=${open ? "true" : "false"}
              onClick=${onToggle}>${open ? "Less" : `Details (${c.notes.length})`}</button>`}
        </div>
        ${open && html`<div class="q-aihw-comp__notes">
          ${c.notes.map((n, i) => html`<p key=${i}>${n}</p>`)}
          ${(c.packages || []).length > 0 && html`<p class="q-aihw-pkgs"><span class="q-muted">Packages</span>
            <code class="q-mono">${c.packages.join(" ")}</code></p>`}
          ${c.licence && html`<p class="q-muted">Licence: ${c.licence}</p>`}
        </div>`}
      </div>
    </li>`;
}

function HardwareTiles({ facts, plan, ready }) {
    const hw = (facts && facts.hardware) || {};
    const gpus = ((facts && facts.gpus) || []).filter((g) => !g.integrated || hw.profile === "amd-halo");
    const gpu = gpus[0];
    const mem = (facts && facts.memory) || {};
    const npu = facts && facts.npu;
    const rt = (plan && plan.runtime) || {};
    const um = ((plan && plan.components) || []).find((c) => c.id === "unified-memory");
    const gpuGb = um && um.target_gb ? um.target_gb : mem.limit_gb || hw.gpu_memory_gb;
    return html`<div class="q-stats q-aihw-tiles">
      <${StatTile} label="Graphics" icon="monitor" tone=${gpu ? "accent" : "neutral"}
        value=${gpu ? gpuName(gpu, { cpu_model: hw.cpu_model || hw.cpu }) : "None"}
        hint=${gpu ? [gpu.gfx, gpu.driver && `driver ${gpu.driver}`].filter(Boolean).join(" · ") : "AI runs on the processor"}/>
      <${StatTile} label="NPU" icon="brain" tone=${npu ? (npu.loaded ? "success" : "warning") : "neutral"}
        value=${npu ? npu.name : "None"}
        hint=${npu ? (npu.loaded ? `amdxdna loaded${npu.fw_version ? `, firmware ${npu.fw_version}` : ""}` : "no driver loaded yet") : "No neural processing unit"}/>
      <${StatTile} label="Memory" icon="memory-stick" tone="accent" value=${hw.memory_gb ? nominalGb(hw.memory_gb) : "–"}
        unit=${hw.unified_memory ? "GB unified" : "GB"}
        hint=${hw.unified_memory && gpuGb ? `GPU may use ${Math.round(gpuGb)} GB` : (hw.gpu_memory_gb ? `${hw.gpu_memory_gb} GB on the GPU` : "")}
        progress=${hw.unified_memory && gpuGb && hw.memory_gb ? gpuGb / hw.memory_gb : undefined}/>
      <${StatTile} label="AI runs on" icon="sparkles" tone=${ready ? "success" : "warning"}
        value=${ENGINES[(rt.engines || [])[0]] || (rt.engines || ["–"])[0]} unit=${rt.backend ? rt.backend.toUpperCase() : ""} hint=${rt.why || ""}/>
    </div>`;
}

/* ------------------------------------------------------------------------------------------- install */
function InstallModal({ open, onClose, ctx, choices, title: heading }) {
    const [lines, setLines] = useState([]);
    const [state, setState] = useState("idle");
    const started = useRef(false);
    useEffect(() => {
        if (!open || started.current) return;
        started.current = true;
        setLines([]);
        setState("running");
        const run = ctx.api.apply({ user: ctx.user && ctx.user.name, modules: { "ai-drivers": choices } },
            { only: ["ai-drivers"], onLine: (l) => setLines((x) => [...x, l]) });
        run.promise.then((r) => { setState(r === "DONE" ? "done" : "failed"); ctx.refresh(); })
            .catch((e) => { setLines((x) => [...x, `! ${e.message || e}`, "FAILED"]); setState("failed"); });
    }, [open]);
    useEffect(() => { if (!open) started.current = false; }, [open]);
    const restart = lines.some((l) => /Restart the server/.test(l));
    return html`<${Modal} open=${open} onClose=${state === "running" ? undefined : onClose} dismissible=${state !== "running"}
        size="lg" icon="hard-drive-download" title=${heading || "Installing AI drivers"}
        description="Each step shows here as it happens. You can leave this page; the install carries on."
        footer=${html`${restart && html`<span class="q-aihw-foot-note"><${Icon} name="rotate-ccw" size=${15}/> Restart the server to finish</span>`}
          <${Button} variant=${state === "running" ? "secondary" : "primary"} disabled=${state === "running"} onClick=${onClose}>
            ${state === "running" ? "Working…" : "Close"}</${Button}>`}>
      <${ProgressLog} lines=${lines} state=${state === "idle" ? "running" : state}/>
    </${Modal}>`;
}

function SourceCard({ ctx, status, isDod }) {
    const plan = status.plan || {};
    const packs = (status.facts && status.facts.packs) || [];
    const allowOnline = status.allow_online !== false;
    const [source, setSource] = useState(plan.offline_ready || !allowOnline ? "offline" : "auto");
    const [install, setInstall] = useState(null);
    const [checking, setChecking] = useState(null);
    const sum = summarize(plan);
    const verify = async (pack, imp) => {
        setChecking(pack.path);
        try {
            const r = await ctx.api.action("ai-drivers", imp ? "import_pack" : "verify_pack", { path: pack.path });
            ctx.toast({ tone: r.ok ? "success" : "danger", title: imp ? (r.ok ? "Driver pack imported" : "Not imported") : (r.ok ? "Driver pack checked" : "Driver pack damaged"),
                        body: r.message });
            if (imp && r.ok) ctx.refresh();
        } catch (e) {
            ctx.toast({ tone: "danger", title: "That did not work", body: e.message });
        } finally { setChecking(null); }
    };
    const options = [
        { value: "auto", label: "Automatic", icon: "wand-sparkles", help: "A driver pack when there is one, else the internet", disabled: !allowOnline },
        { value: "offline", label: "Driver pack", icon: "hard-drive-download", help: "Nothing is downloaded" },
        { value: "online", label: "Internet", icon: "globe", help: "The vendors' signed repositories", disabled: !allowOnline },
    ];
    const missingOffline = (plan.online_only || []).length > 0 && source === "offline";
    return html`<${Card} title="Install" icon="hard-drive-download" class="q-aihw-install"
        subtitle=${sum.todo.length ? `${sum.todo.length} ${sum.todo.length === 1 ? "part" : "parts"} to install` : "Nothing to install"}>
      <div class="q-aihw-stack">
        <div>
          <p class="q-aihw-label">Where drivers come from</p>
          <${Seg} label="Where drivers come from" options=${options} value=${source} onChange=${setSource}/>
          <p class="q-aihw-help">${options.find((o) => o.value === source).help}.${isDod && !allowOnline ? " DOD: internet installs are off (Setup > AI drivers)." : ""}</p>
        </div>
        ${missingOffline && html`<${Notice} tone="warning" title="Not in a driver pack here">
          ${(plan.components || []).filter((c) => (plan.online_only || []).includes(c.id)).map((c) => c.title).join(", ")}: insert the USB drive with the Quorate driver pack${allowOnline ? ", or install from the internet" : ""}.</${Notice}>`}
        <div>
          <p class="q-aihw-label">Driver packs</p>
          ${packs.length ? html`<ul class="q-aihw-packs">${packs.map((p) => html`<li key=${p.path} class="q-aihw-pack">
              <span class="q-aihw-pack__icon"><${Icon} name=${p.installed ? "hard-drive" : "plug"} size=${17}/></span>
              <div class="q-aihw-pack__text"><p class="q-aihw-pack__id">${p.id}</p>
                <p class="q-muted">${p.installed ? "On this server" : "On a USB drive"} · ${p.files} files · ${(p.components || []).join(", ")}</p></div>
              <div class="q-aihw-pack__actions">
                <${Button} size="sm" variant="ghost" icon="shield-check" loading=${checking === p.path} onClick=${() => verify(p, false)}>Check</${Button}>
                ${!p.installed && html`<${Button} size="sm" icon="download" onClick=${() => verify(p, true)}>Import</${Button}>`}
              </div></li>`)}</ul>`
            : html`<p class="q-muted q-aihw-help">None found. The offline installer brings one; a USB drive with a
                <span class="q-mono">quorate-driver-pack</span> folder shows up here when it is plugged in.</p>`}
        </div>
        <div class="q-aihw-actions">
          <${Button} variant="primary" icon="download" disabled=${!sum.todo.length}
              onClick=${() => setInstall({ install: source })}>Install ${sum.todo.length ? `${sum.todo.length} ${sum.todo.length === 1 ? "part" : "parts"}` : ""}</${Button}>
          ${status.mok_pending && html`<${MokButton} ctx=${ctx}/>`}
        </div>
        ${status.restart_needed && html`<${Notice} tone="info" icon="rotate-ccw" title="Restart to finish">
          New drivers or memory settings take effect after the server restarts.</${Notice}>`}
      </div>
      <${InstallModal} open=${!!install} ctx=${ctx} choices=${install || {}} onClose=${() => setInstall(null)}/>
    </${Card}>`;
}

function MokButton({ ctx }) {
    const [result, setResult] = useState(null);
    const [busy, setBusy] = useState(false);
    const enrol = async () => {
        setBusy(true);
        try { setResult(await ctx.api.action("ai-drivers", "mok_enroll", {})); } catch (e) { setResult({ ok: false, message: e.message }); }
        setBusy(false);
    };
    return html`<${Button} icon="key-round" loading=${busy} onClick=${enrol}>Enroll the driver key</${Button}>
      <${Modal} open=${!!result} onClose=${() => setResult(null)} icon="key-round" title="Secure Boot: enrol the driver key"
          description=${result && result.message} footer=${html`<${Button} variant="primary" onClick=${() => setResult(null)}>Done</${Button}>`}>
        ${result && result.secret && html`<div class="q-aihw-code"><p class="q-aihw-label">${result.secret_label}</p>
          <${Copyable} text=${result.secret} label="password"/>
          <p class="q-muted">Shown once. You type it on the server's own screen after the restart.</p></div>`}
      </${Modal}>`;
}

function MemoryCard({ ctx, status }) {
    const facts = status.facts || {};
    const mem = facts.memory || {};
    const hw = facts.hardware || {};
    const comp = ((status.plan && status.plan.components) || []).find((c) => c.id === "unified-memory") || {};
    const [preset, setPreset] = useState(comp.preset || "ai");
    const [install, setInstall] = useState(null);
    const total = mem.total_gb || hw.memory_gb || 0;
    const gb = memoryTarget(preset, total, hw.codename);
    const pct = total ? Math.round((gb / total) * 100) : 0;
    return html`<${Card} title="Unified memory" icon="memory-stick" subtitle="How much of the shared memory the GPU may use for models">
      <div class="q-aihw-stack">
        <${Seg} label="Memory the GPU may use" options=${MEMORY} value=${preset} onChange=${setPreset}/>
        <div class="q-aihw-membar" role="img" aria-label=${`GPU ${gb} GB, system ${Math.round(total - gb)} GB`}>
          <span class="q-aihw-membar__gpu" ref=${(el) => el && el.style.setProperty("--q-fill", `${pct}%`)}></span>
        </div>
        <div class="q-aihw-memlegend">
          <span><i class="q-aihw-dot q-aihw-dot--gpu"></i>GPU up to <b>${gb} GB</b></span>
          <span><i class="q-aihw-dot"></i>System <b>${Math.max(0, Math.round(total - gb))} GB</b></span>
          <span class="q-muted">now ${mem.limit_gb ? `${mem.limit_gb} GB` : "the kernel's default"}</span>
        </div>
        <p class="q-aihw-help">${MEMORY.find((m) => m.value === preset).help} Takes effect after a restart; older kernels in the boot
          menu keep the default, so there is always a way back.${mem.large_carveout ? ` The BIOS reserves ${mem.vram_gb} GB for the GPU: AMD recommends 0.5 GB there and this setting instead.` : ""}</p>
        <div class="q-aihw-actions">
          <${Button} variant="primary" icon="check" disabled=${preset === comp.preset && comp.state === "ready"}
              onClick=${() => setInstall({ unified_memory: preset, install: "auto" })}>Use ${gb} GB</${Button}>
        </div>
      </div>
      <${InstallModal} open=${!!install} ctx=${ctx} choices=${install || {}} title="Setting the GPU's memory" onClose=${() => setInstall(null)}/>
    </${Card}>`;
}

/* ------------------------------------------------------------------------------------------- AI devices */
function Worker({ w, ctx, onRemove }) {
    const [checking, setChecking] = useState(false);
    const [probe, setProbe] = useState(null);
    const hw = w.hardware || {};
    const os = w.os || {};
    const check = async () => {
        setChecking(true);
        try {
            const r = await ctx.api.action("ai-devices", "worker_status", { id: w.id });
            setProbe(((r.values || {}).workers || [])[0]?.probe || { ok: false, detail: r.message });
        } catch (e) { setProbe({ ok: false, detail: e.message }); }
        setChecking(false);
    };
    const models = w.models || [];
    return html`<${Card} class="q-aihw-worker" headingLevel=${3}>
      <div class="q-aihw-worker__head">
        <span class=${cx("q-aihw-worker__os", `is-${os.family || "linux"}`)}><${Icon} name=${os.family === "windows" ? "monitor" : "server"} size=${20}/></span>
        <div class="q-aihw-worker__titles">
          <p class="q-aihw-worker__name">${w.name}</p>
          <p class="q-muted">${os.name || os.distro || os.family} · ${w.address}</p>
        </div>
        <${Pill} tone=${w.online ? "success" : "danger"} pulse=${w.online}>${w.online ? "Online" : "Offline"}</${Pill}>
      </div>
      <${KeyValue} items=${[
          ["Hardware", [hw.cpu, hw.memory_gb && `${nominalGb(hw.memory_gb)} GB`].filter(Boolean).join(", ") || hw.profile || "–"],
          ["Runtime", `${(w.runtime || {}).kind || "–"}${w.state ? ` · ${w.state}` : ""}`],
          ["Models", models.length ? models.slice(0, 3).join(", ") + (models.length > 3 ? ` +${models.length - 3}` : "") : "none yet"],
          ["Last report", since(w.last_seen)],
      ]}/>
      ${probe && html`<${Notice} tone=${probe.ok ? "success" : "danger"} title=${probe.ok ? "Answers over mutual TLS" : "Did not answer"}>
        ${probe.ok ? `Runtime ${(probe.health || {}).runtime || ""} · ${((probe.health || {}).models || []).length} models` : probe.detail}</${Notice}>`}
      <div class="q-aihw-worker__actions">
        <${Button} size="sm" icon="activity" loading=${checking} onClick=${check}>Check</${Button}>
        <${Button} size="sm" variant="ghost" icon="trash" onClick=${() => onRemove(w)}>Remove</${Button}>
      </div>
    </${Card}>`;
}

function AddDevice({ open, onClose, ctx, devices, enabled, isDod }) {
    const settings = (devices && devices.settings) || {};
    const [step, setStep] = useState("choose");
    const [os, setOs] = useState("linux");
    const [name, setName] = useState("");
    const [result, setResult] = useState(null);
    const [error, setError] = useState("");
    const [busy, setBusy] = useState(false);
    const [lines, setLines] = useState([]);
    const [usb, setUsb] = useState("");
    useEffect(() => { if (open) { setStep(enabled ? "choose" : "enable"); setResult(null); setError(""); setLines([]); } }, [open]);
    const turnOn = () => {
        setBusy(true);
        const run = ctx.api.apply({ user: ctx.user && ctx.user.name, modules: { "ai-devices": { enabled: true } } },
            { only: ["ai-devices"], onLine: (l) => setLines((x) => [...x, l]) });
        run.promise.then((r) => { setBusy(false); if (r === "DONE") { ctx.refresh(); setStep("choose"); } });
    };
    const make = async () => {
        setBusy(true);
        setError("");
        try {
            const r = await ctx.api.action("ai-devices", "add_worker", { name: name.trim(), os });
            if (r.ok === false) throw new Error(r.message);
            setResult(r);
            setStep("join");
            ctx.refresh();
        } catch (e) { setError(e.message || String(e)); }
        setBusy(false);
    };
    const fetchSetup = async (kind) => {
        const r = await ctx.api.action("ai-devices", "setup_file", { os: kind });
        download(r.values.filename, r.values.content_b64);
    };
    const toUsb = async () => {
        try {
            const r = await ctx.api.action("ai-devices", "usb_bundle", { target: usb.trim(), os, name: name.trim() });
            ctx.toast({ tone: r.ok ? "success" : "danger", title: r.ok ? "On the USB drive" : "Not written", body: r.message });
        } catch (e) { ctx.toast({ tone: "danger", title: "Not written", body: e.message }); }
    };
    const v = (result && result.values) || {};
    const valid = /^[A-Za-z0-9][A-Za-z0-9 ._()-]{0,59}$/.test(name.trim());
    const foot = step === "choose" ? html`<${Button} variant="ghost" onClick=${onClose}>Cancel</${Button}>
          <${Button} variant="primary" iconRight="arrow-right" loading=${busy} disabled=${!valid} onClick=${make}>Make a join code</${Button}>`
        : step === "enable" ? html`<${Button} variant="ghost" onClick=${onClose}>Cancel</${Button}>
          <${Button} variant="primary" icon="power" loading=${busy} onClick=${turnOn}>Turn on AI devices</${Button}>`
        : html`<${Button} variant="primary" onClick=${onClose}>Done</${Button}>`;
    return html`<${Modal} open=${open} onClose=${onClose} size="lg" icon="plus" title="Add an AI device"
        description=${step === "join" ? `Run the setup on ${v.name}. It asks for the join code once.`
            : "Another Halo box, a GB10, or a Linux or Windows PC with a GPU. It installs its drivers and a runtime and joins this Quorate."}
        footer=${foot}>
      ${step === "enable" && html`<div class="q-aihw-stack">
        <p>AI devices join through a small service on this server, at <span class="q-mono">https://ai-join.${(ctx.status && ctx.status.domain) || "…"}</span>.
          It is off until the first device is added.</p>
        ${lines.length > 0 && html`<${ProgressLog} lines=${lines}/>`}</div>`}
      ${step === "choose" && html`<div class="q-aihw-stack">
        <div class="q-aihw-oschoice" role="radiogroup" aria-label="The device's system">
          ${[["linux", "server", "Linux", "Fedora, EL 9/10, Ubuntu, DGX OS"], ["windows", "monitor", "Windows", "Windows 10 or 11"]].map(([k, ic, lab, sub]) => html`
            <button type="button" key=${k} role="radio" aria-checked=${os === k ? "true" : "false"} disabled=${k === "windows" && settings.allow_windows === false}
                class=${cx("q-aihw-os", os === k && "is-on")} onClick=${() => setOs(k)}>
              <span class="q-aihw-os__icon"><${Icon} name=${ic} size=${22}/></span>
              <span class="q-aihw-os__text"><b>${lab}</b><span class="q-muted">${k === "windows" && settings.allow_windows === false ? "Off on this Quorate" : sub}</span></span>
            </button>`)}
        </div>
        <label class="q-field__label" for="q-aihw-name">The device's name</label>
        <input id="q-aihw-name" class="q-input" value=${name} placeholder="e.g. Halo two" maxlength="60"
            onInput=${(e) => setName(e.target.value)} data-autofocus/>
        ${isDod && html`<${Notice} tone="info" title="DOD">The device must be on your LAN or the IPsec subnet and run in FIPS mode; it
          installs from driver packs unless internet installs are allowed.</${Notice}>`}
        ${error && html`<${Notice} tone="danger">${error}</${Notice}>`}
      </div>`}
      ${step === "join" && result && html`<div class="q-aihw-join">
        <div class="q-aihw-join__code">
          <p class="q-aihw-label">${result.secret_label}</p>
          <div class="q-aihw-bigcode q-mono">${result.secret}</div>
          <p class="q-muted">Shown once, works once, until ${v.expires_at}.</p>
        </div>
        <div class="q-aihw-join__grid">
          <div class="q-aihw-join__steps">
            ${os === "linux" ? html`<p class="q-aihw-label">On the device, in a terminal</p>
              <${Copyable} text=${v.command} label="command"/>
              <p class="q-muted">It checks this server's certificate (fingerprint below) before it downloads anything.</p>`
              : html`<p class="q-aihw-label">On the PC</p>
              <ol class="q-aihw-ol"><li>Download the two files below (or write them to a USB drive).</li>
                <li>Double-click <span class="q-mono">quorate-ai-worker.cmd</span> and allow administrator rights.</li>
                <li>Type the join code when it asks.</li></ol>`}
            <div class="q-aihw-actions">
              <${Button} icon="download" onClick=${() => fetchSetup(os)}>Download ${v.filename}</${Button}>
              ${os === "windows" && html`<${Button} icon="download" variant="ghost" onClick=${() => fetchSetup("windows.cmd")}>quorate-ai-worker.cmd</${Button}>`}
            </div>
            <p class="q-aihw-label">Or a USB drive</p>
            <div class="q-aihw-usb"><input class="q-input" value=${usb} placeholder="/run/media/you/USB" onInput=${(e) => setUsb(e.target.value)}
                aria-label="USB drive folder"/><${Button} icon="hard-drive" disabled=${!usb.trim()} onClick=${toUsb}>Write</${Button}></div>
          </div>
          <${QR} value=${result.qr} label=${result.qr_label} caption="The setup, from this server" size=${168}/>
        </div>
        <p class="q-aihw-fp"><${Icon} name="shield-check" size=${14}/> Server certificate SHA-256 <span class="q-mono">${v.ca_fingerprint}</span></p>
      </div>`}
    </${Modal}>`;
}

function DevicesSection({ ctx, devices, enabled, isDod }) {
    const [adding, setAdding] = useState(false);
    const [removing, setRemoving] = useState(null);
    const workers = (devices && devices.workers) || [];
    const pending = (devices && devices.pending) || [];
    const online = workers.filter((w) => w.online).length;
    const remove = async () => {
        const w = removing;
        setRemoving(null);
        const r = await ctx.api.action("ai-devices", "remove_worker", { id: w.id });
        ctx.toast({ tone: r.ok ? "success" : "danger", title: r.ok ? `${w.name} removed` : "Not removed", body: r.message });
        ctx.refresh();
    };
    return html`<${Section} title="AI devices" class="q-aihw-devices"
        description=${workers.length ? `${online} of ${workers.length} online. Their models are served through this Quorate's AI endpoint.`
            : "Other machines with a GPU or NPU can work for this Quorate."}
        actions=${html`<${Button} variant="primary" icon="plus" onClick=${() => setAdding(true)}>Add an AI device</${Button}>`}>
      ${workers.length ? html`<div class="q-aihw-workers">${workers.map((w) => html`<${Worker} key=${w.id} w=${w} ctx=${ctx} onRemove=${setRemoving}/>`)}</div>`
        : html`<${Card}><${EmptyState} icon="network" title="No AI devices yet"
            body="Add another Halo box, a GB10 or a PC with a GPU: it gets its drivers and a runtime, and its models show up here."
            action=${html`<${Button} icon="plus" onClick=${() => setAdding(true)}>Add an AI device</${Button}>`} compact/></${Card}>`}
      ${pending.length > 0 && html`<p class="q-aihw-pending"><${Icon} name="clock" size=${15}/>
        Waiting for ${pending.map((t) => t.name).join(", ")} to join (the code works for a while, once).</p>`}
      <${AddDevice} open=${adding} onClose=${() => setAdding(false)} ctx=${ctx} devices=${devices} enabled=${enabled} isDod=${isDod}/>
      <${Modal} open=${!!removing} onClose=${() => setRemoving(null)} size="sm" icon="trash" tone="danger"
          title=${removing ? `Remove ${removing.name}?` : ""} description="Its models stop being served here. To add it again it needs a new join code."
          footer=${html`<${Button} variant="ghost" onClick=${() => setRemoving(null)}>Keep it</${Button}>
            <${Button} variant="danger" icon="trash" onClick=${remove}>Remove</${Button}>`}/>
    </${Section}>`;
}

/* ------------------------------------------------------------------------------------------- the page */
export function Page({ ctx }) {
    useStyles();
    const s = ctx.status || {};
    const drivers = (s.modules && s.modules["ai-drivers"]) || null;
    const devices = (s.modules && s.modules["ai-devices"]) || null;
    const enabled = !!(s.state && s.state["ai-devices"] && s.state["ai-devices"].enabled);
    const [open, setOpen] = useState({});
    const [scanning, setScanning] = useState(false);
    const plan = (drivers && drivers.plan) || {};
    const facts = (drivers && drivers.facts) || {};
    const hw = facts.hardware || s.hardware || {};
    const comps = plan.components || [];
    const sum = useMemo(() => summarize(plan), [plan]);
    const rescan = async () => { setScanning(true); await ctx.refresh(); setScanning(false); };
    const machine = [hw.machine, hw.codename && hw.codename !== hw.machine ? hw.codename : null].filter(Boolean).join(" · ");
    const halo = hw.profile === "amd-halo";

    if (!drivers || drivers.error) {
        return html`<div class="q-page q-page--narrow"><${EmptyState} icon="cpu" title="AI drivers are not part of this server yet"
            body=${(drivers && drivers.error) || "Update Quorate to get the AI drivers and devices."}/></div>`;
    }
    return html`<div class="q-page q-aihw">
      <${PageHeader} eyebrow="AI" icon="cpu" title="AI hardware"
        subtitle=${`${machine || "This machine"}${facts.os ? ` · ${facts.os}` : ""}${facts.kernel_version ? ` · Linux ${facts.kernel_version}` : ""}`}
        actions=${html`<${Button} icon="refresh-cw" loading=${scanning} onClick=${rescan}>Scan again</${Button}>`}/>

      <${HardwareTiles} facts=${facts} plan=${plan} ready=${drivers.ready}/>

      ${sum.blocked.length > 0 && html`<${Notice} tone="danger" title="Something stops part of the AI hardware">
        ${comps.filter((c) => sum.blocked.includes(c.id)).map((c) => html`<p key=${c.id}><b>${c.title}:</b> ${(c.notes || []).slice(-1)[0] || "see Details"}</p>`)}</${Notice}>`}
      ${facts.secure_boot && html`<p class="q-aihw-flag"><${Icon} name="shield-check" size=${15}/> Secure Boot is on${facts.fips ? " · FIPS mode is on" : ""}</p>`}

      <div class="q-aihw-grid">
        <${Card} title="Drivers and runtimes" icon="layers" class="q-aihw-comps"
            subtitle=${comps.length ? `${sum.ready} of ${comps.length} ready` : "Nothing needed"}
            actions=${drivers.ready ? html`<${Badge} tone="success" icon="circle-check">All set</${Badge}>` : null} flush>
          ${comps.length ? html`<ul class="q-aihw-complist">${comps.map((c) => html`<${Component} key=${c.id} c=${c} open=${!!open[c.id]}
                onToggle=${() => setOpen({ ...open, [c.id]: !open[c.id] })}/>`)}</ul>`
            : html`<${EmptyState} icon="cpu" compact title="No GPU or NPU for AI" body="AI models run on the processor here. Add an AI device below for more speed."/>`}
        </${Card}>
        <div class="q-aihw-side">
          ${comps.length > 0 && html`<${SourceCard} ctx=${ctx} status=${drivers} isDod=${ctx.isDod}/>`}
          ${halo && html`<${MemoryCard} ctx=${ctx} status=${drivers}/>`}
        </div>
      </div>

      <${DevicesSection} ctx=${ctx} devices=${devices} enabled=${enabled} isDod=${ctx.isDod}/>
    </div>`;
}

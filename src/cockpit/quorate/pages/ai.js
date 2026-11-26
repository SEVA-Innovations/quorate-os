/* AI (owner S3): the model servers this machine runs and their health, the one OpenAI-compatible endpoint and its
 * API keys, the models (size, quantisation, how much of the memory they need), the agents, downloads and imports,
 * and "Add a model": a USB AI pack, a Hugging Face link or the catalogue.
 *
 * Reads status.modules.ai and status.modules["ai-models"] (quorate/modules/ai.py, ai_models.py); everything that
 * changes something is a quorate-setup action (api.action). Imports and downloads run as background jobs the page
 * follows (action ai-models jobs) until they finish. */
import {
    html, useState, useEffect, useRef, useMemo, PageHeader, Card, Button, IconButton, Badge, Pill, StatTile, Table,
    Tabs, TabPanel, Notice, EmptyState, KeyValue, Progress, Modal, Sheet, SecretReveal, Icon, Section, Toggle,
    formatBytes, plural, copyText, isDod, hostnameOf, cx, gpuName, nominalGb,
} from "../ui/index.js";

export const id = "ai";
export const title = "AI";
export const icon = "sparkles";
export const order = 40;
export const group = "AI";
export const editions = "*";

/* the page's own stylesheet (Cockpit's CSP allows stylesheets from the package; no inline styles) */
if (typeof document !== "undefined" && !document.querySelector("link[data-q-page='ai']")) {
    const link = document.createElement("link");
    link.rel = "stylesheet";
    link.href = new URL("./ai.css", import.meta.url).href;
    link.dataset.qPage = "ai";
    document.head.appendChild(link);
}

const RUNTIME_ICONS = { lemonade: "zap", llamacpp: "cpu", "llamacpp-cuda": "gauge", vllm: "rocket", "vllm-rocm": "rocket",
                        npu: "brain" };
const KIND_LABEL = { chat: "Chat", embedding: "Embeddings", rerank: "Reranking", vision: "Vision", speech: "Speech", other: "Other" };
const SIG = { valid: ["success", "shield-check", "Signed, trusted"], unsigned: ["neutral", "shield", "Not signed"],
              untrusted: ["warning", "shield-exclamation-point", "Signed, publisher unknown"],
              invalid: ["danger", "shield-exclamation-point", "Signature does not match"] };
const GB = 1e9;

function gb(n, digits = 1) {
    return `${(Number(n || 0) / GB).toFixed(digits)} GB`;
}

function setFill(pct) {
    return (el) => el && el.style.setProperty("--q-fill", `${Math.max(0, Math.min(100, pct))}%`);
}

/** How much of the memory budget a model needs: a bar and "needs 70 GB of 104". */
export function FitMeter({ need, budget, label }) {
    const pct = budget ? (100 * need) / budget : 0;
    const over = need > budget;
    return html`<div class=${cx("ai-fit", over && "is-over")} role="meter" aria-label=${label || "Memory it needs"}
        aria-valuemin="0" aria-valuemax=${Math.round(budget || 0)} aria-valuenow=${Math.round(need || 0)}>
      <div class="ai-fit__bar"><span class="ai-fit__fill" ref=${setFill(pct)}></span></div>
      <span class="ai-fit__text">${over ? "Too big: needs" : "Needs"} ${Number(need || 0).toFixed(1)} of ${Number(budget || 0).toFixed(0)} GB</span>
    </div>`;
}

function stateTone(state) {
    return { ready: "success", running: "info", queued: "neutral", done: "success", failed: "danger", cancelled: "neutral",
             "no-runtime": "warning", downloading: "info" }[state] || "neutral";
}

function stateLabel(state) {
    return { ready: "Ready", running: "Working", queued: "Waiting", done: "Done", failed: "Failed", cancelled: "Cancelled",
             "no-runtime": "No server for it", downloading: "Downloading" }[state] || state || "";
}

function CopyField({ value, label }) {
    const [done, setDone] = useState(false);
    return html`<div class="ai-url"><code class="q-mono" title=${value}>${value}</code>
      <${IconButton} icon=${done ? "check" : "copy"} label=${`Copy ${label || "address"}`} size="sm"
        onClick=${async () => { if (await copyText(value)) { setDone(true); setTimeout(() => setDone(false), 1500); } }}/></div>`;
}

/* ------------------------------------------------------------------------------------------------ data */
function useAi(ctx) {
    const ai = ctx.status?.modules?.ai || {};
    const models = ctx.status?.modules?.["ai-models"] || {};
    const [jobs, setJobs] = useState(null);
    const active = (jobs || ai.jobs || []).some((j) => j.state === "queued" || j.state === "running");
    const before = useRef(new Set());
    useEffect(() => {
        if (!active || !ctx.api) return undefined;
        let stop = false;
        const tick = async () => {
            try {
                const r = await ctx.api.action("ai-models", "jobs", {});
                if (stop) return;
                const list = (r.values && r.values.jobs) || [];
                const running = new Set(list.filter((j) => j.state === "queued" || j.state === "running").map((j) => j.id));
                const finished = [...before.current].filter((x) => !running.has(x));
                before.current = running;
                setJobs(list);
                if (finished.length && ctx.refresh) ctx.refresh();
            } catch (e) { /* the next tick tries again */ }
        };
        tick();
        const t = setInterval(tick, 1500);
        return () => { stop = true; clearInterval(t); };
    }, [active]);
    return { ai, models, jobs: jobs || ai.jobs || [], setJobs };
}

async function run(ctx, module, name, payload, { success, error } = {}) {
    try {
        const r = await ctx.api.action(module, name, payload || {});
        if (r && r.ok === false) {
            if (error === false) return r;
            ctx.toast && ctx.toast({ tone: "danger", title: "That did not work", body: r.message || "" });
        } else if (success !== false && r && r.message) {
            ctx.toast && ctx.toast({ tone: "success", title: success || "Done", body: r.message });
        }
        return r || {};
    } catch (e) {
        ctx.toast && ctx.toast({ tone: "danger", title: "That did not work", body: (e && e.message) || String(e) });
        return { ok: false, message: (e && e.message) || String(e) };
    }
}

/* ------------------------------------------------------------------------------------------------ parts */
function Hero({ ai, hw, host }) {
    const plan = ai.plan || {};
    const engines = (ai.runtimes || plan.runtimes || []);
    return html`<section class="ai-hero" aria-label="This machine's AI">
      <span class="ai-hero__chip"><${Icon} name="sparkles" size=${24}/></span>
      <div>
        <p class="ai-hero__title">${hw.machine || "This machine"}${hw.codename ? ` · ${hw.codename}` : ""}</p>
        <p class="ai-hero__sub">${[hw.gpus && hw.gpus[0] && gpuName(hw.gpus[0], hw), hw.gfx, hw.memory_gb && `${nominalGb(hw.memory_gb)} GB${hw.unified_memory ? " unified memory" : ""}`,
            hw.npu && "XDNA 2 NPU"].filter(Boolean).join("  ·  ")}</p>
        <div class="ai-hero__engines">${engines.map((r) => html`<span class="ai-engine" key=${r.id}>
          <${Icon} name=${RUNTIME_ICONS[r.id] || "cpu"} size=${13}/>${r.title}</span>`)}</div>
      </div>
      ${ai.endpoint && html`<div class="ai-hero__url" title="The OpenAI-compatible endpoint for apps and agents">
        <${Icon} name="link" size=${15}/><code class="q-mono">${ai.endpoint.url}</code></div>`}
    </section>`;
}

function Runtimes({ ai }) {
    const list = ai.runtimes || [];
    if (!list.length) return null;
    return html`<${Section} title="Model servers" description="Chosen for this machine's hardware. Apps never talk to them directly: the endpoint does.">
      <div class="ai-runtimes">${list.map((r) => html`<article class="ai-runtime" key=${r.id}>
        <div class="ai-runtime__head">
          <span class="ai-runtime__icon"><${Icon} name=${RUNTIME_ICONS[r.id] || "cpu"} size=${18}/></span>
          <p class="ai-runtime__title">${r.title}</p>
          <${Pill} tone=${r.running ? "success" : r.installed ? "warning" : "neutral"} pulse=${r.running}>
            ${r.running ? "Running" : r.installed ? "Stopped" : "Starting"}</${Pill}>
        </div>
        <p class="ai-runtime__engine">${r.engine}</p>
        <p class="ai-runtime__why">${r.why}</p>
        <div class="ai-runtime__foot"><span>${plural((r.models || []).length, "model")}</span>
          ${r.image && html`<code class="q-mono" title=${r.image}>${r.image.split("/").pop()}</code>`}</div>
      </article>`)}</div>
      ${(ai.plan?.notes || []).map((n, i) => html`<${Notice} key=${i} tone="info" class="ai-note">${n}</${Notice}>`)}
    </${Section}>`;
}

function Models({ ctx, ai, onAdd }) {
    const rows = ai.registry || [];
    const budget = ai.plan?.budget_gb || ai.memory?.budget_gb || 0;
    const titles = Object.fromEntries((ai.runtimes || []).map((r) => [r.id, r.title]));
    const [removing, setRemoving] = useState(null);
    const [busy, setBusy] = useState("");
    const act = async (name, payload, module = "ai", success) => {
        setBusy(`${name}:${payload.model || payload.name}`);
        await run(ctx, module, name, payload, { success });
        setBusy("");
        ctx.refresh && ctx.refresh();
    };
    const columns = [
        { key: "title", label: "Model", render: (m) => html`<div class="ai-model">
            <span class="ai-model__title">${m.title}${m.default && html`<${Badge} tone="accent" icon="check">Default</${Badge}>`}</span>
            <span class="ai-model__meta"><span class="ai-tag">${(m.format || "").toUpperCase()}</span>${m.quant && html`<span class="ai-tag ai-tag--accent">${m.quant}</span>`}
              <span>${KIND_LABEL[m.kind] || m.kind} · ${m.runtime ? (titles[m.runtime] || m.runtime) : "no server for it"}</span></span></div>` },
        { key: "size", label: "Size", align: "end", render: (m) => html`<span class="q-num ai-nowrap">${formatBytes(m.size)}</span>` },
        { key: "fit", label: "Memory", render: (m) => html`<${FitMeter} need=${m.need_gb} budget=${budget} label=${`Memory ${m.title} needs`}/>` },
        { key: "state", label: "State", render: (m) => html`<${Pill} tone=${stateTone(m.state)}>${stateLabel(m.state)}</${Pill}>` },
        { key: "actions", label: "", align: "end", render: (m) => html`<div class="ai-actions">
            <${IconButton} icon="play" label=${`Try ${m.title}`} size="sm" disabled=${busy !== "" || m.state !== "ready"}
              onClick=${() => act("test_model", { model: m.name }, "ai", "It answered")}/>
            ${!m.default && m.state === "ready" && html`<${IconButton} icon="circle-check" label=${`Make ${m.title} the default`} size="sm"
              onClick=${() => act("set_default", { model: m.name })}/>`}
            <${IconButton} icon="trash" label=${`Remove ${m.title}`} size="sm" variant="ghost" onClick=${() => setRemoving(m)}/>
          </div>` },
    ];
    return html`<${Card} title="Models" icon="layers" flush
        subtitle=${rows.length ? `${plural(rows.length, "model")}, ${formatBytes(rows.reduce((n, m) => n + (m.size || 0), 0))} on disk` : "None yet"}
        actions=${html`<${Button} size="sm" icon="plus" onClick=${onAdd}>Add a model</${Button}>`}>
      ${rows.length ? html`<${Table} columns=${columns} rows=${rows} rowKey="name" caption="Models on this server"/>`
        : html`<${EmptyState} icon="package" title="No models yet" compact
            body="Plug in a USB drive with an AI pack, paste a Hugging Face link, or pick one from the catalogue."
            action=${html`<${Button} variant="primary" icon="plus" onClick=${onAdd}>Add a model</${Button}>`}/>`}
      <${Modal} open=${!!removing} onClose=${() => setRemoving(null)} icon="trash" tone="danger" size="sm"
        title=${removing ? `Remove ${removing.title}?` : ""}
        description=${removing ? `Its files (${formatBytes(removing.size)}) are deleted from this server. Apps that use it get an error until you pick another.` : ""}
        footer=${html`<${Button} variant="ghost" onClick=${() => setRemoving(null)}>Keep it</${Button}>
          <${Button} variant="danger" icon="trash" onClick=${async () => { const m = removing; setRemoving(null); await act("remove_model", { name: m.name }, "ai-models", "Removed"); }}>Remove</${Button}>`}/>
    </${Card}>`;
}

function Agents({ ctx, ai }) {
    const list = ai.agents || [];
    const [editing, setEditing] = useState(null);
    const models = (ai.registry || []).filter((m) => m.kind === "chat");
    const TOOL_LABEL = { files: "Files", web: "Web search", cipher: "CIPHER search" };
    return html`<${Section} title="Agents" description="A model with instructions and tools. Each one is a model on the endpoint and in Open WebUI."
        actions=${html`<${Button} size="sm" icon="plus" onClick=${() => setEditing({ id: "", name: "", model: "", instructions: "", tools: ["files"] })}>New agent</${Button}>`}>
      ${list.length ? html`<div class="ai-agents">${list.map((a) => html`<article class="ai-agent" key=${a.id}>
          <div class="ai-agent__head"><span class="ai-agent__avatar"><${Icon} name="bot" size=${18}/></span>
            <div><p class="ai-agent__name">${a.name}</p><p class="ai-agent__model">${a.id} → ${a.model || "default model"}</p></div></div>
          <p class="ai-agent__desc">${a.description}</p>
          <div class="ai-agent__tools">${(a.tools || []).map((t) => html`<${Badge} key=${t} icon=${t === "web" ? "globe" : t === "cipher" ? "audio-lines" : "folder"}>${TOOL_LABEL[t] || t}</${Badge}>`)}
            ${!a.served && html`<${Badge} tone="warning">Waiting for its model</${Badge}>`}</div>
          <div class="ai-agent__foot">
            ${!a.builtin && html`<${Button} size="sm" variant="ghost" icon="pencil" onClick=${() => setEditing({ ...a })}>Edit</${Button}>`}
            ${ai.chat_url && html`<${Button} size="sm" icon="external-link" href=${ai.chat_url} target="_blank" rel="noopener">Chat</${Button}>`}
          </div>
        </article>`)}</div>`
      : html`<${Card}><${EmptyState} icon="bot" compact title="No agents yet" body="The first setup makes the assistant; AI packs can bring more."/></${Card}>`}
      <${AgentModal} ctx=${ctx} agent=${editing} models=${models} onClose=${() => setEditing(null)}/>
    </${Section}>`;
}

function AgentModal({ ctx, agent, models, onClose }) {
    const [a, setA] = useState(agent);
    useEffect(() => setA(agent), [agent]);
    if (!agent || !a) return null;
    const dod = isDod(ctx.edition);
    const tools = dod ? ["files", "cipher"] : ["files", "web", "cipher"];
    const save = async () => {
        const r = await run(ctx, "ai", "save_agent", { agent: a }, { success: "Agent saved" });
        if (r.ok !== false) { onClose(); ctx.refresh && ctx.refresh(); }
    };
    return html`<${Modal} open onClose=${onClose} icon="bot" title=${agent.id ? `Edit ${agent.name}` : "New agent"} size="md"
        footer=${html`<${Button} variant="ghost" onClick=${onClose}>Cancel</${Button}><${Button} variant="primary" icon="check" onClick=${save}>Save</${Button}>`}>
      <div class="ai-form">
        <label for="ai-agent-name">Name</label>
        <input id="ai-agent-name" class="q-input" value=${a.name} onInput=${(e) => setA({ ...a, name: e.target.value,
            id: agent.id || e.target.value.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") })}/>
        <label for="ai-agent-model">Model</label>
        <div class="q-select"><select id="ai-agent-model" class="q-input" value=${a.model} onChange=${(e) => setA({ ...a, model: e.target.value })}>
          <option value="">The default model</option>${models.map((m) => html`<option value=${m.name}>${m.title}</option>`)}</select>
          <${Icon} name="chevron-down" size=${16} class="q-select__chev"/></div>
        <label for="ai-agent-instr">Instructions</label>
        <textarea id="ai-agent-instr" class="q-input ai-textarea" value=${a.instructions} onInput=${(e) => setA({ ...a, instructions: e.target.value })}></textarea>
        <p class="ai-muted">Tools</p>
        <div class="ai-row">${tools.map((t) => html`<label class="ai-check" key=${t}><input type="checkbox" checked=${(a.tools || []).includes(t)}
            onChange=${(e) => setA({ ...a, tools: e.target.checked ? [...(a.tools || []), t] : (a.tools || []).filter((x) => x !== t) })}/>${t}</label>`)}</div>
      </div>
    </${Modal}>`;
}

function Endpoint({ ctx, ai }) {
    const [open, setOpen] = useState(false);
    const [created, setCreated] = useState(null);
    const [owner, setOwner] = useState(ctx.user?.name || "");
    const [label, setLabel] = useState("");
    const keys = (ai.keys || []).filter((k) => k.kind !== "service" || k.owner === "cipher");
    const ep = ai.endpoint || {};
    const create = async () => {
        const r = await run(ctx, "ai", "create_key", { owner, label: label || "API key" }, { success: false });
        if (r.ok !== false && r.secret) setCreated(r);
    };
    const close = () => { setOpen(false); setCreated(null); setLabel(""); ctx.refresh && ctx.refresh(); };
    const revoke = async (k) => { await run(ctx, "ai", "revoke_key", { id: k.id }, { success: "Key revoked" }); ctx.refresh && ctx.refresh(); };
    return html`<${Card} title="Endpoint" icon="link" subtitle="OpenAI-compatible, for apps, scripts, agents and CIPHER">
      ${ep.url && html`<${CopyField} value=${ep.url} label="endpoint"/>`}
      <p class="ai-url__label">On this server and its containers</p>
      ${ep.local && html`<${CopyField} value=${ep.local} label="local address"/>`}
      ${ep.internal && html`<${CopyField} value=${ep.internal} label="container address"/>`}
      <div class="q-section__head ai-keys__head"><div><h3 class="q-card__title">API keys</h3>
        <p class="q-section__desc">One per person or app. Only a fingerprint is kept.</p></div>
        <${Button} size="sm" icon="key-round" onClick=${() => setOpen(true)}>New key</${Button}></div>
      <div class="ai-keys">${keys.length ? keys.map((k) => html`<div class="ai-key" key=${k.id}>
          <span class="ai-key__who">${k.owner}${k.label ? ` · ${k.label}` : ""}</span>
          ${k.kind !== "service" ? html`<${IconButton} icon="trash" label=${`Revoke ${k.label || k.owner}'s key`} size="sm" onClick=${() => revoke(k)}/>` : html`<span></span>`}
          <span class="ai-key__meta"><code class="q-mono">${k.prefix}…</code> · ${k.last_used ? `used ${String(k.last_used).slice(0, 10)}, ${plural(k.requests || 0, "request")}` : "not used yet"}</span>
        </div>`) : html`<p class="ai-muted">No personal keys yet. Open WebUI has its own.</p>`}</div>
      <${Modal} open=${open} onClose=${close} icon="key-round" size="md" title=${created ? "Your new key" : "New API key"}
          description=${created ? created.message : "For a person, a laptop or an app that talks to the endpoint."}
          footer=${created ? html`<${Button} variant="primary" onClick=${close}>Done</${Button}>`
            : html`<${Button} variant="ghost" onClick=${close}>Cancel</${Button}><${Button} variant="primary" icon="key-round" onClick=${create} disabled=${!owner}>Make the key</${Button}>`}>
        ${created ? html`<${SecretReveal} value=${created.secret} label=${created.secret_label || "API key"} revealLabel="Show the key"/>
            <pre class="ai-snippet">curl ${created.values?.base_url || ep.url}/models \\
  -H "Authorization: Bearer $QUORATE_AI_KEY"</pre>`
          : html`<div class="ai-form">
            <label for="ai-key-owner">Whose key</label><input id="ai-key-owner" class="q-input" value=${owner} onInput=${(e) => setOwner(e.target.value)}/>
            <label for="ai-key-label">What for</label><input id="ai-key-label" class="q-input" placeholder="Laptop, a script, Home Assistant..." value=${label} onInput=${(e) => setLabel(e.target.value)}/>
          </div>`}
      </${Modal}>
    </${Card}>`;
}

function Jobs({ ctx, jobs }) {
    const shown = jobs.filter((j) => j.state === "queued" || j.state === "running" ||
        (j.finished_at && Date.now() - Date.parse(j.finished_at) < 6 * 3600 * 1000)).slice(0, 4);
    if (!shown.length) return null;
    return html`<${Card} title="Downloads and imports" icon="hard-drive-download">
      ${shown.map((j) => html`<div class="ai-job" key=${j.id}>
        <div class="ai-job__head"><span class="ai-job__title">${j.title}</span>
          <${Pill} tone=${stateTone(j.state)} pulse=${j.state === "running"}>${stateLabel(j.state)}</${Pill}>
          ${(j.state === "running" || j.state === "queued") && html`<${IconButton} icon="x" label=${`Cancel ${j.title}`} size="sm"
            onClick=${() => run(ctx, "ai-models", "cancel_job", { id: j.id }, { success: "Cancelling" })}/>`}</div>
        ${(j.state === "running" || j.state === "queued") && html`<${Progress} value=${j.progress || 0} indeterminate=${!j.total_bytes} label=${j.title}/>
          ${j.total_bytes > 0 && html`<div class="ai-job__bytes"><span>${gb(j.done_bytes)} of ${gb(j.total_bytes)}</span><span>${Math.round((j.progress || 0) * 100)}%</span></div>`}`}
        ${(j.error || (j.lines || []).length > 0) && html`<p class="ai-job__line" title=${j.error || j.lines[j.lines.length - 1]}>${j.error || j.lines[j.lines.length - 1]}</p>`}
      </div>`)}
    </${Card}>`;
}

function Hardware({ ai, hw }) {
    const d = ai.drivers || {};
    const items = [
        ["Machine", hw.machine || hw.cpu_model],
        hw.gpus && hw.gpus.length && ["Graphics", hw.gpus.filter((g) => g.vendor !== "intel" || hw.gpus.length === 1).map((g) => gpuName(g, hw)).join(", ") + (hw.gfx ? ` (${hw.gfx})` : "")],
        hw.memory_gb && ["Memory", `${nominalGb(hw.memory_gb)} GB${hw.unified_memory ? ", shared by CPU and GPU" : ""}`],
        ["For models", `${(ai.plan?.budget_gb ?? 0).toFixed(1)} GB`],
        hw.npu !== undefined && ["NPU", hw.npu ? (d.npu?.ready ? "XDNA 2, serving" : "XDNA 2, waiting for its runtime") : "None"],
        d.gpu && ["GPU driver", d.gpu.ready ? "Ready" : "Not ready"],
        d.nvidia && ["NVIDIA", d.nvidia.container_toolkit === false ? "Container toolkit missing" : "Ready"],
        d.restart_needed && ["Drivers", "Restart to finish"],
    ];
    return html`<${Card} title="This machine" icon="cpu"><${KeyValue} items=${items}/></${Card}>`;
}

/* ------------------------------------------------------------------------------------------------ add a model */
function UsbTab({ ctx, models, onStarted }) {
    const [scan, setScan] = useState(null);
    const [busy, setBusy] = useState(false);
    const [detail, setDetail] = useState({});
    const [keyOpen, setKeyOpen] = useState(false);
    const [pem, setPem] = useState("");
    const [keyName, setKeyName] = useState("");
    const doScan = async () => {
        setBusy(true);
        const r = await run(ctx, "ai-models", "scan_usb", {}, { success: false });
        setScan(r.values || { packs: [], drives: [] });
        setBusy(false);
    };
    useEffect(() => { doScan(); }, []);
    const inspect = async (p) => {
        const r = await run(ctx, "ai-models", "inspect_pack", { path: p.path }, { success: false });
        if (r.values) setDetail({ ...detail, [p.path]: r.values.pack });
    };
    const [unsure, setUnsure] = useState(null);      // the unsigned pack waiting for the administrator's yes
    const importPack = async (p, confirmUnsigned = false) => {
        const payload = confirmUnsigned ? { path: p.path, confirm_unsigned: true } : { path: p.path };
        const r = await run(ctx, "ai-models", "import_pack", payload, { success: "Import started", error: false });
        if (r.ok === false && r.values?.needs_confirm) { setUnsure(p.path); return; }
        if (r.ok === false) { ctx.toast && ctx.toast({ tone: "danger", title: "Not imported", body: r.message }); return; }
        setUnsure(null);
        onStarted(r.values?.job);
    };
    const signedOnly = models.signatures === "required";
    const open = async (d) => {
        setBusy(true);
        const r = await run(ctx, "ai-models", "mount_usb", { device: d.device }, { success: false });
        if (r.values) setScan(r.values);
        setBusy(false);
    };
    const addKey = async () => {
        const r = await run(ctx, "ai-models", "add_trusted_key", { name: keyName, pem }, { success: "Publisher trusted" });
        if (r.ok !== false) { setKeyOpen(false); setPem(""); setKeyName(""); doScan(); ctx.refresh && ctx.refresh(); }
    };
    const packs = scan?.packs || [];
    return html`<div class="ai-stack">
      <p class="ai-muted">Plug in a drive with a Quorate AI pack (a folder with quorate-ai-pack.json). Every file is checked against
        its SHA-256 while it is copied; nothing is installed from a file that does not match.</p>
      ${scan === null ? html`<${Progress} indeterminate label="Looking for AI packs"/>` : null}
      ${packs.map((p) => {
          if (p.error) return html`<${Notice} tone="danger" title=${p.path} key=${p.path}>${p.error}</${Notice}>`;
          const sig = SIG[p.signature] || SIG.unsigned;
          const info = detail[p.path];
          return html`<article class="ai-pack" key=${p.path}>
            <div class="ai-pack__head"><span class="ai-runtime__icon"><${Icon} name="package" size=${18}/></span>
              <div><p class="ai-pack__title">${p.title}</p>
                <p class="ai-pack__sub">${[p.publisher, p.version && `version ${p.version}`, p.on_image ? "on the installer" : p.path.split("/").slice(0, -1).join("/")].filter(Boolean).join(" · ")}</p></div>
              <${Badge} tone=${sig[0]} icon=${sig[1]}>${sig[2]}</${Badge}></div>
            <div class="ai-pack__list">${(info ? info.models : p.models || []).map((m) => html`<div class="ai-pack__row" key=${m.name}>
                <span>${m.title} <span class="ai-tag">${(m.format || "").toUpperCase()}</span>${m.quant ? html` <span class="ai-tag ai-tag--accent">${m.quant}</span>` : ""}</span>
                <span>${formatBytes(m.size)}${info ? (m.runtime ? (m.fits ? " · fits" : " · too big") : " · no server for it") : ""}</span></div>`)}
              ${(p.agents || []).length > 0 && html`<div class="ai-pack__row"><span>${plural(p.agents.length, "agent")}: ${p.agents.map((a) => a.name).join(", ")}</span><span></span></div>`}
              ${(p.drivers || 0) > 0 && html`<div class="ai-pack__row"><span>${plural(p.drivers, "driver package")}</span><span>for the AI drivers</span></div>`}</div>
            ${p.signature === "invalid" && html`<${Notice} tone="danger">The pack changed after it was signed. It cannot be imported.</${Notice}>`}
            ${signedOnly && p.signature !== "valid" && p.signature !== "invalid" && !p.on_image && html`<${Notice} tone="warning">This server imports only packs signed by a trusted publisher. Add the publisher’s key below, or change “Signed packs” in Setup &gt; AI models.</${Notice}>`}
            ${unsure === p.path && html`<${Notice} tone="warning" title="This pack is not signed by a publisher you trust">Its files are checked against
                its checksums, but anyone could have made it. Import it only if you know where this drive came from.
              <div class="ai-pack__foot"><${Button} size="sm" variant="ghost" onClick=${() => setUnsure(null)}>Cancel</${Button}>
                <${Button} size="sm" variant="danger" icon="hard-drive-download" onClick=${() => importPack(p, true)}>Import this unsigned pack</${Button}></div></${Notice}>`}
            <div class="ai-pack__foot"><span class="ai-muted">${formatBytes(p.size)} in all</span>
              ${!info && html`<${Button} size="sm" variant="ghost" icon="search" onClick=${() => inspect(p)}>Check it</${Button}>`}
              <${Button} size="sm" variant="primary" icon="hard-drive-download" disabled=${p.signature === "invalid" || (signedOnly && p.signature !== "valid" && !p.on_image)}
                onClick=${() => importPack(p)}>Import</${Button}></div>
          </article>`;
      })}
      ${scan && !packs.length && html`<${EmptyState} icon="hard-drive" compact title="No AI pack found"
          body="Plug the drive in (or open it below), then look again."/>`}
      ${(scan?.drives || []).map((d) => html`<div class="ai-plan__file" key=${d.device}>
          <span><${Icon} name="hard-drive" size=${15}/> ${d.label} <span class="ai-muted">${d.size} · ${d.fstype}</span></span>
          <${Button} size="sm" icon="folder-open" onClick=${() => open(d)}>Open read-only</${Button}></div>`)}
      <div class="ai-row"><${Button} icon="refresh-cw" loading=${busy} onClick=${doScan}>Look again</${Button}>
        <${Button} variant="ghost" icon="shield-check" onClick=${() => setKeyOpen(!keyOpen)}>Trusted publishers (${(models.trusted_keys || []).length})</${Button}></div>
      ${keyOpen && html`<div class="ai-plan">
        ${(models.trusted_keys || []).map((k) => html`<div class="ai-pack__row" key=${k.name}><span>${k.name}</span><code class="q-mono">${(k.id || "").slice(0, 23)}…</code></div>`)}
        <div class="ai-form"><label for="ai-pub-name">Publisher</label><input id="ai-pub-name" class="q-input" value=${keyName} onInput=${(e) => setKeyName(e.target.value)}/>
          <label for="ai-pub-pem">Public key (PEM, ECDSA P-256/P-384 or RSA 3072+)</label>
          <textarea id="ai-pub-pem" class="q-input ai-textarea" placeholder="-----BEGIN PUBLIC KEY-----" value=${pem} onInput=${(e) => setPem(e.target.value)}></textarea>
          <div class="ai-pack__foot"><${Button} variant="primary" icon="shield-check" disabled=${!pem || !keyName} onClick=${addKey}>Trust this publisher</${Button}></div></div>
      </div>`}
    </div>`;
}

function HfTab({ ctx, models, ai, onStarted }) {
    const [url, setUrl] = useState("");
    const [plan, setPlan] = useState(null);
    const [msg, setMsg] = useState("");
    const [busy, setBusy] = useState(false);
    const [token, setToken] = useState("");
    const [remember, setRemember] = useState(false);
    const budget = ai.plan?.budget_gb || 0;
    if (models.links_allowed === false) {
        return html`<${Notice} tone="info" icon="lock" title="Hugging Face links are off on this server">
          ${isDod(ctx.edition) ? "This is an air-gapped DOD server: models come on USB AI packs, checked and recorded. " : ""}
          An administrator can turn links on in Setup > AI models.</${Notice}>`;
    }
    const check = async (quant) => {
        setBusy(true);
        setMsg("");
        const r = await run(ctx, "ai-models", "hf_plan", { url, quant, token: token || undefined }, { success: false });
        setBusy(false);
        if (r.values?.plan) setPlan(r.values.plan); else setPlan(null);
        if (r.ok === false) setMsg(r.message || "");
    };
    const go = async () => {
        setBusy(true);
        const r = await run(ctx, "ai-models", "add_from_hf", { url, quant: plan?.quant || undefined, token: token || undefined,
            remember_token: remember }, { success: "Download started" });
        setBusy(false);
        if (r.ok !== false) onStarted(r.values?.job);
    };
    return html`<div class="ai-stack">
      <p class="ai-muted">Paste a model page from huggingface.co. Quorate picks the file that suits this machine, downloads it
        (it carries on after a break), checks its SHA-256 and starts it.</p>
      <div class="ai-row"><label class="q-visually-hidden" for="ai-hf-url">Hugging Face link</label>
        <input id="ai-hf-url" class="q-input q-mono" placeholder="https://huggingface.co/ggml-org/gpt-oss-20b-GGUF" value=${url}
          onInput=${(e) => setUrl(e.target.value)} onKeyDown=${(e) => e.key === "Enter" && url && check()}/>
        <${Button} icon="search" loading=${busy && !plan} disabled=${!url} onClick=${() => check()}>Check</${Button}></div>
      ${msg && !plan && html`<${Notice} tone="warning">${msg}</${Notice}>`}
      ${plan && html`<div class="ai-plan">
        <div class="ai-pack__head"><span class="ai-runtime__icon"><${Icon} name=${plan.kind === "embedding" ? "search" : "sparkles"} size=${18}/></span>
          <div><p class="ai-plan__repo">${plan.repo}</p><p class="ai-pack__sub">${[KIND_LABEL[plan.kind], plan.license && `licence ${plan.license}`, plan.gated && "gated"].filter(Boolean).join(" · ")}</p></div>
          <${Badge} tone=${plan.ok ? (plan.fits ? "success" : "warning") : "danger"} icon=${plan.ok ? "circle-check" : "circle-x"}>${plan.ok ? (plan.fits ? "Fits" : "Too big") : "Not here"}</${Badge}></div>
        ${(plan.files || []).slice(0, 3).map((f) => html`<div class="ai-plan__file" key=${f.path}><code class="q-mono" title=${f.path}>${f.path}</code><span class="ai-muted">${formatBytes(f.size)}</span></div>`)}
        ${(plan.files || []).length > 3 && html`<p class="ai-muted">and ${plural(plan.files.length - 3, "more file")}</p>`}
        ${plan.need_gb && html`<${FitMeter} need=${plan.need_gb} budget=${plan.budget_gb || budget}/>`}
        <${KeyValue} items=${[["Runs on", plan.runtime_title || "-"], plan.quant && ["Quantisation", plan.quant], ["Why", plan.why], ["Name here", plan.name]]}/>
        ${(plan.options || []).length > 1 && html`<div class="ai-row" role="group" aria-label="Quantisation">${plan.options.map((o) => html`
          <button type="button" key=${o.quant} class=${cx("q-chip", o.quant === plan.quant && "is-on")} onClick=${() => check(o.quant)}
            title=${`${formatBytes(o.size)}, needs ${o.need_gb} GB`}>${o.quant} · ${formatBytes(o.size)}${o.fits ? "" : " (too big)"}</button>`)}</div>`}
        ${(plan.warnings || []).map((w, i) => html`<${Notice} key=${i} tone="warning">${w}</${Notice}>`)}
        ${(plan.gated || token) && html`<div class="ai-form"><label for="ai-hf-token">Hugging Face token (read access)</label>
          <input id="ai-hf-token" class="q-input q-mono" type="password" autocomplete="off" value=${token} onInput=${(e) => setToken(e.target.value)}/>
          <${Toggle} checked=${remember} onChange=${setRemember} label="Keep it in this server's secrets store" description="Otherwise it is used for this download only."/></div>`}
        <div class="ai-pack__foot"><${Button} variant="primary" icon="hard-drive-download" loading=${busy} disabled=${!plan.ok || (!plan.fits)}
          onClick=${go}>Download and start</${Button}></div>
      </div>`}
    </div>`;
}

function CatalogueTab({ ctx, models, onStarted }) {
    const [list, setList] = useState(null);
    useEffect(() => {
        run(ctx, "ai-models", "catalogue", {}, { success: false }).then((r) => setList((r.values && r.values.catalogue) || []));
    }, []);
    if (models.links_allowed === false) {
        return html`<${Notice} tone="info" icon="lock" title="The catalogue downloads from Hugging Face">Links are off on this server.
          The same models can come on a USB AI pack.</${Notice}>`;
    }
    const add = async (c) => {
        const r = await run(ctx, "ai-models", "add_from_catalogue", { id: c.id }, { success: "Download started" });
        if (r.ok !== false) onStarted(r.values?.job);
    };
    if (list === null) return html`<${Progress} indeterminate label="Loading the catalogue"/>`;
    return html`<div class="ai-catalogue">${list.map((c) => html`<article class="ai-cat" key=${c.id}>
        <p class="ai-cat__title">${c.title}${c.recommended && html`<${Badge} tone="accent" icon="sparkles">For this machine</${Badge}>`}
          ${c.here && html`<${Badge} tone="success" icon="check">Here</${Badge}>`}</p>
        <p class="ai-cat__about">${c.about}</p>
        <${Button} size="sm" variant=${c.recommended ? "primary" : "secondary"} icon="plus" disabled=${c.here || !c.runtime || !c.fits}
          onClick=${() => add(c)}>Add</${Button}>
        <div class="ai-cat__meta"><span class="ai-tag">${c.format.toUpperCase()}</span>${c.quant && html`<span class="ai-tag ai-tag--accent">${c.quant}</span>`}
          <span>${formatBytes(c.size)}</span><span>·</span><span>${c.runtime_title || "no server for it here"}</span><span>·</span>
          <span>${c.fits ? `needs ${c.need_gb} GB` : `too big (needs ${c.need_gb} GB)`}</span><span>·</span><span>${c.license}</span></div>
      </article>`)}</div>`;
}

function AddSheet({ ctx, ai, models, open, tab, setTab, onClose, onStarted }) {
    const tabs = [{ id: "usb", label: "USB drive", icon: "hard-drive" }, { id: "hf", label: "Hugging Face", icon: "link" },
                  { id: "catalogue", label: "Catalogue", icon: "package" }];
    return html`<${Sheet} open=${open} onClose=${onClose} title="Add a model" class="ai-sheet">
      <${Tabs} tabs=${tabs} active=${tab} onChange=${setTab} label="Where the model comes from"/>
      <${TabPanel} id="usb" active=${tab}><${UsbTab} ctx=${ctx} models=${models} onStarted=${onStarted}/></${TabPanel}>
      <${TabPanel} id="hf" active=${tab}><${HfTab} ctx=${ctx} models=${models} ai=${ai} onStarted=${onStarted}/></${TabPanel}>
      <${TabPanel} id="catalogue" active=${tab}><${CatalogueTab} ctx=${ctx} models=${models} onStarted=${onStarted}/></${TabPanel}>
    </${Sheet}>`;
}

/* ------------------------------------------------------------------------------------------------ the page */
export function Page({ ctx }) {
    const { ai, models, jobs, setJobs } = useAi(ctx);
    const hw = ctx.status?.hardware || {};
    const [adding, setAdding] = useState(false);
    const [tab, setTab] = useState("usb");
    const dod = isDod(ctx.edition);
    const enabled = ctx.status?.state?.ai?.enabled !== false && Object.keys(ai).length > 0;
    const usbPacks = ((models.usb && models.usb.packs) || []).filter((p) => !p.error && !p.on_image);
    const budget = ai.plan?.budget_gb || 0;
    const used = ai.memory?.models_gb || 0;
    const ready = ai.state === "ready";
    const rows = ai.registry || [];
    const started = (job) => {
        setAdding(false);
        if (job) setJobs([job, ...jobs.filter((j) => j.id !== job.id)]);
        ctx.refresh && ctx.refresh();
    };
    const openAdd = (t) => { setTab(t || (dod ? "usb" : "catalogue")); setAdding(true); };

    if (!enabled) {
        return html`<div class="q-page ai-page">
          <${PageHeader} eyebrow="AI" icon="sparkles" title="AI"/>
          <${Card}><${EmptyState} icon="sparkles" title="AI is not set up yet"
            body="Turn it on in Setup: Quorate picks the model servers for this machine and brings the first models and agents."
            action=${html`<${Button} variant="primary" icon="wand-sparkles" href="#/wizard/ai">Set up AI</${Button}>`}/></${Card}>
        </div>`;
    }
    return html`<div class="q-page ai-page">
      <${PageHeader} eyebrow="AI" icon="sparkles" title="AI"
        subtitle="Private models, one endpoint for every app and agent, nothing sent to an AI company."
        actions=${html`${ai.chat_url && html`<${Button} icon="external-link" href=${ai.chat_url} target="_blank" rel="noopener">Open chat</${Button}>`}
          <${Button} variant="primary" icon="plus" onClick=${() => openAdd()}>Add a model</${Button}>`}/>

      ${usbPacks.length > 0 && html`<${Notice} tone="accent" icon="hard-drive-download" title=${`AI pack on a USB drive: ${usbPacks[0].title}`}
          actions=${html`<${Button} size="sm" variant="primary" onClick=${() => openAdd("usb")}>Review and import</${Button}>`}>
        ${formatBytes(usbPacks[0].size)}${usbPacks[0].signed ? ", signed" : ", not signed"}. Nothing is installed until you import it.</${Notice}>`}

      <${Hero} ai=${ai} hw=${hw}/>

      <div class="q-stats">
        <${StatTile} label="Status" icon="activity" tone=${ready ? "success" : "warning"} value=${ready ? "Ready" : (ai.state || "Starting").replace(/^./, (c) => c.toUpperCase())}
          hint=${`${plural(rows.filter((m) => m.served).length, "model")} · ${plural((ai.agents || []).filter((a) => a.served).length, "agent")}`}/>
        <${StatTile} label="Memory for models" icon="memory-stick" tone="accent" value=${used.toFixed(0)} unit=${`of ${budget.toFixed(0)} GB`}
          progress=${budget ? used / budget : 0} hint=${ai.memory?.unified ? "Shared by the CPU and GPU" : "GPU memory"}/>
        <${StatTile} label="Default model" icon="sparkles" tone="accent" value=${ai.model || "None yet"}
          hint=${ai.embedding ? `Embeddings: ${ai.embedding}` : "Add a model to start"}/>
        <${StatTile} label="API keys" icon="key-round" tone="accent" value=${String((ai.keys || []).filter((k) => k.kind !== "service").length)}
          hint="Plus one for each app that uses AI"/>
      </div>

      <${Runtimes} ai=${ai}/>

      <div class="ai-grid">
        <div class="ai-main">
          <${Models} ctx=${ctx} ai=${ai} onAdd=${() => openAdd()}/>
          <${Agents} ctx=${ctx} ai=${ai}/>
        </div>
        <aside class="ai-side">
          <${Jobs} ctx=${ctx} jobs=${jobs}/>
          <${Endpoint} ctx=${ctx} ai=${ai}/>
          <${Hardware} ai=${ai} hw=${hw}/>
          ${dod && html`<${Card} title="Where models came from" icon="scroll-text" subtitle="Every import is recorded with who, when and the file hashes">
            ${(models.provenance || []).slice(-4).reverse().map((p, i) => html`<div class="ai-pack__row" key=${i}>
              <span>${p.action} ${p.model || p.key || ""}</span><span>${String(p.time || "").slice(0, 16).replace("T", " ")} · ${p.who || ""}</span></div>`)}
            ${!(models.provenance || []).length && html`<p class="ai-muted">Nothing imported yet.</p>`}</${Card}>`}
        </aside>
      </div>

      <${AddSheet} ctx=${ctx} ai=${ai} models=${models} open=${adding} tab=${tab} setTab=${setTab}
        onClose=${() => setAdding(false)} onStarted=${started}/>
    </div>`;
}

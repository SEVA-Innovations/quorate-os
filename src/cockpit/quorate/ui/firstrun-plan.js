/* The first-run wizard's logic, without any DOM: presets ("What is this machine for?"), the plan of steps, the
 * hardware summary, the people/device/login/credential queues (blueprint 3.9a actions run after apply), apply
 * progress per module, and the draft that makes the wizard resumable. ui/firstrun.js renders it.
 *
 * Everything reads the schema defensively: a module, field or option that is missing simply does less, so the
 * wizard works with only the core modules (A1) and grows as the wave-2 modules arrive. */
import { buildSteps, GROUP_ORDER } from "./wizard.js";
import { INPUT_TYPES, initialValues } from "./fields.js";
import { isDod } from "./theme.js";
import { gpuName, nominalGb, readStore, writeStore } from "./util.js";

/* ------------------------------------------------------------------------------------------------ modules */

/** Collections the wizard's own steps manage through actions (3.9a). A schema table with one of these keys is not
 * shown in the first run (people, logins and device passwords are added through the actions instead). */
export const MANAGED_TABLES = { identity: ["people"], logins: ["logins"], vault: ["credentials"], "remote-access": ["devices"] };

/** The schema's modules as the first run uses them: managed tables left out, locked fields read-only. */
export function prepareModules(modules = []) {
    return modules.map((m) => {
        const skip = MANAGED_TABLES[m.id] || [];
        const fields = (m.fields || []).filter((f) => !(f.type === "table" && skip.includes(f.key)))
            // the engine fixes a `locked` field to its default (core.md 2); show it so
            .map((f) => (f.locked && !f.readonly ? { ...f, readonly: true } : f));
        return { ...m, fields };
    });
}

export const byId = (modules) => Object.fromEntries((modules || []).map((m) => [m.id, m]));

export function fieldOf(module, key) {
    return ((module && module.fields) || []).find((f) => f.key === key);
}

/** Whether an optional module starts on: the schema's `enabled` (the engine's own record) first, then status.state,
 * then status.modules (some modules use their status `enabled` for something else), then `default_enabled`. */
export function initialEnabled(m, status) {
    if (!m.optional) return true;
    if (typeof m.enabled === "boolean") return m.enabled;
    const st = status?.state?.[m.id];
    if (st && typeof st.enabled === "boolean") return st.enabled;
    const sm = status?.modules?.[m.id];
    if (sm && typeof sm.enabled === "boolean") return sm.enabled;
    return !!m.default_enabled;
}

/** A module already set up on this server (its actions work now, not only after apply). */
export function moduleLive(status, id) {
    const st = status?.state?.[id];
    if (st && (st.ok === true || st.applied_at)) return st.ok !== false && st.enabled !== false;
    return !!status?.done && status?.modules?.[id]?.enabled === true;
}

/* ------------------------------------------------------------------------------------------------ steps */

const STEP_META = {
    purpose: { title: "Purpose", icon: "flag" },
    machine: { title: "This machine", icon: "cpu" },
    dod: { title: "Compliance", icon: "shield-check" },
    people: { title: "People", icon: "users" },
    devices: { title: "Devices", icon: "smartphone" },
    ai: { title: "AI", icon: "sparkles" },
};

const STEP_BLURBS = {
    Storage: "Choose where apps, files and media live. Quorate never formats a drive.",
    Connect: "How this server joins your network, and how you reach it from anywhere.",
    Apps: "Pick what runs here. You can turn anything on or off later.",
    Security: "Protection for this server. The defaults are safe; nothing here can lock you out without asking.",
    Advanced: "Fine-tuning. The defaults suit most machines.",
};
const DOD_STEP_BLURBS = {
    Storage: "Where data lives. Quorate never formats a drive; DOD mounts add nodev and nosuid.",
    Connect: "How this server joins the network, and how authorized people reach it from outside the site.",
    Apps: "CIPHER and the work services this server runs.",
};

/* where each kind of step sits; generic group steps use their group's rank */
const RANK = { purpose: 0, machine: 1, dod: 2, Basics: 3, Storage: 4, Connect: 5, People: 6, people: 6.1, devices: 6.2,
               Apps: 7, ai: 8, AI: 8.5, Security: 9, Advanced: 11 };

/**
 * The steps of the first run: [{id, kind, title, icon, blurb, modules}]. kind is purpose | machine | dod | people |
 * devices | ai | modules (a group of modules shown as cards, like U1's wizard). Steps whose module is absent are
 * left out; modules no custom step claims fall back to their group's step.
 */
export function planSteps(modules = [], edition, status) {
    const dod = isDod(edition);
    const has = (id) => modules.some((m) => m.id === id);
    const claimed = new Set();
    const take = (pred) => {
        const out = modules.filter((m) => !claimed.has(m.id) && pred(m));
        out.forEach((m) => claimed.add(m.id));
        return out;
    };
    const group = (m) => m.group || "Advanced";
    const steps = [];
    const add = (id, kind, mods, extra = {}) => steps.push({ id, kind, ...STEP_META[id], blurb: "", modules: mods, ...extra });

    add("purpose", "purpose", []);
    add("machine", "machine", take((m) => group(m) === "Basics"));
    if (dod && has("compliance")) {
        add("dod", "dod", take((m) => m.id === "compliance" || m.id === "firewall" || group(m) === "Security"),
            { title: "Compliance", blurb: "Classification, the system-use notice and the hardening that protects CUI." });
    }
    if (has("identity")) {
        add("people", "people", take((m) => m.id === "identity" || m.id === "logins" || (group(m) === "People" && m.id !== "vault")),
            { blurb: dod ? "One CAC-ready sign-in per person, with the roles they need." : "Who uses this server. Everyone gets one sign-in for every app." });
    }
    if (has("remote-access") || has("vault")) {
        add("devices", "devices", take((m) => m.id === "vault"),
            { blurb: dod ? "The computers that reach this server, and the admin passwords of the equipment around it."
                : "Your phones and laptops, and the passwords of the gear on your network." });
    }
    if (has("ai")) {
        add("ai", "ai", take((m) => group(m) === "AI" || m.id === "ai" || m.id.startsWith("ai-")),
            { blurb: dod ? "Models and agents that run on this machine, fully offline." : "Models and agents tuned to this machine. Your data stays here." });
    }
    const rest = modules.filter((m) => !claimed.has(m.id));
    for (const s of buildSteps(rest, edition)) {
        steps.push({ id: s.group.toLowerCase(), kind: "modules", title: s.title, icon: s.icon,
                     blurb: (dod && DOD_STEP_BLURBS[s.group]) || STEP_BLURBS[s.group] || s.blurb, modules: s.modules, group: s.group });
    }
    const rank = (s) => (s.kind === "modules" ? (RANK[s.group] ?? 10) : RANK[s.id]);
    return steps.map((s, i) => [s, i]).sort((a, b) => (rank(a[0]) - rank(b[0])) || (a[1] - b[1])).map(([s]) => s);
}

/* ------------------------------------------------------------------------------------------------ presets */

const CONSUMER_PRESETS = [
    { id: "family", title: "Media & family hub", icon: "film",
      lead: "Movies, shows and music for everyone at home, each with their own sign-in, on the TV and on the go.",
      modules: { share: true, "remote-access": true, vault: true, logins: true, cipher: false, fans: true },
      stacks: { media: true, arr: true, monitoring: true, network: true, games: false, "game-servers": false },
      ai: "assistant" },
    { id: "ai", title: "AI box", icon: "sparkles", forAi: true,
      lead: "Private chat, coding help and agents on this machine, tuned to its hardware. Nothing leaves your home.",
      modules: { share: false, "remote-access": true, vault: true, logins: false, cipher: false, fans: true },
      stacks: { media: false, arr: false, monitoring: true, network: false, games: false, "game-servers": false },
      ai: "max" },
    { id: "lab", title: "Home lab", subtitle: "everything", icon: "boxes",
      lead: "Every app and service Quorate has, ready to explore. Switch off what you do not use later.",
      modules: { share: true, "remote-access": true, vault: true, logins: true, cipher: true, fans: true },
      stacks: { media: true, arr: true, monitoring: true, network: true, games: true, "game-servers": true },
      ai: "max" },
    { id: "custom", title: "Custom", icon: "sliders-horizontal", custom: true,
      lead: "Start from Quorate's defaults and choose every part yourself." },
];

const DOD_PRESETS = [
    { id: "cipher", title: "CIPHER capture & analysis", icon: "audio-lines",
      lead: "Record audio and video offline and analyze it with on-device AI. Recordings stay on this server.",
      modules: { cipher: true, files: true, vault: true, logins: true, "remote-access": false },
      ai: "speech" },
    { id: "ai", title: "AI workstation", icon: "brain", forAi: true,
      lead: "Models and agents for CUI work behind one endpoint for your team, fully offline.",
      modules: { cipher: false, files: true, vault: true, logins: false, "remote-access": false },
      ai: "max" },
    { id: "files", title: "File & identity server", icon: "id-card",
      lead: "Shared folders per team and one CAC-ready sign-in for every service. AI and CIPHER stay off.",
      modules: { cipher: false, files: true, vault: true, logins: true, "remote-access": false },
      ai: "off" },
    { id: "custom", title: "Custom", icon: "sliders-horizontal", custom: true,
      lead: "Start from the hardened defaults and choose every part yourself." },
];

export function presetsFor(edition) {
    return isDod(edition) ? DOD_PRESETS : CONSUMER_PRESETS;
}

/** Hardware that makes "AI box" / "AI workstation" the natural pick. */
export function aiCapable(hw) {
    if (!hw) return false;
    if (["amd-halo", "nvidia-gb10"].includes(hw.profile)) return true;
    const vram = Number(hw.gpu_memory_gb) || 0;
    return (hw.profile === "nvidia" || hw.profile === "amd") && vram >= 16;
}

/* --- AI levels: nudge the ai module's own (hardware-aware) choices */

const KIND_WORDS = [["speech", /whisper|speech|parakeet|stt|tts|voice/i], ["embed", /embed|bge|e5-|nomic/i],
                    ["code", /coder|code/i], ["vision", /vision|vl\b|llava/i]];

/** What a model option is: {kind, size} from its metadata, else guessed from its name and help text. */
export function modelInfo(opt = {}) {
    const text = `${opt.value || ""} ${opt.label || ""}`;
    let kind = opt.kind;
    if (!kind) kind = (KIND_WORDS.find(([, re]) => re.test(text)) || ["chat"])[0];
    let size = Number(opt.size_gb);
    if (!Number.isFinite(size) || size <= 0) {
        const m = String(opt.help || "").match(/(\d+(?:\.\d+)?)\s*GB/i);
        if (m) size = Number(m[1]);
        else {
            const b = text.match(/(\d+(?:\.\d+)?)\s*b\b/i);
            size = b ? Math.round(Number(b[1]) * 0.6 * 10) / 10 : NaN;
        }
    }
    return { kind, size: Number.isFinite(size) ? size : null };
}

/** The model ids an AI level picks from a models multiselect (null: leave the module's default). */
export function pickModels(field, level) {
    const opts = (field?.options || []).filter((o) => !o.disabled && o.fits !== false);
    if (!opts.length) return null;
    const info = opts.map((o) => ({ o, ...modelInfo(o) }));
    const chat = info.filter((x) => x.kind === "chat" || x.kind === "code").sort((a, b) => (b.size ?? 0) - (a.size ?? 0));
    const embed = info.filter((x) => x.kind === "embed").map((x) => x.o.value);
    const speech = info.filter((x) => x.kind === "speech").map((x) => x.o.value);
    const talk = chat.filter((x) => x.kind === "chat");
    const pool = talk.length ? talk : chat;
    const assistant = pool.find((x) => x.size !== null && x.size <= 24) || pool[pool.length - 1];
    switch (level) {
    case "max": return info.filter((x) => x.o.recommended !== false).map((x) => x.o.value);
    case "assistant": return [...(assistant ? [assistant.o.value] : []), ...embed];
    case "speech": return [...speech, ...(assistant ? [assistant.o.value] : []), ...embed];
    case "off": return [];
    default: return null;
    }
}

function aiPatch(module, level, patch) {
    if (!module || !level) return;
    const v = {};
    if (module.optional) patch.enabled[module.id] = level !== "off";
    const models = fieldOf(module, "models");
    if (models && models.type === "multiselect") {
        const picked = pickModels(models, level);
        if (picked && (picked.length || !models.required)) v.models = picked;
    }
    const agents = fieldOf(module, "agents");
    if (agents && agents.type === "toggle" && !agents.locked) v.agents = level === "max" || level === "speech";
    if (agents && agents.type === "multiselect") {
        const all = (agents.options || []).filter((o) => !o.disabled).map((o) => o.value);
        v.agents = level === "max" ? all : level === "off" ? [] : (agents.options || []).filter((o) => o.recommended).map((o) => o.value);
    }
    const speech = fieldOf(module, "npu_speech");
    if (speech && speech.type === "toggle") v.npu_speech = level !== "off" && level !== "assistant" ? true : !!speech.default;
    // S3's real module: the starter models are chosen by the module for the hardware; a level only turns them on/off
    const npu = fieldOf(module, "npu");
    if (npu && npu.type === "toggle" && !npu.locked) v.npu = level === "speech" || level === "max" ? true : !!npu.default;
    const starter = fieldOf(module, "starter");
    if (starter && starter.type === "toggle" && !starter.locked && level === "off") v.starter = false;
    if (Object.keys(v).length) patch.values[module.id] = { ...(patch.values[module.id] || {}), ...v };
}

/** {enabled: {id: bool}, values: {id: {key: value}}} that a preset sets on these modules (only what exists). */
export function presetPatch(preset, modules) {
    const patch = { enabled: {}, values: {} };
    if (!preset || preset.custom) return patch;
    const mods = byId(modules);
    for (const [id, on] of Object.entries(preset.modules || {})) {
        if (mods[id] && mods[id].optional) patch.enabled[id] = on;
    }
    if (preset.stacks) {
        for (const m of modules) {
            for (const f of m.fields || []) {
                if (f.type === "toggle" && f.stack && !f.locked && f.key in preset.stacks) {
                    patch.values[m.id] = { ...(patch.values[m.id] || {}), [f.key]: preset.stacks[f.key] };
                }
                if (f.type === "multiselect" && (m.id === "stacks" || m.id === "apps" || f.key === "stacks") &&
                    (f.options || []).some((o) => o.value in preset.stacks)) {
                    const on = (f.options || []).filter((o) => preset.stacks[o.value] === true || (!(o.value in preset.stacks) && o.default))
                        .map((o) => o.value);
                    patch.values[m.id] = { ...(patch.values[m.id] || {}), [f.key]: on };
                }
            }
        }
    }
    aiPatch(mods.ai, preset.ai, patch);
    return patch;
}

/**
 * The state after choosing a preset. Every key any preset of this edition touches is reset to `base` (the state
 * before any preset) and then set by the chosen one, so switching presets never piles up; keys no preset touches
 * keep what the person chose.
 */
export function applyPreset(presetId, { modules, edition, base, enabled, values }) {
    const presets = presetsFor(edition);
    const touched = { enabled: new Set(), values: {} };
    for (const p of presets) {
        const pt = presetPatch(p, modules);
        Object.keys(pt.enabled).forEach((id) => touched.enabled.add(id));
        for (const [id, vals] of Object.entries(pt.values)) {
            touched.values[id] = touched.values[id] || new Set();
            Object.keys(vals).forEach((k) => touched.values[id].add(k));
        }
    }
    const chosen = presetPatch(presets.find((p) => p.id === presetId), modules);
    const nextEnabled = { ...enabled };
    for (const id of touched.enabled) nextEnabled[id] = id in chosen.enabled ? chosen.enabled[id] : base.enabled[id];
    const nextValues = { ...values };
    for (const [id, keys] of Object.entries(touched.values)) {
        const mod = { ...(nextValues[id] || {}) };
        for (const k of keys) {
            const v = chosen.values[id] && k in chosen.values[id] ? chosen.values[id][k] : (base.values[id] || {})[k];
            mod[k] = Array.isArray(v) ? [...v] : v;
        }
        nextValues[id] = mod;
    }
    return { enabled: nextEnabled, values: nextValues };
}

const SHORT = {
    media: "Plex & Jellyfin", arr: "Downloads", monitoring: "Health checks", network: "Ad blocking", games: "Games",
    "game-servers": "Game servers", share: "File share", "remote-access": "Remote access", logins: "TV logins",
    cipher: "CIPHER", files: "Team folders", vault: "Device vault", fans: "Quiet fans",
};

/** What a preset does here, in words: {on: [labels], off: [labels], apps: [labels], ai: text}. "off" lists only
 * modules that would otherwise be on; quiet housekeeping (vault, fans) is left out of the chips. */
export function presetEffect(preset, modules) {
    const out = { on: [], off: [], apps: [], ai: null };
    if (!preset || preset.custom) return out;
    const mods = byId(modules);
    const pt = presetPatch(preset, modules);
    for (const [id, on] of Object.entries(pt.enabled)) {
        if (id === "ai" || id === "vault" || id === "fans") continue;
        const label = SHORT[id] || mods[id].title || id;
        if (on && !mods[id].default_enabled) out.on.push(label);
        if (!on && mods[id].default_enabled) out.off.push(label);
        if (on && mods[id].default_enabled && (id === "remote-access" || id === "files" || id === "cipher")) out.on.push(label);
    }
    for (const m of modules) {
        for (const f of m.fields || []) {
            const v = pt.values[m.id]?.[f.key];
            if (f.type === "toggle" && f.stack && v === true) out.apps.push(SHORT[f.key] || f.label || f.key);
            if (f.type === "multiselect" && Array.isArray(v) && (m.id === "stacks" || m.id === "apps" || f.key === "stacks")) {
                for (const o of f.options || []) if (v.includes(o.value)) out.apps.push(SHORT[o.value] || o.label);
            }
        }
    }
    if (mods.ai && preset.ai) {
        out.ai = { max: "The biggest AI models", assistant: "A chat assistant", speech: "Speech to text and chat", off: null }[preset.ai] || null;
    }
    return out;
}

/* ------------------------------------------------------------------------------------------------ hardware */

const PROFILE_NAMES = {
    "amd-halo": "AMD Ryzen AI Max (Strix Halo)", "nvidia-gb10": "NVIDIA GB10 Grace Blackwell", nvidia: "NVIDIA graphics",
    amd: "AMD graphics", cpu: "Processor only",
};

export function profileName(hw) {
    if (!hw) return "";
    if (hw.profile === "amd-halo" && /4\d\d/.test(hw.machine || hw.cpu_model || "")) return "AMD Ryzen AI Max PRO (Gorgon Halo)";
    return PROFILE_NAMES[hw.profile] || "";
}

/** The GPUs worth naming: integrated Intel graphics next to a real GPU are left out (they do no AI work). */
const gpuNames = (hw) => {
    const all = (hw?.gpus || []).filter(Boolean);
    const real = all.filter((g) => typeof g === "string" || g.vendor !== "intel");
    return [...new Set((real.length ? real : all).map((g) => gpuName(g, hw)).filter(Boolean))];
};
const memGb = (hw) => nominalGb(hw?.memory_gb);

/** "AMD RYZEN AI MAX+ 395 w/ Radeon 8060S" -> "Ryzen AI Max+ 395"; "12th Gen Intel(R) Core(TM) i7-12700K" -> "Core i7-12700K". */
export function cpuName(cpu) {
    let s = String(cpu || "").replace(/\s+w\/\s.*$/i, "").replace(/\((R|TM)\)/gi, "").replace(/^\d+(st|nd|rd|th) Gen\s+/i, "")
        .replace(/^(AMD|Intel)\s+/i, "").replace(/\s+/g, " ").trim();
    if (s === s.toUpperCase()) s = s.toLowerCase().replace(/\b([a-z])/g, (c) => c.toUpperCase()).replace(/\bAi\b/g, "AI").replace(/\bPro\b/g, "PRO");
    return s;
}

/** One line: "Ryzen AI Max+ 395 · Radeon 8060S · NPU · 128 GB unified memory". */
export function hardwareLine(hw) {
    if (!hw) return "";
    return [hw.machine || cpuName(hw.cpu_model), ...gpuNames(hw), hw.npu && "NPU",
            hw.memory_gb && `${memGb(hw)} GB ${hw.unified_memory ? "unified memory" : "memory"}`]
        .filter(Boolean).join(" · ");
}

/** Tiles for the hardware screen: [{id, icon, label, value, detail}]. */
export function hardwareFacts(hw) {
    if (!hw) return [];
    const out = [];
    const cpu = hw.cpu_model || hw.machine;
    if (cpu) out.push({ id: "cpu", icon: "cpu", label: "Processor", value: cpuName(cpu),
                        detail: [(hw.cores || hw.cpu_cores) && `${hw.cores || hw.cpu_cores} threads`, hw.arch].filter(Boolean).join(" · ") });
    const gpus = gpuNames(hw);
    if (gpus.length) {
        out.push({ id: "gpu", icon: "monitor", label: "Graphics", value: gpus.join(", "),
                   detail: [hw.gfx, hw.gpu_memory_gb && !hw.unified_memory && `${hw.gpu_memory_gb} GB`].filter(Boolean).join(" · ") });
    }
    if (hw.npu) out.push({ id: "npu", icon: "brain", label: "AI engine", value: hw.npu_name ? `${hw.npu_name} NPU` : hw.profile === "amd-halo" ? "XDNA 2 NPU" : "NPU",
                           detail: "Low-power speech and small models" });
    if (hw.memory_gb) {
        out.push({ id: "memory", icon: "memory-stick", label: "Memory", value: `${memGb(hw)} GB`,
                   detail: hw.unified_memory ? "Unified: shared by the processor and graphics" : "" });
    }
    return out;
}

const RUNTIME_GUESS = {
    "amd-halo": { name: "Lemonade", detail: "ROCm and Vulkan on the Radeon GPU, the NPU for speech; vLLM for the largest models" },
    "nvidia-gb10": { name: "vLLM", detail: "CUDA on the Blackwell GPU with the full unified memory" },
    nvidia: { name: "vLLM", detail: "CUDA on the NVIDIA GPU; llama.cpp for models larger than its memory" },
    amd: { name: "llama.cpp", detail: "Vulkan or ROCm on the AMD GPU" },
    cpu: { name: "llama.cpp", detail: "On the processor: small models only" },
};

/**
 * What Quorate does with the hardware: {runtime: {name, detail, source}, drivers: [{name, state, detail}],
 * gpuMemory, video}. From the ai and ai-drivers modules when they say, else a plain guess from the profile.
 */
export function machinePlan(hw, status, modules, values) {
    const mods = byId(modules);
    const ai = mods.ai;
    const aiStatus = status?.modules?.ai || {};
    let runtime = null;
    const rtField = fieldOf(ai, "runtime");
    if (rtField && rtField.options) {
        const v = values?.ai?.runtime ?? rtField.value ?? rtField.default;
        const o = rtField.options.find((x) => x.value === v);
        if (o && v !== "auto") runtime = { name: o.label, detail: o.help || "", source: "module" };
        else if (o && aiStatus.runtime) runtime = null;
    }
    const aiPlan = aiStatus.plan && Array.isArray(aiStatus.plan.runtimes) ? aiStatus.plan : null;
    if (!runtime && aiPlan && aiPlan.runtimes.length) {
        const on = aiPlan.runtimes.filter((r) => r.on !== false);
        const main = on[0] || aiPlan.runtimes[0];
        runtime = { name: on.map((r) => r.title).join(" + ") || main.title, detail: main.engine || main.why || "", source: "module",
                    runtimes: on };
    }
    if (!runtime && aiStatus.runtime) {
        const r = aiStatus.runtime;
        runtime = typeof r === "string" ? { name: r, detail: aiStatus.runtime_detail || "", source: "module" }
            : { name: r.name || r.label, detail: r.reason || r.detail || "", source: "module" };
    }
    if (!runtime && ai && hw) runtime = { ...(RUNTIME_GUESS[hw.profile] || RUNTIME_GUESS.cpu), source: "guess" };

    let drivers = [];
    const dstat = status?.modules?.["ai-drivers"];
    const comps = dstat && dstat.plan && Array.isArray(dstat.plan.components) ? dstat.plan.components : null;
    if (comps) {
        drivers = comps.filter((c) => c.needed !== false).map((c) => ({ id: c.id, name: c.title || c.id, state: c.state || "unknown",
                                                                         detail: c.what || "" }));
    } else if (dstat && Array.isArray(dstat.drivers)) {
        drivers = dstat.drivers.map((d) => ({ name: d.name || d.id, state: d.state || "unknown",
                                              detail: d.detail || d.note || [d.version, d.source && `from ${sourceWord(d.source)}`].filter(Boolean).join(" · ") }));
    } else if (hw) {
        const g = status?.modules?.gpu || {};
        const gp = status?.gpus || g.gpus || {};
        if (hw.profile === "nvidia" || hw.profile === "nvidia-gb10") {
            const ok = hw.nvidia_driver ?? gp.nvidia_driver ?? g.driver;
            drivers.push({ name: "NVIDIA driver", state: ok ? "ready" : hw.profile === "nvidia-gb10" ? "ready" : "missing",
                           detail: ok || hw.profile === "nvidia-gb10" ? "" : "Installed from Advanced > Graphics" });
        }
        if (hw.profile === "amd-halo" || hw.profile === "amd") {
            drivers.push({ name: "amdgpu", state: "ready", detail: hw.gfx ? `GPU target ${hw.gfx}` : "" });
            if ("kfd" in hw) drivers.push({ name: "ROCm compute", state: hw.kfd ? "ready" : "missing", detail: hw.kfd ? "" : "Not set up yet" });
            if (hw.npu) drivers.push({ name: "NPU (amdxdna)", state: "ready", detail: "" });
        }
    }
    const gm = fieldOf(ai, "gpu_memory_gb");
    const gpuMemory = gm ? Number(values?.ai?.gpu_memory_gb ?? gm.default) || null
        : aiPlan && aiPlan.budget_gb ? Number(aiPlan.budget_gb) : (hw?.unified_memory ? hw?.gpu_memory_gb : null);
    return { runtime, drivers, gpuMemory, notes: (aiPlan && aiPlan.notes) || [], video: !!(hw && (hw.dri || hw.profile !== "cpu")) };
}

function sourceWord(s) {
    return { online: "the internet", pack: "the offline driver pack", usb: "a USB drive", image: "the install image" }[s] || s;
}

export const DRIVER_STATES = {
    ready: ["success", "Ready"], installed: ["success", "Ready"], will_install: ["accent", "Installed during setup"],
    available: ["accent", "Installed during setup"], missing: ["accent", "Installed during setup"], unavailable: ["neutral", "Not available"],
    update: ["accent", "Updated during setup"], blocked: ["warning", "Needs attention"], manual: ["neutral", "From the system"],
    unknown: ["neutral", "Checked during setup"],
};

/* ------------------------------------------------------------------------------------------------ people */

export const GROUP_LABELS = {
    "quorate-admins": "Administrators", "quorate-users": "Everyone", media: "Media", family: "Family", guests: "Guests",
    "cipher-operators": "CIPHER operators", "cipher-analysts": "CIPHER analysts", "cui-users": "CUI users", auditors: "Auditors",
};

const DEFAULT_GROUPS = {
    consumer: ["quorate-admins", "quorate-users", "family", "media", "guests"],
    dod: ["quorate-admins", "quorate-users", "cipher-operators", "cipher-analysts", "cui-users", "auditors"],
};

const ROLES = {
    consumer: [
        { id: "family", label: "Family", icon: "house", groups: ["quorate-users", "family", "media"], help: "Media, files and the family apps" },
        { id: "guest", label: "Guest", icon: "user-round", groups: ["guests", "media"], help: "Watch and listen, nothing else" },
        { id: "admin", label: "Administrator", icon: "shield-check", groups: ["quorate-admins", "quorate-users", "family", "media"], help: "Can change how this server is set up" },
    ],
    dod: [
        { id: "analyst", label: "Analyst", icon: "search", groups: ["quorate-users", "cui-users", "cipher-analysts"], help: "Reviews and analyzes recordings and files", cipher: true },
        { id: "operator", label: "Operator", icon: "mic", groups: ["quorate-users", "cui-users", "cipher-operators"], help: "Runs capture with CIPHER", cipher: true },
        { id: "user", label: "CUI user", icon: "user-round", groups: ["quorate-users", "cui-users"], help: "Files and services; no CIPHER" },
        { id: "auditor", label: "Auditor", icon: "clipboard-check", groups: ["quorate-users", "auditors"], help: "Reads audit records and evidence" },
        { id: "admin", label: "Administrator", icon: "shield-check", groups: ["quorate-admins", "quorate-users", "cui-users"], help: "Changes how this server is set up" },
    ],
};

/** The groups people can join: from the identity module (schema field `groups` or status), else blueprint 3.8. */
export function availableGroups(identity, status, edition) {
    const f = fieldOf(identity, "groups");
    if (f && f.options) return f.options.map((o) => o.value);
    const st = status?.modules?.identity?.groups;
    if (Array.isArray(st) && st.length) return st.map((g) => (typeof g === "string" ? g : g.id || g.name));
    return DEFAULT_GROUPS[isDod(edition) ? "dod" : "consumer"];
}

export function groupLabel(g, identity) {
    const f = fieldOf(identity, "groups");
    const o = f && (f.options || []).find((x) => x.value === g);
    return (o && o.label) || GROUP_LABELS[g] || g;
}

/** Roles shown as simple choices; their groups are narrowed to the groups this server has. */
export function rolesFor(edition, groups, { cipher = true } = {}) {
    const have = new Set(groups);
    return ROLES[isDod(edition) ? "dod" : "consumer"]
        .filter((r) => cipher || !r.cipher)
        .map((r) => ({ ...r, groups: r.groups.filter((g) => have.has(g)) }))
        .filter((r) => r.groups.length);
}

export function roleOf(groups, roles) {
    const key = [...(groups || [])].sort().join(",");
    return roles.find((r) => [...r.groups].sort().join(",") === key) || null;
}

/** "Aroha Ngata" -> "aroha"; taken -> "aroha.n", then "aroha2". */
export function usernameFrom(name, taken = []) {
    const clean = String(name || "").normalize("NFKD").replace(/[̀-ͯ]/g, "").toLowerCase();
    const parts = clean.split(/[^a-z0-9]+/).filter(Boolean);
    if (!parts.length) return "";
    // "A. Chen" -> "achen": an initial alone is not a name
    let base = parts[0].length === 1 && parts[1] ? `${parts[0]}${parts[1]}` : parts[0];
    base = base.replace(/^[0-9]+/, "") || `user${parts[0]}`;
    base = base.slice(0, 24);
    const used = new Set(taken.map((t) => String(t).toLowerCase()));
    if (!used.has(base)) return base;
    if (parts[1] && parts[0].length > 1) {
        const alt = `${base}.${parts[1][0]}`;
        if (!used.has(alt)) return alt;
    }
    for (let i = 2; i < 100; i++) if (!used.has(`${base}${i}`)) return `${base}${i}`;
    return base;
}

export const USERNAME_RE = /^[a-z_][a-z0-9_.-]{0,31}$/;

/* ------------------------------------------------------------------------------------------------ queues */

/** The four queues and the action each item runs after apply (blueprint 3.9a). */
export const QUEUES = {
    people: { module: "identity", action: "add_person", again: "reset_person" },
    logins: { module: "logins", action: "add_login" },
    devices: { module: "remote-access", action: "enroll_device", again: "enroll_device" },
    creds: { module: "vault", action: "add_device_credential" },
    models: { module: "ai-models" },
};

export const DEVICE_KINDS = [
    { value: "phone", label: "Phone", icon: "smartphone" }, { value: "laptop", label: "Laptop", icon: "laptop" },
    { value: "tv", label: "TV", icon: "tv" }, { value: "server", label: "Computer", icon: "monitor" },
    { value: "other", label: "Other", icon: "package" },
];
export const LOGIN_KINDS = [
    { value: "tv", label: "TV", icon: "tv", help: "Sign a TV in to the media apps" },
    { value: "kiosk", label: "Wall tablet", icon: "layout-dashboard", help: "A screen that shows the dashboard" },
    { value: "capture", label: "Capture station", icon: "mic", help: "Records into CIPHER", cipher: true },
    { value: "service", label: "Service", icon: "settings-2", help: "A script or backup job" },
];
export const CRED_KINDS = [
    { value: "router", label: "Router", icon: "router" }, { value: "camera", label: "Camera", icon: "video" },
    { value: "switch", label: "Switch", icon: "ethernet-port" }, { value: "printer", label: "Printer", icon: "file-text" },
    { value: "nas", label: "Storage box", icon: "hard-drive" }, { value: "other", label: "Other", icon: "package" },
];

export function kindOf(list, value) {
    return list.find((k) => k.value === value) || list[list.length - 1];
}

let seq = 0;
export function newId(prefix) {
    seq += 1;
    return `${prefix}-${Date.now().toString(36)}-${seq}`;
}

/** Icons for modules U1's MODULE_ICONS does not know yet. */
export const FR_ICONS = { "ai-drivers": "package", "ai-models": "package", "ai-devices": "server", files: "folder-open",
                          gpu: "cpu", logins: "key-round" };

export function emptyQueue() {
    return { people: [], logins: [], devices: [], creds: [], models: [] };
}

/** The payload an item sends (3.9a); only the documented keys. */
export function actionPayload(kind, item) {
    switch (kind) {
    case "people": return { username: item.username, name: item.name, email: item.email || "", groups: item.groups || [] };
    case "logins": return { name: item.name, kind: item.kind, apps: item.apps || [] };
    case "devices": return { owner: item.owner, name: item.name, kind: item.kind };
    case "creds": return { name: item.name, kind: item.kind, address: item.address || "", username: item.username || "" };
    case "models": return item.url ? { url: item.url } : {};
    default: return {};
    }
}

/** [{kind, item, module, action}] still to run: pending or failed items whose module is set up and on. */
export function pendingActions(queue, enabledNow) {
    const out = [];
    for (const [kind, def] of Object.entries(QUEUES)) {
        for (const item of queue[kind] || []) {
            if (item.state === "done") continue;
            const module = def.module;
            if (enabledNow && enabledNow[module] === false) continue;
            const action = kind === "models" ? (item.url ? "add_from_hf" : "import_pack") : def.action;
            out.push({ kind, item, module, action });
        }
    }
    return out;
}

/** Run one queued item's action(s). A USB item looks for Quorate AI packs (`scan_usb`) and imports each one found
 * (`import_pack {path}`); everything else is one 3.9a action. Resolves to the result to show; throws on failure. */
export async function runQueued(api, kind, module, action, item, payload) {
    if (kind === "models" && !item.url) {
        const scan = (await api.action(module, "scan_usb", {})) || {};
        if (scan.ok === false) throw new Error(scan.message || "Could not look at the USB drives.");
        const packs = ((scan.values && scan.values.packs) || []).filter((pk) => pk && pk.path && !pk.error);
        if (!packs.length) throw new Error("No Quorate AI pack on a USB drive. Plug one in and try again.");
        const names = [];
        const unsure = [];
        for (const pk of packs) {
            const r = (await api.action(module, "import_pack", { path: pk.path })) || {};
            // an unsigned pack needs the administrator's own yes on the AI page (R1-001): the others still come in
            if (r.ok === false && r.values && r.values.needs_confirm) { unsure.push(pk.title || pk.id || pk.path); continue; }
            if (r.ok === false) throw new Error(r.message || `Could not import ${pk.title || pk.path}.`);
            names.push(pk.title || pk.id || pk.path);
        }
        if (unsure.length) {
            throw new Error(`${unsure.join(", ")} ${unsure.length === 1 ? "is" : "are"} not signed by a publisher this server trusts. `
                + `${names.length ? `Importing ${names.join(", ")}; ` : ""}import the unsigned one${unsure.length === 1 ? "" : "s"} on the AI page, where you can confirm it.`);
        }
        return { ok: true, message: `Importing ${names.join(", ")}. Follow it on the AI page.` };
    }
    const res = (await api.action(module, action, payload)) || {};
    if (res.ok === false) throw new Error(res.message || "It did not work.");
    return res;
}

/** Draft-safe copy of the queue: no secrets, links or codes (an invite link is a credential). Only the fields an
 * item was made from are kept; a model's Hugging Face link is a public address, so it stays. */
export function queueForDraft(queue) {
    const KEEP = { people: ["username", "name", "email", "groups"], logins: ["name", "kind", "apps"], devices: ["owner", "name", "kind"],
                   creds: ["name", "kind", "address", "username"], models: ["name", "url"] };
    const out = {};
    for (const [k, items] of Object.entries(queue || {})) {
        out[k] = (items || []).map((item) => {
            const keep = { id: item.id, state: item.state === "running" ? "pending" : item.state, error: item.error };
            for (const key of KEEP[k] || ["name"]) if (key in item) keep[key] = item[key];
            return keep;
        });
    }
    return out;
}

/** A Hugging Face model link or "org/model" -> normalised https URL, or null. */
export function normalizeHfLink(text) {
    const s = String(text || "").trim();
    if (!s) return null;
    const short = s.match(/^([A-Za-z0-9][\w.-]{0,95})\/([\w.-]{1,96})$/);
    if (short) return `https://huggingface.co/${short[1]}/${short[2]}`;
    let u;
    try { u = new URL(s); } catch (e) { return null; }
    if (u.protocol !== "https:" && u.protocol !== "http:") return null;
    if (!/^(www\.)?(huggingface\.co|hf\.co)$/.test(u.hostname)) return null;
    const parts = u.pathname.split("/").filter(Boolean);
    if (parts.length < 2) return null;
    return `https://huggingface.co/${parts.slice(0, parts[0] === "datasets" ? 3 : 2).join("/")}`;
}

/* ------------------------------------------------------------------------------------------------ apply */

/** The modules an apply runs, in the engine's order (requirements first, then `order`), as [{id, title, icon}]. */
export function applyPlan(modules, enabled) {
    const on = modules.filter((m) => !m.optional || enabled[m.id] !== false);
    const ids = new Set(on.map((m) => m.id));
    const sorted = on.slice().sort((a, b) => ((a.order ?? 50) - (b.order ?? 50)) || a.id.localeCompare(b.id));
    const out = [];
    const seen = new Set();
    const visit = (m, depth = 0) => {
        if (seen.has(m.id) || depth > 20) return;
        for (const r of m.requires || []) {
            const req = sorted.find((x) => x.id === r);
            if (req && ids.has(r)) visit(req, depth + 1);
        }
        seen.add(m.id);
        out.push(m);
    };
    sorted.forEach((m) => visit(m));
    return out.map((m) => ({ id: m.id, title: m.title || m.id, icon: m.icon }));
}

/**
 * Per-module progress from the apply lines. The engine says "» <Module title>" when a module starts,
 * "! <Title>: <problem>" when it fails and "! Skipped <Title>: ..." when a requirement failed; other lines belong to
 * the module that is running. -> {rows: [{id, title, state, detail, problems, error}], final}
 * state: waiting | active | done | failed | skipped
 */
export function moduleProgress(lines, plan) {
    const rows = plan.map((p) => ({ ...p, state: "waiting", detail: "", problems: [], error: "" }));
    const byTitle = new Map(rows.map((r) => [String(r.title).toLowerCase(), r]));
    const find = (text) => {
        const t = String(text).trim().toLowerCase();
        if (byTitle.has(t)) return byTitle.get(t);
        const i = t.indexOf(":");
        return i > 0 ? byTitle.get(t.slice(0, i).trim()) : undefined;
    };
    let cur = null;
    let final = null;
    const finish = (r) => { if (r && r.state === "active") r.state = "done"; };
    for (const raw of lines) {
        const line = String(raw).trim();
        if (!line) continue;
        if (line === "DONE" || line === "FAILED") { final = line === "DONE" ? "done" : "failed"; continue; }
        const mark = line[0];
        const text = line.slice(1).trim();
        if (mark === "»") {
            const r = byTitle.get(text.toLowerCase());
            if (r) {
                finish(cur);
                cur = r;
                r.state = "active";
                r.detail = "";
                continue;
            }
            const sw = find(text);
            if (sw && /switching off/i.test(text)) { finish(cur); cur = sw; sw.state = "active"; sw.detail = "Switching off"; continue; }
            if (cur) cur.detail = text;
            continue;
        }
        if (mark === "!") {
            const sk = text.match(/^Skipped (.+?):\s*(.*)$/);
            if (sk && byTitle.has(sk[1].toLowerCase())) {
                const r = byTitle.get(sk[1].toLowerCase());
                r.state = "skipped";
                r.error = sk[2];
                continue;
            }
            const r = find(text);
            if (r && (r === cur || r.state === "active" || r.state === "waiting")) {
                r.state = "failed";
                r.error = text.slice(text.indexOf(":") + 1).trim();
                if (r === cur) cur = null;
                continue;
            }
            if (cur) cur.problems.push(text);
            else if (rows.length) rows[rows.length - 1].problems.push(text);
            continue;
        }
        if (cur) cur.detail = mark === "·" ? text : line;
    }
    if (final) {
        // a module that fails says so ("! Title: ..."); FAILED with no such line means the one running broke
        const blamed = rows.some((r) => r.state === "failed" || r.state === "skipped");
        for (const r of rows) {
            if (r.state === "active") r.state = final === "done" || blamed ? "done" : "failed";
            if (r.state === "waiting") r.state = final === "done" ? "done" : "skipped";
        }
    }
    return { rows, final };
}

/** Rows of a later run (a retry) replace the same modules' rows of the first. */
export function mergeRuns(runs, plan) {
    let rows = plan.map((p) => ({ ...p, state: "waiting", detail: "", problems: [], error: "" }));
    let final = null;
    for (const run of runs) {
        const pr = moduleProgress(run.lines, run.plan || plan);
        const only = run.only ? new Set(run.only) : null;
        rows = rows.map((r) => {
            const n = pr.rows.find((x) => x.id === r.id);
            if (!n) return r;
            if (only && !only.has(r.id) && n.state === "waiting") return r;
            if (only && !only.has(r.id) && n.state === "skipped" && pr.final) return r;
            return n;
        });
        final = pr.final;
    }
    if (final) {
        const anyBad = rows.some((r) => r.state === "failed" || r.state === "skipped");
        final = anyBad ? "failed" : "done";
    }
    return { rows, final };
}

/** Use the server's own record after an apply: status.state[id].ok/error is the truth for each module. */
export function reconcile(rows, status) {
    const st = status?.state;
    if (!st) return rows;
    return rows.map((r) => {
        const s = st[r.id];
        if (!s || s.ok === null || s.ok === undefined) return r;
        if (s.ok === true && (r.state === "failed" || r.state === "skipped")) return { ...r, state: "done", error: "" };
        if (s.ok === false && r.state !== "failed") return { ...r, state: "failed", error: s.error || r.error };
        return r;
    });
}

/** Modules to run again for these failed ones: each failed module plus those skipped because of it. */
export function retrySet(rows, modules, ids) {
    const want = new Set(ids);
    const mods = byId(modules);
    let grew = true;
    while (grew) {
        grew = false;
        for (const r of rows) {
            if (want.has(r.id) || r.state !== "skipped") continue;
            if ((mods[r.id]?.requires || []).some((q) => want.has(q))) { want.add(r.id); grew = true; }
        }
    }
    return rows.map((r) => r.id).filter((id) => want.has(id));
}

/* ------------------------------------------------------------------------------------------------ review */

const OUTCOMES = [
    { id: "server", title: "This server", icon: "server", modules: ["system", "gateway", "network"] },
    { id: "compliance", title: "Classification and compliance", icon: "shield-check", modules: ["compliance"], dod: true },
    { id: "files", title: "Your files", icon: "hard-drive", modules: ["storage", "share", "files"] },
    { id: "apps", title: "Apps that will run", icon: "layout-grid", modules: ["stacks", "apps", "cipher"] },
    { id: "ai", title: "AI on this machine", icon: "sparkles", modules: ["ai", "ai-models", "ai-drivers", "ai-devices", "gpu"] },
    { id: "people", title: "People who get an invite", icon: "users", modules: ["identity", "logins"] },
    { id: "devices", title: "Devices that get a code", icon: "smartphone", modules: ["remote-access", "vault"] },
    { id: "protection", title: "Protection and upkeep", icon: "shield", modules: ["firewall", "compliance", "updates", "fans"] },
];

/** Review cards grouped by what will happen: [{id, title, icon, stepId, modules: [module]}]; other modules last. */
export function outcomes(modules, steps, edition) {
    const dod = isDod(edition);
    const placed = new Set();
    const stepOf = (id) => (steps.find((s) => s.modules.some((m) => m.id === id)) || {}).id;
    const out = [];
    for (const o of OUTCOMES) {
        if (o.dod && !dod) continue;
        const mods = o.modules.map((id) => modules.find((m) => m.id === id)).filter((m) => m && !placed.has(m.id));
        mods.forEach((m) => placed.add(m.id));
        if (mods.length || o.id === "people" || o.id === "devices") out.push({ ...o, modules: mods, stepId: mods[0] ? stepOf(mods[0].id) : o.id });
    }
    const rest = modules.filter((m) => !placed.has(m.id));
    if (rest.length) out.push({ id: "other", title: "Other settings", icon: "settings", modules: rest, stepId: stepOf(rest[0].id) });
    return out;
}

/* ------------------------------------------------------------------------------------------------ drafts */

export const DRAFT_VERSION = 1;
export function draftKey(edition) {
    return `quorate.firstrun.${edition || "x"}`;
}

/** The saved draft (localStorage, so it survives closing the browser), or null. */
export function loadDraft(edition) {
    const d = readStore(draftKey(edition), null);
    return d && d.v === DRAFT_VERSION ? d : null;
}

export function saveDraft(edition, draft) {
    writeStore(draftKey(edition), { ...draft, v: DRAFT_VERSION, saved_at: Date.now() });
}

export function clearDraft(edition) {
    writeStore(draftKey(edition), undefined);
}

/** Values safe to keep in the browser: input fields only, no passwords (or their confirmations). */
export function draftValues(modules, values) {
    const out = {};
    for (const m of modules) {
        const v = { ...(values[m.id] || {}) };
        for (const f of m.fields || []) {
            if (f.type === "password") { delete v[f.key]; delete v[`${f.key}__confirm`]; }
            else if (!INPUT_TYPES.has(f.type)) delete v[f.key];
            if (f.type === "table") {
                v[f.key] = (v[f.key] || []).map((r) => {
                    const row = { ...r };
                    for (const c of f.columns || []) if (c.type === "password") delete row[c.key];
                    return row;
                });
            }
        }
        out[m.id] = v;
    }
    return out;
}

/** The starting values of every module (schema values/defaults), as U1's wizard makes them. */
export function startValues(modules) {
    return Object.fromEntries(modules.map((m) => [m.id, initialValues(m.fields || [])]));
}

export { GROUP_ORDER };

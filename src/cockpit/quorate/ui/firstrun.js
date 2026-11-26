/* The first-run wizard (U5): Welcome -> Purpose -> This machine -> [Compliance] -> Storage -> Connect -> People ->
 * Devices -> Apps -> AI -> Security -> Advanced -> Review -> Apply -> Finish. It builds on U1's engine
 * (ui/wizard.js: Stepper, ModuleBlock, buildPayload, validateStep) and renders any module the schema has; the steps
 * for wave-2 modules (people, devices, AI, compliance) appear only when those modules are there.
 *
 *   <FirstRun schema=${schema} status=${status} edition=${edition} api=${api} user=${user} navigate=${fn}
 *             refresh=${() => Promise<status>} onFinished=${fn} toast=${fn} readFile=${(path) => Promise<text>}/>
 *
 * People, logins, devices and equipment passwords are queued in the browser and created with the blueprint 3.9a
 * actions right after apply, so "nothing changes until you review and apply" holds. The choices (never passwords,
 * codes or links) are kept in localStorage, so closing the browser at any point loses nothing. */
import { html, useState, useEffect, useMemo, useRef } from "./html.js";
import { Icon } from "./icons.js";
import { Button, Notice, Progress } from "./primitives.js";
import { Stepper, ModuleBlock, buildPayload, validateStep } from "./wizard.js";
import { isDod } from "./theme.js";
import { cx, reducedMotion } from "./util.js";
import { appsOf, hostnameOf } from "./status.js";
import {
    prepareModules, byId, planSteps, initialEnabled, FR_ICONS, presetsFor, applyPreset, startValues, loadDraft, saveDraft, clearDraft, draftValues,
    emptyQueue, queueForDraft, applyPlan, mergeRuns, reconcile, retrySet, pendingActions, actionPayload, QUEUES,
    normalizeHfLink, newId, usernameFrom, runQueued,
} from "./firstrun-plan.js";
import { Welcome, PurposeStep, MachineStep, DodStep, ModulesStep } from "./firstrun-steps.js";
import { PeopleStep, DevicesStep, validatePerson } from "./firstrun-people.js";
import { AiStep } from "./firstrun-ai.js";
import { KeepSettings, pendingChanges } from "./pending.js";
import { notify } from "./events.js";
import { Review, ApplyView, Finish, Interrupted } from "./firstrun-finish.js";

/** The wizard's stylesheet (ui/firstrun.css), added once; a <link> from 'self' is fine under Cockpit's CSP. */
export function ensureStyles() {
    if (typeof document === "undefined" || !document.head || document.getElementById("q-firstrun-css")) return;
    const link = document.createElement("link");
    link.id = "q-firstrun-css";
    link.rel = "stylesheet";
    link.href = new URL("./firstrun.css", import.meta.url).href;
    document.head.appendChild(link);
}

/** Where a saved draft starts: the finish screen, the "interrupted" screen, or the welcome (with Continue). */
export function startPhase(draft, status) {
    if (!draft) return "welcome";
    if (draft.phase === "finish") return "finish";
    if (draft.phase === "apply" || draft.phase === "interrupted") return status?.done ? "finish" : "interrupted";
    return "welcome";
}

function mergeValues(base, saved) {
    const out = { ...base };
    for (const [id, vals] of Object.entries(saved || {})) if (out[id]) out[id] = { ...out[id], ...vals };
    return out;
}

export function FirstRun({ schema, status: statusIn, edition, api, user, navigate, toast, onFinished, refresh, readFile }) {
    ensureStyles();
    const dod = isDod(edition);
    const modules = useMemo(() => prepareModules(schema?.modules || []), [schema]);
    const mods = useMemo(() => byId(modules), [modules]);
    const [status, setStatus] = useState(statusIn);
    useEffect(() => { if (statusIn) setStatus(statusIn); }, [statusIn]);
    const steps = useMemo(() => planSteps(modules, edition, statusIn), [modules, edition]);
    const base = useMemo(() => ({
        enabled: Object.fromEntries(modules.map((m) => [m.id, initialEnabled(m, statusIn)])),
        values: startValues(modules),
    }), [modules]);
    const [draft, setDraft] = useState(() => loadDraft(edition));
    const restoreNow = draft && ["finish", "apply", "interrupted"].includes(draft.phase);

    const [phase, setPhase] = useState(() => startPhase(draft, statusIn));
    const [index, setIndex] = useState(0);
    const [maxReached, setMaxReached] = useState(0);
    const [preset, setPreset] = useState(() => (restoreNow ? draft.preset || null : null));
    const [enabled, setEnabled] = useState(() => (restoreNow ? { ...base.enabled, ...draft.enabled } : base.enabled));
    const [values, setValues] = useState(() => (restoreNow ? mergeValues(base.values, draft.values) : base.values));
    const [queue, setQueueAll] = useState(() => (restoreNow ? { ...emptyQueue(), ...draft.queue } : emptyQueue()));
    const [composer, setComposerAll] = useState({});
    const [errors, setErrors] = useState({});
    const [stepError, setStepError] = useState(null);
    const [runs, setRuns] = useState([]);
    const [mainPlan, setMainPlan] = useState(() => (restoreNow ? applyPlan(modules, { ...base.enabled, ...(draft.enabled || {}) }) : []));
    const [running, setRunning] = useState(false);
    const [retrying, setRetrying] = useState(null);
    const [results, setResults] = useState({});
    const [busyItem, setBusyItem] = useState(null);
    const [fixing, setFixing] = useState(null);
    const [skipped, setSkipped] = useState([]);       // failed modules the person chose to carry on without
    const head = useRef(null);
    const linesRef = useRef([]);
    const queueRef = useRef(queue);
    queueRef.current = queue;

    /* ---- the draft: everything but secrets, on every change once the person has started */
    useEffect(() => {
        if (phase === "welcome") return;
        const p = presetsFor(edition).find((x) => x.id === preset);
        const step = steps[index];
        saveDraft(edition, {
            phase: phase === "step" || phase === "review" ? phase : phase === "finish" ? "finish" : phase === "interrupted" ? "interrupted" : "apply",
            stepId: phase === "review" ? "review" : step && step.id, maxReached, preset, presetTitle: p && !p.custom ? p.title : "",
            enabled, values: draftValues(modules, values), queue: queueForDraft(queue),
        });
    }, [phase, index, preset, enabled, values, queue]);

    const focusHead = () => setTimeout(() => {
        const el = head.current || document.querySelector(".q-fr .q-step__title, .q-fr h1");
        if (el && el.focus) el.focus({ preventScroll: true });
        const scroller = document.scrollingElement || document.documentElement;
        if (scroller && scroller.scrollTo) scroller.scrollTo({ top: 0, behavior: reducedMotion() ? "auto" : "smooth" });
    }, 0);

    const go = (p, i = index) => {
        setPhase(p);
        setIndex(i);
        setStepError(null);
        if (p === "step") setMaxReached((m) => Math.max(m, i));
        if (p === "review") setMaxReached(steps.length);
        focusHead();
    };

    /* ---- state helpers */
    const setEnabledOne = (id, v) => setEnabled((e) => ({ ...e, [id]: v }));
    const changeCache = useRef({});
    const onChange = (id) => {
        if (!changeCache.current[`c:${id}`]) {
            changeCache.current[`c:${id}`] = (k, v) => {
                setValues((all) => ({ ...all, [id]: { ...all[id], [k]: v } }));
                setErrors((e) => (e[id] && e[id][k] ? { ...e, [id]: { ...e[id], [k]: undefined } } : e));
            };
        }
        return changeCache.current[`c:${id}`];
    };
    const onValues = (id) => {
        if (!changeCache.current[`v:${id}`]) {
            changeCache.current[`v:${id}`] = (patch) => setValues((all) => ({ ...all, [id]: { ...all[id], ...patch } }));
        }
        return changeCache.current[`v:${id}`];
    };
    const setQueue = (kind, items) => setQueueAll((q) => ({ ...q, [kind]: items }));
    const setComposer = (key, v) => { setComposerAll((c) => ({ ...c, [key]: v })); setStepError(null); };
    const choosePreset = (id) => {
        const next = applyPreset(id, { modules, edition, base, enabled, values });
        setEnabled(next.enabled);
        setValues(next.values);
        setPreset(id);
        setStepError(null);
    };

    /* ---- the welcome */
    const resume = () => {
        if (!draft) return;
        setEnabled({ ...base.enabled, ...draft.enabled });
        setValues(mergeValues(base.values, draft.values));
        setQueueAll({ ...emptyQueue(), ...draft.queue });
        setPreset(draft.preset || null);
        if (draft.phase === "apply" || draft.phase === "interrupted") {
            setMainPlan(applyPlan(modules, { ...base.enabled, ...draft.enabled }));
            go("interrupted");
            return;
        }
        const i = Math.max(0, steps.findIndex((s) => s.id === draft.stepId));
        setMaxReached(Math.min(Math.max(draft.maxReached || 0, i), steps.length));
        if (draft.stepId === "review") go("review", steps.length - 1);
        else go("step", i);
    };
    const restart = () => {
        clearDraft(edition);
        setDraft(null);
        setEnabled(base.enabled);
        setValues(base.values);
        setQueueAll(emptyQueue());
        setPreset(null);
        setMaxReached(0);
        go("step", 0);
    };

    /* ---- validation: the step's modules (U1), plus what the custom steps ask */
    const pendingComposers = (step) => {
        const out = [];
        if (step.kind === "people") {
            const c = composer.person;
            if (c && c.name && c.name.trim()) out.push("person");
            const l = composer.login;
            if (l && l.name && l.name.trim() && enabled.logins !== false) out.push("login");
        }
        if (step.kind === "devices") {
            const c = composer.cred;
            if (c && ((c.name && c.name.trim()) || (c.address && c.address.trim())) && enabled.vault !== false) out.push("cred");
        }
        if (step.kind === "ai" && composer.hf && composer.hf.link && composer.hf.link.trim()) out.push("hf");
        return out;
    };
    /** Typed into a form but did not press Add: add it if it is complete, else say so. */
    const flushComposers = (step) => {
        let q = queueRef.current;
        let blocked = false;
        for (const kind of pendingComposers(step)) {
            if (kind === "person") {
                const c = composer.person;
                const taken = [user?.name, ...q.people.map((p) => p.username)].filter(Boolean);
                const p = { name: c.name.trim(), username: (c.username || usernameFrom(c.name, taken)).trim(), email: (c.email || "").trim(), groups: c.groups || [] };
                const e = validatePerson(p, taken);
                if (Object.keys(e).length) { setComposerAll((all) => ({ ...all, person: { ...c, errors: e } })); blocked = true; continue; }
                q = { ...q, people: [...q.people, { id: newId("p"), ...p, state: "pending" }] };
                setComposerAll((all) => ({ ...all, person: { name: "", username: "", email: "", groups: c.groups, auto: true, errors: {} } }));
            }
            if (kind === "login") {
                const c = composer.login;
                q = { ...q, logins: [...q.logins, { id: newId("l"), name: c.name.trim(), kind: c.kind, apps: c.apps || [], state: "pending" }] };
                setComposerAll((all) => ({ ...all, login: { ...c, name: "", apps: [], errors: {} } }));
            }
            if (kind === "cred") {
                const c = composer.cred;
                q = { ...q, creds: [...q.creds, { id: newId("c"), name: (c.name || "").trim() || c.kind, kind: c.kind, address: (c.address || "").trim(), username: (c.username || "").trim(), state: "pending" }] };
                setComposerAll((all) => ({ ...all, cred: { ...c, name: "", address: "", errors: {} } }));
            }
            if (kind === "hf") {
                const url = normalizeHfLink(composer.hf.link);
                if (!url) { setComposerAll((all) => ({ ...all, hf: { ...all.hf, error: "Paste a Hugging Face model link, or clear the box." } })); blocked = true; continue; }
                if (!q.models.some((m) => m.url === url)) q = { ...q, models: [...q.models, { id: newId("m"), url, name: url.replace("https://huggingface.co/", ""), state: "pending" }] };
                setComposerAll((all) => ({ ...all, hf: { link: "", error: "" } }));
            }
        }
        if (q !== queueRef.current) setQueueAll(q);
        return !blocked;
    };
    const validate = (step) => {
        if (step.kind === "purpose" && !preset) { setStepError("purpose"); return false; }
        const errs = validateStep(step, enabled, values);
        if (Object.keys(errs).length) {
            setErrors(errs);
            setTimeout(() => {
                const el = document.querySelector(".q-fr .has-error");
                if (el) {
                    if (el.scrollIntoView) el.scrollIntoView({ behavior: reducedMotion() ? "auto" : "smooth", block: "center" });
                    const input = el.querySelector("input,select,textarea,button");
                    if (input) input.focus({ preventScroll: true });
                }
            }, 0);
            return false;
        }
        if (!flushComposers(step)) { setStepError("composer"); return false; }
        setErrors({});
        return true;
    };

    const next = () => {
        const step = steps[index];
        if (!validate(step)) return;
        if (index < steps.length - 1) go("step", index + 1);
        else go("review");
    };
    const back = () => {
        if (phase === "review") go("step", steps.length - 1);
        else if (index > 0) go("step", index - 1);
        else go("welcome");
    };

    /* ---- apply, retry, then the 3.9a actions */
    const reread = async () => {
        try {
            const s = refresh ? await refresh() : await api.status();
            if (s) setStatus(s);
            return s;
        } catch (e) {
            return null;
        }
    };

    const runApply = async (only, { follow = false } = {}) => {
        const list = only ? modules.filter((m) => only.includes(m.id)) : modules;
        const payload = buildPayload(list, enabled, values, user?.name);
        const plan = applyPlan(modules, enabled);
        if (!only) { setMainPlan(plan); setRuns([]); setSkipped([]); }
        const run = { only: only || null, plan: only ? plan.filter((p) => only.includes(p.id)) : plan, lines: [] };
        linesRef.current = [];
        setRuns((rs) => [...(only ? rs : []), run]);
        setRunning(true);
        let result = "FAILED";
        const push = (line) => {
            linesRef.current = [...linesRef.current, line];
            const lines = linesRef.current;
            setRuns((rs) => rs.map((r, i) => (i === rs.length - 1 ? { ...r, lines } : r)));
        };
        try {
            // I1's detached apply: the setup runs as its own unit, so closing the browser does not stop it; a reload
            // re-attaches with follow (api.follow is the real api's; test fakes run it inline)
            const r = follow && api.follow ? api.follow({ onLine: push })
                : api.apply(payload, { only: only || undefined, onLine: push, ...(api.follow ? { detach: true } : {}) });
            result = await r.promise;
        } catch (e) {
            push(`! ${(e && e.message) || e}`);
            push("FAILED");
        }
        const s = await reread();
        setRunning(false);
        return { ok: result === "DONE", status: s };
    };

    const usable = (kind, rows, failed = []) => {
        const id = QUEUES[kind].module;
        const m = mods[id];
        if (!m) return false;
        if (m.optional && enabled[id] === false) return false;
        if (failed.includes(id)) return false;
        const r = rows && rows.find((x) => x.id === id);
        return !r || r.state === "done";
    };

    const runActions = async (rows) => {
        const failedIds = (rows || []).filter((r) => r.state !== "done").map((r) => r.id);
        const off = { ...enabled };
        for (const k of Object.keys(QUEUES)) if (!usable(k, rows, failedIds)) off[QUEUES[k].module] = false;
        const todo = pendingActions(queueRef.current, off);
        for (const a of todo) {
            setQueueAll((q) => ({ ...q, [a.kind]: q[a.kind].map((x) => (x.id === a.item.id ? { ...x, state: "running", error: "" } : x)) }));
            let state = "done";
            let error = "";
            try {
                const res = await runQueued(api, a.kind, a.module, a.action, a.item, actionPayload(a.kind, a.item));
                setResults((r) => ({ ...r, [a.item.id]: res }));
            } catch (e) {
                state = "failed";
                error = (e && e.message) || String(e);
            }
            setQueueAll((q) => ({ ...q, [a.kind]: q[a.kind].map((x) => (x.id === a.item.id ? { ...x, state, error } : x)) }));
        }
    };

    // S1's risky changes (address, router, VPN, firewall) undo themselves unless kept: ask before anything else
    const [keepRows, setKeepRows] = useState(null);
    const needsKeep = (s, kept) => !kept && pendingChanges(s).length > 0;

    const announce = (rows) => {
        const bad = (rows || []).filter((r) => r.state !== "done");
        notify(bad.length
            ? { id: `setup-${Date.now()}`, tone: "warning", title: "Setup finished, with parts to look at",
                body: `${bad.map((r) => r.title).join(", ")} ${bad.length === 1 ? "is" : "are"} not set up yet.`, href: "#/wizard/all" }
            : { id: `setup-${Date.now()}`, tone: "success", title: dod ? "Setup finished" : "Your server is ready",
                body: "Every part is set up.", href: "#/home" });
    };

    const finishUp = async (rows, s = status, kept = false) => {
        if (needsKeep(s, kept)) { setKeepRows(rows || []); go("keep"); return; }
        setSkipped(rows ? rows.filter((r) => r.state !== "done") : []);
        await runActions(rows);
        if (onFinished) onFinished();
        announce(rows);
        if (toast) toast({ tone: "success", title: dod ? "Setup finished" : "Your server is ready" });
        go("finish");
    };

    const startApply = async () => {
        for (let i = 0; i < steps.length; i++) {
            const errs = validateStep(steps[i], enabled, values);
            if (Object.keys(errs).length) { setErrors(errs); go("step", i); return; }
        }
        setFixing(null);
        go("apply");
        const { ok, status: s } = await runApply(null);
        if (ok) await finishUp(reconcile(applyPlan(modules, enabled).map((p) => ({ ...p, state: "done", problems: [], detail: "", error: "" })), s), s);
    };

    // the setup still runs on the server (status.apply.state "running"): follow it instead of starting again
    const followApply = async () => {
        setFixing(null);
        go("apply");
        const { ok, status: s } = await runApply(null, { follow: true });
        if (ok) await finishUp(reconcile(applyPlan(modules, enabled).map((p) => ({ ...p, state: "done", problems: [], detail: "", error: "" })), s), s);
    };

    const merged = useMemo(() => mergeRuns(runs, mainPlan), [runs, mainPlan]);
    const rows = useMemo(() => (running ? merged.rows : reconcile(merged.rows, status)), [merged, running, status]);
    const final = running ? null : merged.final && (rows.some((r) => r.state === "failed" || r.state === "skipped") ? "failed" : "done");

    // a retry that leaves nothing failed carries on to the invites and the finish screen by itself
    const [autoFinish, setAutoFinish] = useState(false);
    useEffect(() => {
        if (phase !== "apply" || running || !autoFinish || !final) return;
        setAutoFinish(false);
        if (final === "done") finishUp(rows);
    }, [running, final, phase, autoFinish]);

    const retry = async (ids, which) => {
        const set = retrySet(rows, modules, ids);
        if (!set.length) return;
        setRetrying(which || ids[0]);
        setFixing(null);
        if (phase !== "apply") go("apply");
        setAutoFinish(true);
        await runApply(set);
        setRetrying(null);
    };

    const carryOn = async (kept = false) => {
        if (needsKeep(status, kept === true)) { setKeepRows(rows); go("keep"); return; }
        const bad = rows.filter((r) => r.state !== "done");
        setSkipped(bad);
        await runActions(rows);
        if (onFinished) onFinished();
        announce(rows);
        go("finish");
    };

    const fix = (id) => {
        const i = steps.findIndex((s) => s.modules.some((m) => m.id === id));
        setFixing([id]);
        go("step", i < 0 ? 0 : i);
    };

    const again = async (kind, item) => {
        setBusyItem(item.id);
        const def = QUEUES[kind];
        const lost = item.state === "done" && def.again;
        const action = kind === "models" ? (item.url ? "add_from_hf" : "import_pack") : lost ? def.again : def.action;
        const payload = lost && kind === "people" ? { username: item.username } : actionPayload(kind, item);
        try {
            const res = await runQueued(api, kind, def.module, action, item, payload);
            setResults((r) => ({ ...r, [item.id]: res }));
            setQueueAll((q) => ({ ...q, [kind]: q[kind].map((x) => (x.id === item.id ? { ...x, state: "done", error: "" } : x)) }));
        } catch (e) {
            setQueueAll((q) => ({ ...q, [kind]: q[kind].map((x) => (x.id === item.id ? { ...x, state: "failed", error: (e && e.message) || String(e) } : x)) }));
        }
        setBusyItem(null);
    };

    // a reload on the finish screen: make what was still waiting (the modules are set up by now)
    const autoRan = useRef(false);
    useEffect(() => {
        if (phase !== "finish" || autoRan.current) return;
        autoRan.current = true;
        if (pendingActions(queueRef.current, enabled).some((a) => a.item.state === "pending")) runActions(null);
    }, [phase]);

    const done = () => {
        clearDraft(edition);
        if (navigate) navigate("#/home");
    };

    /* ---- render */
    const renderModule = (m) => html`<${ModuleBlock} key=${m.id} module=${m.icon || !FR_ICONS[m.id] ? m : { ...m, icon: FR_ICONS[m.id] }} on=${enabled[m.id] !== false}
        onToggle=${(v) => setEnabledOne(m.id, v)} values=${values[m.id] || {}} all=${values} errors=${errors[m.id]}
        onChange=${onChange(m.id)} onValues=${onValues(m.id)} api=${api}/>`;

    if (!modules.length) {
        return html`<div class="q-fr"><${Notice} tone="warning" title="Nothing to set up here">This server did not offer any setup steps.
            Check that the quorate-os package is installed.</${Notice}></div>`;
    }

    if (phase === "welcome") {
        return html`<div class="q-wizard q-wizard--intro q-fr">
          <${Welcome} edition=${edition} status=${status} user=${user} steps=${steps} draft=${draft}
            onStart=${() => go("step", 0)} onResume=${resume} onRestart=${restart}/></div>`;
    }

    if (phase === "interrupted") {
        return html`<div class="q-wizard is-apply q-fr">
          <${Interrupted} status=${status} plan=${mainPlan.length ? mainPlan : applyPlan(modules, enabled)}
            onFinish=${startApply} onReview=${() => go("review", steps.length - 1)}
            onFollow=${api.follow && status?.apply?.state === "running" ? followApply : null}/></div>`;
    }

    if (phase === "keep") {
        const pend = pendingChanges(status);
        const rowsNow = keepRows || rows;
        const onward = async () => {
            const s2 = await reread();
            if (rowsNow.some((r) => r.state !== "done")) { setKeepRows(null); await carryOn(true); }
            else { setKeepRows(null); await finishUp(rowsNow, s2, true); }
        };
        return html`<div class="q-wizard is-apply q-fr"><div class="q-keep-step" data-step="keep">
          <header class="q-step__head"><p class="q-eyebrow"><${Icon} name="shield-check" size=${14}/>One more check</p>
            <h1 class="q-step__title" tabindex="-1">Can you still reach this server?</h1>
            <p class="q-step__blurb">Setup changed how this ${dod ? "system" : "server"} connects. Quorate keeps the new settings only
              when you say this page still works, so a mistake can never lock you out.</p></header>
          ${pend.length ? html`<${KeepSettings} api=${api} pendings=${pend} toast=${toast} onDone=${onward} onExpired=${reread}/>`
            : html`<${Notice} tone="info" title="Nothing is waiting any more">The change was kept or undone already.
                <div class="q-gap"></div><${Button} variant="primary" iconRight="arrow-right" onClick=${onward}>Continue</${Button}></${Notice}>`}
        </div></div>`;
    }

    if (phase === "apply") {
        const actions = [];
        for (const kind of Object.keys(QUEUES)) {
            if (!usable(kind, rows)) continue;
            for (const item of queue[kind] || []) actions.push({ kind, item, state: item.state || "pending" });
        }
        return html`<div class="q-wizard is-apply q-fr">
          <${ApplyView} rows=${rows} final=${final} running=${running} lines=${(runs[runs.length - 1] || {}).lines || []}
            edition=${edition} actions=${actions} onRetry=${retry} onFix=${fix} onContinue=${carryOn} modulesById=${mods}
            retrying=${retrying}/></div>`;
    }

    if (phase === "finish") {
        const failedRows = (skipped.length ? skipped : []).filter((r) => r.state !== "done");
        const show = {};
        for (const kind of Object.keys(QUEUES)) show[kind] = usable(kind, null, failedRows.map((r) => r.id)) ? queue[kind] : [];
        const gw = mods.gateway;
        const gwOn = gw && (!gw.optional || enabled.gateway !== false);
        const caUrl = gwOn ? (status?.modules?.gateway?.ca_url || status?.ca_url || ((gw.fields || []).find((f) => f.type === "qr") || {}).value || null) : null;
        const allLines = runs.flatMap((r) => r.lines);
        // warnings only: a module's own failure lines are shown as its row (and are stale once a retry fixed it)
        const titles = modules.map((m) => m.title).filter(Boolean);
        const problems = allLines.filter((l) => String(l).trim().startsWith("!")).map((l) => String(l).trim().slice(1).trim())
            .filter((p) => !titles.some((t) => p.startsWith(`${t}:`) || p.startsWith(`Skipped ${t}:`)));
        return html`<div class="q-wizard is-done q-fr q-fr--finish">
          <${Finish} edition=${edition} status=${status} modules=${modules} enabled=${enabled} queue=${show} results=${results}
            busy=${busyItem} onAgain=${again} links=${appsOf(status).filter((a) => a.url)} navigate=${navigate} problems=${problems}
            failedRows=${failedRows} onRetryFailed=${() => retry(failedRows.filter((r) => r.state === "failed").map((r) => r.id), "all")}
            hostname=${dod ? "" : hostnameOf(status)} caUrl=${caUrl} api=${api} onDone=${done}
            level=${(values.compliance?.classification ?? values.compliance?.level)}/></div>`;
    }

    // step | review
    const step = steps[index];
    const total = steps.length + 1;
    const position = phase === "review" ? total : index + 1;
    const errCount = Object.values(errors).reduce((n, e) => n + Object.values(e || {}).filter(Boolean).length, 0);
    const common = {
        step, edition, status, user, modules, values, enabled, setEnabled: setEnabledOne, onChange, onValues, errors, api,
        all: values, queue, setQueue, composer, setComposer, renderModule,
        cipherOn: !!mods.cipher && (!mods.cipher.optional || enabled.cipher !== false),
    };
    let body = null;
    if (phase === "step") {
        switch (step.kind) {
        case "purpose": body = html`<${PurposeStep} edition=${edition} modules=${modules} status=${status} preset=${preset}
            onPreset=${choosePreset} error=${stepError === "purpose"}/>`; break;
        case "machine": body = html`<${MachineStep} step=${step} status=${status} modules=${modules} values=${values} enabled=${enabled}>
            <div class="q-step__modules">${step.modules.map(renderModule)}</div></${MachineStep}>`; break;
        case "dod": body = html`<${DodStep} ...${common} readFile=${readFile}/>`; break;
        case "people": body = html`<${PeopleStep} ...${common}/>`; break;
        case "devices": body = html`<${DevicesStep} ...${common}/>`; break;
        case "ai": body = html`<${AiStep} ...${common}/>`; break;
        default: body = html`<${ModulesStep} step=${step} renderModule=${renderModule}/>`;
        }
    }
    const heads = {
        purpose: [dod ? "What will this system do?" : "What is this machine for?", dod ? "Choose the closest match. It fills in sensible, hardened choices for every step; you can change any of them." : "Pick the closest match and Quorate fills in the rest. You can change every part on the next steps."],
        machine: ["This machine", "Here is what Quorate found, and what it will do with it."],
    };
    const [title, blurb] = phase === "review" ? ["Review", dod ? "What Quorate will set up, grouped by what it does. Nothing changes until you press Set up this system."
        : "Here is what will happen, in plain words. Nothing changes until you press Set up this server."] : heads[step.kind] || [step.title, step.blurb];
    const fixingTitle = fixing && mods[fixing[0]] ? mods[fixing[0]].title : "";

    return html`<div class=${cx("q-wizard q-fr", `is-${phase}`)}>
      <aside class="q-wizard__rail">
        <p class="q-wizard__railtitle">Setup</p>
        <${Stepper} steps=${steps} index=${index} phase=${phase} maxReached=${maxReached}
          onJump=${(i) => (i >= steps.length ? go("review") : go("step", i))}/>
        <p class="q-wizard__railnote"><${Icon} name="lock" size=${13}/> Nothing changes until you review and apply. Your choices are saved as you go.</p>
      </aside>
      <div class="q-wizard__main">
        <div class="q-wizard__mobilebar" aria-hidden="true">
          <span>Step ${position} of ${total}</span><span>${phase === "review" ? "Review" : step.title}</span>
          <${Progress} value=${position / total} label="Setup progress"/></div>
        <div class="q-step" key=${phase === "review" ? "review" : step.id} data-step=${phase === "review" ? "review" : step.id}>
          <header class="q-step__head">
            <p class="q-eyebrow"><${Icon} name=${phase === "review" ? "list-checks" : step.icon} size=${14}/>Step ${position} of ${total}</p>
            <h1 class="q-step__title" tabindex="-1" ref=${head}>${title}</h1>
            ${blurb && html`<p class="q-step__blurb">${blurb}</p>`}
          </header>
          ${fixing && html`<${Notice} tone="warning" icon="wrench" title=${`Fix ${fixingTitle}, then retry it`}>Only ${fixingTitle} runs again; everything else stays as it is.</${Notice}>`}
          ${errCount > 0 && html`<${Notice} tone="danger" title=${errCount === 1 ? "One thing needs your attention" : `${errCount} things need your attention`}>
            Look for the messages in red below.</${Notice}>`}
          ${stepError === "composer" && html`<${Notice} tone="danger" title="Finish the form, or clear it">You typed something but it is not complete yet.</${Notice}>`}
          ${phase === "review" ? html`<${Review} modules=${modules} steps=${steps} edition=${edition} enabled=${enabled} values=${values}
              queue=${queue} user=${user} status=${status} onEdit=${(id) => { const i = steps.findIndex((s) => s.id === id); go("step", i < 0 ? 0 : i); }}/>
            <${Notice} tone="accent" icon="clock" title="What happens next">
              Quorate sets everything up in order and shows each part as it goes, then makes the invites and codes. It usually
              takes 5 to 15 minutes; keep this page open. If the browser closes, come back: your choices are kept.</${Notice}>` : body}
        </div>
        <footer class="q-wizard__footer">
          ${fixing ? html`<${Button} variant="ghost" icon="arrow-left" onClick=${() => { setFixing(null); setPhase("apply"); }}>Back to progress</${Button}>`
            : html`<${Button} variant="ghost" icon="arrow-left" onClick=${back}>Back</${Button}>`}
          <span class="q-wizard__count">${position} / ${total}</span>
          ${fixing ? html`<${Button} variant="primary" icon="refresh-cw" onClick=${() => { if (validate(step)) retry(fixing); }}>Retry ${fixingTitle}</${Button}>`
            : phase === "step" ? html`<${Button} variant="primary" iconRight="arrow-right" onClick=${next}>
              ${index === steps.length - 1 ? "Review" : "Continue"}</${Button}>`
            : html`<${Button} variant="primary" icon="rocket" onClick=${startApply}>${dod ? "Set up this system" : "Set up this server"}</${Button}>`}
        </footer>
      </div>
    </div>`;
}

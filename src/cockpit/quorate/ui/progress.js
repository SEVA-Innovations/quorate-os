/* ProgressLog: shows the lines `quorate-setup apply` streams (» step, ! problem, · detail, DONE / FAILED) as a
 * timeline of steps, with the raw log one click away. */
import { html, useEffect, useRef, useState, useMemo } from "./html.js";
import { Icon } from "./icons.js";
import { cx } from "./util.js";

/** "» Mounting drives" -> {kind: "step", text: "Mounting drives"} */
export function parseLine(raw) {
    const line = String(raw).replace(/\s+$/, "");
    const t = line.trim();
    if (t === "DONE") return { kind: "done", text: "Done" };
    if (t === "FAILED") return { kind: "failed", text: "Failed" };
    if (t.startsWith("»")) return { kind: "step", text: t.slice(1).trim() };
    if (t.startsWith("!")) return { kind: "problem", text: t.slice(1).trim() };
    if (t.startsWith("·")) return { kind: "detail", text: t.slice(1).trim() };
    return { kind: "detail", text: t };
}

/** Group parsed lines into steps: [{text, details: [], problems: []}] and the final state. */
export function groupLines(lines) {
    const steps = [];
    let final = null;
    for (const raw of lines) {
        const l = typeof raw === "string" ? parseLine(raw) : raw;
        if (!l.text && l.kind === "detail") continue;
        if (l.kind === "done" || l.kind === "failed") { final = l.kind; continue; }
        if (l.kind === "step" || !steps.length) steps.push({ text: l.kind === "step" ? l.text : "Getting ready", details: [], problems: [] });
        const cur = steps[steps.length - 1];
        if (l.kind === "problem") cur.problems.push(l.text);
        else if (l.kind === "detail") cur.details.push(l.text);
    }
    return { steps, final };
}

/**
 * <ProgressLog lines=${["» Step", "· detail", ...]} state="running|done|failed" title="Setting up"/>
 * `state` may be left out: it then comes from the last line (DONE / FAILED).
 */
export function ProgressLog({ lines = [], state, class: klass, maxDetails = 3 }) {
    const { steps, final } = useMemo(() => groupLines(lines), [lines]);
    const status = state || (final === "done" ? "done" : final === "failed" ? "failed" : "running");
    const [raw, setRaw] = useState(false);
    const [open, setOpen] = useState({});
    const box = useRef(null);
    const stick = useRef(true);
    useEffect(() => {
        const el = box.current;
        if (el && stick.current) el.scrollTop = el.scrollHeight;
    }, [lines.length, raw]);
    const onScroll = () => {
        const el = box.current;
        if (el) stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
    };
    const problems = steps.reduce((n, s) => n + s.problems.length, 0);
    return html`<div class=${cx("q-plog", `is-${status}`, klass)}>
      <div class="q-plog__bar">
        <span class="q-plog__summary" aria-live="polite">
          ${status === "running" ? html`<span class="q-spinner q-spinner--sm" aria-hidden="true"></span> Working… step ${steps.length || 1}`
          : status === "done" ? html`<${Icon} name="circle-check" size=${16}/> Finished, ${steps.length} ${steps.length === 1 ? "step" : "steps"}`
          : html`<${Icon} name="circle-x" size=${16}/> Stopped at step ${steps.length}`}
          ${problems > 0 && html`<span class="q-plog__problems"><${Icon} name="triangle-exclamation-point" size=${14}/>${problems} ${problems === 1 ? "warning" : "warnings"}</span>`}
        </span>
        <button type="button" class="q-btn q-btn--ghost q-btn--sm" aria-pressed=${raw ? "true" : "false"} onClick=${() => setRaw(!raw)}>
          <${Icon} name="square-terminal" size=${15}/><span class="q-btn__label">${raw ? "Steps" : "Full log"}</span></button>
      </div>
      <div class="q-plog__scroll" ref=${box} onScroll=${onScroll} tabindex="0" aria-label="Setup progress">
        ${raw ? html`<pre class="q-plog__raw">${lines.map((l) => (typeof l === "string" ? l : l.text)).join("\n")}</pre>` : html`
        <ol class="q-plog__steps">
          ${steps.map((s, i) => {
            const last = i === steps.length - 1;
            const st = !last || status === "done" ? "done" : status === "failed" ? "failed" : "active";
            const shown = open[i] ? s.details : s.details.slice(-maxDetails);
            return html`<li key=${i} class=${cx("q-plog__step", `is-${st}`, s.problems.length && "has-problems")}>
              <span class="q-plog__icon" aria-hidden="true">${st === "active" ? html`<span class="q-spinner q-spinner--sm"></span>`
                : html`<${Icon} name=${st === "failed" ? "x" : "check"} size=${13} stroke=${2.6}/>`}</span>
              <div class="q-plog__content">
                <p class="q-plog__title">${s.text}<span class="q-visually-hidden">${st === "active" ? " (in progress)" : st === "failed" ? " (failed)" : " (done)"}</span></p>
                ${s.problems.map((p, j) => html`<p key=${`p${j}`} class="q-plog__problem"><${Icon} name="triangle-exclamation-point" size=${14}/>${p}</p>`)}
                ${shown.length > 0 && html`<ul class="q-plog__details">${shown.map((d, j) => html`<li key=${j}>${d}</li>`)}</ul>`}
                ${s.details.length > maxDetails && html`<button type="button" class="q-plog__more" onClick=${() => setOpen({ ...open, [i]: !open[i] })}>
                  ${open[i] ? "Show less" : `Show all ${s.details.length} lines`}</button>`}
              </div>
            </li>`;
          })}
        </ol>`}
      </div>
    </div>`;
}

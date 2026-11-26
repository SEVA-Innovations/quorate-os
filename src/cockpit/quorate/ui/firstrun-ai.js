/* First-run AI step: the starter models and agents the ai module sets up for this hardware, and the ways to add
 * more (module ai-models: import_pack from a USB drive, add_from_hf for a Hugging Face link; links are off on DOD
 * editions). Model options may carry {kind, size_gb, device, fits, recommended, badge}; without them the step still
 * works from labels and help text. */
import { html, useState } from "./html.js";
import { Icon } from "./icons.js";
import { Badge, Button, Notice, Toggle } from "./primitives.js";
import { FieldList } from "./fields.js";
import { isDod } from "./theme.js";
import { cx } from "./util.js";
import { fieldOf, machinePlan, modelInfo, newId, normalizeHfLink } from "./firstrun-plan.js";

const KIND = {
    chat: ["bot", "Chat"], code: ["square-terminal", "Code"], speech: ["mic", "Speech"], embed: ["search", "Search"],
    vision: ["scan-face", "Vision"],
};

function fmtGb(n) {
    if (n === null || n === undefined) return "";
    return n < 1 ? `${Math.round(n * 1000)} MB` : `${Math.round(n * 10) / 10} GB`;
}

function ModelPicker({ field, value = [], onInput, budget, error }) {
    const opts = field.options || [];
    const chosen = new Set(value);
    const total = opts.filter((o) => chosen.has(o.value)).reduce((n, o) => n + (modelInfo(o).size || 0), 0);
    const over = budget && total > budget;
    const flip = (v) => onInput(chosen.has(v) ? value.filter((x) => x !== v) : [...value, v]);
    return html`<div class="q-fr-models">
      <div class="q-fr-models__grid" role="group" aria-label=${field.label || "Models"}>
        ${opts.map((o) => {
            const info = modelInfo(o);
            const [icon, word] = KIND[info.kind] || KIND.chat;
            const on = chosen.has(o.value);
            const off = o.disabled || o.fits === false;
            return html`<label key=${o.value} class=${cx("q-fr-model", on && "is-on", off && "is-disabled")} data-model=${o.value}>
              <input type="checkbox" class="q-visually-hidden" checked=${on} disabled=${off} onChange=${() => flip(o.value)}/>
              <span class="q-fr-model__icon"><${Icon} name=${o.icon && o.icon !== "bot" ? o.icon : icon} size=${18}/></span>
              <span class="q-fr-model__text">
                <span class="q-fr-model__name">${o.label}${o.badge && html` <${Badge} tone="accent">${o.badge}</${Badge}>`}</span>
                <span class="q-fr-model__help">${off && o.fits === false ? "Too big for this machine’s memory." : String(o.help || "").replace(/\s*\d+(\.\d+)?\s*GB\.?\s*$/i, "")}</span>
                <span class="q-fr-model__meta"><span>${word}</span>${info.size !== null && html`<span>${fmtGb(info.size)}</span>`}
                  ${o.device && html`<span>${String(o.device).toUpperCase()}</span>`}</span>
              </span>
              <span class="q-choice__mark q-choice__mark--check" aria-hidden="true"><${Icon} name="check" size=${13} stroke=${3}/></span>
            </label>`;
        })}
      </div>
      <div class=${cx("q-fr-budget", over && "is-over")} aria-live="polite">
        <span><b>${value.length}</b> ${value.length === 1 ? "model" : "models"} · ${fmtGb(total) || "size unknown"}${budget ? ` of ${budget} GB for AI` : ""}</span>
        ${budget && html`<span class="q-fr-budget__bar"><i ref=${(el) => el && el.style.setProperty("--w", `${Math.min(100, (total / budget) * 100)}%`)}></i></span>`}
        ${over && html`<span class="q-fr-budget__warn"><${Icon} name="triangle-exclamation-point" size=${14}/>More than fits at once: Quorate loads them one at a time.</span>`}
      </div>
      ${error && html`<p class="q-field__error" role="alert"><${Icon} name="circle-exclamation-point" size=${14}/>${error}</p>`}
    </div>`;
}

function AgentPicker({ field, value = [], onInput }) {
    const chosen = new Set(value);
    return html`<div class="q-fr-agents" role="group" aria-label=${field.label || "Agents"}>
      ${(field.options || []).map((o) => {
          const on = chosen.has(o.value);
          return html`<div key=${o.value} class=${cx("q-fr-agent", on && "is-on")} data-agent=${o.value}>
            <span class="q-fr-agent__icon"><${Icon} name=${o.icon || "bot"} size=${17}/></span>
            <${Toggle} checked=${on} label=${o.label} description=${o.help}
              onChange=${() => onInput(on ? value.filter((x) => x !== o.value) : [...value, o.value])}/>
          </div>`;
      })}
    </div>`;
}

export function AiStep({ step, edition, status, modules, values, enabled, setEnabled, onChange, onValues, errors, api, all,
                         queue, setQueue, composer, setComposer, renderModule }) {
    const dod = isDod(edition);
    const ai = step.modules.find((m) => m.id === "ai");
    const more = step.modules.find((m) => m.id === "ai-models");
    const others = step.modules.filter((m) => m.id !== "ai" && m.id !== "ai-models");
    const av = values.ai || {};
    const plan = machinePlan(status?.hardware, status, modules, values);
    const models = fieldOf(ai, "models");
    const agents = fieldOf(ai, "agents");
    const aiOn = ai && (!ai.optional || enabled.ai !== false);
    // the module's own summary of the plan (an `info` named plan, and its notes as warnings) is drawn in the header
    const noteText = new Set(plan.notes || []);
    const restFields = ai ? (ai.fields || []).filter((f) => !(f === models && f.type === "multiselect") && !(f === agents && f.type === "multiselect")
        && !(f.type === "info" && f.key === "plan") && !((f.type === "warning" || f.type === "info") && noteText.has(f.label || f.text))) : [];
    const starterOnly = !models;
    const budget = plan.gpuMemory || (status?.hardware?.gpu_memory_gb ?? null);
    const offline = !!av.offline;
    const linksField = fieldOf(more, "allow_links");
    const linksOn = !offline && (linksField ? !!(values["ai-models"] || {}).allow_links : !dod);
    const c = composer.hf || { link: "", error: "" };
    const usbQueued = queue.models.find((x) => !x.url);
    const addLink = () => {
        const url = normalizeHfLink(c.link);
        if (!url) { setComposer("hf", { ...c, error: "Paste a Hugging Face model link, like https://huggingface.co/org/model or org/model." }); return; }
        if (queue.models.some((x) => x.url === url)) { setComposer("hf", { link: "", error: "" }); return; }
        setQueue("models", [...queue.models, { id: newId("m"), url, name: url.replace("https://huggingface.co/", ""), state: "pending" }]);
        setComposer("hf", { link: "", error: "" });
    };
    const ctx = (id) => ({ runAction: (n, p) => api.action(id, n, p) });

    return html`<div class="q-fr-ai">
      ${ai && html`<section class=${cx("q-fr-card", ai.optional && !aiOn && "is-off")} data-module="ai" aria-labelledby="q-fr-ai-t">
        <header class="q-fr-card__head"><span class="q-fr-card__icon"><${Icon} name="sparkles" size=${18}/></span>
          <div class="q-fr-card__titles"><h2 class="q-fr-card__title" id="q-fr-ai-t">${starterOnly ? "AI on this machine" : "Starter models"}</h2>
            <p class="q-fr-card__sub">${plan.runtime ? html`Served by <b>${plan.runtime.name}</b>${plan.runtime.detail ? `: ${plan.runtime.detail}` : ""}. ` : ""}${budget && starterOnly ? `About ${Math.round(budget)} GB of memory for models. ` : ""}One OpenAI-compatible endpoint for apps, agents${dod ? " and CIPHER" : " and your phone"}.</p></div>
          ${ai.optional && html`<${Toggle} checked=${aiOn} onChange=${(v) => setEnabled("ai", v)} aria-label="Use AI"/>`}
        </header>
        ${aiOn && html`<div class="q-fr-card__body">
          ${(plan.notes || []).length > 0 && html`<ul class="q-fr-ai__notes">${plan.notes.map((n) => html`<li key=${n}><${Icon} name="info" size=${14}/><span>${n}</span></li>`)}</ul>`}
          ${models && models.type === "multiselect" && html`<${ModelPicker} field=${models} value=${av.models || []} budget=${budget}
              error=${(errors.ai || {}).models} onInput=${(v) => onChange("ai")("models", v)}/>`}
          ${agents && agents.type === "multiselect" && html`<div class="q-fr-ai__agents"><p class="q-fr-sublabel">${agents.label || "Agents"} that start with the server</p>
            <${AgentPicker} field=${agents} value=${av.agents || []} onInput=${(v) => onChange("ai")("agents", v)}/></div>`}
          ${restFields.length > 0 && html`<${FieldList} fields=${restFields} values=${av} all=${all} errors=${errors.ai || {}}
              onChange=${onChange("ai")} onValues=${onValues("ai")} ctx=${ctx("ai")} idPrefix="f-ai"/>`}
        </div>`}
      </section>`}

      ${more && aiOn && html`<section class="q-fr-card" data-module="ai-models" aria-labelledby="q-fr-more-t">
        <header class="q-fr-card__head"><span class="q-fr-card__icon"><${Icon} name="package" size=${18}/></span>
          <div class="q-fr-card__titles"><h2 class="q-fr-card__title" id="q-fr-more-t">Add more models and agents</h2>
            <p class="q-fr-card__sub">${dod ? "Quorate imports packs signed by a publisher you trust, checks every file’s checksum and keeps an audit record of where each model came from."
                : "Quorate picks the right files for this machine, checks them and starts them. They are added right after setup."}</p></div></header>
        <div class="q-fr-card__body q-fr-more">
          <div class=${cx("q-fr-source", usbQueued && "is-on")}>
            <span class="q-fr-source__icon"><${Icon} name="memory-stick" size=${20}/></span>
            <div class="q-fr-source__text"><p class="q-fr-source__title">From a USB drive</p>
              <p class="q-fr-source__body">Plug in a drive with a Quorate AI pack (models, agents, drivers). Works with no internet.</p></div>
            ${usbQueued ? html`<div class="q-fr-source__done"><${Badge} tone="success" icon="check">After setup</${Badge}>
                <${Button} size="sm" variant="ghost" onClick=${() => setQueue("models", queue.models.filter((x) => x.url))}>Undo</${Button}></div>`
              : html`<${Button} size="sm" icon="search" onClick=${() => setQueue("models", [...queue.models, { id: newId("m"), name: "USB packs", state: "pending" }])}>Look for packs</${Button}>`}
          </div>
          <div class=${cx("q-fr-source", !linksOn && "is-disabled")}>
            <span class="q-fr-source__icon"><${Icon} name="link" size=${20}/></span>
            <div class="q-fr-source__text"><p class="q-fr-source__title">From a Hugging Face link</p>
              <p class="q-fr-source__body">${linksOn ? "Paste a model link; Quorate picks the size and format that fit this machine and resumes if the download stops."
                  : offline ? "This server never downloads models (Never download models is on above)."
                  : "Links are off: this server is air-gapped. Bring models on a USB pack instead."}</p>
              ${linksOn && html`<div class="q-fr-hf">
                <input class=${cx("q-input q-mono", c.error && "has-error")} aria-label="Hugging Face link" value=${c.link} placeholder="https://huggingface.co/org/model"
                  spellcheck="false" autocomplete="off" aria-invalid=${c.error ? "true" : undefined}
                  onInput=${(e) => setComposer("hf", { link: e.currentTarget.value, error: "" })}
                  onKeyDown=${(e) => { if (e.key === "Enter") { e.preventDefault(); addLink(); } }}/>
                <${Button} icon="plus" onClick=${addLink}>Add</${Button}></div>`}
              ${c.error && html`<p class="q-field__error" role="alert"><${Icon} name="circle-exclamation-point" size=${14}/>${c.error}</p>`}
              ${queue.models.filter((x) => x.url).length > 0 && html`<ul class="q-fr-links">${queue.models.filter((x) => x.url).map((m) => html`<li key=${m.id}>
                <${Icon} name="link" size=${14}/><span class="q-mono">${m.name}</span>
                <button type="button" class="q-btn q-btn--ghost q-btn--sm q-btn--icon-only" aria-label=${`Remove ${m.name}`}
                  onClick=${() => setQueue("models", queue.models.filter((x) => x.id !== m.id))}><${Icon} name="x" size=${14}/></button></li>`)}</ul>`}
              ${linksField && !offline && html`<div class="q-fr-source__switch"><${Toggle} checked=${!!(values["ai-models"] || {}).allow_links}
                  label=${linksField.label} description=${dod ? "Needs the internet. Not for an air-gapped CUI system." : linksField.help}
                  onChange=${(v) => onChange("ai-models")("allow_links", v)}/></div>`}
            </div>
          </div>
          ${(more.fields || []).filter((f) => f !== linksField).length > 0 && html`<${FieldList} fields=${more.fields.filter((f) => f !== linksField)}
              values=${values["ai-models"] || {}} all=${all} errors=${errors["ai-models"] || {}} onChange=${onChange("ai-models")}
              onValues=${onValues("ai-models")} ctx=${ctx("ai-models")} idPrefix="f-ai-models"/>`}
        </div>
      </section>`}
      ${!more && aiOn && html`<p class="q-fr-hint"><${Icon} name="info" size=${14}/>More models and agents can be added later on the AI page.</p>`}
      ${others.map((m) => renderModule(m))}
    </div>`;
}

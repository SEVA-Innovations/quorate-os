/* <SecretReveal value="..."|load=${() => promise} label="Recovery key"/>: shown once, with copy and "I saved it". */
import { html, useState } from "./html.js";
import { Button } from "./primitives.js";
import { Icon } from "./icons.js";
import { cx, copyText } from "./util.js";

export function SecretReveal({ value, load, label = "Secret", help, onSaved, revealLabel = "Show it once",
                               class: klass }) {
    const [secret, setSecret] = useState(null);
    const [state, setState] = useState("hidden");   // hidden | loading | shown | saved | error
    const [copied, setCopied] = useState(false);
    const [error, setError] = useState("");
    const reveal = async () => {
        setState("loading");
        try {
            const v = value !== undefined && value !== null ? value : await load();
            setSecret(String(v));
            setState("shown");
        } catch (e) {
            setError((e && e.message) || String(e));
            setState("error");
        }
    };
    const copy = async () => {
        if (await copyText(secret)) { setCopied(true); setTimeout(() => setCopied(false), 1800); }
    };
    const saved = () => { setSecret(null); setState("saved"); onSaved && onSaved(); };
    return html`<div class=${cx("q-secret", `is-${state}`, klass)}>
      <div class="q-secret__head">
        <span class="q-secret__icon"><${Icon} name=${state === "saved" ? "shield-check" : "key-round"} size=${18}/></span>
        <div><p class="q-secret__label">${label}</p>${help && html`<p class="q-secret__help">${help}</p>`}</div>
      </div>
      ${state === "hidden" || state === "loading" ? html`<div class="q-secret__box q-secret__box--veiled" aria-hidden="true">
          <span class="q-mono">•••• •••• •••• •••• •••• ••••</span></div>
        <div class="q-secret__actions"><${Button} icon="eye" loading=${state === "loading"} onClick=${reveal}>${revealLabel}</${Button}>
          <span class="q-secret__note">It is shown once. Store it somewhere safe, like a password manager.</span></div>`
      : state === "shown" ? html`<div class="q-secret__box"><code class="q-mono q-secret__value">${secret}</code></div>
        <div class="q-secret__actions">
          <${Button} icon=${copied ? "check" : "copy"} onClick=${copy}>${copied ? "Copied" : "Copy"}</${Button}>
          <${Button} variant="primary" icon="check" onClick=${saved}>I saved it</${Button}>
          <span class="q-visually-hidden" aria-live="polite">${copied ? "Copied to the clipboard" : ""}</span></div>`
      : state === "saved" ? html`<p class="q-secret__done"><${Icon} name="circle-check" size=${16}/> Saved. It will not be shown again here.</p>`
      : html`<p class="q-secret__error"><${Icon} name="circle-x" size=${16}/> ${error}</p>`}
    </div>`;
}

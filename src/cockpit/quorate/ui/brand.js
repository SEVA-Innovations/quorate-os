/* The Quorate mark and wordmark as inline SVG (same geometry as src/brand/*.svg; the wordmark is outlined text). */
import { html } from "./html.js";
import { uid } from "./util.js";
import { WORDMARK } from "./brand-paths.js";

/** The mark. dod: flat steel ring with olive core (Quorate Field); otherwise the violet -> cyan gradient. */
export function Mark({ size = 28, dod = false, title, class: klass, spin = false }) {
    const id = uid("qmark");
    const stroke = dod ? "#8FA3B8" : `url(#${id})`;
    const core = dod ? "#A3A86B" : `url(#${id})`;
    const a11y = title ? { role: "img", "aria-label": title } : { "aria-hidden": "true" };
    return html`<svg class=${["q-mark", spin && "q-mark--spin", klass].filter(Boolean).join(" ")} width=${size}
        height=${size} viewBox="0 0 64 64" ...${a11y}>
      ${!dod && html`<defs><linearGradient id=${id} x1="8" y1="8" x2="56" y2="56" gradientUnits="userSpaceOnUse">
        <stop offset="0" stop-color="#7C5CFF"/><stop offset="1" stop-color="#22D3EE"/></linearGradient></defs>`}
      <circle class="q-mark__ring" cx="30" cy="30" r="20" fill="none" stroke=${stroke} stroke-width="7"
        stroke-linecap="round" stroke-dasharray="17.415 14" stroke-dashoffset="8.69"/>
      <line x1="41" y1="41" x2="55" y2="55" stroke=${stroke} stroke-width="7" stroke-linecap="round"/>
      <circle class="q-mark__core" cx="30" cy="30" r="5.5" fill=${core}/>
    </svg>`;
}

/** "Quorate" in outlined Inter Display; takes the text color (currentColor). */
export function Wordmark({ height = 18, class: klass }) {
    const w = Math.round((WORDMARK.width / WORDMARK.height) * height);
    return html`<svg class=${["q-wordmark", klass].filter(Boolean).join(" ")} width=${w} height=${height}
        viewBox=${`0 0 ${WORDMARK.width} ${WORDMARK.height}`} role="img" aria-label="Quorate">
      <path fill="currentColor" d=${WORDMARK.d}/></svg>`;
}

/** Mark + wordmark side by side. */
export function Logo({ dod = false, height = 22, class: klass }) {
    return html`<span class=${["q-logo", klass].filter(Boolean).join(" ")}>
      <${Mark} size=${Math.round(height * 1.3)} dod=${dod}/>
      <${Wordmark} height=${Math.round(height * 0.86)}/>
    </span>`;
}

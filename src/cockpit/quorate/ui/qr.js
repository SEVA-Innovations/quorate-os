/* <QR value="https://..." size=${184} label="Scan with your phone" caption="..."/> - drawn as one SVG path. */
import { html, useMemo, useState } from "./html.js";
import { encode } from "../vendor/uqr.js";
import { Icon } from "./icons.js";
import { cx, copyText } from "./util.js";

/** The SVG path of a QR code for `value` (one 1x1 square per dark module, quiet zone of `margin`). */
export function qrPath(value, ecc = "M", margin = 2) {
    const { size, data } = encode(String(value), { ecc, border: 0 });
    let d = "";
    for (let y = 0; y < size; y++) {
        for (let x = 0; x < size; x++) {
            if (data[y][x]) d += `M${x + margin} ${y + margin}h1v1h-1z`;
        }
    }
    return { d, box: size + margin * 2, size };
}

export function QR({ value, size = 184, label, caption, ecc = "M", copy = true, class: klass }) {
    const qr = useMemo(() => (value ? qrPath(value, ecc) : null), [value, ecc]);
    const [copied, setCopied] = useState(false);
    if (!qr) return null;
    const doCopy = async () => {
        if (await copyText(value)) { setCopied(true); setTimeout(() => setCopied(false), 1600); }
    };
    return html`<figure class=${cx("q-qr", klass)}>
      <div class="q-qr__frame">
        <svg class="q-qr__code" width=${size} height=${size} viewBox=${`0 0 ${qr.box} ${qr.box}`} role="img"
            aria-label=${label || `QR code for ${value}`} shape-rendering="crispEdges">
          <rect width=${qr.box} height=${qr.box} fill="#FFFFFF"/>
          <path d=${qr.d} fill="#0B0E14"/>
        </svg>
      </div>
      <figcaption class="q-qr__caption">
        ${label && html`<span class="q-qr__label">${label}</span>`}
        ${caption && html`<span class="q-qr__hint">${caption}</span>`}
        ${copy && html`<button type="button" class="q-qr__value" onClick=${doCopy} title="Copy">
          <span class="q-mono">${value}</span><${Icon} name=${copied ? "check" : "copy"} size=${14}/>
          <span class="q-visually-hidden" aria-live="polite">${copied ? "Copied" : ""}</span></button>`}
      </figcaption>
    </figure>`;
}

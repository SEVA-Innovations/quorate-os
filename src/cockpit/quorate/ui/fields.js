/* Field renderers for every schema field type (blueprint 3.3), `when` conditions and validation.
 *
 * A field: {key, type, label, help, default, value, required, when, placeholder, readonly, ...type options}
 * Types: toggle text password number select multiselect ip cidr hostname email list table info warning qr action
 *        secret_reveal. See docs/decisions/ui-design-system.md for every option.
 */
import { html, useState, useRef } from "./html.js";
import { Icon } from "./icons.js";
import { Button, Toggle, Notice, Badge } from "./primitives.js";
import { QR } from "./qr.js";
import { SecretReveal } from "./secret.js";
import { cx, get } from "./util.js";

export const INPUT_TYPES = new Set(["toggle", "text", "password", "number", "select", "multiselect", "ip", "cidr",
    "hostname", "email", "list", "table"]);
export const DISPLAY_TYPES = new Set(["info", "warning", "qr", "action", "secret_reveal"]);
export const FIELD_TYPES = [...INPUT_TYPES, ...DISPLAY_TYPES];

/* ------------------------------------------------------------------------------------------------ validators */
export function isIPv4(v) {
    const parts = String(v).split(".");
    return parts.length === 4 && parts.every((p) => /^\d{1,3}$/.test(p) && Number(p) <= 255 && String(Number(p)) === p);
}

export function isIPv6(v) {
    const s = String(v);
    if (!s.includes(":") || /[^0-9a-fA-F:.]/.test(s)) return false;
    try {
        // the URL parser knows every IPv6 spelling (::, embedded IPv4 ...)
        return new URL(`http://[${s}]/`).hostname.length > 2;
    } catch (e) {
        return false;
    }
}

export function isIP(v, version) {
    if (version === 4 || version === "4") return isIPv4(v);
    if (version === 6 || version === "6") return isIPv6(v);
    return isIPv4(v) || isIPv6(v);
}

export function isCIDR(v, version) {
    const m = String(v).match(/^(.+)\/(\d{1,3})$/);
    if (!m) return false;
    const [, ip, bits] = m;
    const n = Number(bits);
    if (isIPv4(ip) && version !== 6 && version !== "6") return n >= 0 && n <= 32;
    if (isIPv6(ip) && version !== 4 && version !== "4") return n >= 0 && n <= 128;
    return false;
}

export function isHostname(v, singleLabel = false) {
    const s = String(v);
    if (!s || s.length > 253) return false;
    const labels = s.split(".");
    if (singleLabel && labels.length !== 1) return false;
    return labels.every((l) => /^[a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?$/.test(l));
}

export function isEmail(v) {
    return /^[^\s@"<>]+@[^\s@"<>]+\.[^\s@"<>]{2,}$/.test(String(v));
}

const isEmpty = (v) => v === undefined || v === null || v === "" || (Array.isArray(v) && v.length === 0);

/* ------------------------------------------------------------------------------------------------ when */
/**
 * when: {key, equals} | {key, in: [...]} | {key, truthy: true|false} | [conditions, all must hold] | {not: cond}
 * A key may name another module's field as "module.key". For list values (multiselect), `equals` means
 * "contains" and `in` means "contains any of".
 */
export function evalWhen(when, values = {}, all = {}) {
    if (!when) return true;
    if (Array.isArray(when)) return when.every((w) => evalWhen(w, values, all));
    if (when.not) return !evalWhen(when.not, values, all);
    if (when.any) return when.any.some((w) => evalWhen(w, values, all));
    let v;
    if (when.module) v = (all[when.module] || {})[when.key];
    else if (when.key in values) v = values[when.key];
    else if (String(when.key).includes(".")) v = get(all, when.key);
    if ("equals" in when) return Array.isArray(v) ? v.includes(when.equals) : v === when.equals;
    if ("in" in when) return Array.isArray(v) ? v.some((x) => when.in.includes(x)) : when.in.includes(v);
    if ("truthy" in when) {
        const t = Array.isArray(v) ? v.length > 0 : !!v;
        return when.truthy === false ? !t : t;
    }
    return true;
}

export function isVisible(field, values, all) {
    return !field.hidden && evalWhen(field.when, values, all);
}

/* ------------------------------------------------------------------------------------------------ values */
function emptyFor(field) {
    switch (field.type) {
    case "toggle": return false;
    case "multiselect": case "list": return [];
    case "table": return field.rows ? field.rows.map((r) => ({ ...r })) : [];
    default: return "";
    }
}

export function initialValue(field) {
    if (field.type === "password") return "";             // never prefilled, never echoed back
    if (field.value !== undefined && INPUT_TYPES.has(field.type)) return clone(field.value);
    if (field.default !== undefined) return clone(field.default);
    return emptyFor(field);
}

function clone(v) {
    return v && typeof v === "object" ? JSON.parse(JSON.stringify(v)) : v;
}

export function initialValues(fields = []) {
    const out = {};
    for (const f of fields) {
        if (f.key && INPUT_TYPES.has(f.type)) out[f.key] = initialValue(f);
    }
    return out;
}

/** What goes to `apply` for one module: visible input fields only; an empty saved password is left out (kept). */
export function collectValues(fields = [], values = {}, all = {}) {
    const out = {};
    for (const f of fields) {
        if (!f.key || !INPUT_TYPES.has(f.type) || !isVisible(f, values, all)) continue;
        let v = values[f.key];
        if (f.type === "password" && isEmpty(v)) continue;
        if (f.type === "number" && v !== "" && v !== undefined && v !== null) v = Number(v);
        if (f.type === "number" && (v === "" || v === undefined)) continue;
        if (f.type === "list") v = (v || []).map((x) => String(x).trim()).filter(Boolean);
        if (f.type === "table") {
            v = (v || []).map((row) => {
                const r = { ...row };
                for (const c of f.columns || []) {
                    if (c.type === "number" && r[c.key] !== "" && r[c.key] !== undefined) r[c.key] = Number(r[c.key]);
                    if (c.type === "password" && isEmpty(r[c.key])) delete r[c.key];
                }
                return r;
            });
        }
        if (typeof v === "string" && f.type !== "password") v = v.trim();
        out[f.key] = v;
    }
    return out;
}

/* ------------------------------------------------------------------------------------------------ validation */
const MESSAGES = {
    required: "Fill this in.",
    choose: "Choose one.",
    chooseSome: "Choose at least one.",
    ip: "Use an address like 192.168.1.20.",
    ip6: "Use an IPv6 address like fd7a:115c::1.",
    cidr: "Use an address with its network size, like 192.168.1.0/24.",
    hostname: "Use letters, digits and hyphens, like quorate or nas.home.arpa.",
    hostnameSingle: "Use letters, digits and hyphens only, like quorate.",
    email: "Use an email address like name@example.com.",
    pattern: "This does not look right.",
};

function checkText(type, v, field) {
    if (type === "ip" && !isIP(v, field.version)) return field.version === 6 ? MESSAGES.ip6 : MESSAGES.ip;
    if (type === "cidr" && !isCIDR(v, field.version)) return MESSAGES.cidr;
    if (type === "hostname" && !isHostname(v, field.single_label)) return field.single_label ? MESSAGES.hostnameSingle : MESSAGES.hostname;
    if (type === "email" && !isEmail(v)) return MESSAGES.email;
    return null;
}

/** One field's problem in plain words, or null. */
export function validateField(field, value, values = {}) {
    const t = field.type;
    if (!INPUT_TYPES.has(t) || field.readonly) return null;
    const required = !!field.required;
    if (t === "toggle") return required && !value ? (field.required_message || "Turn this on to continue.") : null;
    if (t === "password") {
        if (isEmpty(value)) return required && !field.has_value ? MESSAGES.required : null;
        if (field.min_length && String(value).length < field.min_length) return `Use ${field.min_length} or more characters.`;
        if (field.confirm && values[`${field.key}__confirm`] !== value) return "The two passwords are not the same.";
        return null;
    }
    if (t === "multiselect") {
        const n = (value || []).length;
        if (required && !n) return MESSAGES.chooseSome;
        if (field.min && n < field.min) return `Choose at least ${field.min}.`;
        if (field.max && n > field.max) return `Choose at most ${field.max}.`;
        return null;
    }
    if (t === "list") {
        const items = (value || []).map((x) => String(x).trim()).filter(Boolean);
        if (required && !items.length) return "Add at least one.";
        if (field.item_type) {
            const bad = items.find((x) => checkText(field.item_type, x, field));
            if (bad) return `${bad}: ${checkText(field.item_type, bad, field)}`;
        }
        if (field.max_items && items.length > field.max_items) return `Add at most ${field.max_items}.`;
        return null;
    }
    if (t === "table") {
        const rows = value || [];
        if (required && !rows.length) return "Add at least one row.";
        if (field.min_rows && rows.length < field.min_rows) return `Add at least ${field.min_rows}.`;
        for (let i = 0; i < rows.length; i++) {
            for (const c of field.columns || []) {
                if (c.when && !evalWhen(c.when, rows[i])) continue;
                const e = validateField(c, rows[i][c.key], rows[i]);
                if (e) return `Row ${i + 1}, ${c.label || c.key}: ${e}`;
            }
        }
        return null;
    }
    if (t === "select") return required && isEmpty(value) ? MESSAGES.choose : null;
    if (isEmpty(value)) return required ? (field.required_message || MESSAGES.required) : null;
    if (t === "number") {
        const n = Number(value);
        if (!Number.isFinite(n)) return "Use a number.";
        if ((field.min !== undefined && n < field.min) || (field.max !== undefined && n > field.max)) {
            if (field.min !== undefined && field.max !== undefined) return `Use a number from ${field.min} to ${field.max}.`;
            return field.min !== undefined ? `Use ${field.min} or more.` : `Use ${field.max} or less.`;
        }
        return null;
    }
    const s = String(value).trim();
    const typed = checkText(t, s, field);
    if (typed) return typed;
    if (field.min_length && s.length < field.min_length) return `Use ${field.min_length} or more characters.`;
    if (field.max_length && s.length > field.max_length) return `Use ${field.max_length} characters or fewer.`;
    if (field.pattern) {
        let re;
        try { re = new RegExp(`^(?:${field.pattern})$`); } catch (e) { re = null; }
        if (re && !re.test(s)) return field.pattern_message || MESSAGES.pattern;
    }
    return null;
}

/** {key: message} for the visible fields of one module. */
export function validateFields(fields = [], values = {}, all = {}) {
    const errors = {};
    for (const f of fields) {
        if (!f.key || !isVisible(f, values, all)) continue;
        const e = validateField(f, values[f.key], values);
        if (e) errors[f.key] = e;
    }
    return errors;
}

/** A value in plain words for the review screen. */
export function formatValue(field, value) {
    const t = field.type;
    const opt = (v) => {
        const o = (field.options || []).find((x) => x.value === v);
        return o ? o.label : (v === "" || v === undefined ? "Not chosen" : String(v));
    };
    switch (t) {
    case "toggle": return value ? "On" : "Off";
    case "password": return isEmpty(value) ? (field.has_value ? "Unchanged" : "Not set") : "Set (hidden)";
    case "select": return opt(value);
    case "multiselect": return (value || []).length ? value.map(opt).join(", ") : "None";
    case "list": { const xs = (value || []).filter((x) => String(x).trim()); return xs.length ? xs.join(", ") : "None"; }
    case "table": {
        let rows = value || [];
        const pick = (field.columns || []).find((c) => c.type === "toggle");
        if (pick) rows = rows.filter((r) => r[pick.key]);
        if (!rows.length) return "None";
        const first = (field.columns || []).find((c) => c.type !== "info" && c.type !== "password" && c.type !== "toggle") || (field.columns || [])[0];
        const names = first ? rows.map((r) => r[first.key]).filter((x) => x !== undefined && x !== "") : [];
        return names.length ? names.join(", ") : `${rows.length} ${rows.length === 1 ? "row" : "rows"}`;
    }
    case "number": return isEmpty(value) ? "Not set" : `${value}${field.unit ? ` ${field.unit}` : ""}`;
    default: return isEmpty(value) ? "Not set" : String(value);
    }
}

/* ------------------------------------------------------------------------------------------------ renderers */
function FieldShell({ field, id, error, children, inline = false, after }) {
    const helpId = field.help ? `${id}-help` : undefined;
    return html`<div class=${cx("q-field", `q-field--${field.type}`, error && "has-error", inline && "q-field--inline")}
        data-key=${field.key} data-type=${field.type}>
      ${field.label && html`<div class="q-field__labelrow">
        <label class="q-field__label" for=${id} id=${`${id}-label`}>${field.label}</label>
        ${field.badge && html`<${Badge} tone="accent">${field.badge}</${Badge}>`}
      </div>`}
      ${children}
      ${field.help && html`<p class="q-field__help" id=${helpId}>${field.help}</p>`}
      ${error && html`<p class="q-field__error" id=${`${id}-err`} role="alert"><${Icon} name="circle-exclamation-point" size=${14}/>${error}</p>`}
      ${after}
    </div>`;
}

function describedBy(field, id, error) {
    return [field.help && `${id}-help`, error && `${id}-err`].filter(Boolean).join(" ") || undefined;
}

const TEXT_META = {
    text: { type: "text" }, hostname: { type: "text", mono: true, autocap: "none", spell: false },
    ip: { type: "text", mono: true, inputmode: "decimal", spell: false }, cidr: { type: "text", mono: true, spell: false },
    email: { type: "email", inputmode: "email", autocap: "none", spell: false },
};

function TextInput({ field, id, value, onInput, error, type }) {
    const meta = TEXT_META[type] || TEXT_META.text;
    const placeholder = field.placeholder || ({ ip: "192.168.1.20", cidr: "192.168.1.20/24", hostname: "quorate",
        email: "name@example.com" })[type] || "";
    const input = html`<input id=${id} class=${cx("q-input", (meta.mono || field.monospace) && "q-mono")}
        type=${meta.type} value=${value ?? ""} placeholder=${placeholder} inputmode=${meta.inputmode}
        autocapitalize=${meta.autocap} autocomplete=${field.autocomplete || "off"} spellcheck=${meta.spell === false ? "false" : undefined}
        readonly=${field.readonly} disabled=${field.disabled} required=${field.required} aria-invalid=${error ? "true" : undefined}
        aria-describedby=${describedBy(field, id, error)} maxlength=${field.max_length}
        onInput=${(e) => onInput(e.currentTarget.value)}/>`;
    if (!field.prefix && !field.suffix) return input;
    return html`<div class="q-inputgroup">${field.prefix && html`<span class="q-inputgroup__addon">${field.prefix}</span>`}
      ${input}${field.suffix && html`<span class="q-inputgroup__addon">${field.suffix}</span>`}</div>`;
}

function randomPassword(n = 20) {
    const chars = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789";
    const buf = new Uint32Array(n);
    (globalThis.crypto || window.crypto).getRandomValues(buf);
    let s = "";
    for (let i = 0; i < n; i++) s += chars[buf[i] % chars.length];
    return s.replace(/(.{5})(?=.)/g, "$1-");
}

function strength(pw) {
    if (!pw) return 0;
    let score = Math.min(4, Math.floor(pw.length / 5));
    const kinds = [/[a-z]/, /[A-Z]/, /\d/, /[^A-Za-z0-9]/].filter((r) => r.test(pw)).length;
    if (kinds >= 3) score += 1;
    return Math.max(1, Math.min(4, score - (pw.length < 8 ? 2 : 0)));
}

function PasswordInput({ field, id, value, onInput, error, values, setExtra }) {
    const [show, setShow] = useState(false);
    const placeholder = field.has_value ? "Saved. Leave empty to keep it." : (field.placeholder || (field.min_length ? `${field.min_length} or more characters` : ""));
    const s = strength(value);
    const words = ["", "Weak", "Fair", "Good", "Strong"];
    return html`<div class="q-password">
      <div class="q-inputgroup">
        <input id=${id} class="q-input" type=${show ? "text" : "password"} value=${value || ""} placeholder=${placeholder}
          autocomplete="new-password" spellcheck="false" required=${field.required && !field.has_value} disabled=${field.disabled}
          aria-invalid=${error ? "true" : undefined} aria-describedby=${describedBy(field, id, error)}
          onInput=${(e) => onInput(e.currentTarget.value)}/>
        <button type="button" class="q-inputgroup__btn" aria-label=${show ? "Hide password" : "Show password"}
          aria-pressed=${show ? "true" : "false"} onClick=${() => setShow(!show)}><${Icon} name=${show ? "eye-off" : "eye"} size=${16}/></button>
        ${field.generate && html`<button type="button" class="q-inputgroup__btn q-inputgroup__btn--text"
          onClick=${() => { const p = randomPassword(); onInput(p); if (field.confirm) setExtra(`${field.key}__confirm`, p); setShow(true); }}>
          <${Icon} name="wand-sparkles" size=${15}/>Generate</button>`}
      </div>
      ${value && html`<div class=${`q-strength q-strength--${s}`} aria-live="polite"><span class="q-strength__bars" aria-hidden="true">
          <i></i><i></i><i></i><i></i></span><span class="q-strength__word">${words[s]}</span></div>`}
      ${field.confirm && value && html`<input class="q-input q-password__confirm" type=${show ? "text" : "password"}
          aria-label=${`${field.label || "Password"}, again`} placeholder="Type it again" autocomplete="new-password"
          value=${values[`${field.key}__confirm`] || ""} onInput=${(e) => setExtra(`${field.key}__confirm`, e.currentTarget.value)}/>`}
    </div>`;
}

export function chooseStyle(field) {
    if (field.style) return field.style;
    const opts = field.options || [];
    if (opts.length <= 4 && opts.some((o) => o.help)) return "cards";
    if (opts.length <= 3 && opts.every((o) => String(o.label).length <= 18)) return "segmented";
    return "dropdown";
}

function SelectInput({ field, id, value, onInput, error }) {
    const style = chooseStyle(field);
    const opts = field.options || [];
    if (style === "cards" || style === "segmented") {
        return html`<div class=${cx(style === "cards" ? "q-choices" : "q-seg q-seg--field")} role="radiogroup"
            aria-labelledby=${`${id}-label`} aria-describedby=${describedBy(field, id, error)} id=${id}>
          ${opts.map((o) => html`<label key=${o.value} class=${cx(style === "cards" ? "q-choice" : "q-seg__opt",
              value === o.value && "is-on", o.disabled && "is-disabled")}>
            <input type="radio" class="q-visually-hidden" name=${id} value=${o.value} checked=${value === o.value}
              disabled=${o.disabled || field.disabled || field.readonly} onChange=${() => onInput(o.value)}/>
            ${style === "cards" ? html`
              <span class="q-choice__mark" aria-hidden="true"></span>
              ${o.icon && html`<span class="q-choice__icon"><${Icon} name=${o.icon} size=${18}/></span>`}
              <span class="q-choice__text"><span class="q-choice__label">${o.label}${o.badge && html` <${Badge} tone="accent">${o.badge}</${Badge}>`}</span>
                ${o.help && html`<span class="q-choice__help">${o.help}</span>`}</span>`
            : html`${o.icon && html`<${Icon} name=${o.icon} size=${15}/>`}<span>${o.label}</span>`}
          </label>`)}
        </div>`;
    }
    return html`<div class="q-select">
      <select id=${id} class="q-input" value=${value ?? ""} disabled=${field.disabled || field.readonly}
          aria-invalid=${error ? "true" : undefined} aria-describedby=${describedBy(field, id, error)}
          onChange=${(e) => onInput(e.currentTarget.value)}>
        ${(value === "" || value === undefined) && html`<option value="" disabled>${field.placeholder || "Choose…"}</option>`}
        ${opts.map((o) => html`<option key=${o.value} value=${o.value} disabled=${o.disabled} selected=${o.value === value}>${o.label}</option>`)}
      </select>
      <${Icon} name="chevron-down" size=${16} class="q-select__chev"/>
    </div>`;
}

function MultiSelect({ field, id, value, onInput, error }) {
    const v = value || [];
    const flip = (x) => onInput(v.includes(x) ? v.filter((y) => y !== x) : [...v, x]);
    const chips = (field.options || []).length > 8 || field.style === "chips";
    return html`<div class=${cx(chips ? "q-chips" : "q-choices q-choices--multi")} role="group"
        aria-labelledby=${`${id}-label`} aria-describedby=${describedBy(field, id, error)} id=${id}>
      ${(field.options || []).map((o) => html`<label key=${o.value} class=${cx(chips ? "q-chip" : "q-choice q-choice--check",
          v.includes(o.value) && "is-on", o.disabled && "is-disabled")}>
        <input type="checkbox" class="q-visually-hidden" checked=${v.includes(o.value)} disabled=${o.disabled || field.disabled}
          onChange=${() => flip(o.value)}/>
        ${chips ? html`<${Icon} name=${v.includes(o.value) ? "check" : "plus"} size=${14}/><span>${o.label}</span>` : html`
          <span class="q-choice__mark q-choice__mark--check" aria-hidden="true"><${Icon} name="check" size=${13} stroke=${3}/></span>
          ${o.icon && html`<span class="q-choice__icon"><${Icon} name=${o.icon} size=${18}/></span>`}
          <span class="q-choice__text"><span class="q-choice__label">${o.label}${o.badge && html` <${Badge} tone="accent">${o.badge}</${Badge}>`}</span>
            ${o.help && html`<span class="q-choice__help">${o.help}</span>`}</span>`}
      </label>`)}
    </div>`;
}

function ListInput({ field, id, value, onInput, error }) {
    const items = value && value.length ? value : [""];
    const set = (i, x) => { const n = [...items]; n[i] = x; onInput(n); };
    const remove = (i) => onInput(items.filter((_, j) => j !== i));
    const mono = ["ip", "cidr", "hostname"].includes(field.item_type);
    const ph = field.placeholder || ({ ip: "192.168.1.1", cidr: "10.0.0.0/8", hostname: "example.home.arpa", email: "name@example.com" })[field.item_type] || "";
    return html`<div class="q-list" id=${id} role="group" aria-labelledby=${`${id}-label`} aria-describedby=${describedBy(field, id, error)}>
      ${items.map((x, i) => html`<div class="q-list__row" key=${i}>
        <input class=${cx("q-input", mono && "q-mono")} value=${x} placeholder=${ph} aria-label=${`${field.label || "Item"} ${i + 1}`}
          spellcheck="false" autocomplete="off" disabled=${field.disabled} onInput=${(e) => set(i, e.currentTarget.value)}/>
        <button type="button" class="q-btn q-btn--ghost q-btn--sm q-btn--icon-only" aria-label=${`Remove ${x || `item ${i + 1}`}`}
          onClick=${() => remove(i)} disabled=${items.length === 1 && !x}><${Icon} name="x" size=${15}/></button>
      </div>`)}
      ${(!field.max_items || items.length < field.max_items) && html`<${Button} size="sm" variant="ghost" icon="plus"
        onClick=${() => onInput([...items, ""])}>${field.add_label || "Add another"}</${Button}>`}
    </div>`;
}

function Cell({ col, row, onCell, rowIndex, tableId }) {
    const id = `${tableId}-r${rowIndex}-${col.key}`;
    const v = row[col.key];
    if (col.type === "info") return html`<span class=${cx("q-cell-info", col.monospace && "q-mono")}>${v ?? ""}${col.unit ? ` ${col.unit}` : ""}</span>`;
    if (col.type === "toggle") return html`<${Toggle} checked=${!!v} size="sm" aria-label=${col.label} onChange=${(x) => onCell(col.key, x)}/>`;
    if (col.type === "select") {
        return html`<div class="q-select q-select--sm"><select class="q-input" aria-label=${col.label} value=${v ?? ""}
            onChange=${(e) => onCell(col.key, e.currentTarget.value)}>
          ${(v === "" || v === undefined) && html`<option value="" disabled>Choose…</option>`}
          ${(col.options || []).map((o) => html`<option value=${o.value} selected=${o.value === v}>${o.label}</option>`)}
        </select><${Icon} name="chevron-down" size=${14} class="q-select__chev"/></div>`;
    }
    const meta = TEXT_META[col.type] || TEXT_META.text;
    return html`<input id=${id} class=${cx("q-input q-input--sm", meta.mono && "q-mono")} aria-label=${col.label}
        type=${col.type === "password" ? "password" : col.type === "number" ? "number" : meta.type} value=${v ?? ""}
        placeholder=${col.placeholder || ""} spellcheck="false" autocomplete=${col.type === "password" ? "new-password" : "off"}
        min=${col.min} max=${col.max} disabled=${col.readonly || (col.when && !evalWhen(col.when, row))}
        onInput=${(e) => onCell(col.key, e.currentTarget.value)}/>`;
}

function TableInput({ field, id, value, onInput, error }) {
    const rows = value || [];
    const cols = field.columns || [];
    const fixed = !!field.fixed_rows;
    const setCell = (i, key, v) => onInput(rows.map((r, j) => (j === i ? { ...r, [key]: v } : r)));
    const add = () => onInput([...rows, Object.fromEntries(cols.filter((c) => c.type !== "info")
        .map((c) => [c.key, c.default !== undefined ? c.default : c.type === "toggle" ? false : ""]))]);
    const remove = (i) => onInput(rows.filter((_, j) => j !== i));
    return html`<div class="q-tablefield" id=${id} role="group" aria-labelledby=${`${id}-label`} aria-describedby=${describedBy(field, id, error)}>
      ${rows.length ? html`<div class="q-table-wrap"><table class="q-table q-table--form">
        <thead><tr>${cols.map((c) => html`<th key=${c.key} scope="col">${c.label}</th>`)}${!fixed && html`<th><span class="q-visually-hidden">Remove</span></th>`}</tr></thead>
        <tbody>${rows.map((r, i) => html`<tr key=${r.id || r.uuid || i}>
          ${cols.map((c) => html`<td key=${c.key} data-label=${c.label}><${Cell} col=${c} row=${r} rowIndex=${i} tableId=${id}
              onCell=${(k, v) => setCell(i, k, v)}/></td>`)}
          ${!fixed && html`<td class="is-end"><button type="button" class="q-btn q-btn--ghost q-btn--sm q-btn--icon-only"
              aria-label=${`Remove row ${i + 1}`} onClick=${() => remove(i)}><${Icon} name="trash" size=${15}/></button></td>`}
        </tr>`)}</tbody></table></div>`
      : html`<div class="q-table-empty">${field.empty || "Nothing added yet."}</div>`}
      ${!fixed && (!field.max_rows || rows.length < field.max_rows) && html`<${Button} size="sm" variant="ghost" icon="plus" onClick=${add}>
        ${field.add_label || "Add a row"}</${Button}>`}
    </div>`;
}

function ActionField({ field, values, ctx, onValues }) {
    const [busy, setBusy] = useState(false);
    const [result, setResult] = useState(null);
    const [confirming, setConfirming] = useState(false);
    const run = async () => {
        if (field.confirm && !confirming) { setConfirming(true); return; }
        setConfirming(false);
        setBusy(true);
        setResult(null);
        try {
            const payload = {};
            for (const k of field.payload_keys || []) payload[k] = values[k];
            const res = (await ctx.runAction(field.action || field.key, payload)) || {};
            setResult(res);
            if (res.values && onValues) onValues(res.values);
            if (field.key && onValues) onValues({ [field.key]: res });
        } catch (e) {
            setResult({ ok: false, message: (e && e.message) || String(e) });
        } finally {
            setBusy(false);
        }
    };
    const tone = result ? (result.ok === false ? "danger" : "success") : null;
    return html`<div class="q-field q-field--action" data-key=${field.key} data-type="action">
      <div class="q-action">
        <div class="q-action__text">
          ${(field.title || (field.button && field.label)) && html`<p class="q-field__label">${field.title || field.label}</p>`}
          ${field.help && html`<p class="q-field__help">${field.help}</p>`}
        </div>
        <${Button} variant=${field.variant || "secondary"} icon=${field.icon || "play"} loading=${busy} onClick=${run}>
          ${field.button || field.label || "Run"}</${Button}>
      </div>
      ${confirming && html`<${Notice} tone="warning" title="Are you sure?" actions=${html`
          <${Button} size="sm" variant="danger" onClick=${run}>Yes, go ahead</${Button}>
          <${Button} size="sm" variant="ghost" onClick=${() => setConfirming(false)}>Cancel</${Button}>`}>${field.confirm}</${Notice}>`}
      ${result && html`<div class="q-action__result">
        ${result.message && html`<${Notice} tone=${tone}>${result.message}</${Notice}>`}
        ${result.url && html`<p><a class="q-link" href=${result.url} target="_blank" rel="noopener">${result.url_label || "Open the link"}
          <${Icon} name="external-link" size=${14}/></a></p>`}
        ${result.qr && html`<${QR} value=${result.qr} label=${result.qr_label || "Scan with your phone"}/>`}
        ${result.secret && html`<${SecretReveal} value=${result.secret} label=${result.secret_label || "Secret"}/>`}
      </div>`}
    </div>`;
}

/**
 * One field. props: field, value, values (this module's), all (every module's), error, onChange(key, value),
 * onValues(patch) for action results, ctx: {runAction(name, payload) -> Promise<object>}, idPrefix.
 */
export function Field({ field, value, values = {}, all = {}, error, onChange, onValues, ctx = {}, idPrefix = "f" }) {
    const id = `${idPrefix}-${field.key || field.type}`;
    const set = (v) => onChange && onChange(field.key, v);
    const setExtra = (k, v) => onChange && onChange(k, v);
    switch (field.type) {
    case "toggle":
        return html`<div class=${cx("q-field q-field--toggle", error && "has-error")} data-key=${field.key} data-type="toggle">
          <${Toggle} id=${id} checked=${!!value} label=${field.label} description=${field.help}
            disabled=${field.disabled || field.readonly} onChange=${set}/>
          ${error && html`<p class="q-field__error" role="alert"><${Icon} name="circle-exclamation-point" size=${14}/>${error}</p>`}
        </div>`;
    case "text": case "ip": case "cidr": case "hostname": case "email":
        return html`<${FieldShell} field=${field} id=${id} error=${error}>
          <${TextInput} field=${field} id=${id} value=${value} onInput=${set} error=${error} type=${field.type}/></${FieldShell}>`;
    case "password":
        return html`<${FieldShell} field=${field} id=${id} error=${error}>
          <${PasswordInput} field=${field} id=${id} value=${value} onInput=${set} error=${error} values=${values} setExtra=${setExtra}/></${FieldShell}>`;
    case "number":
        return html`<${FieldShell} field=${field} id=${id} error=${error}>
          <div class="q-inputgroup q-inputgroup--number">
            <input id=${id} class="q-input q-num" type="number" value=${value ?? ""} min=${field.min} max=${field.max}
              step=${field.step} placeholder=${field.placeholder} disabled=${field.disabled} readonly=${field.readonly}
              aria-invalid=${error ? "true" : undefined} aria-describedby=${describedBy(field, id, error)}
              onInput=${(e) => set(e.currentTarget.value)}/>
            ${field.unit && html`<span class="q-inputgroup__addon">${field.unit}</span>`}
          </div></${FieldShell}>`;
    case "select":
        return html`<${FieldShell} field=${field} id=${id} error=${error}>
          <${SelectInput} field=${field} id=${id} value=${value} onInput=${set} error=${error}/></${FieldShell}>`;
    case "multiselect":
        return html`<${FieldShell} field=${field} id=${id} error=${error}>
          <${MultiSelect} field=${field} id=${id} value=${value} onInput=${set} error=${error}/></${FieldShell}>`;
    case "list":
        return html`<${FieldShell} field=${field} id=${id} error=${error}>
          <${ListInput} field=${field} id=${id} value=${value} onInput=${set} error=${error}/></${FieldShell}>`;
    case "table":
        return html`<${FieldShell} field=${field} id=${id} error=${error}>
          <${TableInput} field=${field} id=${id} value=${value} onInput=${set} error=${error}/></${FieldShell}>`;
    case "info":
        return html`<div class="q-field q-field--info" data-type="info" data-key=${field.key}>
          <div class="q-infonote"><${Icon} name=${field.icon || "info"} size=${16}/>
            <div>${field.label && html`<p class="q-infonote__title">${field.label}</p>`}
              <p class="q-infonote__text">${field.text || field.help || field.value}</p></div></div></div>`;
    case "warning":
        return html`<div class="q-field q-field--warning" data-type="warning" data-key=${field.key}>
          <${Notice} tone=${field.level === "danger" ? "danger" : field.level === "info" ? "info" : "warning"} title=${field.label}>
            ${field.text || field.help || field.value}</${Notice}></div>`;
    case "qr": {
        const v = field.value_from ? get(all, field.value_from) ?? get(values, field.value_from) : field.value;
        return html`<div class="q-field q-field--qr" data-type="qr" data-key=${field.key}>
          ${v ? html`<${QR} value=${v} label=${field.label} caption=${field.help} size=${field.size || 168}/>`
              : html`<p class="q-field__help">${field.empty || "The code appears here once it is ready."}</p>`}</div>`;
    }
    case "action":
        return html`<${ActionField} field=${field} values=${values} ctx=${ctx} onValues=${onValues}/>`;
    case "secret_reveal":
        return html`<div class="q-field q-field--secret" data-type="secret_reveal" data-key=${field.key}>
          <${SecretReveal} label=${field.label} help=${field.help} value=${field.value}
            load=${field.value === undefined ? () => ctx.runAction(field.action || field.key, {}).then((r) => r.secret ?? r.value) : undefined}/></div>`;
    default:
        return html`<div class="q-field" data-type=${field.type}><${Notice} tone="warning">
          This setting (${field.type}) needs a newer Control Center.</${Notice}></div>`;
    }
}

const WIDE = new Set(["toggle", "info", "warning", "table", "multiselect", "qr", "secret_reveal", "action", "list"]);

/** Full-width fields; short inputs sit two to a row on wide screens unless the field says width: "full". */
export function isWide(f) {
    if (f.width === "full") return true;
    if (f.width === "half") return false;
    return WIDE.has(f.type) || (f.type === "select" && chooseStyle(f) !== "dropdown");
}

/** Every visible field of one module, in order. Consecutive short fields sit side by side on wide screens. */
export function FieldList({ fields = [], values = {}, all = {}, errors = {}, onChange, onValues, ctx, idPrefix = "f" }) {
    const visible = fields.filter((f) => isVisible(f, values, all));
    return html`<div class="q-fields">
      ${visible.map((f) => html`<div key=${f.key || `${f.type}-${f.label}`} class=${cx("q-fields__item",
          f.width === "half" && "is-half", isWide(f) && "is-wide")}>
        <${Field} field=${f} value=${values[f.key]} values=${values} all=${all} error=${errors[f.key]}
          onChange=${onChange} onValues=${onValues} ctx=${ctx} idPrefix=${idPrefix}/></div>`)}
    </div>`;
}

/* Shared by the People, Device vault and Logins pages (S2). Not a page itself: the shell only loads
 * pages/<letter>...js, and this file starts with "_". Secrets are only ever shown by <SecretReveal>, once, from the
 * result of the action that made them; lists never carry them. */
import {
    html, useState, useEffect, useCallback, useRef, Button, Notice, QR, SecretReveal, Modal, Icon, FieldList,
    validateFields, collectValues, initialValues,
} from "../ui/index.js";

/** pages/identity.css, once per document (Cockpit's CSP allows stylesheets from 'self'). */
export function useIdentityStyles() {
    useEffect(() => {
        if (typeof document === "undefined" || document.querySelector('link[data-q-styles="identity"]')) return;
        const link = document.createElement("link");
        link.rel = "stylesheet";
        link.href = new URL("./identity.css", import.meta.url).href;
        link.dataset.qStyles = "identity";
        document.head.appendChild(link);
    }, []);
}

export const errorText = (e) => (e && (e.message || e.error)) || String(e || "Something went wrong.");

/** An action's result, or throws its error (one JSON object; `error` or `ok: false` mean it failed). */
export async function runAction(ctx, module, name, payload = {}) {
    const res = await ctx.api.action(module, name, payload);
    if (res && res.error) throw new Error(res.error);
    return res || {};
}

/**
 * useList(ctx, module, action, key): {rows, values, loading, error, reload, notSetUp}
 * notSetUp: the module answered that it is not set up yet (the page then points to Setup).
 */
export function useList(ctx, module, action, key) {
    const [state, setState] = useState({ rows: null, values: {}, loading: true, error: null });
    const alive = useRef(true);
    const reload = useCallback(async () => {
        setState((s) => ({ ...s, loading: true }));
        try {
            const res = await runAction(ctx, module, action, {});
            const values = res.values || {};
            if (alive.current) setState({ rows: values[key] || [], values, loading: false, error: null });
        } catch (e) {
            if (alive.current) setState({ rows: null, values: {}, loading: false, error: e });
        }
    }, [ctx.api, module, action, key]);
    useEffect(() => { alive.current = true; reload(); return () => { alive.current = false; }; }, [reload]);
    const notSetUp = !!state.error && /not set up|Apply/i.test(errorText(state.error));
    return { ...state, reload, notSetUp };
}

/** A small form for a sheet or modal: fields (schema style), values, errors, a submit that validates first. */
export function useForm(fields, initial = {}) {
    const [values, setValues] = useState(() => ({ ...initialValues(fields), ...initial }));
    const [errors, setErrors] = useState({});
    const onChange = (k, v) => { setValues((s) => ({ ...s, [k]: v })); setErrors((e) => ({ ...e, [k]: undefined })); };
    const check = () => {
        const errs = validateFields(fields, values, {});
        setErrors(errs);
        return Object.keys(errs).length === 0;
    };
    const reset = (to = {}) => { setValues({ ...initialValues(fields), ...to }); setErrors({}); };
    return { values, setValues, errors, setErrors, onChange, check, reset, collect: () => collectValues(fields, values, {}) };
}

export function Form({ fields, form, prefix }) {
    return html`<${FieldList} fields=${fields} values=${form.values} errors=${form.errors} onChange=${form.onChange}
        idPrefix=${prefix}/>`;
}

/**
 * The result of an action that made something: its message, a QR and/or link, the secret behind "Show it once".
 * <ActionResult result=${res} title="Aroha can sign in"/>
 */
export function ActionResult({ result, title, help = "Shown once. Give it to them, or keep it in a password manager.", children }) {
    if (!result) return null;
    const failed = result.ok === false;
    return html`<div class="qi-done" data-result=${failed ? "failed" : "ok"}>
      <div class="qi-done__head">
        <span class="qi-done__badge"><${Icon} name=${failed ? "circle-x" : "circle-check"} size=${22}/></span>
        <div><p class="qi-done__title">${failed ? "That did not work" : title}</p></div>
      </div>
      ${result.message && html`<p class="qi-done__text">${result.message}</p>`}
      ${(result.qr || result.secret) && html`<div class="qi-done__pair">
        ${result.qr && html`<div class="qi-done__qr"><${QR} value=${result.qr} label=${result.qr_label || "Scan with a phone"}
            size=${156} copy=${false}/></div>`}
        ${result.secret && html`<${SecretReveal} value=${result.secret} label=${result.secret_label || "Secret"}
            help=${help}/>`}
      </div>`}
      ${result.url && html`<p><a class="q-link" href=${result.url} target="_blank" rel="noopener">
        ${result.url_label || "Open the link"} <${Icon} name="external-link" size=${14}/></a></p>`}
      ${children}
    </div>`;
}

/** Are you sure? A modal with a danger or primary button that runs `onConfirm` (a promise). */
export function Confirm({ open, title, body, button = "Yes", tone = "danger", icon = "triangle-exclamation-point",
                          onConfirm, onClose }) {
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState(null);
    useEffect(() => { if (open) { setBusy(false); setError(null); } }, [open]);
    const go = async () => {
        setBusy(true);
        setError(null);
        try {
            await onConfirm();
        } catch (e) {
            setError(errorText(e));
            setBusy(false);
        }
    };
    return html`<${Modal} open=${open} onClose=${onClose} title=${title} icon=${icon} tone=${tone} size="sm"
        footer=${html`<${Button} variant="ghost" onClick=${onClose}>Cancel</${Button}>
          <${Button} variant=${tone === "danger" ? "danger" : "primary"} loading=${busy} onClick=${go} data-autofocus>${button}</${Button}>`}>
      <p class="qi-done__text">${body}</p>
      ${error && html`<${Notice} tone="danger">${error}</${Notice}>`}
    </${Modal}>`;
}

/** The "not set up yet" and "could not load" states of a page. */
export function LoadProblem({ list, setupHref, what }) {
    if (list.notSetUp) {
        return html`<${Notice} tone="info" title=${`${what} is not set up yet`}
            actions=${html`<${Button} size="sm" icon="wand-sparkles" href=${setupHref}>Set it up</${Button}>`}>
          ${errorText(list.error)}</${Notice}>`;
    }
    return html`<${Notice} tone="danger" title=${`Could not load ${what.toLowerCase()}`}
        actions=${html`<${Button} size="sm" icon="refresh-cw" onClick=${list.reload}>Try again</${Button}>`}>
      ${errorText(list.error)}</${Notice}>`;
}

export const KIND_ICONS = {
    router: "router", camera: "video", switch: "ethernet-port", printer: "file-text", nas: "hard-drive",
    other: "cpu", tv: "tv", kiosk: "monitor", capture: "mic", service: "bot",
};

export function KindIcon({ kind }) {
    return html`<span class=${`qi-kind qi-kind--${kind}`} aria-hidden="true"><${Icon} name=${KIND_ICONS[kind] || "circle"} size=${17}/></span>`;
}

/** "2026-11-26 10:45" -> "26 Nov" (this year) or "26 Nov 2025". */
export function shortDate(text) {
    const m = String(text || "").match(/^(\d{4})-(\d\d)-(\d\d)/);
    if (!m) return text || "";
    const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
    const now = new Date();
    return `${Number(m[3])} ${months[Number(m[2]) - 1]}${Number(m[1]) === now.getFullYear() ? "" : ` ${m[1]}`}`;
}

/* Modal, Sheet (side or bottom panel), Toasts. Focus is trapped while open and given back on close. */
import { html, useEffect, useRef, useState, useCallback, createContext, useContext, createPortal } from "./html.js";
import { Icon } from "./icons.js";
import { IconButton } from "./primitives.js";
import { cx, uid } from "./util.js";

const FOCUSABLE = 'a[href],button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex="-1"])';

function useFocusTrap(open, ref, onClose, dismissible) {
    useEffect(() => {
        if (!open) return undefined;
        const before = document.activeElement;
        const node = ref.current;
        // the element marked data-autofocus, else the dialog itself (so no focus ring lands on a random link)
        const first = node && node.querySelector("[data-autofocus]");
        (first || node)?.focus?.();
        const onKey = (e) => {
            if (e.key === "Escape" && dismissible) {
                e.stopPropagation();
                onClose && onClose();
            } else if (e.key === "Tab" && node) {
                const items = [...node.querySelectorAll(FOCUSABLE)].filter((el) => el.offsetParent !== null || el === document.activeElement);
                if (!items.length) return;
                const a = items[0];
                const z = items[items.length - 1];
                if (e.shiftKey && document.activeElement === a) { e.preventDefault(); z.focus(); }
                else if (!e.shiftKey && document.activeElement === z) { e.preventDefault(); a.focus(); }
            }
        };
        document.addEventListener("keydown", onKey, true);
        document.documentElement.classList.add("q-noscroll");
        return () => {
            document.removeEventListener("keydown", onKey, true);
            document.documentElement.classList.remove("q-noscroll");
            if (before && before.focus) before.focus();
        };
    }, [open]);
}

function portal(node) {
    return typeof document !== "undefined" && document.body ? createPortal(node, document.body) : node;
}

/**
 * <Modal open title="Install the driver?" description="..." onClose=${...} footer=${html`<Button ...>`} size="sm|md|lg">
 *   body
 * </Modal>
 */
export function Modal({ open, onClose, title, description, icon, tone, children, footer, size = "md",
                        dismissible = true, class: klass }) {
    const ref = useRef(null);
    const ids = useRef({ t: uid("modal-t"), d: uid("modal-d") }).current;
    useFocusTrap(open, ref, onClose, dismissible);
    if (!open) return null;
    return portal(html`<div class="q-overlay" onClick=${(e) => { if (e.target === e.currentTarget && dismissible) onClose && onClose(); }}>
      <div class=${cx("q-modal", `q-modal--${size}`, klass)} role="dialog" aria-modal="true" aria-labelledby=${ids.t}
          aria-describedby=${description ? ids.d : undefined} ref=${ref} tabindex="-1">
        <header class="q-modal__head">
          ${icon && html`<span class=${cx("q-modal__icon", tone && `q-tone--${tone}`)}><${Icon} name=${icon} size=${20}/></span>`}
          <div class="q-modal__titles">
            <h2 class="q-modal__title" id=${ids.t}>${title}</h2>
            ${description && html`<p class="q-modal__desc" id=${ids.d}>${description}</p>`}
          </div>
          ${dismissible && html`<${IconButton} icon="x" label="Close" size="sm" onClick=${onClose}/>`}
        </header>
        ${children && html`<div class="q-modal__body">${children}</div>`}
        ${footer && html`<footer class="q-modal__foot">${footer}</footer>`}
      </div>
    </div>`);
}

/** <Sheet open side="right|left|bottom" title="..." onClose=${...}>...</Sheet> - a panel that slides in. */
export function Sheet({ open, onClose, side = "right", title, children, footer, class: klass, label }) {
    const ref = useRef(null);
    const tid = useRef(uid("sheet")).current;
    useFocusTrap(open, ref, onClose, true);
    if (!open) return null;
    return portal(html`<div class="q-overlay q-overlay--sheet" onClick=${(e) => { if (e.target === e.currentTarget) onClose && onClose(); }}>
      <aside class=${cx("q-sheet", `q-sheet--${side}`, klass)} role="dialog" aria-modal="true"
          aria-labelledby=${title ? tid : undefined} aria-label=${title ? undefined : label} ref=${ref} tabindex="-1">
        ${title && html`<header class="q-sheet__head"><h2 class="q-sheet__title" id=${tid}>${title}</h2>
          <${IconButton} icon="x" label="Close" size="sm" onClick=${onClose}/></header>`}
        <div class="q-sheet__body">${children}</div>
        ${footer && html`<footer class="q-sheet__foot">${footer}</footer>`}
      </aside>
    </div>`);
}

/* ------------------------------------------------------------------------------------------------ toasts */
const ToastContext = createContext(() => {});

/** const toast = useToast(); toast({ title: "Saved", body: "...", tone: "success" }) */
export function useToast() {
    return useContext(ToastContext);
}

export function ToastProvider({ children }) {
    const [toasts, setToasts] = useState([]);
    const dismiss = useCallback((id) => setToasts((t) => t.filter((x) => x.id !== id)), []);
    const push = useCallback((t) => {
        const id = uid("toast");
        const toast = { tone: "info", timeout: t.tone === "danger" ? 9000 : 5000, ...t, id };
        setToasts((list) => [...list.slice(-3), toast]);
        if (toast.timeout) setTimeout(() => dismiss(id), toast.timeout);
        return id;
    }, [dismiss]);
    const icons = { success: "circle-check", danger: "circle-x", warning: "triangle-exclamation-point", info: "info", accent: "sparkles" };
    return html`<${ToastContext.Provider} value=${push}>
      ${children}
      <div class="q-toasts" aria-live="polite" aria-relevant="additions">
        ${toasts.map((t) => html`<div key=${t.id} class=${cx("q-toast", `q-tone--${t.tone}`)} role=${t.tone === "danger" ? "alert" : "status"}>
          <span class="q-toast__icon"><${Icon} name=${icons[t.tone] || "info"} size=${18}/></span>
          <div class="q-toast__text">${t.title && html`<p class="q-toast__title">${t.title}</p>`}
            ${t.body && html`<p class="q-toast__body">${t.body}</p>`}</div>
          <${IconButton} icon="x" label="Dismiss" size="sm" onClick=${() => dismiss(t.id)}/>
        </div>`)}
      </div>
    </${ToastContext.Provider}>`;
}

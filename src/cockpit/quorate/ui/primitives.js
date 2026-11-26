/* Building blocks: Button, Badge, Pill, Card, StatTile, Toggle, Tabs, Table, EmptyState, Skeleton, Notice ... */
import { html, useRef, useState, useEffect } from "./html.js";
import { Icon } from "./icons.js";
import { cx, uid } from "./util.js";

/* ------------------------------------------------------------------------------------------------ buttons */
/**
 * <Button variant="primary|secondary|ghost|danger" size="sm|md|lg" icon="plus" iconRight="arrow-right" loading block
 *         href=... onClick=...>Label</Button>
 */
export function Button({ variant = "secondary", size = "md", icon, iconRight, loading = false, block = false, href,
                         type = "button", disabled, class: klass, children, ...rest }) {
    const cls = cx("q-btn", `q-btn--${variant}`, `q-btn--${size}`, block && "q-btn--block",
        loading && "q-btn--loading", !children && "q-btn--icon-only", klass);
    const iconSize = size === "lg" ? 18 : 16;
    const inner = html`
      ${loading ? html`<span class="q-spinner q-spinner--btn" aria-hidden="true"></span>`
                : icon && html`<${Icon} name=${icon} size=${iconSize}/>`}
      ${children && html`<span class="q-btn__label">${children}</span>`}
      ${iconRight && !loading && html`<${Icon} name=${iconRight} size=${iconSize} class="q-btn__after"/>`}`;
    if (href && !disabled) {
        return html`<a class=${cls} href=${href} ...${rest}>${inner}</a>`;
    }
    return html`<button class=${cls} type=${type} disabled=${disabled || loading} aria-busy=${loading ? "true" : undefined}
        ...${rest}>${inner}</button>`;
}

/** A square button with only an icon; label is required (screen readers, tooltip). */
export function IconButton({ icon, label, size = "md", variant = "ghost", class: klass, ...rest }) {
    return html`<button type="button" class=${cx("q-btn", `q-btn--${variant}`, `q-btn--${size}`, "q-btn--icon-only", klass)}
        aria-label=${label} title=${label} ...${rest}><${Icon} name=${icon} size=${size === "sm" ? 15 : 17}/></button>`;
}

/* ------------------------------------------------------------------------------------------------ badges */
/** <Badge tone="neutral|accent|success|warning|danger|info" icon="check">Text</Badge> */
export function Badge({ tone = "neutral", icon, dot = false, class: klass, children, ...rest }) {
    return html`<span class=${cx("q-badge", `q-tone--${tone}`, klass)} ...${rest}>
      ${dot && html`<span class="q-badge__dot" aria-hidden="true"></span>`}
      ${icon && html`<${Icon} name=${icon} size=${13}/>`}${children}</span>`;
}

/** A rounded status pill with a dot: <Pill tone="success" pulse>Healthy</Pill> */
export function Pill({ tone = "neutral", pulse = false, class: klass, children, ...rest }) {
    return html`<span class=${cx("q-pill", `q-tone--${tone}`, pulse && "q-pill--pulse", klass)} ...${rest}>
      <span class="q-pill__dot" aria-hidden="true"></span>${children}</span>`;
}

/* ------------------------------------------------------------------------------------------------ surfaces */
/**
 * <Card title="Storage" subtitle="..." icon="hard-drive" actions=${...} footer=${...} interactive href=...>
 * `flush` removes the body padding (for tables), `tone` adds a colored edge.
 */
export function Card({ title, subtitle, icon, actions, footer, children, flush = false, interactive = false, href,
                       tone, class: klass, headingLevel = 3, ...rest }) {
    const Tag = href ? "a" : "section";
    const H = `h${headingLevel}`;
    const head = (title || actions || icon) && html`
      <header class="q-card__head">
        ${icon && html`<span class="q-card__icon"><${Icon} name=${icon} size=${18}/></span>`}
        <div class="q-card__titles">
          ${title && html`<${H} class="q-card__title">${title}</${H}>`}
          ${subtitle && html`<p class="q-card__subtitle">${subtitle}</p>`}
        </div>
        ${actions && html`<div class="q-card__actions">${actions}</div>`}
      </header>`;
    return html`<${Tag} class=${cx("q-card", interactive && "q-card--interactive", tone && `q-card--${tone}`, klass)}
        href=${href} ...${rest}>
      ${head}
      ${children !== undefined && children !== null && html`<div class=${cx("q-card__body", flush && "q-card__body--flush")}>${children}</div>`}
      ${footer && html`<footer class="q-card__foot">${footer}</footer>`}
    </${Tag}>`;
}

/**
 * <StatTile label="Storage" value="3.2" unit="TB" icon="hard-drive" tone="success" hint="of 14 TB" progress=${0.23}/>
 */
export function StatTile({ label, value, unit, icon, tone = "accent", hint, progress, loading = false, href, class: klass }) {
    const Tag = href ? "a" : "div";
    const pct = typeof progress === "number" ? Math.max(0, Math.min(1, progress)) : null;
    return html`<${Tag} class=${cx("q-stat", `q-tone--${tone}`, href && "q-stat--link", klass)} href=${href}>
      <div class="q-stat__top">
        <span class="q-stat__label">${label}</span>
        ${icon && html`<span class="q-stat__icon"><${Icon} name=${icon} size=${16}/></span>`}
      </div>
      ${loading ? html`<${Skeleton} width="60%" height=${30}/>` : html`
        <div class="q-stat__value"><span class="q-num">${value}</span>${unit && html`<span class="q-stat__unit">${unit}</span>`}</div>`}
      ${pct !== null && html`<div class="q-meter" role="meter" aria-valuemin="0" aria-valuemax="100"
          aria-valuenow=${Math.round(pct * 100)} aria-label=${label}><span class="q-meter__fill" ref=${(el) => el && el.style.setProperty("--q-fill", `${pct * 100}%`)}></span></div>`}
      ${hint && html`<div class="q-stat__hint">${hint}</div>`}
    </${Tag}>`;
}

/* ------------------------------------------------------------------------------------------------ controls */
/** <Toggle checked onChange=${(v) => ...} label="Use Tailscale" description="..."/> (a role=switch button) */
export function Toggle({ checked = false, onChange, label, description, disabled = false, id, size = "md",
                         class: klass, "aria-label": ariaLabel }) {
    const myId = useRef(id || uid("toggle")).current;
    const btn = html`<button type="button" role="switch" id=${myId} aria-checked=${checked ? "true" : "false"}
        aria-label=${label ? undefined : ariaLabel} aria-describedby=${description ? `${myId}-d` : undefined}
        class=${cx("q-switch", `q-switch--${size}`, checked && "is-on")} disabled=${disabled}
        onClick=${() => !disabled && onChange && onChange(!checked)}>
      <span class="q-switch__thumb" aria-hidden="true"></span></button>`;
    if (!label) return btn;
    return html`<div class=${cx("q-toggle", disabled && "is-disabled", klass)}>
      <div class="q-toggle__text">
        <label for=${myId} class="q-toggle__label">${label}</label>
        ${description && html`<p class="q-toggle__desc" id=${`${myId}-d`}>${description}</p>`}
      </div>
      ${btn}
    </div>`;
}

/** <Tabs tabs=${[{id, label, icon, badge}]} active="a" onChange=${setTab}/> with arrow-key navigation */
export function Tabs({ tabs, active, onChange, class: klass, label = "Sections" }) {
    const refs = useRef({});
    const onKey = (e, i) => {
        const d = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
        if (!d) return;
        e.preventDefault();
        const next = tabs[(i + d + tabs.length) % tabs.length];
        onChange && onChange(next.id);
        const el = refs.current[next.id];
        if (el) el.focus();
    };
    return html`<div class=${cx("q-tabs", klass)} role="tablist" aria-label=${label}>
      ${tabs.map((t, i) => html`<button type="button" role="tab" key=${t.id} id=${`tab-${t.id}`}
          ref=${(el) => { refs.current[t.id] = el; }} aria-selected=${t.id === active ? "true" : "false"}
          aria-controls=${`panel-${t.id}`} tabindex=${t.id === active ? 0 : -1}
          class=${cx("q-tab", t.id === active && "is-active")} onClick=${() => onChange && onChange(t.id)}
          onKeyDown=${(e) => onKey(e, i)}>
        ${t.icon && html`<${Icon} name=${t.icon} size=${15}/>`}${t.label}
        ${t.badge !== undefined && html`<span class="q-tab__badge">${t.badge}</span>`}
      </button>`)}
    </div>`;
}

export function TabPanel({ id, active, children }) {
    if (id !== active) return null;
    return html`<div role="tabpanel" id=${`panel-${id}`} aria-labelledby=${`tab-${id}`} class="q-tabpanel">${children}</div>`;
}

/* ------------------------------------------------------------------------------------------------ data */
/**
 * <Table columns=${[{key, label, align, width, render: (row) => ...}]} rows=${rows} rowKey="id" empty="Nothing yet"/>
 * On phones each row becomes a small card (labels come from the column headers).
 */
export function Table({ columns, rows, rowKey, empty = "Nothing here yet.", caption, class: klass, dense = false }) {
    if (!rows || !rows.length) {
        return html`<div class="q-table-empty">${empty}</div>`;
    }
    return html`<div class=${cx("q-table-wrap", klass)}>
      <table class=${cx("q-table", dense && "q-table--dense")}>
        ${caption && html`<caption class="q-visually-hidden">${caption}</caption>`}
        <thead><tr>${columns.map((c) => html`<th key=${c.key} scope="col" class=${c.align && `is-${c.align}`}
            width=${c.width}>${c.label}</th>`)}</tr></thead>
        <tbody>${rows.map((r, i) => html`<tr key=${rowKey ? r[rowKey] : i}>
          ${columns.map((c) => html`<td key=${c.key} class=${c.align && `is-${c.align}`} data-label=${c.label}>
            ${c.render ? c.render(r, i) : r[c.key]}</td>`)}</tr>`)}
        </tbody>
      </table></div>`;
}

/** Label/value rows: <KeyValue items=${[["Hostname", "quorate"], ...]}/> */
export function KeyValue({ items, class: klass }) {
    return html`<dl class=${cx("q-kv", klass)}>${items.filter(Boolean).map(([k, v], i) => html`
      <div class="q-kv__row" key=${i}><dt>${k}</dt><dd>${v}</dd></div>`)}</dl>`;
}

/* ------------------------------------------------------------------------------------------------ states */
/** <EmptyState icon="boxes" title="No apps yet" body="..." action=${html`<Button ...>`}/> */
export function EmptyState({ icon = "sparkles", title, body, action, class: klass, compact = false }) {
    return html`<div class=${cx("q-empty", compact && "q-empty--compact", klass)}>
      <div class="q-empty__icon"><${Icon} name=${icon} size=${compact ? 20 : 24}/></div>
      ${title && html`<h3 class="q-empty__title">${title}</h3>`}
      ${body && html`<p class="q-empty__body">${body}</p>`}
      ${action && html`<div class="q-empty__action">${action}</div>`}
    </div>`;
}

/** Shimmering placeholder: <Skeleton width="40%" height=${14}/> or <Skeleton lines=${3}/> */
export function Skeleton({ width = "100%", height = 14, radius, lines, class: klass }) {
    const set = (el) => {
        if (!el) return;
        el.style.width = typeof width === "number" ? `${width}px` : width;
        el.style.height = typeof height === "number" ? `${height}px` : height;
        if (radius !== undefined) el.style.borderRadius = typeof radius === "number" ? `${radius}px` : radius;
    };
    if (lines) {
        return html`<div class="q-skeleton-lines" aria-hidden="true">${Array.from({ length: lines }, (_, i) => html`
          <span key=${i} class=${cx("q-skeleton", klass)} ref=${(el) => {
            if (el) { el.style.width = i === lines - 1 ? "62%" : "100%"; el.style.height = `${height}px`; }
          }}></span>`)}</div>`;
    }
    return html`<span class=${cx("q-skeleton", klass)} aria-hidden="true" ref=${set}></span>`;
}

export function Spinner({ size = 18, label }) {
    return html`<span class="q-spinner" role=${label ? "status" : undefined} aria-label=${label}
        ref=${(el) => el && el.style.setProperty("--q-spinner-size", `${size}px`)}></span>`;
}

/** Inline message: <Notice tone="warning" title="Heads up">Body</Notice> */
export function Notice({ tone = "info", title, icon, children, actions, class: klass }) {
    const icons = { info: "info", warning: "triangle-exclamation-point", danger: "circle-exclamation-point",
                    success: "circle-check", accent: "sparkles", neutral: "info" };
    return html`<div class=${cx("q-notice", `q-tone--${tone}`, klass)} role=${tone === "danger" ? "alert" : undefined}>
      <span class="q-notice__icon"><${Icon} name=${icon || icons[tone] || "info"} size=${18}/></span>
      <div class="q-notice__body">
        ${title && html`<p class="q-notice__title">${title}</p>`}
        ${children && html`<div class="q-notice__text">${children}</div>`}
        ${actions && html`<div class="q-notice__actions">${actions}</div>`}
      </div>
    </div>`;
}

/** <Progress value=${0.4}/> or <Progress indeterminate/> */
export function Progress({ value = 0, indeterminate = false, tone = "accent", label = "Progress", class: klass }) {
    const pct = Math.max(0, Math.min(1, value)) * 100;
    return html`<div class=${cx("q-progress", `q-tone--${tone}`, indeterminate && "is-indeterminate", klass)}
        role="progressbar" aria-label=${label} aria-valuemin="0" aria-valuemax="100"
        aria-valuenow=${indeterminate ? undefined : Math.round(pct)}>
      <span class="q-progress__bar" ref=${(el) => el && el.style.setProperty("--q-fill", `${pct}%`)}></span></div>`;
}

export function Avatar({ name = "", size = 30, class: klass }) {
    const initials = name.split(/[\s._-]+/).filter(Boolean).slice(0, 2).map((p) => p[0].toUpperCase()).join("") || "?";
    return html`<span class=${cx("q-avatar", klass)} aria-hidden="true"
        ref=${(el) => el && el.style.setProperty("--q-avatar-size", `${size}px`)}>${initials}</span>`;
}

/** Page title block: <PageHeader eyebrow="Overview" title="Home" subtitle="..." actions=${...}/> */
export function PageHeader({ eyebrow, title, subtitle, actions, icon, class: klass }) {
    return html`<header class=${cx("q-pagehead", klass)}>
      <div class="q-pagehead__text">
        ${eyebrow && html`<p class="q-eyebrow">${icon && html`<${Icon} name=${icon} size=${14}/>`}${eyebrow}</p>`}
        <h1 class="q-pagehead__title">${title}</h1>
        ${subtitle && html`<p class="q-pagehead__subtitle">${subtitle}</p>`}
      </div>
      ${actions && html`<div class="q-pagehead__actions">${actions}</div>`}
    </header>`;
}

/** A titled region of a page. */
export function Section({ title, description, actions, children, class: klass }) {
    return html`<section class=${cx("q-section", klass)}>
      ${(title || actions) && html`<div class="q-section__head">
        <div>${title && html`<h2 class="q-section__title">${title}</h2>`}
          ${description && html`<p class="q-section__desc">${description}</p>`}</div>
        ${actions && html`<div class="q-section__actions">${actions}</div>`}
      </div>`}
      ${children}
    </section>`;
}

/** Re-render every `ms` (for relative times, polling UIs). */
export function useInterval(fn, ms) {
    const saved = useRef(fn);
    saved.current = fn;
    useEffect(() => {
        if (!ms) return undefined;
        const t = setInterval(() => saved.current(), ms);
        return () => clearInterval(t);
    }, [ms]);
}

/** Toggleable boolean state helper. */
export function useToggle(initial = false) {
    const [on, set] = useState(initial);
    return [on, () => set((v) => !v), set];
}

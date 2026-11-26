/* AppShell: sidebar with grouped, collapsible navigation; top bar with server name, edition, health and user;
 * a drawer on phones (<= 640 px). */
import { html, useState, useEffect } from "./html.js";
import { Icon } from "./icons.js";
import { Mark, Wordmark } from "./brand.js";
import { IconButton, Pill, Avatar } from "./primitives.js";
import { Sheet } from "./overlay.js";
import { ThemeSwitch } from "./theme.js";
import { cx, readStore, writeStore } from "./util.js";

const COLLAPSE_KEY = "quorate.sidebar.collapsed";

/** Group pages for the sidebar: groups ordered by their first page's order. */
export function buildNav(pages) {
    const groups = new Map();
    for (const p of [...pages].sort((a, b) => a.order - b.order)) {
        if (p.hidden) continue;
        const g = p.group || "Manage";
        if (!groups.has(g)) groups.set(g, []);
        groups.get(g).push(p);
    }
    return [...groups.entries()].map(([group, items]) => ({ group, items }));
}

function NavList({ nav, current, collapsed, onNavigate }) {
    return html`<nav class="q-nav" aria-label="Control Center">
      ${nav.map((g) => html`<div class="q-nav__group" key=${g.group}>
        <p class="q-nav__heading" aria-hidden=${collapsed ? "true" : undefined}>${g.group}</p>
        <ul class="q-nav__list">
          ${g.items.map((p) => html`<li key=${p.id}>
            <a class=${cx("q-nav__item", current === p.id && "is-active")} href=${`#/${p.id}`}
                aria-current=${current === p.id ? "page" : undefined} title=${collapsed ? p.title : undefined}
                onClick=${() => onNavigate && onNavigate(p.id)}>
              <${Icon} name=${p.icon || "circle"} size=${17}/>
              <span class="q-nav__label">${p.title}</span>
              ${p.badge && html`<span class="q-nav__badge">${p.badge}</span>`}
            </a></li>`)}
        </ul>
      </div>`)}
    </nav>`;
}

function Brand({ dod, editionLabel, collapsed }) {
    return html`<a class="q-brand" href="#/home" aria-label="Quorate home">
      <${Mark} size=${collapsed ? 30 : 28} dod=${dod}/>
      ${!collapsed && html`<span class="q-brand__text"><${Wordmark} height=${17}/>
        <span class="q-brand__edition">${editionLabel}</span></span>`}
    </a>`;
}

/**
 * <AppShell nav=${buildNav(pages)} current="home" server="quorate" edition="consumer-server" editionLabel="Server"
 *           dod=${false} health=${{tone: "success", label: "Healthy"}} user=${{name: "jim"}} themeMode="auto"
 *           onThemeMode=${fn} pageTitle="Home" top=${banner} bottom=${banner}>page</AppShell>
 */
export function AppShell({ nav = [], current, server, editionLabel, edition, dod = false, health, user, themeMode,
                           onThemeMode, pageTitle, children, version, top, bottom, tools }) {
    const [collapsed, setCollapsed] = useState(() => readStore(COLLAPSE_KEY, false));
    const [drawer, setDrawer] = useState(false);
    useEffect(() => writeStore(COLLAPSE_KEY, collapsed), [collapsed]);
    useEffect(() => setDrawer(false), [current]);
    const sidebar = (inDrawer) => html`
      <div class="q-sidebar__top"><${Brand} dod=${dod} editionLabel=${editionLabel} collapsed=${collapsed && !inDrawer}/></div>
      <div class="q-sidebar__scroll"><${NavList} nav=${nav} current=${current} collapsed=${collapsed && !inDrawer}
          onNavigate=${() => setDrawer(false)}/></div>
      <div class="q-sidebar__foot">
        ${(!collapsed || inDrawer) && html`<${ThemeSwitch} mode=${themeMode} onChange=${onThemeMode} compact=${true}/>`}
        ${!inDrawer && html`<${IconButton} icon=${collapsed ? "panel-left-open" : "panel-left-close"}
            label=${collapsed ? "Expand the sidebar" : "Collapse the sidebar"} size="sm" onClick=${() => setCollapsed(!collapsed)}/>`}
      </div>`;
    return html`<div class=${cx("q-app", collapsed && "is-collapsed", dod && "is-dod", top && "has-classbar")} data-edition=${edition}>
      ${top}
      <a class="q-skip" href="#q-main">Skip to content</a>
      <aside class="q-sidebar" aria-label="Sidebar">${sidebar(false)}</aside>
      <${Sheet} open=${drawer} onClose=${() => setDrawer(false)} side="left" label="Menu" class="q-drawer">${sidebar(true)}</${Sheet}>
      <div class="q-frame">
        <header class="q-topbar">
          <div class="q-topbar__left">
            <${IconButton} icon="menu" label="Open the menu" class="q-topbar__menu" onClick=${() => setDrawer(true)}/>
            <span class="q-topbar__mark"><${Mark} size=${24} dod=${dod}/></span>
            <div class="q-topbar__crumbs">
              <span class="q-topbar__server"><${Icon} name="server" size=${15}/><span class="q-topbar__servername">${server || "Quorate"}</span></span>
              ${pageTitle && html`<${Icon} name="chevron-right" size=${14} class="q-topbar__sep"/><span class="q-topbar__page">${pageTitle}</span>`}
            </div>
          </div>
          <div class="q-topbar__right">
            ${editionLabel && html`<span class=${cx("q-edition", dod && "q-edition--dod")} title=${`Edition: ${editionLabel}`}>${editionLabel}</span>`}
            ${health && html`<${Pill} tone=${health.tone} pulse=${health.tone === "success"} class="q-topbar__health"
                title=${health.detail || health.label}>${health.label}</${Pill}>`}
            ${tools}
            ${user && user.name && html`<span class="q-user" title=${`Signed in as ${user.full_name || user.name}`}>
              <${Avatar} name=${user.full_name || user.name} size=${28}/><span class="q-user__name">${user.name}</span></span>`}
          </div>
        </header>
        <main class="q-main" id="q-main" tabindex="-1">${children}</main>
        ${version && html`<footer class="q-foot">Quorate ${version}</footer>`}
      </div>
      ${bottom}
    </div>`;
}

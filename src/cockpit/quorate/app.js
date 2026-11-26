/* The Control Center shell: finds the pages, routes #/<page>/<more>, loads `quorate-setup status`, applies the
 * edition's theme, and wraps DOD editions in the classification banner and the consent gate. main.js starts it. */
import { html, render, useState, useEffect, useCallback, useMemo, Component } from "./ui/html.js";
import {
    AppShell, buildNav, ToastProvider, useToast, useThemeMode, applyTheme, ClassificationBanner, ConsentGate,
    EmptyState, Button, Skeleton, Icon, isDod, healthOf, hostnameOf, classificationOf, editionShort,
} from "./ui/index.js";
import { THEME_KEY } from "./ui/theme.js";
import { readStore, writeStore } from "./ui/util.js";

const EDITION_KEY = "quorate.edition";   // remembered so the next visit starts in the right theme (no flash)
import { createApi, isAdminProblem } from "./api.js";
import { NotificationCenter } from "./ui/notify.js";      // U4: the bell in the top bar
import { KeepSettings, pendingChanges, useKeepOwned } from "./ui/pending.js";

export const BUILTIN_PAGES = ["home.js", "wizard.js"];

/** Where each known page sits in the navigation (U6, wave 3): six groups in one order. The pages export the same
 * values; this keeps the sidebar coherent when a page (or a new one, like S8's directory) says something else. */
export const NAV_LAYOUT = {
    home: ["Overview", 0], apps: ["Overview", 10],
    people: ["People", 20], devices: ["People", 22], logins: ["People", 24], vault: ["People", 26], directory: ["People", 28],
    files: ["Files & storage", 30], storage: ["Files & storage", 34],
    ai: ["AI", 40], "ai-hardware": ["AI", 42],
    network: ["Network & security", 50], compliance: ["Network & security", 60],
    system: ["System", 80], wizard: ["System", 900],
};

/** {id, title, icon, order, editions, group, Page} from a page module (named exports or a default object). */
export function normalizePage(mod, file) {
    const m = mod && mod.default && mod.default.Page ? mod.default : mod;
    if (!m || typeof m.Page !== "function") return null;
    const id = m.id || String(file).replace(/\.js$/, "");
    const place = NAV_LAYOUT[id];
    return {
        id, title: m.title || id, icon: m.icon || (id === "directory" ? "contact" : "circle"),
        order: place ? place[1] : typeof m.order === "number" ? m.order : 500,
        group: place ? place[0] : m.group || "System", editions: m.editions || "*", Page: m.Page, hidden: !!m.hidden,
    };
}

export function pageMatchesEdition(page, edition) {
    const e = page.editions;
    if (!e || e === "*" || e === "all") return true;
    if (!edition) return true;
    return (Array.isArray(e) ? e : [e]).includes(edition);
}

/** List pages/ (no administrative access needed) and import each <id>.js. A broken page is skipped, not fatal. */
export async function discoverPages(api, importer = (file) => import(`./pages/${file}`)) {
    let files;
    try {
        files = await api.listPages();
        if (!files.length) files = BUILTIN_PAGES;
    } catch (e) {
        files = BUILTIN_PAGES;
    }
    const loaded = await Promise.all(files.map(async (file) => {
        try {
            return normalizePage(await importer(file), file);
        } catch (e) {
            console.warn(`Quorate: page ${file} did not load:`, e);
            return null;
        }
    }));
    const seen = new Set();
    return loaded.filter((p) => p && !seen.has(p.id) && seen.add(p.id)).sort((a, b) => a.order - b.order);
}

export function parseRoute(hash) {
    const h = String(hash || "").replace(/^#\/?/, "");
    const [path, query] = h.split("?");
    const parts = path.split("/").filter(Boolean).map((p) => { try { return decodeURIComponent(p); } catch (e) { return p; } });
    return { page: parts[0] || "", rest: parts.slice(1), query: new URLSearchParams(query || "") };
}

class PageBoundary extends Component {
    constructor() { super(); this.state = { error: null }; }
    componentDidCatch(error) { this.setState({ error }); console.error(error); }
    render({ children, title }, { error }) {
        if (!error) return children;
        return html`<div class="q-page q-page--narrow"><${EmptyState} icon="circle-exclamation-point"
            title=${`${title || "This page"} ran into a problem`} body=${String(error.message || error)}
            action=${html`<${Button} icon="refresh-cw" onClick=${() => this.setState({ error: null })}>Try again</${Button}>`}/></div>`;
    }
}

function AdminNeeded({ onRetry, checking }) {
    return html`<div class="q-page q-page--narrow q-admin">
      <div class="q-admin__card">
        <span class="q-admin__icon"><${Icon} name="lock-keyhole" size=${26}/></span>
        <h1 class="q-admin__title">Administrative access needed</h1>
        <p class="q-admin__body">The Control Center changes how this server is set up, so Cockpit has to let it act as
          administrator. Press <b>Limited access</b> at the top right of Cockpit and turn on <b>administrative access</b>.
          This page carries on by itself once it is on.</p>
        <ol class="q-admin__steps">
          <li><span class="q-admin__n">1</span><span>Find <b>Limited access</b> in Cockpit's top bar.</span></li>
          <li><span class="q-admin__n">2</span><span>Choose <b>Turn on administrative access</b> and type your password.</span></li>
          <li><span class="q-admin__n">3</span><span>Come back here. Nothing else to do.</span></li>
        </ol>
        <${Button} icon="refresh-cw" loading=${checking} onClick=${onRetry}>Check again</${Button}>
      </div>
    </div>`;
}

function LoadError({ error, onRetry }) {
    return html`<div class="q-page q-page--narrow"><${EmptyState} icon="server" title="Could not read this server"
        body=${error.message || String(error)} action=${html`<${Button} icon="refresh-cw" onClick=${onRetry}>Try again</${Button}>`}/></div>`;
}

function LoadingPage() {
    return html`<div class="q-page" aria-busy="true" aria-label="Loading">
      <${Skeleton} width="18%" height=${12}/><div class="q-gap"></div><${Skeleton} width="38%" height=${32}/>
      <div class="q-gap-lg"></div>
      <div class="q-stats">${[0, 1, 2, 3].map((i) => html`<${Skeleton} key=${i} height=${118} radius=${16}/>`)}</div>
      <div class="q-gap-lg"></div><${Skeleton} height=${260} radius=${16}/></div>`;
}

function Shell({ api, importer }) {
    const toast = useToast();
    const [edition, setEdition] = useState(null);
    const [summary, setSummary] = useState(null);
    const [user, setUser] = useState(null);
    const [pages, setPages] = useState(null);
    const [status, setStatus] = useState(null);
    const [problem, setProblem] = useState(null);        // null | "admin" | Error
    const [checking, setChecking] = useState(false);
    const [route, setRoute] = useState(() => parseRoute(window.location.hash));
    const [themeMode, setThemeMode] = useThemeMode(edition || status?.edition);

    const loadStatus = useCallback(async () => {
        setChecking(true);
        try {
            const s = await api.status();
            setStatus(s);
            setProblem(null);
            if (s.edition) setEdition((e) => e || s.edition);
            return s;
        } catch (e) {
            setProblem(isAdminProblem(e) ? "admin" : e);
            return null;
        } finally {
            setChecking(false);
        }
    }, [api]);

    useEffect(() => {
        api.edition().then((e) => e && setEdition(e)).catch(() => {});
        api.summary().then((s) => s && setSummary(s)).catch(() => {});
        api.user().then(setUser).catch(() => {});
        discoverPages(api, importer).then(setPages);
        loadStatus();
        const onHash = () => setRoute(parseRoute(window.location.hash));
        window.addEventListener("hashchange", onHash);
        // Cockpit's Superuser.Current is "none", "init" (starting) or the bridge in use ("sudo", "pkexec"; "root"
        // when the person is root): anything else than none/init means administrative access is on.
        const off = api.onSuperuserChange((current) => { if (current && current !== "none" && current !== "init") loadStatus(); });
        return () => { window.removeEventListener("hashchange", onHash); off(); };
    }, []);

    const ed = edition || status?.edition || null;
    useEffect(() => { if (ed) writeStore(EDITION_KEY, ed); }, [ed]);
    const dod = isDod(ed);
    const visible = useMemo(() => (pages || []).filter((p) => pageMatchesEdition(p, ed)), [pages, ed]);
    const nav = useMemo(() => buildNav(visible), [visible]);

    const fallback = status && !status.done ? "wizard" : "home";
    const pageId = route.page || (status ? fallback : "");
    const page = visible.find((p) => p.id === pageId);
    useEffect(() => {
        if (!route.page && status && visible.some((p) => p.id === fallback)) {
            window.history.replaceState(null, "", `#/${fallback}`);
            setRoute(parseRoute(`#/${fallback}`));
        }
    }, [status, visible.length]);
    useEffect(() => {
        document.title = page ? `${page.title} · Quorate` : "Quorate";
    }, [page && page.id]);

    const navigate = useCallback((hash) => {
        const h = hash.startsWith("#") ? hash : `#/${hash}`;
        if (window.location.hash === h) setRoute(parseRoute(h));
        else window.location.hash = h;
    }, []);

    const level = classificationOf(status, summary);
    const ctx = {
        api, status, summary, edition: ed, isDod: dod, user, route, navigate, toast,
        refresh: loadStatus, pages: visible, theme: themeMode,
    };

    // S1's changes that undo themselves: one card above every page while one waits (the Network page and the
    // first-run wizard show their own)
    const owned = useKeepOwned();
    const pendings = useMemo(() => pendingChanges(status), [status]);
    const keep = pendings.length > 0 && !owned && page && page.id !== "network" && !problem
        && html`<div class="q-page q-keep-host"><${KeepSettings} api=${api} pendings=${pendings} toast=${toast} owner=${false}
            onDone=${() => loadStatus()}/></div>`;

    let body;
    if (problem === "admin") body = html`<${AdminNeeded} onRetry=${loadStatus} checking=${checking}/>`;
    else if (problem) body = html`<${LoadError} error=${problem} onRetry=${loadStatus}/>`;
    else if (!status || !pages) body = html`<${LoadingPage}/>`;
    else if (!page) body = html`<div class="q-page q-page--narrow"><${EmptyState} icon="map-pin" title="There is no such page"
        body="It may not be part of this edition." action=${html`<${Button} icon="house" href="#/home">Go to Home</${Button}>`}/></div>`;
    else body = html`${keep}<${PageBoundary} key=${page.id} title=${page.title}><${page.Page} ctx=${ctx}/></${PageBoundary}>`;

    const shell = html`<${AppShell} nav=${nav} current=${page && page.id} server=${hostnameOf(status, summary)}
        edition=${ed} editionLabel=${editionShort(ed)} dod=${dod} health=${problem ? null : healthOf(status, summary)}
        user=${user} themeMode=${themeMode} onThemeMode=${setThemeMode} pageTitle=${page && page.title}
        version=${status?.version} tools=${status && !problem && html`<${NotificationCenter} ctx=${ctx}/>`}
        top=${dod && html`<${ClassificationBanner} level=${level} position="top"/>`}
        bottom=${dod && html`<${ClassificationBanner} level=${level} position="bottom"/>`}>${body}</${AppShell}>`;

    if (!dod) return shell;
    const consent = status?.modules?.compliance?.consent_text || summary?.consent_text;
    return html`<${ConsentGate} level=${level} text=${consent || undefined}>${shell}</${ConsentGate}>`;
}

/** The whole app (tests render this with a fake api). */
export function App({ api, importer }) {
    return html`<${ToastProvider}><${Shell} api=${api} importer=${importer}/></${ToastProvider}>`;
}

/** Start the Control Center in `root` with Cockpit's `cockpit` object. */
export function start({ cockpit = window.cockpit, root = document.getElementById("app"), importer } = {}) {
    const api = createApi(cockpit);
    applyTheme(readStore(EDITION_KEY, null), readStore(THEME_KEY, "auto"));
    render(html`<${App} api=${api} importer=${importer}/>`, root);
    return api;
}

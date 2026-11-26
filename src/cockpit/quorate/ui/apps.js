/* App tiles and icons shared by Home and the wizard's success screen. */
import { html } from "./html.js";
import { Icon, ICON_NAMES } from "./icons.js";
import { cx } from "./util.js";

export const APP_ICONS = {
    plex: "film", jellyfin: "tv", seerr: "search", overseerr: "search", jellyseerr: "search", tdarr: "refresh-cw",
    sonarr: "tv", radarr: "film", prowlarr: "search", bazarr: "file-text", qbittorrent: "download", sabnzbd: "download",
    "uptime kuma": "activity", scrutiny: "hard-drive", filebrowser: "folder-open", duplicati: "archive", romm: "gamepad-2",
    crafty: "gamepad-2", "adguard home": "shield", homepage: "layout-dashboard", dockge: "container", portainer: "boxes",
    dozzle: "scroll-text", "open webui": "bot", cipher: "audio-lines", nextcloud: "cloud", authentik: "users",
    keycloak: "users", vaultwarden: "vault", grafana: "activity", headscale: "waypoints", samba: "folder-open",
    agents: "sparkles", "file shares": "folder-open",
    // wave-2 services (U6): identity, vault, files, game servers, AI and CIPHER as their stack.json names them
    accounts: "id-card", "your account": "user-round", "single sign-on admin": "shield-check", "gateway sign-in": "lock-keyhole",
    vault: "vault", files: "folder-open", sftpgo: "folder-open", valheim: "gamepad-2", palworld: "gamepad-2",
    minecraft: "gamepad-2", "ai endpoint": "sparkles", searxng: "search", lemonade: "cpu", "lemonade server": "cpu",
    vllm: "cpu", "vllm (rocm)": "cpu", "llama.cpp": "cpu", "llama.cpp (cuda)": "cpu", "ai join": "server",
    "cipher capture": "audio-lines", headscale: "waypoints",
};

/** A stable hue per app, kept in the brand's cool range (blue, violet, cyan, teal). */
export function appHue(name) {
    let h = 7;
    for (const c of String(name)) h = (h * 31 + c.charCodeAt(0)) % 9973;
    return 180 + (h % 120);
}

export function appIconName(app) {
    if (ICON_NAMES.includes(app.icon)) return app.icon;
    return APP_ICONS[String(app.name || "").toLowerCase()];
}

/** The rounded, tinted square with the app's icon (or its first letter). */
export function AppIcon({ app, size = 40, class: klass }) {
    const icon = appIconName(app);
    return html`<span class=${cx("q-appicon", klass)} aria-hidden="true" ref=${(el) => {
        if (el) { el.style.setProperty("--q-hue", appHue(app.name)); el.style.setProperty("--q-appicon-size", `${size}px`); }
    }}>${icon ? html`<${Icon} name=${icon} size=${Math.round(size / 2)}/>` : (app.name || "?")[0]}</span>`;
}

/** A card linking to one app: icon, name, what it is, a running dot. */
export function AppTile({ app, compact = false }) {
    const ok = !app.state || ["running", "healthy", "ok"].includes(app.state);
    const Tag = app.url ? "a" : "div";
    return html`<${Tag} class=${cx("q-apptile", compact && "q-apptile--compact")} href=${app.url}
        target=${app.url ? "_blank" : undefined} rel="noopener">
      <${AppIcon} app=${app} size=${compact ? 30 : 40}/>
      <span class="q-apptile__text"><span class="q-apptile__name">${app.name}</span>
        ${!compact && html`<span class="q-apptile__about">${app.about || app.group || ""}</span>`}</span>
      ${!compact && html`<span class=${`q-apptile__state ${ok ? "is-ok" : "is-bad"}`} title=${ok ? "Running" : app.state}
        role="img" aria-label=${ok ? "Running" : app.state}></span>`}
      ${app.url && html`<${Icon} name="arrow-up-right" size=${15} class="q-apptile__go"/>`}
    </${Tag}>`;
}

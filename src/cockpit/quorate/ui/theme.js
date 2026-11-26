/* Themes: each edition has a default (tokens.json "editions"); the person can pick light or dark. */
import { html, useEffect, useState } from "./html.js";
import { Icon } from "./icons.js";
import tokens from "./tokens.js";
import { cx, readStore, writeStore } from "./util.js";

export const THEME_KEY = "quorate.theme";        // "auto" | "light" | "dark"
export const EDITIONS = tokens.editions;

export function isDod(edition) {
    return String(edition || "").startsWith("dod-");
}

export function editionName(edition) {
    return (EDITIONS[edition] && EDITIONS[edition].name) || "Quorate";
}

/** consumer-server + "light" -> "consumer-light"; "auto" -> the edition's own theme. */
export function themeFor(edition, mode = "auto") {
    const base = (EDITIONS[edition] && EDITIONS[edition].theme) || (isDod(edition) ? "dod-dark" : "consumer-dark");
    if (mode !== "light" && mode !== "dark") return base;
    const family = base.split("-")[0];
    const id = `${family}-${mode}`;
    return tokens.themes[id] ? id : base;
}

export function applyTheme(edition, mode) {
    const id = themeFor(edition, mode);
    const root = document.documentElement;
    root.dataset.theme = id;
    root.dataset.family = id.split("-")[0];
    root.style.colorScheme = (tokens.themes[id] && tokens.themes[id].scheme) || "dark";
    return id;
}

/** [mode, setMode] kept in localStorage and applied to <html data-theme>. */
export function useThemeMode(edition) {
    const [mode, setMode] = useState(() => readStore(THEME_KEY, "auto"));
    useEffect(() => {
        // until the edition is known, keep the one remembered from the last visit (app.js stores it)
        applyTheme(edition || readStore("quorate.edition", null), mode);
        writeStore(THEME_KEY, mode);
    }, [edition, mode]);
    return [mode, setMode];
}

/** Three-way switch: edition default / light / dark. */
export function ThemeSwitch({ mode, onChange, compact = false }) {
    const options = [
        { id: "auto", icon: "sparkle", label: "Edition default" },
        { id: "light", icon: "sun", label: "Light" },
        { id: "dark", icon: "moon", label: "Dark" },
    ];
    return html`<div class=${cx("q-seg", compact && "q-seg--compact")} role="radiogroup" aria-label="Appearance">
      ${options.map((o) => html`<button type="button" key=${o.id} role="radio" aria-checked=${mode === o.id ? "true" : "false"}
          class=${cx("q-seg__opt", mode === o.id && "is-on")} title=${o.label} aria-label=${o.label}
          onClick=${() => onChange(o.id)}><${Icon} name=${o.icon} size=${15}/>${!compact && html`<span>${o.label}</span>`}</button>`)}
    </div>`;
}

/* <Icon name="server"/> - Lucide icons (ISC) drawn from ui/icons-data.js. Decorative unless given a label. */
import { h } from "../vendor/preact.js";
import { ICONS } from "./icons-data.js";

export const ICON_NAMES = Object.keys(ICONS);

export function Icon({ name, size = 16, stroke = 1.9, label, class: klass, className }) {
    const shapes = ICONS[name] || ICONS.circle;
    const a11y = label ? { role: "img", "aria-label": label } : { "aria-hidden": "true", focusable: "false" };
    return h("svg", {
        xmlns: "http://www.w3.org/2000/svg", width: size, height: size, viewBox: "0 0 24 24", fill: "none",
        stroke: "currentColor", "stroke-width": stroke, "stroke-linecap": "round", "stroke-linejoin": "round",
        class: ["q-icon", klass || className].filter(Boolean).join(" "), "data-icon": name, ...a11y,
    }, shapes.map(([tag, attrs], i) => h(tag, { key: i, ...attrs })));
}

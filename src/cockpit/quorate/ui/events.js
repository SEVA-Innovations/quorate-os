/* Page-to-shell announcements (U4's notification center listens; U6 moved them here so any page or the wizard can
 * announce something without loading the dashboard's styles):
 *   notify({id, tone: "success|warning|danger|info|accent", title, body, href}) */
export const NOTIFY_EVENT = "quorate:notify";

export function notify(detail) {
    if (typeof window === "undefined" || !detail) return;
    window.dispatchEvent(new window.CustomEvent(NOTIFY_EVENT, { detail: { at: Date.now(), ...detail } }));
}

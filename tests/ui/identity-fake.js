/* The identity actions for the screenshot harness (S2): appended to tests/ui/harness/fake-cockpit.js by
 * tests/ui/screenshots_identity.py. Answers identity / vault / logins actions from a small in-page state, like the
 * real modules do (lists without secrets; secrets once, in the result of the action that made them). */
(function () {
    "use strict";
    const q = new URLSearchParams(window.location.search);
    const edition = q.get("edition") || "consumer-server";
    const dod = edition.startsWith("dod-");
    const desktop = edition.endsWith("-desktop");
    const domain = dod ? "quorate.internal" : "quorate.home.arpa";
    const TOOL = "/usr/libexec/quorate/quorate-setup";
    const signIn = `https://auth.${domain}/realms/quorate/account`;
    const groups = dod ? ["quorate-admins", "quorate-users", "cipher-operators", "cipher-analysts", "cui-users", "auditors"]
        : ["quorate-admins", "quorate-users", "media", "family", "guests"];
    const labels = { "quorate-admins": "Administrators", "quorate-users": "Everyone", media: "Media", family: "Family",
                     guests: "Guests", "cipher-operators": "CIPHER operators", "cipher-analysts": "CIPHER analysts",
                     "cui-users": "CUI users", auditors: "Auditors" };
    const help = { "quorate-admins": "Can change this server and see every device password",
                   "quorate-users": "Every person (added by itself)", media: "Plex, Jellyfin, requests",
                   family: "Family apps and files", guests: "Only what you share with guests",
                   "cipher-operators": "Run capture in CIPHER", "cipher-analysts": "Review and analyse in CIPHER",
                   "cui-users": "May handle CUI", auditors: "Read the audit records and evidence" };
    const state = {
        people: dod ? [
            { username: "j.rivera", name: "J. Rivera", email: "j.rivera@example.mil", groups: ["quorate-admins", "quorate-users", "cui-users"], devices: 2, state: "active" },
            { username: "s.patel", name: "S. Patel", email: "s.patel@example.mil", groups: ["cipher-analysts", "cui-users", "quorate-users"], devices: 1, state: "active" },
            { username: "m.okafor", name: "M. Okafor", email: "m.okafor@example.mil", groups: ["cipher-operators", "quorate-users"], devices: 3, state: "active", second_step: "to set up" },
            { username: "a.chen", name: "A. Chen", email: "a.chen@example.mil", groups: ["auditors", "quorate-users"], devices: 0, state: "invited" },
        ] : [
            { username: "jim", name: "Jim", email: "jim@example.com", groups: ["quorate-admins", "quorate-users", "media"], devices: 4, state: "active" },
            { username: "aroha", name: "Aroha Smith", email: "aroha@example.com", groups: ["family", "media", "quorate-users"], devices: 2, state: "active" },
            { username: "mere", name: "Mere", email: "", groups: ["family", "quorate-users"], devices: 1, state: "invited" },
            { username: "tama", name: "Tama Wilson", email: "", groups: ["guests", "quorate-users"], devices: 0, state: "active" },
        ],
        creds: dod ? [
            { id: "core-switch-1a", name: "Core switch", kind: "switch", address: "10.20.0.2", username: "admin", updated_at: "2026-11-20 09:12", onvif: "" },
            { id: "perimeter-cam-2b", name: "Perimeter camera 1", kind: "camera", address: "https://10.20.5.11", username: "quorate", updated_at: "2026-11-24 15:40", onvif: "created" },
            { id: "field-router-3c", name: "Field kit router", kind: "router", address: "10.20.0.1", username: "admin", updated_at: "2026-10-02 08:05", onvif: "" },
        ] : [
            { id: "living-router-1a", name: "Living room router", kind: "router", address: "192.168.1.1", username: "admin", updated_at: "2026-11-25 19:02", onvif: "" },
            { id: "door-camera-2b", name: "Front door camera", kind: "camera", address: "192.168.1.50", username: "quorate", updated_at: "2026-11-25 19:10", onvif: "created" },
            { id: "office-switch-3c", name: "Office switch", kind: "switch", address: "192.168.1.2", username: "admin", updated_at: "2026-09-14 10:30", onvif: "" },
            { id: "printer-4d", name: "Brother printer", kind: "printer", address: "192.168.1.30", username: "admin", updated_at: "2026-06-01 12:00", onvif: "" },
        ],
        logins: dod ? [
            { id: "capture-kit-1", name: "Field kit 1", kind: "capture", apps: ["cipher"], created_at: "2026-11-21 10:00", username: "kit-01", detail: "CIPHER capture" },
            { id: "service-export", name: "Evidence export", kind: "service", apps: ["files"], created_at: "2026-11-18 16:20", username: "svc-evidence-export", detail: "client svc-evidence-export" },
        ] : [
            { id: "tv-living", name: "Living room TV", kind: "tv", apps: ["jellyfin"], created_at: "2026-11-25 20:00", username: "tv-living-room-tv" },
            { id: "service-backup", name: "Backup job", kind: "service", apps: ["files"], created_at: "2026-10-30 07:45", username: "svc-backup-job" },
        ],
    };
    const otp = "Kx7m-Qp4t-Wn9h-Rc3v";
    const devicePw = "c7Rq-9vLx#T2mW!pZ8kE4nHa";
    const vaultUrl = `https://vault.${domain}`;
    const kinds = dod ? { capture: "CIPHER capture station", service: "Service (API token)" }
        : { tv: "TV", capture: "CIPHER capture station", service: "Service (API token)" };
    if (desktop) kinds.kiosk = "Kiosk screen";

    const actions = {
        list_people: () => ({ values: { people: state.people, groups, group_labels: labels, group_help: help, mail: false,
                                        desktop_accounts: desktop, sign_in: signIn } }),
        add_person: (p) => {
            state.people.push({ username: p.username, name: p.name, email: p.email, groups: [...p.groups, "quorate-users"], devices: 0, state: "invited" });
            return { ok: true, message: `${p.name} was added. They sign in at ${signIn} with their user name ${p.username} and this one-time password, then choose their own.`,
                     secret: otp, secret_label: `One-time password for ${p.username}`, url: signIn, url_label: "Sign-in page",
                     qr: signIn, qr_label: `Scan to sign in as ${p.username}` };
        },
        reset_person: (p) => ({ ok: true, message: `${p.username} was given a new start.`, secret: otp, qr: signIn, url: signIn }),
        set_groups: (p) => ({ ok: true, message: `${p.username} is now in: ${p.groups.join(", ")}.` }),
        remove_person: (p) => { state.people = state.people.filter((x) => x.username !== p.username); return { ok: true, message: "Removed." }; },
        list_device_credentials: () => ({ values: { credentials: state.creds, backend: dod ? "sealed" : "vaultwarden", vault_url: dod ? undefined : vaultUrl } }),
        add_device_credential: (p) => {
            state.creds.push({ id: `x-${state.creds.length}`, name: p.name, kind: p.kind, address: p.address, username: p.username, updated_at: "2026-11-26 11:00", onvif: p.onvif ? "created" : "" });
            const where = dod ? "the sealed device vault" : "the Devices collection of the vault";
            return { ok: true, message: `A new password for ${p.name} is made and kept in ${where}. ` + (p.onvif
                ? `The camera now has the account ${p.username} (created). Switch its old admin account off on the camera's own page once you have checked this one.`
                : `Set it as the ${p.username} password on the device's own admin page${p.address ? ` (${p.address})` : ""}.`),
                     secret: devicePw, secret_label: `${p.name}: ${p.username}`, url: dod ? undefined : vaultUrl, url_label: "Open the vault" };
        },
        reveal_device_credential: () => ({ ok: true, secret: devicePw, message: "This look was written to the audit log." }),
        rotate_device_credential: () => ({ ok: true, message: "A new password is made.", secret: devicePw }),
        remove_device_credential: () => ({ ok: true, message: "Taken out." }),
        list_logins: () => ({ values: { logins: state.logins, kinds, capture_ready: dod, jellyfin_key: !dod } }),
        add_login: (p) => {
            state.logins.push({ id: `l-${state.logins.length}`, name: p.name, kind: p.kind, apps: p.apps || [], created_at: "2026-11-26 11:00" });
            if (p.kind === "tv") {
                return { ok: true, message: `On the TV, open Jellyfin, add the server http://192.168.1.10:8096 and sign in as tv-${p.name.toLowerCase().replace(/[^a-z0-9]+/g, "-")} with the password below. It can only watch: no settings, no deleting.`,
                         secret: "Hv7Kq2Wm9Lx4Pz3T", secret_label: "Jellyfin password", qr: "http://192.168.1.10:8096", qr_label: "The server address for the TV" };
            }
            return { ok: true, message: `${p.name} is ready.`, secret: "a4Fw-Example-Service-Secret-Zx81" };
        },
        reset_login: () => ({ ok: true, message: "A new one.", secret: "Nq3-Example-New-Secret" }),
        remove_login: () => ({ ok: true, message: "Removed." }),
    };

    function proc(run) {
        let input = null;
        let inputCb = null;
        const p = new Promise((resolve, reject) => setTimeout(() => run(resolve, reject, (cb) => { inputCb = cb; if (input !== null) cb(input); }), 0));
        p.stream = () => p;
        p.input = (d) => { input = d; if (inputCb) inputCb(d); return p; };
        p.close = () => {};
        return p;
    }

    const original = window.cockpit.spawn;
    window.cockpit.spawn = function (args, opts) {
        if (args[0] === TOOL && args[1] === "action" && actions[args[3]]) {
            window.__calls.push(args);
            return proc((resolve, _reject, onInput) => onInput((d) => setTimeout(() => {
                resolve(JSON.stringify(actions[args[3]](JSON.parse(d || "{}"))));
            }, 260)));
        }
        if (args[0] === TOOL && args[1] === "status") {
            return proc((resolve) => fetch(`/fixtures/status-${edition}.json`).then((r) => r.json()).then((s) => {
                s.domain = domain;
                s.modules.identity = { ...(s.modules.identity || {}), sso: true, groups, group_labels: labels,
                                       gated: dod ? ["homepage", "dockge", "portainer", "dozzle", "uptime", "scrutiny", "filebrowser", "duplicati"]
                                           : ["homepage", "dockge", "portainer", "dozzle", "uptime", "scrutiny", "filebrowser", "duplicati",
                                              "adguard", "seerr", "tdarr", "sonarr", "radarr", "prowlarr", "bazarr", "qbittorrent", "sabnzbd", "crafty"] };
                s.modules.vault = { ...(s.modules.vault || {}), escrow: dod, backend: dod ? "sealed" : "vaultwarden",
                                    members: dod ? {} : { "jim@example.com": "confirmed", "aroha@example.com": "invited" } };
                setTimeout(() => resolve(JSON.stringify(s)), 120);
            }));
        }
        return original.call(this, args, opts);
    };
})();

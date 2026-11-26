/* A stand-in for Cockpit's cockpit.js, for screenshots and manual checks of the Control Center without a server.
 * tests/ui/harness/serve.py serves it at /cockpit/base1/cockpit.js. Query parameters of index.html:
 *   edition=consumer-server|consumer-desktop|dod-server|dod-desktop   theme=auto|light|dark
 *   first=1 (status.done=false)   admin=0 (no administrative access)   apply=ok|fail|hold   delay=<ms per line>
 *   consent=1 (DOD consent already given this session)   pages=home,wizard
 */
(function () {
    "use strict";
    const q = new URLSearchParams(window.location.search);
    const edition = q.get("edition") || "consumer-server";
    const TOOL = "/usr/libexec/quorate/quorate-setup";
    const delay = Number(q.get("delay") || 110);
    if (q.get("reset") === "1") { sessionStorage.clear(); localStorage.removeItem("quorate.sidebar.collapsed"); }
    if (q.get("theme")) localStorage.setItem("quorate.theme", JSON.stringify(q.get("theme")));
    if (q.get("consent") === "1") sessionStorage.setItem("quorate.consent", "true");
    const dod = edition.startsWith("dod-");
    window.__calls = [];

    const fixture = (kind) => fetch(`/fixtures/${kind}-${edition}.json`).then((r) => r.json());

    const APPLY_CONSUMER = [
        "» Checking this server", "· Quorate 2.0.0 on Fedora 45 (x86_64), AMD Ryzen AI Max+ 395, 128 GB",
        "» Setting the name and clock", "· hostname: quorate", "· time zone: Pacific/Auckland",
        "» Mounting drives", "· /mnt/media/movies (ntfs3, 14 TB)", "· /mnt/media/backup (exfat, 8 TB)", "· /srv on Samsung 990 PRO (xfs)",
        "» Making this server's certificate authority", "· root: ECDSA P-384, valid 10 years", "· leaf *.quorate.home.arpa: ECDSA P-256",
        "» Starting the gateway", "· 14 routes under quorate.home.arpa",
        "» Connecting remote access", "! Tailscale is not signed in yet: open Setup > Connect to finish signing in",
        "» Creating accounts", "· 2 people; groups quorate-admins, quorate-users, family, media, guests",
        "» Starting apps", "· media: plex, jellyfin, seerr, tdarr", "· arr: sonarr, radarr, prowlarr, bazarr, qbittorrent, sabnzbd",
        "· monitoring: uptime-kuma, scrutiny, filebrowser, duplicati",
        "» Loading AI models", "· llama-3.3-70b: 40.2 GB from the offline image", "· qwen3-32b: 19.8 GB", "· nomic-embed: 0.3 GB",
        "» Checking everything", "· 23 containers running, 0 unhealthy",
    ];
    const APPLY_DOD = [
        "» Checking this server", "· Quorate 2.0.0 on Rocky Linux 10 (x86_64), FIPS mode on, SELinux enforcing",
        "» Setting the name and clock", "· hostname: q-field-01", "· time zone: America/New_York",
        "» Mounting drives", "· /srv on Samsung 990 PRO (xfs)",
        "» Making this server's certificate authority", "· root: ECDSA P-384 (FIPS), leaf P-256",
        "» Applying the CUI hardening profile", "· OpenSCAP: xccdf_org.ssgproject.content_profile_cui", "· 214 rules pass, 6 are the organisation's",
        "» Turning on USBGuard and AIDE", "· USBGuard: 4 devices allowed (present at setup)", "· AIDE: baseline of 48 211 files",
        "» Creating accounts", "· 3 people; smart cards on", "! A. Chen has no smart card yet: password sign-in until it is enrolled",
        "» Starting CIPHER", "· capture: USB microphones, network cameras", "· recordings marked CUI, kept 90 days",
        "» Loading AI models", "· llama-3.3-70b: 40.2 GB from the offline image", "· whisper-large-v3 on the NPU",
        "» Writing the evidence report", "· /var/lib/quorate/evidence/2026-11-26.html",
        "» Checking everything", "· 17 containers running, 0 unhealthy",
    ];

    function proc(executor) {
        let streamCb = null;
        let inputData = null;
        let inputCb = null;
        let closed = false;
        const p = new Promise((resolve, reject) => {
            setTimeout(() => executor({
                resolve, reject, emit: (d) => streamCb && !closed && streamCb(d),
                input: () => inputData, onInput: (cb) => { inputCb = cb; if (inputData !== null) cb(inputData); },
                closed: () => closed,
            }), 0);
        });
        p.stream = (cb) => { streamCb = cb; return p; };
        p.input = (d) => { inputData = d; window.__calls.push(["input", d]); if (inputCb) inputCb(d); return p; };
        p.close = () => { closed = true; };
        return p;
    }

    const denied = () => ({ problem: "access-denied", message: "Not permitted to perform this action." });

    function quorate(args) {
        const [cmd, ...rest] = args;
        if (q.get("admin") === "0") return proc(({ reject }) => setTimeout(() => reject(denied()), 120));
        if (cmd === "status") {
            return proc(({ resolve }) => fixture("status").then((s) => {
                if (q.get("first") === "1") {
                    // a fresh install: nothing chosen yet
                    s.done = false;
                    for (const m of Object.values(s.modules || {})) delete m.enabled;
                }
                if (window.__applied) s.done = true;
                setTimeout(() => resolve(JSON.stringify(s)), 150);
            }));
        }
        if (cmd === "schema") return proc(({ resolve }) => fixture("schema").then((s) => setTimeout(() => resolve(JSON.stringify(s)), 120)));
        if (cmd === "action") {
            const [module, name] = rest;
            return proc(({ resolve, onInput }) => onInput(() => setTimeout(() => {
                const results = {
                    login: { ok: true, message: "Open the link or scan the code to sign this server in to your tailnet.",
                             url: "https://login.tailscale.com/a/1f2e3d4c5b6a", url_label: "Open the sign-in page",
                             values: { auth_url: "https://login.tailscale.com/a/1f2e3d4c5b6a" } },
                    recovery_key: { secret: "QRT7-K9PM-4XWB-2HDF-8VNC-JL3S" },
                    install_nvidia: { ok: true, message: "The NVIDIA driver is installed. Restart the server to use it." },
                    evidence: { ok: true, message: "Evidence report written: 98 of 110 controls covered by the system, 12 are the organisation's.",
                                url: "#/compliance", url_label: "Open the report" },
                };
                resolve(JSON.stringify(results[name] || { ok: false, message: `No action ${module}/${name} in the fake.` }));
            }, 700)));
        }
        if (cmd === "apply") {
            const lines = dod ? APPLY_DOD : APPLY_CONSUMER;
            const mode = q.get("apply") || "ok";
            return proc(({ resolve, emit, onInput }) => onInput(async () => {
                for (let i = 0; i < lines.length; i++) {
                    if (mode === "hold" && lines[i].startsWith("» Loading AI")) {
                        await new Promise((r) => { window.__releaseApply = r; });
                    }
                    if (mode === "fail" && lines[i].startsWith("» Starting apps")) {
                        emit("» Starting apps\n! Docker could not pull jellyfin:10.11.2 (no internet and not on the offline image)\nFAILED\n");
                        setTimeout(() => resolve(""), 50);
                        return;
                    }
                    emit(`${lines[i]}\n`);
                    await new Promise((r) => setTimeout(r, delay));
                }
                emit("DONE\n");
                window.__applied = true;
                resolve("");
            }));
        }
        return proc(({ reject }) => reject({ problem: "not-found", message: `fake: ${cmd}` }));
    }

    window.cockpit = {
        spawn(args, opts) {
            window.__calls.push(args);
            if (args[0] === TOOL) return quorate(args.slice(1));
            if (args[0] === "ls") {
                const pages = (q.get("pages") || "home,wizard").split(",").map((p) => `${p}.js`);
                return proc(({ resolve }) => resolve(pages.join("\n") + "\n"));
            }
            return proc(({ reject }) => reject({ problem: "not-found", message: `fake: ${args[0]}` }));
        },
        file(path) {
            return {
                read() {
                    if (path === "/etc/quorate/edition") return Promise.resolve(`${edition}\n`);
                    return Promise.resolve(null);
                },
                close() {},
            };
        },
        user() { return Promise.resolve({ name: "jim", full_name: "Jim" }); },
        jump(path) { window.__calls.push(["jump", path]); },
    };
})();

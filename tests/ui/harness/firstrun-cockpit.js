/* A stand-in for Cockpit's cockpit.js for the first-run wizard (tests/ui/firstrun_screenshots.py serves it at
 * /cockpit/base1/cockpit.js). Unlike harness/fake-cockpit.js it keeps state like the real engine: apply prints
 * "» <Module title>" per module, "! <Title>: ..." when one fails and "! Skipped <Title>: ..." for those that need it;
 * status.state follows; the blueprint 3.9a actions answer with invite links, codes and one-time secrets.
 * Query parameters of index.html:
 *   edition=consumer-server|...  theme=auto|light|dark  consent=1  reset=1 (forget drafts and the fake's state)
 *   set=core (only A1's modules)  delay=<ms per line>  fail=<module id> (fails on the first apply only)
 *   hold=<module id> (pause there until window.__releaseApply())  stop=<module id> (never finishes: "browser closed")
 *   actionfail=<action name> (fails the first time)
 */
(function () {
    "use strict";
    const q = new URLSearchParams(window.location.search);
    const edition = q.get("edition") || "consumer-server";
    const set = q.get("set") === "core" ? "core-" : "";
    const TOOL = "/usr/libexec/quorate/quorate-setup";
    const delay = Number(q.get("delay") || 70);
    const KEY = `fr.fake.${edition}.${set}`;
    if (q.get("reset") === "1") {
        sessionStorage.clear();
        for (const k of Object.keys(localStorage)) if (k.startsWith("quorate.firstrun.") || k.startsWith("fr.fake.")) localStorage.removeItem(k);
    }
    if (q.get("theme")) localStorage.setItem("quorate.theme", JSON.stringify(q.get("theme")));
    if (q.get("consent") === "1") sessionStorage.setItem("quorate.consent", "true");
    window.__calls = [];

    const fixture = (kind) => fetch(`/fixtures/firstrun/${kind}-${set}${edition}.json`).then((r) => r.json());
    let schemaP = null;
    const schema = () => (schemaP = schemaP || fixture("schema"));
    let stateP = null;
    const saved = () => { try { return JSON.parse(localStorage.getItem(KEY) || "null"); } catch (e) { return null; } };
    const status = () => (stateP = stateP || fixture("status").then((s) => {
        const keep = saved();
        if (keep) { s.state = keep.state; s.done = keep.done; }
        s.state = s.state || {};
        return s;
    }));
    const persist = (s) => localStorage.setItem(KEY, JSON.stringify({ state: s.state, done: s.done }));
    const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
    const failed = new Set(JSON.parse(localStorage.getItem(`${KEY}.failed`) || "[]"));
    const markFailed = (id) => { failed.add(id); localStorage.setItem(`${KEY}.failed`, JSON.stringify([...failed])); };

    const DETAIL = {
        system: ["· hostname: {host}", "· time zone: Pacific/Auckland"],
        "ai-drivers": ["· amdgpu ready (gfx1151)", "· ROCm 7.1 from the offline driver pack", "· XDNA 2 NPU firmware 1.6"],
        gpu: ["· Radeon 8060S: video and compute ready"],
        storage: ["· /srv on /dev/sdb (XFS, 2.0 TB)", "· Movies at /mnt/media/movies"],
        share: ["· \\\\{host}\\media for Windows and Mac"],
        stacks: ["· core: Homepage, Dockge, Portainer, Dozzle", "· media: Plex, Jellyfin, Seerr, Tdarr", "· monitoring: Uptime Kuma, Scrutiny"],
        gateway: ["· certificate authority: ECDSA P-384, 10 years", "» Apps get names under {domain}"],
        network: ["· fixed address 192.168.1.10/24"],
        firewall: ["· deny by default; 6 services allowed from 192.168.1.0/24"],
        identity: ["· sign-in for every app at https://id.{domain}", "· groups made"],
        vault: ["· vault encrypted with the recovery key"],
        logins: ["· ready for TVs and wall tablets"],
        "remote-access": ["» Tailscale: not signed in yet - use 'Connect to Tailscale' on this page."],
        files: ["· team shares need SMB 3 with AES"],
        ai: ["· model server: Lemonade with ROCm 7.1, speech on the NPU", "· gpt-oss-120b: 63 GB from the offline image", "· qwen3-32b: 20 GB", "· endpoint https://ai.{domain}/v1"],
        "ai-models": ["· ready for USB packs"],
        cipher: ["· capture: USB microphones, network cameras", "· recordings kept 90 days"],
        compliance: ["· OpenSCAP profile cui: 214 rules pass, 6 are the organization's", "· USBGuard: 4 devices allowed (present at setup)",
                     "· AIDE baseline of 48 211 files", "· system-use notice on every sign-in"],
        fans: ["· fan curve: quiet below 60 °C"],
        updates: ["» System updates: security updates are installed at 03:30"],
    };
    const FAIL = {
        ai: "Lemonade did not start: ROCm could not reach the GPU. Restart the server, then retry.",
        stacks: "Docker could not pull jellyfin:10.11.2 (no internet, and it is not on the offline image)",
        identity: "The sign-in service did not answer on 127.0.0.1:8950 in 60 seconds",
        compliance: "OpenSCAP: 3 rules could not be fixed automatically (see the evidence report)",
    };

    function ordered(mods) {
        const byId = Object.fromEntries(mods.map((m) => [m.id, m]));
        const sorted = mods.slice().sort((a, b) => ((a.order ?? 50) - (b.order ?? 50)) || a.id.localeCompare(b.id));
        const out = [];
        const seen = new Set();
        const visit = (m) => {
            if (seen.has(m.id)) return;
            seen.add(m.id);
            for (const r of m.requires || []) if (byId[r]) visit(byId[r]);
            out.push(m);
        };
        sorted.forEach(visit);
        return out;
    }

    function proc(executor) {
        let streamCb = null;
        let inputData = null;
        let inputCb = null;
        const p = new Promise((resolve, reject) => {
            setTimeout(() => executor({ resolve, reject, emit: (d) => streamCb && streamCb(d),
                                        onInput: (cb) => { inputCb = cb; if (inputData !== null) cb(inputData); } }), 0);
        });
        p.stream = (cb) => { streamCb = cb; return p; };
        p.input = (d) => { inputData = d; window.__calls.push(["input", d]); if (inputCb) inputCb(d); return p; };
        p.close = () => {};
        return p;
    }

    async function apply(args, emit, input) {
        const req = JSON.parse(input || "{}");
        const onlyIdx = args.indexOf("--only");
        const only = onlyIdx >= 0 ? args[onlyIdx + 1].split(",") : null;
        const [sc, st] = await Promise.all([schema(), status()]);
        const host = st.hostname || "quorate";
        const domain = edition.startsWith("dod") ? "quorate.internal" : "quorate.home.arpa";
        const given = req.modules || {};
        const bad = [];
        let plan = ordered(sc.modules);
        if (only) plan = plan.filter((m) => only.includes(m.id));
        for (const m of plan) {
            const g = given[m.id];
            const on = !m.optional || (g && "enabled" in g ? g.enabled : (st.state[m.id]?.enabled ?? m.default_enabled));
            if (!on) { st.state[m.id] = { ...(st.state[m.id] || {}), enabled: false, ok: true }; continue; }
            const blocked = (m.requires || []).filter((r) => bad.includes(r));
            if (blocked.length) {
                const titles = blocked.map((r) => sc.modules.find((x) => x.id === r).title).join(", ");
                emit(`! Skipped ${m.title}: ${titles} did not finish\n`);
                bad.push(m.id);
                continue;
            }
            if (q.get("hold") === m.id && !window.__held) {
                window.__held = true;
                await new Promise((r) => { window.__releaseApply = r; });
            }
            emit(`» ${m.title}\n`);
            await sleep(delay);
            if (q.get("stop") === m.id) { persist(st); return new Promise(() => {}); }
            for (const line of DETAIL[m.id] || []) {
                emit(`${line.replace("{host}", host).replace("{domain}", domain)}\n`);
                await sleep(delay);
            }
            if (q.get("fail") === m.id && !failed.has(m.id)) {
                markFailed(m.id);
                emit(`! ${m.title}: ${FAIL[m.id] || "it did not start"}\n`);
                st.state[m.id] = { enabled: true, ok: false, error: FAIL[m.id] || "it did not start", applied_at: null };
                bad.push(m.id);
                persist(st);
                continue;
            }
            st.state[m.id] = { enabled: true, ok: true, error: null, applied_at: "2026-11-26 10:42:00" };
            persist(st);
        }
        if (!bad.length) {
            const all = sc.modules.every((m) => !st.state[m.id] || st.state[m.id].ok !== false);
            if (all) st.done = true;
        }
        persist(st);
        return bad.length ? "FAILED" : "DONE";
    }

    const tok = (s, n = 4) => {
        let h = 2166136261;
        for (const c of String(s)) h = Math.imul(h ^ c.charCodeAt(0), 16777619) >>> 0;
        const A = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789";
        let out = "";
        for (let i = 0; i < n * 3; i++) { out += A[h % A.length]; h = Math.imul(h ^ (i + 7), 2654435761) >>> 0; }
        return out.match(new RegExp(`.{${n}}`, "g")).join("-");
    };
    const failedOnce = new Set();

    async function action(module, name, payload) {
        if (q.get("actionfail") === name && !failedOnce.has(name)) {
            failedOnce.add(name);
            return { ok: false, message: "The sign-in service is still starting. Try again in a minute." };
        }
        const dod = edition.startsWith("dod");
        const domain = dod ? "quorate.internal" : "quorate.home.arpa";
        const soon = (h) => new Date(Date.now() + h * 3600e3).toISOString();
        switch (`${module}/${name}`) {
        case "identity/list_people": return { values: { people: [] } };
        case "identity/add_person": case "identity/reset_person":
            if (dod) return { message: `${payload.name || payload.username} has an account. Give them this password in person; they choose their own at first sign-in.`,
                              secret: tok(`${payload.username}pw`, 4), values: { person: payload } };
            return { message: `${payload.name || payload.username} is invited.`, url: `https://id.${domain}/invite/${tok(payload.username, 4)}`,
                     qr: `https://id.${domain}/invite/${tok(payload.username, 4)}`, values: { person: payload, expires_at: soon(72) } };
        case "remote-access/enroll_device":
            return { message: "Open the Tailscale app, choose Use a custom server or Scan, and scan this code.",
                     qr: `https://hs.${domain}/register/${tok(payload.name, 5)}`, url: `https://hs.${domain}/register/${tok(payload.name, 5)}`,
                     values: { expires_at: soon(1) } };
        case "vault/add_device_credential":
            return { message: "Saved in the vault.", secret: tok(`${payload.name}x`, 5).replace(/-/g, "") + "!7q" };
        case "logins/add_login":
            if (payload.kind === "tv" || payload.kind === "kiosk") {
                return { message: payload.kind === "tv" ? "Open Jellyfin or Plex on the TV and scan, or type the code." : "Open the address on the tablet once.",
                         url: `https://home.${domain}/pair/${tok(payload.name, 4)}`, qr: `https://home.${domain}/pair/${tok(payload.name, 4)}` };
            }
            return { message: "Type this password once on the device.", secret: tok(`${payload.name}s`, 5) };
        case "ai-models/import_pack": return { message: "Found 1 pack on SANDISK: Quorate Agents 2026.11 (3 models, 41 GB). Installing in the background." };
        case "ai-models/add_from_hf": return { message: "Downloading the Q4_K_M files (18.6 GB) for Lemonade; the model starts when ready." };
        case "remote-access/login": return { ok: true, message: "Scan the code with your phone to sign this server in to your tailnet.",
                                             url: "https://login.tailscale.com/a/1f2e3d4c5b6a", values: { auth_url: "https://login.tailscale.com/a/1f2e3d4c5b6a" } };
        case "vault/recovery_key": return { secret: "QRT7-K9PM-4XWB-2HDF-8VNC-JL3S" };
        default: return { ok: false, message: `No action ${module}/${name} in the fake.` };
        }
    }

    function quorate(args) {
        const [cmd, ...rest] = args;
        if (cmd === "status") return proc(({ resolve }) => status().then((s) => setTimeout(() => resolve(JSON.stringify(s)), 60)));
        if (cmd === "schema") return proc(({ resolve }) => schema().then((s) => setTimeout(() => resolve(JSON.stringify(s)), 60)));
        if (cmd === "action") {
            const [module, name] = rest;
            return proc(({ resolve, onInput }) => onInput((d) => setTimeout(async () => {
                const r = await action(module, name, JSON.parse(d || "{}"));
                resolve(JSON.stringify(r));
            }, 260)));
        }
        if (cmd === "apply") {
            return proc(({ resolve, emit, onInput }) => onInput(async (d) => {
                const result = await apply(rest, emit, d);
                emit(`${result}\n`);
                resolve("");
            }));
        }
        return proc(({ reject }) => reject({ problem: "not-found", message: `fake: ${cmd}` }));
    }

    window.cockpit = {
        spawn(args) {
            window.__calls.push(args);
            if (args[0] === TOOL) return quorate(args.slice(1));
            if (args[0] === "ls") return proc(({ resolve }) => resolve((q.get("pages") || "home,wizard").split(",").map((p) => `${p}.js`).join("\n") + "\n"));
            return proc(({ reject }) => reject({ problem: "not-found", message: `fake: ${args[0]}` }));
        },
        file(path) {
            return {
                read() {
                    if (path === "/etc/quorate/edition") return Promise.resolve(`${edition}\n`);
                    const m = path.match(/^\/usr\/share\/quorate\/notices\/([\w.-]+)$/);
                    if (m) return fetch(`/notices/${m[1]}`).then((r) => (r.ok ? r.text() : null));
                    return Promise.resolve(null);
                },
                close() {},
            };
        },
        user() { return Promise.resolve(edition.startsWith("dod") ? { name: "jmorgan", full_name: "J. Morgan" } : { name: "jim", full_name: "Jim" }); },
        jump(path) { window.__calls.push(["jump", path]); },
    };
})();

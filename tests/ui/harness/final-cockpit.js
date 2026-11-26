/* U6's last layer over the fake cockpit (tests/ui/final_shots.py): appended after fake-cockpit.js, dashboard-host.js,
 * identity-fake.js, network-fake.js and ai-hardware-cockpit.js. window.__QW = {pages, actions: {"module/name": result}}
 * (tests/ui/final_world.py); the base status, schema and summary are served from the same world by the shots
 * script. Lists every page, answers the areas' actions made by the real modules, and keeps "Keep these settings?"
 * off unless the shot asks for it (window.__QW.pending). */
(function () {
    "use strict";
    const W = window.__QW || {};
    const TOOL = "/usr/libexec/quorate/quorate-setup";
    const base = window.cockpit.spawn;
    function later(value, ms) {
        let cb = null;
        const p = new Promise((resolve) => setTimeout(() => { if (cb) cb(value); resolve(value); }, ms));
        p.stream = () => p;
        p.input = (d) => { window.__calls.push(["input", d]); return p; };
        p.close = () => {};
        return p;
    }
    window.cockpit.spawn = function (args, opts) {
        if (args[0] === "ls") return later((W.pages || ["home", "wizard"]).map((p) => `${p}.js`).join("\n") + "\n", 5);
        if (args[0] === TOOL && args[1] === "action") {
            const key = `${args[2]}/${args[3]}`;
            window.__calls.push(["action", key]);
            if (W.actions && Object.prototype.hasOwnProperty.call(W.actions, key)) return later(JSON.stringify(W.actions[key]), 160);
            if (key === "network/confirm" || key === "network/revert") return later(JSON.stringify({ ok: true, message: "Done." }), 300);
        }
        if (args[0] === TOOL && args[1] === "status" && W.pending) {
            const inner = base(args, opts);
            const p = inner.then((text) => {
                const s = JSON.parse(text);
                s.modules.network = { ...(s.modules.network || {}), pending: W.pending, pendings: [W.pending] };
                return JSON.stringify(s);
            });
            p.stream = () => p; p.input = () => p; p.close = () => {};
            return p;
        }
        return base(args, opts);
    };
})();

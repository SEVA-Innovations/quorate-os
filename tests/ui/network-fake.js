/* S1's additions to tests/ui/harness/fake-cockpit.js for the Network and Devices screenshots: the network,
 * firewall and remote-access status from tests/ui/network-samples.json (window.__NET, set by
 * tests/ui/network_screenshots.py) and the remote-access / identity / network actions. Loaded after the fake. */
(function () {
    "use strict";
    const S = window.__NET;
    if (!S || !window.cockpit) return;
    const TOOL = "/usr/libexec/quorate/quorate-setup";
    const orig = window.cockpit.spawn.bind(window.cockpit);
    const origFile = window.cockpit.file.bind(window.cockpit);

    function proc(make, delay) {
        let resolveFn;
        let rejectFn;
        const p = new Promise((res, rej) => { resolveFn = res; rejectFn = rej; });
        setTimeout(() => Promise.resolve().then(make).then(resolveFn, rejectFn), delay);
        p.input = (d) => { window.__calls.push(["input", d]); return p; };
        p.stream = () => p;
        p.close = () => {};
        return p;
    }

    window.cockpit.spawn = function (args, opts) {
        if (args[0] === TOOL && args[1] === "status") {
            const inner = orig(args, opts);
            return proc(() => inner.then((text) => {
                const s = JSON.parse(text);
                for (const [k, v] of Object.entries(S.status)) {
                    if (k === "state") s.state = { ...(s.state || {}), ...v };
                    else s.modules[k] = v;
                }
                return JSON.stringify(s);
            }), 0);
        }
        if (args[0] === TOOL && args[1] === "action") {
            const key = `${args[2]}/${args[3]}`;
            window.__calls.push(["action", key]);
            if (key in S.actions) return proc(() => JSON.stringify(S.actions[key]), key.endsWith("enroll_device") ? 500 : 250);
        }
        return orig(args, opts);
    };
    window.cockpit.file = function (path, opts) {
        if (String(path).startsWith("/var/lib/quorate/devices/")) {
            return { read: () => Promise.resolve(new Uint8Array([48, 130, 1, 2])), close() {} };
        }
        return origFile(path, opts);
    };
})();

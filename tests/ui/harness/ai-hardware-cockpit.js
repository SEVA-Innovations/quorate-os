/* AI hardware page (S7): an add-on to fake-cockpit.js for screenshots. tests/ui/ai_hardware_shots.py serves it right
 * after fake-cockpit.js as cockpit.js. It adds the ai-drivers / ai-devices status from
 * tests/ui/fixtures/ai-hardware-<consumer|dod>.json (made by the real modules), answers their actions and streams an
 * install. Query: install=hold keeps the install running (for its screenshot). */
(function () {
    "use strict";
    const q = new URLSearchParams(window.location.search);
    const edition = q.get("edition") || "consumer-server";
    const kind = edition.startsWith("dod-") ? "dod" : "consumer";
    const TOOL = "/usr/libexec/quorate/quorate-setup";
    const base = window.cockpit.spawn;
    const fixture = fetch(`/fixtures/ai-hardware-${kind}.json`).then((r) => r.json()).then((f) => {
        const shift = Math.round(Date.now() / 1000) - f.now;                 // "last report" relative to now
        for (const w of f.modules["ai-devices"].workers) { w.last_seen += shift; w.joined_at += shift; }
        for (const t of f.modules["ai-devices"].pending) t.expires += shift;
        return f;
    });
    const domain = kind === "dod" ? "quorate.internal" : "quorate.home.arpa";
    const results = {
        add_worker: (p) => ({
            ok: true, secret: "QJ-H7KQ2M-4TXB-9WQR-MK3P-ZD7C", secret_label: "Join code (works once, for " + (kind === "dod" ? 30 : 60) + " minutes)",
            url: `https://ai-join.${domain}/v1/setup/${p.os}`, url_label: "The setup for this device", qr: `https://ai-join.${domain}/v1/setup/${p.os}`,
            qr_label: "Open on the device", message: `Run the setup on ${p.name}; it asks for this join code once.`,
            values: { token_id: "H7KQ2M", name: p.name, os: p.os, minutes: 60, expires_at: "2026-11-26 11:40", filename: p.os === "windows" ? "quorate-ai-worker.ps1" : "quorate-ai-worker.sh",
                      ca_fingerprint: "5F:0C:9A:9A:3E:71:C2:08:4B:D0:11:6E:A9:5C:27:F3:80:1B:9E:44:D2:63:0A:7F:C8:15:E9:2B:6D:40:A3:91",
                      command: `curl -fsSo quorate-ca.crt http://${kind === "dod" ? "10.20.0.10" : "192.168.1.10"}/quorate-ca.crt && openssl x509 -in quorate-ca.crt -noout -fingerprint -sha256 | grep -qi '5F:0C:9A:…:A3:91' && curl -fsS --cacert quorate-ca.crt --resolve ai-join.${domain}:443:${kind === "dod" ? "10.20.0.10" : "192.168.1.10"} -o quorate-ai-worker.sh https://ai-join.${domain}/v1/setup/linux && sudo bash quorate-ai-worker.sh` },
        }),
        worker_status: () => ({ ok: true, message: "1 of 1 AI devices answer.", values: { workers: [{ probe: { ok: true, health: { runtime: "lemonade", models: ["qwen3-32b-GGUF", "gpt-oss-120b-GGUF"] } } }] } }),
        verify_pack: () => ({ ok: true, message: "The driver pack is complete and unchanged." }),
        import_pack: () => ({ ok: true, message: "Driver pack fedora45-x86_64-test is on this server (3 files checked)." }),
        setup_file: () => ({ ok: true, values: { filename: "quorate-ai-worker.sh", content_b64: btoa("#!/bin/bash\n") } }),
        remove_worker: () => ({ ok: true, message: "Removed." }),
        usb_bundle: () => ({ ok: true, message: "The AI device setup is on the drive." }),
    };
    const INSTALL = [
        "» AI drivers", "· Ryzen AI Max+ 395: Lemonade (llama.cpp on Vulkan)",
        "» AI drivers: installing rocm compute (hip), npu runtime (xrt), gpu access for the ai services, unified memory for the gpu (from a driver pack)",
        "· Driver pack fedora45-x86_64-test: 3 files checked",
        "» Installing ROCm compute (HIP)", "· Dependencies resolved.", "· Installing: rocm-hip 7.2.2-4.fc45, rocblas 7.2.2-2.fc45, hipblaslt 7.2.2-1.fc45",
        "· Downloading Packages: 41 files, 1.9 GiB", "HOLD",
        "» Installing NPU runtime (XRT)", "· Installing: xrt 2.25.0-2.fc45", "· admin may now use the GPU and NPU (from its next sign-in)",
        "» Unified memory: the GPU may use up to 112 GB of 125 GB after a restart",
        "» Restart the server to finish the driver install, then come back here", "DONE",
    ];

    function proc(run) {
        let cb = null;
        const p = new Promise((resolve, reject) => setTimeout(() => run(resolve, reject, (d) => cb && cb(d)), 30));
        p.stream = (f) => { cb = f; return p; };
        p.input = () => p;
        p.close = () => {};
        return p;
    }

    window.cockpit.spawn = function (args, opts) {
        if (args[0] === "ls") return proc((resolve) => resolve("home.js\nwizard.js\nai-hardware.js\n"));
        if (args[0] !== TOOL) return base(args, opts);
        const [cmd, ...rest] = args.slice(1);
        if (cmd === "status") {
            return proc((resolve, reject) => {
                const st = base(args, opts);
                Promise.all([st, fixture]).then(([text, f]) => {
                    const s = JSON.parse(text);
                    Object.assign(s.modules, f.modules);
                    s.state = Object.assign(s.state || {}, f.state);
                    s.domain = domain;
                    resolve(JSON.stringify(s));
                }).catch(reject);
            });
        }
        if (cmd === "action" && (rest[0] === "ai-drivers" || rest[0] === "ai-devices")) {
            let input = "{}";
            const p = proc((resolve) => setTimeout(() => {
                const r = results[rest[1]];
                resolve(JSON.stringify(r ? r(JSON.parse(input || "{}")) : { ok: false, message: `fake: no ${rest[1]}` }));
            }, 350));
            p.input = (d) => { input = d; return p; };
            return p;
        }
        if (cmd === "apply" && rest[0] === "--only" && /^ai-(drivers|devices)$/.test(rest[1])) {
            return proc(async (resolve, reject, emit) => {
                const lines = rest[1] === "ai-devices"
                    ? ["» AI devices", "» Made the AI devices' certificate authority (ECDSA P-384) and the AI router's certificate", "· AI devices: 0 joined", "DONE"]
                    : INSTALL;
                for (const l of lines) {
                    if (l === "HOLD") {
                        if (q.get("install") === "hold") await new Promise((r) => { window.__releaseInstall = r; });
                        continue;
                    }
                    emit(`${l}\n`);
                    await new Promise((r) => setTimeout(r, 60));
                }
                resolve("");
            });
        }
        return base(args, opts);
    };
})();

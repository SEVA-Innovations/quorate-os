/* U4: appended to fake-cockpit.js by tests/ui/dashboard_shots.py. Adds what Home, System and Storage read: /proc
 * (live CPU and memory), df, /run/quorate/summary.json, the list actions, `stack up`, power, and a short apply log
 * for `apply --only <module>`. Query parameters: summary=0 (no summary file), dfail=1 (no df). */
(function () {
    "use strict";
    const q = new URLSearchParams(window.location.search);
    const edition = q.get("edition") || "consumer-server";
    const TOOL = "/usr/libexec/quorate/quorate-setup";
    const base = window.cockpit;
    let n = 0;
    let t0 = Date.now();

    function proc(run) {
        let streamCb = null;
        let inputCb = null;
        let input = null;
        const p = new Promise((resolve, reject) => setTimeout(() => run({ resolve, reject, emit: (d) => streamCb && streamCb(d),
            onInput: (cb) => { inputCb = cb; if (input !== null) cb(input); } }), 0));
        p.stream = (cb) => { streamCb = cb; return p; };
        p.input = (d) => { input = d; window.__calls.push(["input", d]); if (inputCb) inputCb(d); return p; };
        p.close = () => {};
        return p;
    }
    const wave = (i, period, lo, hi) => lo + (hi - lo) * (0.5 + 0.5 * Math.sin(i / period));
    const PROC = {
        "/proc/stat": () => {
            n += 1;
            const busy = Math.round(wave(n, 2.3, 18, 46) * 4);
            t0 += 400;
            return `cpu  ${t0 + n * busy} 0 ${n * 30} ${t0 * 4 + n * (400 - busy)} 20 0 0 0 0 0\n` +
                Array.from({ length: 32 }, (_, i) => `cpu${i} 1 0 1 1 0 0 0 0 0 0`).join("\n") + "\n";
        },
        "/proc/meminfo": () => "MemTotal:       131072000 kB\nMemFree:        30000000 kB\nMemAvailable:   79650400 kB\nCached:          9000000 kB\n",
        "/proc/loadavg": () => "2.41 2.10 1.87 3/1412 88231\n",
        "/proc/uptime": () => "1065600.12 2000000.00\n",
    };
    const DF = {
        "consumer-server": "Filesystem Mounted on Type 1B-blocks Used Avail\n/dev/nvme0n1p3 / xfs 1000000000000 61000000000 939000000000\n" +
            "/dev/nvme1n1p1 /srv xfs 2000398934016 412000000000 1588398934016\n/dev/sda2 /mnt/media/movies fuseblk 14000519643136 11200000000000 2800519643136\n" +
            "/dev/sdb1 /mnt/media/backup exfat 8001563222016 2210000000000 5791563222016\n/dev/sdc1 /run/media/jim/KINGSTON exfat 128043712512 52500000000 75543712512\n",
        "dod-server": "Filesystem Mounted on Type 1B-blocks Used Avail\n/dev/nvme0n1p3 / xfs 1000000000000 48000000000 952000000000\n" +
            "/dev/nvme1n1p1 /srv xfs 4000787030016 1310000000000 2690787030016\n",
    };
    DF["consumer-desktop"] = DF["consumer-server"];
    DF["dod-desktop"] = DF["dod-server"];
    const APPLY = {
        storage: ["» Checking the drives", "· /dev/sdd1 photos: ext4, 4.0 TB, nothing on it is changed", "» Saved the drives in /etc/fstab (a copy of the old one is next to it)",
                  "» Mounted /mnt/media/photos", "· apps see it as /data/photos", "» Checking everything", "· 3 media drives mounted"],
        share: ["» File share on: \\\\quorate\\media (user jim)"],
        fans: ["» Fan curve: 30 % until 45 °C, full speed at 80 °C", "· 3 fan headers"],
    };
    const actions = {
        list_people: { values: { people: [{ username: "jim" }, { username: "ana" }, { username: "tom" }, { username: "kiosk" }] } },
        list_devices: { values: { devices: Array.from({ length: 7 }, (_, i) => ({ id: String(i) })) } },
    };

    function summary() {
        if (q.get("summary") === "0") return Promise.resolve(null);
        return fetch(`/fixtures/summary-${edition}.json`).then((r) => (r.ok ? r.json() : null)).catch(() => null);
    }

    window.cockpit = Object.assign({}, base, {
        spawn(args, opts) {
            if (args[0] === "df") {
                window.__calls.push(args);
                return proc(({ resolve, reject }) => (q.get("dfail") === "1" ? reject({ message: "df failed" }) : resolve(DF[edition] || DF["consumer-server"])));
            }
            if (args[0] === "shutdown") { window.__calls.push(args); return proc(({ resolve }) => setTimeout(() => resolve(""), 400)); }
            if (args[0] === TOOL && args[1] === "stack") {
                window.__calls.push(args);
                return proc(({ resolve }) => setTimeout(() => resolve(`» Starting ${args[3]}\nDONE\n`), 900));
            }
            if (args[0] === TOOL && args[1] === "action" && actions[args[3]]) {
                window.__calls.push(args);
                return proc(({ resolve }) => setTimeout(() => resolve(JSON.stringify(actions[args[3]])), 120));
            }
            if (args[0] === TOOL && args[1] === "apply" && args[2] === "--only") {
                window.__calls.push(args);
                const lines = APPLY[args[3]] || [`» Setting up ${args[3]}`];
                return proc(({ resolve, emit, onInput }) => onInput(async () => {
                    for (const l of lines) { emit(`${l}\n`); await new Promise((r) => setTimeout(r, Number(q.get("delay") || 160))); }
                    if (q.get("apply") === "hold") await new Promise((r) => { window.__releaseApply = r; });
                    emit("DONE\n");
                    resolve("");
                }));
            }
            return base.spawn(args, opts);
        },
        file(path, options) {
            if (PROC[path]) return { read: () => Promise.resolve(PROC[path]()), close() {} };
            if (path === "/run/quorate/summary.json") return { read: summary, close() {} };
            const st = /^\/usr\/share\/quorate\/stacks\/([a-z0-9-]+)\/stack\.json$/.exec(path);
            if (st) return { read: () => fetch(`/stacks/${st[1]}/stack.json`).then((r) => r.text()).then((x) => (x === "null" ? null : x)).catch(() => null), close() {} };
            return base.file(path, options);
        },
    });
})();

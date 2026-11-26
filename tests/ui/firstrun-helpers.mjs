// The first-run wizard's tests: fixtures from tests/ui/fixtures/firstrun/ and a fake api that behaves like A1's
// engine (module headers "» <Title>", "! <Title>: ..." on failure, "! Skipped ..." for what needs a failed module,
// status.state afterwards) and answers the blueprint 3.9a actions.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { HERE, tick } from "./helpers.mjs";

export function frFixture(kind, edition, set = "") {
    return JSON.parse(readFileSync(join(HERE, "fixtures/firstrun", `${kind}-${set}${edition}.json`), "utf8"));
}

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

/**
 * fakeApi({edition, set: "" | "core-", fail: ["ai"] (fail on the first apply), actions: {name: result | fn},
 *          actionFail: ["add_person"] (fail the first time)}) -> api with .calls
 */
export function fakeApi(opts = {}) {
    const edition = opts.edition || "consumer-server";
    const set = opts.set || "";
    const schema = frFixture("schema", edition, set);
    const status = frFixture("status", edition, set);
    if (opts.done) status.done = true;
    const calls = [];
    const failed = new Set();
    const actionFailed = new Set();
    const api = {
        calls,
        statusObj: status,
        status: async () => JSON.parse(JSON.stringify(status)),
        schema: async () => JSON.parse(JSON.stringify(schema)),
        async action(module, name, payload) {
            calls.push({ type: "action", module, name, payload });
            await tick(1);
            if ((opts.actionFail || []).includes(name) && !actionFailed.has(name)) {
                actionFailed.add(name);
                throw new Error("The sign-in service is still starting.");
            }
            const r = (opts.actions || {})[name];
            if (typeof r === "function") return r(payload, module);
            if (r) return r;
            switch (name) {
            case "add_person": case "reset_person":
                return { message: `${payload.name || payload.username} is invited.`, url: `https://id.example/invite/${payload.username}`,
                         qr: `https://id.example/invite/${payload.username}`, values: { expires_at: "2026-12-01T10:00:00Z" } };
            case "enroll_device": return { message: "Scan it.", qr: `https://hs.example/register/${payload.name}`, values: { expires_at: "2026-11-26T12:00:00Z" } };
            case "add_device_credential": return { message: "Saved in the vault.", secret: "Zq8-strong-and-long-37" };
            case "add_login": return { message: "Scan on the TV.", url: `https://home.example/pair/${payload.name}`, qr: `https://home.example/pair/${payload.name}` };
            case "list_people": return { values: { people: [] } };
            default: return { ok: true, message: `ran ${module}/${name}` };
            }
        },
        apply(payload, { only, onLine = () => {} } = {}) {
            calls.push({ type: "apply", payload, only: only || null });
            const promise = (async () => {
                const bad = [];
                let plan = ordered(schema.modules);
                if (only) plan = plan.filter((m) => only.includes(m.id));
                for (const m of plan) {
                    const g = payload.modules[m.id];
                    const on = !m.optional || (g && "enabled" in g ? g.enabled : !!m.enabled);
                    if (!on) continue;
                    const blocked = (m.requires || []).filter((r) => bad.includes(r));
                    if (blocked.length) {
                        onLine(`! Skipped ${m.title}: ${blocked.map((r) => schema.modules.find((x) => x.id === r).title).join(", ")} did not finish`);
                        bad.push(m.id);
                        continue;
                    }
                    onLine(`» ${m.title}`);
                    await tick(1);
                    onLine(`· ${m.id} detail`);
                    if ((opts.fail || []).includes(m.id) && !failed.has(m.id)) {
                        failed.add(m.id);
                        onLine(`! ${m.title}: it did not start`);
                        status.state[m.id] = { enabled: true, ok: false, error: "it did not start" };
                        bad.push(m.id);
                        continue;
                    }
                    status.state[m.id] = { enabled: true, ok: true, error: null, applied_at: "2026-11-26 10:00:00" };
                }
                const result = bad.length ? "FAILED" : "DONE";
                if (!bad.length) status.done = true;
                onLine(result);
                return result;
            })();
            return { promise, cancel() {} };
        },
    };
    return api;
}

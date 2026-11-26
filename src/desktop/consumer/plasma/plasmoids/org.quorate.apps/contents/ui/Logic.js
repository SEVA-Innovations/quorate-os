// Quorate desktop widgets: turning /run/quorate/summary.json into plain words. Shared by org.quorate.status and
// org.quorate.apps (gen_desktop.py copies this file into both packages; edit it in plasmoids/common/).
// SPDX-License-Identifier: MIT
.pragma library

// health -> {level: "ok"|"warning"|"error"|"unknown", label}
function health(summary, available) {
    if (!available || !summary) {
        return { level: "unknown", label: "Waiting for the server" };
    }
    var h = String(summary.health || "").toLowerCase();
    var text = summary.health_text || "";
    if (h === "ok" || h === "healthy" || h === "good") {
        return { level: "ok", label: text || "Everything is running" };
    }
    if (h === "warning" || h === "degraded" || h === "attention") {
        return { level: "warning", label: text || "Something needs attention" };
    }
    if (h === "error" || h === "down" || h === "critical" || h === "failed") {
        return { level: "error", label: text || "Something is not working" };
    }
    if (h === "starting") {
        return { level: "unknown", label: text || "Starting up" };
    }
    return { level: "unknown", label: text || "Status unknown" };
}

function serviceLevel(s) {
    var h = String((s && s.health) || "").toLowerCase();
    if (h === "ok" || h === "healthy" || h === "running") return "ok";
    if (h === "warning" || h === "degraded" || h === "starting") return "warning";
    if (h === "error" || h === "down" || h === "stopped" || h === "failed" || h === "unhealthy") return "error";
    return "unknown";
}

function services(summary) {
    var list = (summary && summary.services) || [];
    return Array.isArray(list) ? list : [];
}

// Services with an address to open, for the Apps grid.
function apps(summary) {
    return services(summary).filter(function (s) { return s && s.url && s.name; });
}

function counts(summary) {
    var list = services(summary);
    var ok = 0, problems = [];
    for (var i = 0; i < list.length; i++) {
        var level = serviceLevel(list[i]);
        if (level === "ok") ok++;
        else if (level !== "unknown") problems.push({ name: list[i].name || list[i].id || "?", level: level });
    }
    return { total: list.length, ok: ok, problems: problems };
}

function appsText(summary) {
    var c = counts(summary);
    if (c.total === 0) return "No apps yet";
    if (c.ok === c.total) return c.total === 1 ? "1 app running" : c.total + " apps running";
    return c.ok + " of " + c.total + " apps running";
}

function updates(summary) {
    var u = (summary && summary.updates) || null;
    if (!u) return { value: "–", caption: "Updates", level: "unknown" };
    var n = Number(u.pending || 0);
    if (u.reboot_required) return { value: "Restart", caption: "to finish updating", level: "warning" };
    if (n === 0) return { value: "Up to date", caption: "Updates", level: "ok" };
    var sec = Number(u.security || 0);
    // A security update turns the dot amber; the words stay short so the three tiles line up.
    return { value: String(n), caption: n === 1 ? "update ready" : "updates ready", level: sec > 0 ? "warning" : "ok",
             detail: sec > 0 ? sec + (sec === 1 ? " is a security update" : " are security updates") : "" };
}

function ai(summary) {
    var a = (summary && summary.ai) || null;
    if (!a) return { value: "–", caption: "AI", level: "unknown" };
    var st = String(a.state || "").toLowerCase();
    var model = a.model || "";
    if (st === "ready" || st === "running") return { value: a.text || "Ready", caption: model || "AI assistant", level: "ok" };
    if (st === "loading" || st === "starting" || st === "downloading")
        return { value: a.text || "Loading", caption: model || "AI assistant", level: "warning" };
    if (st === "off" || st === "disabled") return { value: "Off", caption: "AI assistant", level: "unknown" };
    if (st === "error" || st === "failed") return { value: "Problem", caption: a.detail || "AI assistant", level: "error" };
    return { value: a.text || "–", caption: model || "AI assistant", level: "unknown" };
}

function since(date) {
    if (!date || isNaN(date.getTime())) return "";
    var s = Math.max(0, Math.round((Date.now() - date.getTime()) / 1000));
    if (s < 10) return "Checked just now";
    if (s < 60) return "Checked " + s + " seconds ago";
    var m = Math.round(s / 60);
    if (m < 60) return "Checked " + m + (m === 1 ? " minute ago" : " minutes ago");
    var h = Math.round(m / 60);
    return "Checked " + h + (h === 1 ? " hour ago" : " hours ago");
}

// A one- or two-letter monogram for an app without an icon.
function monogram(name) {
    var words = String(name || "?").replace(/[^A-Za-z0-9 ]/g, " ").trim().split(/\s+/);
    if (words.length > 1) return (words[0][0] + words[1][0]).toUpperCase();
    return String(words[0] || "?").substring(0, 1).toUpperCase();
}

// Stable gradient pair per app name, from the Quorate palette.
var PAIRS = [["#7C5CFF", "#22D3EE"], ["#22D3EE", "#34D399"], ["#7C5CFF", "#F472B6"], ["#60A5FA", "#7C5CFF"],
             ["#F59E0B", "#F472B6"], ["#34D399", "#60A5FA"], ["#A78BFA", "#60A5FA"], ["#F87171", "#FBBF24"]];
function pair(name) {
    var s = String(name || ""), h = 0;
    for (var i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) % 9973;
    return PAIRS[h % PAIRS.length];
}

function controlCenter(summary, fallback) {
    return (summary && summary.control_center) || fallback || "https://localhost:9090/quorate";
}

function home(summary) {
    if (summary && summary.home) return summary.home;
    var list = services(summary);
    for (var i = 0; i < list.length; i++) {
        if (list[i].id === "homepage" && list[i].url) return list[i].url;
    }
    return "";
}

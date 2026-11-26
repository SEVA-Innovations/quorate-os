/* Stands in for Cockpit's login.js in the login-page preview: shows the form, fills #brand/#badge from the branding
 * CSS the way login.js does, and (with ?banner=1) shows the DoD notice from /etc/issue.cockpit. */
document.addEventListener("DOMContentLoaded", () => {
    const q = new URLSearchParams(window.location.search);
    document.documentElement.classList.add("pf-v6-theme-dark");
    const show = (id) => { const el = document.getElementById(id); if (el) el.hidden = false; };
    for (const el of document.querySelectorAll(".noscript")) el.hidden = true;
    const brand = (id) => {
        const el = document.getElementById(id);
        let c = window.getComputedStyle(el, ":before").content;
        if (c && c !== "none" && c !== "normal") {
            if ((c[0] === '"' || c[0] === "'") && c[c.length - 1] === c[0]) c = c.slice(1, -1);
            el.innerHTML = c;
        } else {
            el.removeAttribute("class");
        }
    };
    brand("badge");
    brand("brand");
    document.title = "q-field-01";
    show("login");
    show("login-details");
    document.getElementById("server-name").textContent = q.get("host") || "quorate";
    if (q.get("banner") === "1") {
        show("banner");
        document.getElementById("banner-message").textContent =
            "You are accessing a U.S. Government (USG) Information System (IS) that is provided for USG-authorized use only.\n\n" +
            "By using this IS (which includes any device attached to this IS), you consent to the following conditions:\n" +
            "-The USG routinely intercepts and monitors communications on this IS for purposes including, but not limited to, " +
            "penetration testing, COMSEC monitoring, network operations and defense, personnel misconduct (PM), law enforcement " +
            "(LE), and counterintelligence (CI) investigations.\n-At any time, the USG may inspect and seize data stored on this IS.\n" +
            "-Communications using, or data stored on, this IS are not private, are subject to routine monitoring, interception, " +
            "and search, and may be disclosed or used for any USG-authorized purpose.";
    }
});

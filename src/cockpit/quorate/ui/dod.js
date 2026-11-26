/* DOD editions: the classification banner (UNCLASSIFIED or CUI only) and the notice-and-consent gate. */
import { html, useState } from "./html.js";
import { Button } from "./primitives.js";
import { Mark } from "./brand.js";
import { Icon } from "./icons.js";
import tokens from "./tokens.js";
import { readStore, writeStore } from "./util.js";

/** The only levels Quorate offers. */
export const CLASSIFICATION_LEVELS = Object.keys(tokens.classification).filter((k) => !k.startsWith("_"));

export const NOT_ACCREDITED = "Quorate is not accredited for classified information. Use it only for UNCLASSIFIED " +
    "information and Controlled Unclassified Information (CUI).";

/** Standard DoD Notice and Consent Banner text (DoD CIO memo, May 2008). Organisations may supply their own. */
export const DOD_CONSENT_TEXT = `You are accessing a U.S. Government (USG) Information System (IS) that is provided for USG-authorized use only.

By using this IS (which includes any device attached to this IS), you consent to the following conditions:

- The USG routinely intercepts and monitors communications on this IS for purposes including, but not limited to, penetration testing, COMSEC monitoring, network operations and defense, personnel misconduct (PM), law enforcement (LE), and counterintelligence (CI) investigations.
- At any time, the USG may inspect and seize data stored on this IS.
- Communications using, or data stored on, this IS are not private, are subject to routine monitoring, interception, and search, and may be disclosed or used for any USG-authorized purpose.
- This IS includes security measures (e.g., authentication and access controls) to protect USG interests -- not for your personal benefit or privacy.
- Notwithstanding the above, using this IS does not constitute consent to PM, LE or CI investigative searching or monitoring of the content of privileged communications, or work product, related to personal representation or services by attorneys, psychotherapists, or clergy, and their assistants. Such communications and work product are private and confidential. See User Agreement for details.`;

/** Normalise anything to a level we offer. When the level is unknown (no access yet, nothing set, or a value
 * Quorate does not offer) it is marked CUI: over-marking is the safe side; the compliance module sets the real one. */
export function classificationLevel(value) {
    const v = String(value || "").toUpperCase().trim();
    return CLASSIFICATION_LEVELS.includes(v) ? v : "CUI";
}

/** Fixed strip at the top (and bottom) of the window: <ClassificationBanner level="CUI" position="top"/> */
export function ClassificationBanner({ level, position = "top" }) {
    const lv = classificationLevel(level);
    return html`<div class=${`q-classbar q-classbar--${position} q-classbar--${lv.toLowerCase()}`} role=${position === "top" ? "banner" : undefined}
        aria-label=${`Classification: ${lv}`} data-level=${lv}>${lv}</div>`;
}

const CONSENT_KEY = "quorate.consent";

export function consentGiven() {
    return readStore(CONSENT_KEY, false, "session") === true;
}

/** Shows the notice and consent text until the person accepts (once per browser session). */
export function ConsentGate({ text = DOD_CONSENT_TEXT, title = "Notice and consent", children, level }) {
    const [ok, setOk] = useState(consentGiven);
    if (ok) return children;
    const accept = () => { writeStore(CONSENT_KEY, true, "session"); setOk(true); };
    return html`<${ClassificationBanner} level=${level} position="top"/>
    <div class="q-consent" role="dialog" aria-modal="true" aria-labelledby="q-consent-title">
      <div class="q-consent__card">
        <div class="q-consent__head">
          <${Mark} size=${36} dod=${true}/>
          <div><p class="q-eyebrow">Quorate DOD · ${classificationLevel(level)}</p>
            <h1 class="q-consent__title" id="q-consent-title">${title}</h1></div>
        </div>
        <div class="q-consent__text" tabindex="0" aria-label="Notice and consent text">${text}</div>
        <p class="q-consent__note"><${Icon} name="info" size=${15}/> ${NOT_ACCREDITED}</p>
        <div class="q-consent__actions">
          <${Button} variant="primary" size="lg" icon="check" onClick=${accept} data-autofocus>I understand and consent</${Button}>
        </div>
      </div>
    </div>
    <${ClassificationBanner} level=${level} position="bottom"/>`;
}

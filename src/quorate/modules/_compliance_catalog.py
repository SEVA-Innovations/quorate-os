"""NIST SP 800-171 Revision 2: the 110 security requirements, and what Quorate does for each (S4, compliance).

Text: NIST SP 800-171 Rev. 2 (Feb 2020, updated 28 Jan 2021), from NIST's CSV of the requirements
(csrc.nist.gov ... /sp800-171r2-security-reqs.csv, SHA-256 0f4d5941...f138d, footnote marks removed). A U.S.
Government work (17 U.S.C. 105). CMMC Level 2 assesses these 110 requirements (32 CFR 170.14(c)(3)).

Points: the CMMC scoring methodology, 32 CFR 170.24(c)(2): 5 or 3 points for the requirements listed there, 1 for
the rest; IA.L2-3.5.3 and SC.L2-3.13.11 have partial credit (3 of 5 points when MFA covers only remote and privileged
users / when encryption is used but not FIPS-validated); CA.L2-3.12.4 (the SSP) has no points. POA&M rules: 32 CFR
170.21(a)(2): only 1-point requirements, plus SC.L2-3.13.11 when encryption is used but not FIPS-validated, and never
3.1.20, 3.1.22, 3.10.3, 3.10.4, 3.10.5, 3.12.4.

What Quorate does (ASSESS below) is S4's assessment, written for this product; it is not NIST's or DoD's text:
  owner    "system"  the requirement is a technical setting Quorate makes and checks on this machine
           "shared"  Quorate does the technical part; the organisation must do the rest (said in `org`)
           "org"     the organisation's responsibility (policy, training, people, physical, procedure)
  checks   the checks (compliance.py CHECKS) whose results are the evidence
  quorate  what Quorate does, in plain words
  org      what the organisation must do (also for "system": describe it in the SSP)
  none     the state when no check or module says anything ("partial" or "not_met")
  combine  "worst" (default): the worst signal decides; "any": one source that fully covers it is enough
           (3.5.3: MFA from the identity service for every account, or smart cards, whichever is in place)
"""

from __future__ import annotations

REVISION = "NIST SP 800-171 Revision 2"
REVISION_SHORT = "Rev. 2"
SOURCE_URL = "https://csrc.nist.gov/pubs/sp/800/171/r2/upd1/final"

FAMILIES = {
    "3.1": ("AC", "Access Control"), "3.2": ("AT", "Awareness and Training"), "3.3": ("AU", "Audit and Accountability"),
    "3.4": ("CM", "Configuration Management"), "3.5": ("IA", "Identification and Authentication"),
    "3.6": ("IR", "Incident Response"), "3.7": ("MA", "Maintenance"), "3.8": ("MP", "Media Protection"),
    "3.9": ("PS", "Personnel Security"), "3.10": ("PE", "Physical Protection"), "3.11": ("RA", "Risk Assessment"),
    "3.12": ("CA", "Security Assessment"), "3.13": ("SC", "System and Communications Protection"),
    "3.14": ("SI", "System and Information Integrity"),
}

# (id, B = basic | D = derived, requirement text)
TEXT = [
    ("3.1.1", "B", 'Limit system access to authorized users, processes acting on behalf of authorized users, and devices (including other systems).'),
    ("3.1.2", "B", 'Limit system access to the types of transactions and functions that authorized users are permitted to execute.'),
    ("3.1.3", "D", 'Control the flow of CUI in accordance with approved authorizations.'),
    ("3.1.4", "D", 'Separate the duties of individuals to reduce the risk of malevolent activity without collusion.'),
    ("3.1.5", "D", 'Employ the principle of least privilege, including for specific security functions and privileged accounts.'),
    ("3.1.6", "D", 'Use non-privileged accounts or roles when accessing nonsecurity functions.'),
    ("3.1.7", "D", 'Prevent non-privileged users from executing privileged functions and capture the execution of such functions in audit logs.'),
    ("3.1.8", "D", 'Limit unsuccessful logon attempts.'),
    ("3.1.9", "D", 'Provide privacy and security notices consistent with applicable CUI rules.'),
    ("3.1.10", "D", 'Use session lock with pattern-hiding displays to prevent access and viewing of data after a period of inactivity.'),
    ("3.1.11", "D", 'Terminate (automatically) a user session after a defined condition.'),
    ("3.1.12", "D", 'Monitor and control remote access sessions.'),
    ("3.1.13", "D", 'Employ cryptographic mechanisms to protect the confidentiality of remote access sessions.'),
    ("3.1.14", "D", 'Route remote access via managed access control points.'),
    ("3.1.15", "D", 'Authorize remote execution of privileged commands and remote access to security-relevant information.'),
    ("3.1.16", "D", 'Authorize wireless access prior to allowing such connections.'),
    ("3.1.17", "D", 'Protect wireless access using authentication and encryption.'),
    ("3.1.18", "D", 'Control connection of mobile devices.'),
    ("3.1.19", "D", 'Encrypt CUI on mobile devices and mobile computing platforms.'),
    ("3.1.20", "D", 'Verify and control/limit connections to and use of external systems.'),
    ("3.1.21", "D", 'Limit use of portable storage devices on external systems.'),
    ("3.1.22", "D", 'Control CUI posted or processed on publicly accessible systems.'),
    ("3.2.1", "B", 'Ensure that managers, systems administrators, and users of organizational systems are made aware of the security risks associated with their activities and of the applicable policies, standards, and procedures related to the security of those systems.'),
    ("3.2.2", "B", 'Ensure that personnel are trained to carry out their assigned information security-related duties and responsibilities.'),
    ("3.2.3", "D", 'Provide security awareness training on recognizing and reporting potential indicators of insider threat.'),
    ("3.3.1", "B", 'Create and retain system audit logs and records to the extent needed to enable the monitoring, analysis, investigation, and reporting of unlawful or unauthorized system activity.'),
    ("3.3.2", "B", 'Ensure that the actions of individual system users can be uniquely traced to those users, so they can be held accountable for their actions.'),
    ("3.3.3", "D", 'Review and update logged events.'),
    ("3.3.4", "D", 'Alert in the event of an audit logging process failure.'),
    ("3.3.5", "D", 'Correlate audit record review, analysis, and reporting processes for investigation and response to indications of unlawful, unauthorized, suspicious, or unusual activity.'),
    ("3.3.6", "D", 'Provide audit record reduction and report generation to support on-demand analysis and reporting.'),
    ("3.3.7", "D", 'Provide a system capability that compares and synchronizes internal system clocks with an authoritative source to generate time stamps for audit records.'),
    ("3.3.8", "D", 'Protect audit information and audit logging tools from unauthorized access, modification, and deletion.'),
    ("3.3.9", "D", 'Limit management of audit logging functionality to a subset of privileged users.'),
    ("3.4.1", "B", 'Establish and maintain baseline configurations and inventories of organizational systems (including hardware, software, firmware, and documentation) throughout the respective system development life cycles.'),
    ("3.4.2", "B", 'Establish and enforce security configuration settings for information technology products employed in organizational systems.'),
    ("3.4.3", "D", 'Track, review, approve or disapprove, and log changes to organizational systems.'),
    ("3.4.4", "D", 'Analyze the security impact of changes prior to implementation.'),
    ("3.4.5", "D", 'Define, document, approve, and enforce physical and logical access restrictions associated with changes to organizational systems.'),
    ("3.4.6", "D", 'Employ the principle of least functionality by configuring organizational systems to provide only essential capabilities.'),
    ("3.4.7", "D", 'Restrict, disable, or prevent the use of nonessential programs, functions, ports, protocols, and services.'),
    ("3.4.8", "D", 'Apply deny-by-exception (blacklisting) policy to prevent the use of unauthorized software or deny-all, permit-by-exception (whitelisting) policy to allow the execution of authorized software.'),
    ("3.4.9", "D", 'Control and monitor user-installed software.'),
    ("3.5.1", "B", 'Identify system users, processes acting on behalf of users, and devices.'),
    ("3.5.2", "B", 'Authenticate (or verify) the identities of users, processes, or devices, as a prerequisite to allowing access to organizational systems.'),
    ("3.5.3", "D", 'Use multifactor authentication for local and network access to privileged accounts and for network access to non-privileged accounts.'),
    ("3.5.4", "D", 'Employ replay-resistant authentication mechanisms for network access to privileged and non-privileged accounts.'),
    ("3.5.5", "D", 'Prevent reuse of identifiers for a defined period.'),
    ("3.5.6", "D", 'Disable identifiers after a defined period of inactivity.'),
    ("3.5.7", "D", 'Enforce a minimum password complexity and change of characters when new passwords are created.'),
    ("3.5.8", "D", 'Prohibit password reuse for a specified number of generations.'),
    ("3.5.9", "D", 'Allow temporary password use for system logons with an immediate change to a permanent password.'),
    ("3.5.10", "D", 'Store and transmit only cryptographically-protected passwords.'),
    ("3.5.11", "D", 'Obscure feedback of authentication information.'),
    ("3.6.1", "B", 'Establish an operational incident-handling capability for organizational systems that includes preparation, detection, analysis, containment, recovery, and user response activities.'),
    ("3.6.2", "B", 'Track, document, and report incidents to designated officials and/or authorities both internal and external to the organization.'),
    ("3.6.3", "D", 'Test the organizational incident response capability.'),
    ("3.7.1", "B", 'Perform maintenance on organizational systems.'),
    ("3.7.2", "B", 'Provide controls on the tools, techniques, mechanisms, and personnel used to conduct system maintenance.'),
    ("3.7.3", "D", 'Ensure equipment removed for off-site maintenance is sanitized of any CUI.'),
    ("3.7.4", "D", 'Check media containing diagnostic and test programs for malicious code before the media are used in organizational systems.'),
    ("3.7.5", "D", 'Require multifactor authentication to establish nonlocal maintenance sessions via external network connections and terminate such connections when nonlocal maintenance is complete.'),
    ("3.7.6", "D", 'Supervise the maintenance activities of maintenance personnel without required access authorization.'),
    ("3.8.1", "B", 'Protect (i.e., physically control and securely store) system media containing CUI, both paper and digital.'),
    ("3.8.2", "B", 'Limit access to CUI on system media to authorized users.'),
    ("3.8.3", "B", 'Sanitize or destroy system media containing CUI before disposal or release for reuse.'),
    ("3.8.4", "D", 'Mark media with necessary CUI markings and distribution limitations.'),
    ("3.8.5", "D", 'Control access to media containing CUI and maintain accountability for media during transport outside of controlled areas.'),
    ("3.8.6", "D", 'Implement cryptographic mechanisms to protect the confidentiality of CUI stored on digital media during transport unless otherwise protected by alternative physical safeguards.'),
    ("3.8.7", "D", 'Control the use of removable media on system components.'),
    ("3.8.8", "D", 'Prohibit the use of portable storage devices when such devices have no identifiable owner.'),
    ("3.8.9", "D", 'Protect the confidentiality of backup CUI at storage locations.'),
    ("3.9.1", "B", 'Screen individuals prior to authorizing access to organizational systems containing CUI.'),
    ("3.9.2", "B", 'Ensure that organizational systems containing CUI are protected during and after personnel actions such as terminations and transfers.'),
    ("3.10.1", "B", 'Limit physical access to organizational systems, equipment, and the respective operating environments to authorized individuals.'),
    ("3.10.2", "B", 'Protect and monitor the physical facility and support infrastructure for organizational systems.'),
    ("3.10.3", "D", 'Escort visitors and monitor visitor activity.'),
    ("3.10.4", "D", 'Maintain audit logs of physical access.'),
    ("3.10.5", "D", 'Control and manage physical access devices.'),
    ("3.10.6", "D", 'Enforce safeguarding measures for CUI at alternate work sites.'),
    ("3.11.1", "B", 'Periodically assess the risk to organizational operations (including mission, functions, image, or reputation), organizational assets, and individuals, resulting from the operation of organizational systems and the associated processing, storage, or transmission of CUI.'),
    ("3.11.2", "D", 'Scan for vulnerabilities in organizational systems and applications periodically and when new vulnerabilities affecting those systems and applications are identified.'),
    ("3.11.3", "D", 'Remediate vulnerabilities in accordance with risk assessments.'),
    ("3.12.1", "B", 'Periodically assess the security controls in organizational systems to determine if the controls are effective in their application.'),
    ("3.12.2", "B", 'Develop and implement plans of action designed to correct deficiencies and reduce or eliminate vulnerabilities in organizational systems.'),
    ("3.12.3", "B", 'Monitor security controls on an ongoing basis to ensure the continued effectiveness of the controls.'),
    ("3.12.4", "B", 'Develop, document, and periodically update system security plans that describe system boundaries, system environments of operation, how security requirements are implemented, and the relationships with or connections to other systems.'),
    ("3.13.1", "B", 'Monitor, control, and protect communications (i.e., information transmitted or received by organizational systems) at the external boundaries and key internal boundaries of organizational systems.'),
    ("3.13.2", "B", 'Employ architectural designs, software development techniques, and systems engineering principles that promote effective information security within organizational systems.'),
    ("3.13.3", "D", 'Separate user functionality from system management functionality.'),
    ("3.13.4", "D", 'Prevent unauthorized and unintended information transfer via shared system resources.'),
    ("3.13.5", "D", 'Implement subnetworks for publicly accessible system components that are physically or logically separated from internal networks.'),
    ("3.13.6", "D", 'Deny network communications traffic by default and allow network communications traffic by exception (i.e., deny all, permit by exception).'),
    ("3.13.7", "D", 'Prevent remote devices from simultaneously establishing non-remote connections with organizational systems and communicating via some other connection to resources in external networks (i.e., split tunneling).'),
    ("3.13.8", "D", 'Implement cryptographic mechanisms to prevent unauthorized disclosure of CUI during transmission unless otherwise protected by alternative physical safeguards.'),
    ("3.13.9", "D", 'Terminate network connections associated with communications sessions at the end of the sessions or after a defined period of inactivity.'),
    ("3.13.10", "D", 'Establish and manage cryptographic keys for cryptography employed in organizational systems.'),
    ("3.13.11", "D", 'Employ FIPS-validated cryptography when used to protect the confidentiality of CUI.'),
    ("3.13.12", "D", 'Prohibit remote activation of collaborative computing devices and provide indication of devices in use to users present at the device.'),
    ("3.13.13", "D", 'Control and monitor the use of mobile code.'),
    ("3.13.14", "D", 'Control and monitor the use of Voice over Internet Protocol (VoIP) technologies.'),
    ("3.13.15", "D", 'Protect the authenticity of communications sessions.'),
    ("3.13.16", "D", 'Protect the confidentiality of CUI at rest.'),
    ("3.14.1", "B", 'Identify, report, and correct system flaws in a timely manner.'),
    ("3.14.2", "B", 'Provide protection from malicious code at designated locations within organizational systems.'),
    ("3.14.3", "B", 'Monitor system security alerts and advisories and take action in response.'),
    ("3.14.4", "D", 'Update malicious code protection mechanisms when new releases are available.'),
    ("3.14.5", "D", 'Perform periodic scans of organizational systems and real-time scans of files from external sources as files are downloaded, opened, or executed.'),
    ("3.14.6", "D", 'Monitor organizational systems, including inbound and outbound communications traffic, to detect attacks and indicators of potential attacks.'),
    ("3.14.7", "D", 'Identify unauthorized use of organizational systems.'),
]

FIVE = {"3.1.1", "3.1.2", "3.2.1", "3.2.2", "3.3.1", "3.4.1", "3.4.2", "3.5.1", "3.5.2", "3.6.1", "3.6.2", "3.7.2",
        "3.8.3", "3.9.2", "3.10.1", "3.10.2", "3.12.1", "3.12.3", "3.13.1", "3.13.2", "3.14.1", "3.14.2", "3.14.3",
        "3.1.12", "3.1.13", "3.1.16", "3.1.17", "3.1.18", "3.3.5", "3.4.5", "3.4.6", "3.4.7", "3.4.8", "3.5.10",
        "3.7.5", "3.8.7", "3.11.2", "3.13.5", "3.13.6", "3.13.15", "3.14.4", "3.14.6"}
THREE = {"3.3.2", "3.7.1", "3.8.1", "3.8.2", "3.9.1", "3.11.1", "3.12.2", "3.1.5", "3.1.19", "3.7.4", "3.8.8",
         "3.13.8", "3.14.5", "3.14.7"}
PARTIAL_CREDIT = {"3.5.3": 3, "3.13.11": 3}      # points lost when only partly done (else 5)
NO_POINTS = {"3.12.4"}
NEVER_ON_POAM = {"3.1.20", "3.1.22", "3.10.3", "3.10.4", "3.10.5", "3.12.4"}


def points(req_id: str) -> int:
    if req_id in NO_POINTS:
        return 0
    if req_id in FIVE or req_id in PARTIAL_CREDIT:
        return 5
    if req_id in THREE:
        return 3
    return 1


def poam_eligible(req_id: str, partly_done: bool = False) -> bool:
    """May this requirement be on a CMMC Level 2 POA&M (32 CFR 170.21(a)(2))? 3.13.11 only when encryption is used
    but not FIPS-validated (partly_done)."""
    if req_id in NEVER_ON_POAM:
        return False
    if req_id == "3.13.11":
        return partly_done
    return points(req_id) == 1


def family(req_id: str) -> tuple:
    return FAMILIES[".".join(req_id.split(".")[:2])]


def cmmc_id(req_id: str) -> str:
    """AC.L2-3.1.1 (the CMMC Level 2 practice id)."""
    return f"{family(req_id)[0]}.L2-{req_id}"


def _a(owner, checks, quorate, org, none="partial", combine="worst"):
    return {"owner": owner, "checks": list(checks), "quorate": quorate, "org": org, "none": none,
            "combine": combine}


SSP = "Describe this setting in your system security plan (SSP)."

ASSESS = {
    # ------------------------------------------------------------------------------------------- 3.1 Access Control
    "3.1.1": _a("system", ["accounts", "ssh"],
                "Every sign-in needs a personal account. No accounts or passwords are preset; root cannot sign in over "
                "the network. People and their groups are managed in Control Center > People.",
                "Decide who is authorized and keep the People list current. " + SSP, "not_met"),
    "3.1.2": _a("system", ["accounts", "selinux"],
                "Groups limit what each person can do (quorate-admins, quorate-users, cui-users, auditors, CIPHER "
                "roles); only administrators reach the Control Center; SELinux confines every system service.",
                "Decide which groups each person needs. " + SSP, "not_met"),
    "3.1.3": _a("shared", ["firewall", "least_functionality"],
                "The firewall only lets in the services you turn on; CUI folders are limited to their groups; DOD "
                "editions have no cloud, streaming or download apps.",
                "Define the approved flows of CUI (who may send it where) and keep them in the SSP."),
    "3.1.4": _a("org", [],
                "Separate groups for administrators and auditors make separation of duties possible.",
                "Assign duties so no one person can misuse the system alone (e.g. administrators are not auditors)."),
    "3.1.5": _a("shared", ["accounts", "selinux"],
                "Only members of quorate-admins (wheel) can use sudo and the Control Center's administrative access; "
                "nobody is in the docker group (Docker is root: only through sudo); services run as their own "
                "unprivileged users and SELinux domains.",
                "Give administrative rights only to people who need them and review them regularly."),
    "3.1.6": _a("org", [],
                "Administrators can have a second, ordinary account in People for everyday work.",
                "Require administrators to use an ordinary account for non-administrative work."),
    "3.1.7": _a("system", ["accounts", "audit_rules"],
                "Ordinary users cannot run privileged functions (no sudo outside quorate-admins, nobody in the docker "
                "group); every use of sudo, of setuid programs and of Docker's socket and programs is recorded by "
                "auditd (key docker).", SSP, "not_met"),
    "3.1.8": _a("system", ["faillock"],
                "Accounts are locked after repeated failed sign-ins (pam_faillock, Compliance > Sign-in rules).",
                SSP, "not_met"),
    "3.1.9": _a("system", ["login_notice"],
                "The notice you choose (CUI system-use notice or the DoD Notice and Consent Banner) is shown before "
                "every sign-in: console, SSH, Control Center, the single sign-on page every app uses and, on DOD "
                "Desktop, the sign-in screen.",
                "Choose the notice that fits your CUI rules; have counsel review an edited text. CIPHER's own sign-in "
                "page shows CIPHER's text: show the notice there too, or record how its users see it first.",
                "not_met"),
    "3.1.10": _a("system", ["session_timeout", "desktop_lock"],
                 "Idle sessions end (console, SSH, Control Center) and the DOD Desktop locks its screen with a blank, "
                 "pattern-hiding lock screen after the idle time you set.", SSP, "not_met"),
    "3.1.11": _a("system", ["session_timeout"],
                 "Console, SSH and Control Center sessions are ended after the idle time you set.", SSP, "not_met"),
    "3.1.12": _a("shared", ["ssh", "auditd"],
                 "SSH and Control Center sign-ins are logged and audited; remote access (VPN) is off by default in DOD "
                 "editions and is set up in Network.",
                 "Review remote sessions and decide who may connect remotely."),
    "3.1.13": _a("system", ["fips_mode", "crypto_policy", "ssh", "tls_gateway"],
                 "SSH, the Control Center and the gateway use only FIPS-approved algorithms (system crypto policy "
                 "FIPS); WireGuard/Tailscale is off by default because it is not FIPS-approved.", SSP, "not_met"),
    "3.1.14": _a("shared", ["firewall"],
                 "Remote access reaches the machine through few, known points: the gateway (HTTPS), SSH and, when set "
                 "up, IPsec (Network).",
                 "Route remote access through your organisation's managed access control points."),
    "3.1.15": _a("shared", ["ssh", "audit_rules"],
                 "Root cannot sign in over SSH; privileged commands need sudo as an administrator and are audited.",
                 "Authorize which administrators may run privileged commands remotely, and document it."),
    "3.1.16": _a("shared", ["wireless"],
                 "Quorate never joins a wireless network by itself; Wi-Fi can be switched off in Compliance.",
                 "Authorize each wireless connection before it is used."),
    "3.1.17": _a("shared", ["wireless"],
                 "When Wi-Fi is used it is set up in Network with WPA2/WPA3; Wi-Fi can be switched off.",
                 "Protect wireless access with authentication and encryption (WPA2/WPA3-Enterprise)."),
    "3.1.18": _a("org", [],
                 "Devices are enrolled one by one (Control Center > Devices) and can be removed.",
                 "Control which mobile devices may connect, and how."),
    "3.1.19": _a("org", [], "", "Encrypt CUI on mobile devices (device encryption managed by your MDM)."),
    "3.1.20": _a("shared", ["firewall", "least_functionality"],
                 "No telemetry, no cloud services; in DOD editions model downloads from the internet are off "
                 "(air gap) and models come from checked USB packs.",
                 "Verify and limit the external systems this machine may connect to, and document them."),
    "3.1.21": _a("org", ["usbguard"],
                 "USBGuard decides which USB devices this machine accepts.",
                 "Limit the use of your portable storage devices on systems outside your organisation."),
    "3.1.22": _a("org", [], "DOD editions publish nothing to the internet by themselves.",
                 "Control CUI posted on public systems (review before posting, train the people allowed to post)."),
    # ------------------------------------------------------------------------------------- 3.2 Awareness and Training
    "3.2.1": _a("org", [], "", "Make managers, administrators and users aware of the security risks of their work."),
    "3.2.2": _a("org", [], "", "Train personnel for their security duties."),
    "3.2.3": _a("org", [], "", "Train people to recognize and report insider-threat indicators."),
    # ---------------------------------------------------------------------------------- 3.3 Audit and Accountability
    "3.3.1": _a("system", ["auditd", "audit_rules", "audit_storage"],
                "auditd records sign-ins, privileged commands, account and permission changes and changes to "
                "Quorate's own security files; logs rotate on this machine.",
                "Decide how long audit logs are kept and copy them to your log server (Compliance > Audit). " + SSP,
                "not_met"),
    "3.3.2": _a("system", ["auditd", "accounts"],
                "Every record carries the person's login id (immutable loginuid); no shared accounts are preset.",
                SSP, "not_met"),
    "3.3.3": _a("shared", ["audit_rules"],
                "Quorate installs the DISA STIG audit rules plus watches on its own files; the Compliance page lists "
                "them.", "Review and update the logged events (at least yearly)."),
    "3.3.4": _a("system", ["audit_storage"],
                "If audit storage runs low or auditd fails, the system log says so and Quorate Heal shows a problem "
                "in the Control Center.", SSP, "not_met"),
    "3.3.5": _a("org", ["auditd"],
                "Audit logs can be searched on the machine (ausearch) and sent to a central log server.",
                "Correlate audit review, analysis and reporting across your systems (e.g. in your SIEM)."),
    "3.3.6": _a("system", ["auditd"],
                "ausearch and aureport reduce and report audit records on demand; the evidence report summarises them.",
                SSP, "not_met"),
    "3.3.7": _a("shared", ["time_sync"],
                "chrony keeps the clock in sync and audit records carry the time.",
                "Point chrony at an authoritative time source (on an air gap: a local GPS/NTP server)."),
    "3.3.8": _a("system", ["audit_storage", "audit_rules"],
                "Audit logs are readable by root only, the audit settings are watched, and the rules are locked "
                "until the next restart.", SSP, "not_met"),
    "3.3.9": _a("system", ["audit_storage"],
                "Only administrators (root through sudo) can change the audit settings.", SSP, "not_met"),
    # ------------------------------------------------------------------------------- 3.4 Configuration Management
    "3.4.1": _a("shared", ["scap", "aide"],
                "Each edition is built from one image; the evidence report lists the software (packages, app "
                "images) and the hardware; AIDE keeps a baseline of the system files.",
                "Keep the inventory of all your systems, and their documentation, current."),
    "3.4.2": _a("system", ["scap", "selinux", "crypto_policy"],
                "The DISA STIG for AlmaLinux OS 10, tailored for Quorate (deviations listed in the report), is "
                "applied at install and checked by scheduled OpenSCAP scans.",
                "Approve the tailoring (the list of deviations) as your baseline. " + SSP, "not_met"),
    "3.4.3": _a("shared", ["aide", "audit_rules"],
                "Quorate Setup keeps a copy of every file it changes, AIDE reports changed files, auditd records "
                "configuration edits.", "Track, review and approve changes through your change control."),
    "3.4.4": _a("org", [], "", "Analyze the security impact of changes before making them."),
    "3.4.5": _a("shared", ["accounts", "audit_rules"],
                "Only administrators can change the system, and changes are audited.",
                "Define who may make changes, and restrict physical access to the machine."),
    "3.4.6": _a("system", ["least_functionality"],
                "DOD editions carry only what the mission needs: no games, media or download apps, no app store; "
                "services are off until you turn them on.", SSP, "not_met"),
    "3.4.7": _a("system", ["least_functionality", "firewall"],
                "Unneeded services, ports and protocols are off; the firewall opens only what you turn on.",
                SSP, "not_met"),
    "3.4.8": _a("system", ["fapolicyd"],
                "fapolicyd allows only installed (signed package) programs to run when set to enforce.",
                SSP, "not_met"),
    "3.4.9": _a("shared", ["least_functionality", "fapolicyd"],
                "Users cannot install system software (no sudo, no app store); fapolicyd reports or blocks other "
                "programs.", "Set and monitor a policy on user-installed software."),
    # -------------------------------------------------------------------------- 3.5 Identification and Authentication
    "3.5.1": _a("system", ["accounts"],
                "People, services and devices each have their own identity (accounts, service logins, enrolled "
                "devices).", SSP, "not_met"),
    "3.5.2": _a("system", ["accounts", "ssh"],
                "Every person and service authenticates before access; devices authenticate with certificates.",
                SSP, "not_met"),
    "3.5.3": _a("system", ["mfa"],
                "Smart card (CAC/PIV) sign-in on DOD Desktop; multifactor sign-in for the Control Center and apps "
                "comes from Quorate's identity service (People).", SSP, "not_met", combine="any"),
    "3.5.4": _a("system", ["crypto_policy", "ssh", "tls_gateway"],
                "Network sign-ins use replay-resistant protocols only (TLS, SSH, Kerberos).", SSP, "not_met"),
    "3.5.5": _a("org", [], "Quorate's identity service keeps removed user names.",
                "Do not reuse identifiers for a defined period."),
    "3.5.6": _a("system", ["inactive_lock"],
                "Accounts are disabled after the days without use you set (useradd INACTIVE).", SSP, "not_met"),
    "3.5.7": _a("system", ["password_policy"],
                "New passwords must meet the length and complexity rules you set (pwquality), with a change of "
                "characters.", SSP, "not_met"),
    "3.5.8": _a("system", ["password_policy"],
                "The last passwords cannot be reused (pam_pwhistory, generations you set).", SSP, "not_met"),
    "3.5.9": _a("shared", [],
                "Passwords Quorate makes for a person are one-time passwords that must be changed at the first "
                "sign-in (identity service).", "Use temporary passwords only for the first sign-in."),
    "3.5.10": _a("system", ["password_policy", "crypto_policy", "tls_gateway"],
                 "Passwords are stored only as salted hashes (yescrypt/SHA-512) and sent only over TLS or SSH.",
                 SSP, "not_met"),
    "3.5.11": _a("system", ["builtin_obscure"],
                 "Passwords are never shown as they are typed (console, SSH, Control Center, sign-in screen).",
                 SSP, "not_met"),
    # ------------------------------------------------------------------------------------- 3.6 Incident Response
    "3.6.1": _a("org", [], "Audit logs, AIDE reports and Quorate Heal's log help detection and analysis.",
                "Set up incident handling: preparation, detection, analysis, containment, recovery, user response."),
    "3.6.2": _a("org", [], "", "Track, document and report incidents (DFARS 252.204-7012: to DoD within 72 hours)."),
    "3.6.3": _a("org", [], "", "Test your incident response capability."),
    # ---------------------------------------------------------------------------------------------- 3.7 Maintenance
    "3.7.1": _a("org", [], "Updates are installed on a schedule (Updates).", "Perform and record maintenance."),
    "3.7.2": _a("shared", ["accounts", "audit_rules"],
                "Maintenance tools need administrator rights and their use is audited.",
                "Control the tools, techniques and people used for maintenance."),
    "3.7.3": _a("org", [], "", "Sanitize equipment of CUI before it leaves for off-site maintenance."),
    "3.7.4": _a("org", ["usbguard"], "USBGuard blocks USB media that have not been allowed.",
                "Check media with diagnostic and test programs for malicious code before use."),
    "3.7.5": _a("shared", ["mfa", "session_timeout"],
                "Remote maintenance sessions end when idle; multifactor sign-in comes from smart cards / the identity "
                "service.", "Require MFA for remote maintenance and end those sessions when done."),
    "3.7.6": _a("org", [], "", "Supervise maintenance personnel who do not have access authorization."),
    # ----------------------------------------------------------------------------------------- 3.8 Media Protection
    "3.8.1": _a("org", ["disk_encryption"], "Disks chosen for encryption in the installer are encrypted (LUKS).",
                "Physically control and securely store media with CUI, paper and digital."),
    "3.8.2": _a("shared", ["disk_encryption"],
                "CUI folders are limited to their groups (Files); encrypted disks need the passphrase to start.",
                "Limit access to CUI on media to authorized users."),
    "3.8.3": _a("org", [], "", "Sanitize or destroy media with CUI before disposal or reuse."),
    "3.8.4": _a("org", ["classification"], "The classification banner marks every screen of this system.",
                "Mark media with CUI markings and distribution limitations."),
    "3.8.5": _a("org", [], "", "Control and account for media with CUI carried outside controlled areas."),
    "3.8.6": _a("org", [], "", "Encrypt CUI on digital media during transport (or protect it physically)."),
    "3.8.7": _a("system", ["usbguard"],
                "USBGuard allows only the USB devices present at setup, smart card readers, and devices an "
                "administrator allows; everything else is blocked and logged.", SSP, "not_met"),
    "3.8.8": _a("system", ["usbguard"],
                "Unknown USB storage is blocked until an administrator allows that one device.", SSP, "not_met"),
    "3.8.9": _a("org", [], "", "Protect the confidentiality of backups with CUI where they are stored."),
    # -------------------------------------------------------------------------------------- 3.9 Personnel Security
    "3.9.1": _a("org", [], "", "Screen people before they get access to systems with CUI."),
    "3.9.2": _a("org", [], "Accounts can be disabled at once in People.",
                "Protect systems when people leave or change jobs (disable access, collect cards and keys)."),
    # ------------------------------------------------------------------------------------- 3.10 Physical Protection
    "3.10.1": _a("org", [], "", "Limit physical access to systems and their rooms to authorized people."),
    "3.10.2": _a("org", [], "", "Protect and monitor the facility and its support infrastructure."),
    "3.10.3": _a("org", [], "", "Escort visitors and monitor their activity."),
    "3.10.4": _a("org", [], "", "Keep audit logs of physical access."),
    "3.10.5": _a("org", [], "", "Control and manage physical access devices (keys, locks, cards)."),
    "3.10.6": _a("org", [], "", "Enforce safeguards for CUI at alternate work sites."),
    # ----------------------------------------------------------------------------------------- 3.11 Risk Assessment
    "3.11.1": _a("org", [], "", "Assess the risk to operations, assets and individuals periodically."),
    "3.11.2": _a("shared", ["scap", "updates"],
                 "Scheduled OpenSCAP scans check the configuration; the security advisories that apply to installed "
                 "packages are listed every day.",
                 "Scan for vulnerabilities in all systems and applications (including app images) periodically."),
    "3.11.3": _a("shared", ["updates"], "Security updates install on a schedule (Updates).",
                 "Remediate vulnerabilities according to your risk assessments."),
    # ------------------------------------------------------------------------------------- 3.12 Security Assessment
    "3.12.1": _a("shared", ["scap"],
                 "Scheduled scans and this control matrix assess the system's controls.",
                 "Assess all security controls periodically, including the organisation's."),
    "3.12.2": _a("shared", ["builtin_report"],
                 "The exported report lists every requirement not met, ready for your POA&M.",
                 "Write and carry out plans of action for each deficiency."),
    "3.12.3": _a("shared", ["scap", "aide"],
                 "Scans, AIDE checks and Quorate Heal run on schedules and show their results here.",
                 "Monitor the controls on an ongoing basis."),
    "3.12.4": _a("org", ["builtin_report"],
                 "The exported CSV and report are a starting point for the SSP (each requirement, its state and "
                 "evidence).", "Write, keep and update the system security plan."),
    # ------------------------------------------------------------------- 3.13 System and Communications Protection
    "3.13.1": _a("shared", ["firewall", "tls_gateway"],
                 "This machine's firewall and its single TLS gateway protect its own boundary.",
                 "Monitor and protect your network's external boundary and key internal boundaries."),
    "3.13.2": _a("shared", ["selinux"],
                 "Services are confined (SELinux, containers on loopback behind one gateway, least privilege).",
                 "Document the architecture and engineering principles of your whole system."),
    "3.13.3": _a("system", ["builtin_admin_split"],
                 "System management is separate from user functions: the Control Center (port 9090) needs an "
                 "administrator; apps are reached through the gateway.", SSP, "not_met"),
    "3.13.4": _a("system", ["selinux"],
                 "The kernel clears memory before reuse; SELinux and file permissions keep users' data apart.",
                 SSP, "not_met"),
    "3.13.5": _a("shared", ["firewall"],
                 "Quorate offers no public-facing service by default.",
                 "Put any publicly accessible component in a separate subnetwork (DMZ)."),
    "3.13.6": _a("system", ["firewall"],
                 "firewalld denies incoming traffic by default and allows only the services you turn on.",
                 SSP, "not_met"),
    "3.13.7": _a("shared", [],
                 "Quorate's VPN set-up (Network) sends all traffic through the tunnel for CUI.",
                 "Prevent split tunneling on remote devices."),
    "3.13.8": _a("system", ["tls_gateway", "crypto_policy", "ssh"],
                 "CUI on the network travels only over TLS 1.2/1.3, SSH or SMB 3 encryption with FIPS-approved "
                 "algorithms.", SSP, "not_met"),
    "3.13.9": _a("system", ["session_timeout"],
                 "Idle SSH, console and Control Center sessions end after the time you set.", SSP, "not_met"),
    "3.13.10": _a("shared", ["builtin_keys"],
                  "Keys are made on this machine (internal CA ECDSA P-384, secrets in a root-only store); none are "
                  "preset.", "Write and follow key management procedures (who holds keys, renewal, revocation)."),
    "3.13.11": _a("system", ["fips_mode", "crypto_policy", "fips_validated"],
                  "FIPS mode from the install and the FIPS crypto policy: only FIPS-approved algorithms are used.",
                  "Track the module certificates; keep 3.13.11 on your POA&M until the modules are validated.",
                  "not_met"),
    "3.13.12": _a("org", [],
                  "CIPHER shows when its capture devices are recording.",
                  "Prohibit remote activation of cameras and microphones and show users when they are in use."),
    "3.13.13": _a("org", [], "Firefox on DOD Desktop blocks add-ons; no Java or Flash is installed.",
                  "Control and monitor the use of mobile code."),
    "3.13.14": _a("org", [], "", "Control and monitor the use of VoIP."),
    "3.13.15": _a("system", ["tls_gateway", "ssh"],
                  "Sessions are authenticated: TLS with certificates from this machine's CA, SSH host keys.",
                  SSP, "not_met"),
    "3.13.16": _a("system", ["disk_encryption"],
                  "CUI at rest is protected when the disks are encrypted (LUKS, chosen in the installer).",
                  "Choose 'Encrypt my data' when installing, or keep CUI only on encrypted drives.", "not_met"),
    # --------------------------------------------------------------------- 3.14 System and Information Integrity
    "3.14.1": _a("system", ["updates"],
                 "Security updates are found and installed on a schedule (Updates).", SSP, "not_met"),
    "3.14.2": _a("org", [],
                 "Quorate does not include anti-malware scanning. AIDE (file integrity) and fapolicyd (allow-list) "
                 "help but are not malware protection.",
                 "Provide malicious code protection (your endpoint protection product)."),
    "3.14.3": _a("shared", ["updates"],
                 "The security advisories for installed packages are checked every day and shown in Updates.",
                 "Monitor security alerts and advisories (CISA, vendors) and act on them."),
    "3.14.4": _a("org", [], "", "Update malicious code protection when new releases are available."),
    "3.14.5": _a("org", ["aide"], "AIDE checks the system files on a schedule.",
                 "Scan systems periodically and files from external sources in real time (anti-malware)."),
    "3.14.6": _a("shared", ["auditd", "firewall"],
                 "auditd, the system log and the firewall log record activity on this machine.",
                 "Monitor systems and traffic to detect attacks (e.g. IDS, SIEM)."),
    "3.14.7": _a("shared", ["auditd", "aide"],
                 "Audit records and AIDE reports show unusual use and changes.",
                 "Identify unauthorized use of your systems (review the records)."),
}


def requirements() -> list:
    """Every requirement, in order: {id, cmmc, family, family_id, kind, text, points, owner, checks, quorate, org}."""
    out = []
    for req_id, kind, text in TEXT:
        fam_id, fam = family(req_id)
        a = ASSESS[req_id]
        out.append({"id": req_id, "cmmc": cmmc_id(req_id), "family": fam, "family_id": fam_id,
                    "kind": "basic" if kind == "B" else "derived", "text": text, "points": points(req_id),
                    **a})
    return out

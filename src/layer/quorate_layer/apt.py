"""Ubuntu packages, safely: the layer installs only what it names, never upgrades the system, never removes
anything, and never touches DGX OS's kernel, NVIDIA driver, CUDA, Docker or network-card packages.

Every install is simulated first (`apt-get -s`); if apt would remove a package, or install/upgrade a protected one
(even as a dependency), the layer stops and says which. Services of new packages do not start while they are
installed (a temporary /usr/sbin/policy-rc.d): Ubuntu's nginx would otherwise try port 80 at once, which an
existing CIPHER holds, and fail the whole install.
"""

from __future__ import annotations

import re

from quorate_layer.host import Host, LayerError

# Packages the layer must never install, upgrade or remove, not even as a dependency (DGX OS's own stack).
PROTECTED = re.compile(
    r"^(linux-(image|headers|modules|nvidia|firmware|generic|signed|objects|restricted|tools|hwe|meta|oem)"
    r"|nvidia|libnvidia|cuda|libcuda|libcudnn|libnccl|tensorrt|dgx|nv-|docker-ce|docker\.io|docker-buildx"
    r"|containerd|runc|grub|shim|mokutil|mlnx|ofed|doca|rdma-core|ibverbs|libibverbs|librdmacm|fwupd|firmware-)")
POLICY_RC = "/usr/sbin/policy-rc.d"
POLICY_TEXT = ("#!/bin/sh\n# Quorate layer: no service starts while its packages are being installed (removed right "
               "after).\nexit 101\n")
APT_ENV = {"DEBIAN_FRONTEND": "noninteractive", "NEEDRESTART_MODE": "l", "NEEDRESTART_SUSPEND": "1"}
INSTALL_OPTS = ["-y", "--no-install-recommends", "--no-remove", "-o", "Dpkg::Options::=--force-confold",
                "-o", "Dpkg::Options::=--force-confdef"]
SIM = re.compile(r"^(Inst|Remv|Purg)\s+(\S+)(?:\s+\[([^\]]+)\])?(?:\s+\(([^)]*)\))?")


def installed(host: Host, package: str) -> bool:
    out = host.run(["dpkg-query", "-W", "-f=${Status}", package], timeout=30).stdout or ""
    return "install ok installed" in out


def installed_version(host: Host, package: str) -> str | None:
    proc = host.run(["dpkg-query", "-W", "-f=${Status}\t${Version}", package], timeout=30)
    status, _, version = (proc.stdout or "").partition("\t")
    return version.strip() or None if "install ok installed" in status else None


def parse_simulation(text: str) -> dict[str, list[dict]]:
    """apt-get -s output -> {"install": [...], "upgrade": [...], "remove": [...]} of {name, old, new}."""
    out: dict[str, list[dict]] = {"install": [], "upgrade": [], "remove": []}
    for line in (text or "").splitlines():
        m = SIM.match(line.strip())
        if not m:
            continue
        verb, name, old, new = m.groups()
        name = name.split(":")[0]
        entry = {"name": name, "old": old, "new": (new or "").split()[0] if new else None}
        if verb in ("Remv", "Purg"):
            out["remove"].append(entry)
        elif old:
            out["upgrade"].append(entry)
        else:
            out["install"].append(entry)
    return out


def check_simulation(sim: dict[str, list[dict]], *, removing: bool = False) -> list[str]:
    """The problems with a simulated transaction (empty: safe)."""
    problems = []
    removed = [e["name"] for e in sim["remove"]]
    if removed and not removing:
        problems.append(f"apt would remove packages: {', '.join(removed)}")
    touched = [e["name"] for key in ("install", "upgrade", "remove") for e in sim[key] if PROTECTED.match(e["name"])]
    if touched:
        problems.append("apt would change DGX OS's own packages (kernel, NVIDIA driver, CUDA, Docker or network "
                        f"drivers), which the layer never does: {', '.join(sorted(set(touched)))}")
    return problems


def simulate(host: Host, packages: list[str], *, remove: bool = False) -> dict[str, list[dict]]:
    verb = "remove" if remove else "install"
    cmd = ["apt-get", "-s", "-o", "Debug::NoLocking=1", verb] + ([] if remove else ["--no-install-recommends",
                                                                             "--no-remove"]) + packages
    proc = host.run(cmd, env=APT_ENV, timeout=300)
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-3:]
        raise LayerError(f"apt cannot {verb} {', '.join(packages)}: {' / '.join(tail) or proc.returncode} "
                         "(run 'sudo apt-get update' and check the software sources)")
    return parse_simulation(proc.stdout or "")


def update(host: Host) -> None:
    """The package lists (changes no installed package)."""
    host.say("Reading the package lists (apt-get update)")
    proc = host.run(["apt-get", "update"], change=True, env=APT_ENV, timeout=900)
    if proc.returncode != 0:
        host.warn("apt-get update had problems (no internet, or a software source is down); going on with the "
                  "lists this machine has")


def install(host: Host, packages: list[str]) -> dict[str, list[dict]]:
    """Install exactly these (with what they need), after a safe simulation. Returns the simulation."""
    if not packages:
        return {"install": [], "upgrade": [], "remove": []}
    sim = simulate(host, packages)
    problems = check_simulation(sim)
    if problems:
        raise LayerError("; ".join(problems) + ". Nothing was installed.")
    if sim["upgrade"]:
        host.detail("Already installed, updated because the new packages need it: "
                    + ", ".join(f"{e['name']} {e['old']} -> {e['new']}" for e in sim["upgrade"]))
    guard = not host.exists(POLICY_RC)
    if guard:
        host.write_file(POLICY_RC, POLICY_TEXT, 0o755, backup=False, what="services wait while packages install")
    try:
        host.say(f"Installing {', '.join(packages)}")
        rc = host.stream(["apt-get", "install", *INSTALL_OPTS, *packages], env=APT_ENV)
    finally:
        if guard:
            host.remove(POLICY_RC)
    if rc != 0:
        raise LayerError(f"apt-get install {' '.join(packages)} failed (exit {rc}); see the lines above")
    return sim


def remove(host: Host, packages: list[str]) -> None:
    """Remove packages the layer installed itself (never autoremove, never a protected package)."""
    present = [p for p in packages if installed(host, p) and not PROTECTED.match(p)]
    if not present:
        return
    sim = simulate(host, present, remove=True)
    problems = check_simulation(sim, removing=True)
    extra = [e["name"] for e in sim["remove"] if e["name"] not in present]
    if extra:
        problems.append(f"removing them would also remove {', '.join(extra)}")
    if problems:
        host.warn("; ".join(problems) + ". Packages kept.")
        return
    host.say(f"Removing the packages the layer installed: {', '.join(present)}")
    host.stream(["apt-get", "remove", "-y", *present], env=APT_ENV)

#!/usr/bin/python3
"""Quorate 2.0 - the editions: merge editions/<edition>.yaml and its fragments into one build plan, and render the
installer kickstart from kickstart/quorate.ks.in. Build-time tool (PyYAML is fine here; nothing of it runs on the
installed system).

  editions.py list                                   the editions, their base and architectures
  editions.py show EDITION [--arch A] [--offline]    the merged plan, for people
  editions.py kickstart EDITION [--arch A] [--offline]   the kickstart, on stdout
  editions.py plan EDITION --arch A [--offline] --out DIR
        everything the build needs: env.sh, plan.json, quorate.ks, repos/*.repo, lorax-repos/*.repo,
        packages.txt, excludes.txt, installer-adds.txt, stacks.txt, images.tsv
  editions.py repo-select EDITION --arch A --rpms DIR [--plan plan.json] [--with-cipher]
        the built packages (files in DIR) that go into the image's Quorate repository (R1-012)
  editions.py repo-list EDITION --arch A [--with-cipher]   the same, from rpms/*.spec (rpmspec; no build)
  editions.py spec-sources SPEC                      the paths a spec's "# quorate-source:" line names
  editions.py spec-tar SPEC SOURCES_DIR              tar them into SOURCES_DIR/<spec name>-src.tar
  editions.py merge-comps OUT.xml IN.xml...          one comps file (package groups) from several repositories

A fragment that an edition names but that does not exist yet is an error, unless QUORATE_ALLOW_MISSING_FRAGMENTS=1
(or --allow-missing): then it is left out and named on stderr. The fragment schema is FRAGMENT_KEYS below; see
docs/decisions/build.md for what each key does.
"""
from __future__ import annotations

import argparse
import fnmatch
import importlib.machinery
import importlib.util
import json
import os
import re
import shlex
import sys
import tarfile
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ARCHES = ("x86_64", "aarch64")
BASES = ("fedora", "el")
FAMILIES = ("consumer", "dod")

# ---------------------------------------------------------------------------------------------- the schemas
# Fragment keys. List keys take a list, or a mapping of selectors to lists; text keys take text or a mapping of
# selectors to text. Selectors: common, fedora, el, consumer, dod, server (no desktop), desktop, x86_64, aarch64,
# online, offline, or an edition id; "a+b" needs both (e.g. el+aarch64).
FRAGMENT_LIST_KEYS = (
    "packages",            # %packages lines (groups as "@core"); also checked by the build's dependency resolution
    "exclude",             # "-name" lines; also removes those names (globs allowed) from every fragment's packages
    "services_enable",     # services --enabled=
    "services_disable",    # services --disabled=
    "firewall_services",   # firewall --service=
    "stacks",              # stacks (src/stacks/<id>) whose images go on the offline image
    "boot_args",           # kernel arguments: the installed system (bootloader --append) and the installer
    "installer_packages",  # extra packages for the installer image itself (lorax --installpkgs), e.g. its theme
    "repos",               # extra package repositories: {name, baseurl | metalink, gpgkey?, excludepkgs?}
)
FRAGMENT_TEXT_KEYS = (
    "kickstart_commands",       # extra kickstart commands (top section); must not repeat the template's commands
    "kickstart_addons",         # whole %addon ... %end blocks (e.g. com_redhat_oscap), after %packages
    "kickstart_post",           # shell, in its own %post (chroot) with QUORATE_* variables set
    "kickstart_post_nochroot",  # shell, in its own %post --nochroot (installer side; ANA_INSTALL_PATH is the system)
)
FRAGMENT_META_KEYS = ("area", "editions", "description", "owner", "notes")
FRAGMENT_KEYS = FRAGMENT_META_KEYS + FRAGMENT_LIST_KEYS + FRAGMENT_TEXT_KEYS
EDITION_KEYS = ("id", "name", "variant", "family", "base", "desktop", "arches", "volid", "fragments", "defaults",
                "security", "description")
TEMPLATE_COMMANDS = ("graphical", "text", "lang", "keyboard", "network", "selinux", "firewall", "firstboot",
                     "bootloader", "services", "url", "rootpw", "user", "timezone")

# What Anaconda adds to the kickstart's packages by itself (kernel, firmware, boot loader, language packs): the
# offline repository must hold these too.
INSTALLER_ADDS = {
    ("fedora", "x86_64"): ["kernel", "kernel-core", "kernel-modules", "kernel-modules-core", "kernel-modules-extra",
                           "linux-firmware", "grub2-efi-x64", "grub2-efi-x64-modules", "grub2-pc", "grub2-pc-modules",
                           "grub2-tools", "grub2-tools-extra", "shim-x64", "efibootmgr", "langpacks-en",
                           "glibc-langpack-en", "NetworkManager-wifi", "kexec-tools"],
    ("fedora", "aarch64"): ["kernel", "kernel-core", "kernel-modules", "kernel-modules-core", "kernel-modules-extra",
                            "linux-firmware", "grub2-efi-aa64", "grub2-efi-aa64-modules", "grub2-tools",
                            "grub2-tools-extra", "shim-aa64", "efibootmgr", "langpacks-en", "glibc-langpack-en",
                            "NetworkManager-wifi", "kexec-tools"],
    ("el", "x86_64"): ["kernel", "kernel-core", "kernel-modules", "kernel-modules-core", "linux-firmware",
                       "grub2-efi-x64", "grub2-pc", "grub2-pc-modules", "grub2-tools", "grub2-tools-extra", "shim-x64",
                       "efibootmgr", "langpacks-en", "glibc-langpack-en", "NetworkManager-wifi", "kexec-tools"],
    ("el", "aarch64"): ["kernel", "kernel-core", "kernel-modules", "kernel-modules-core", "linux-firmware",
                        "grub2-efi-aa64", "grub2-tools", "grub2-tools-extra", "shim-aa64", "efibootmgr",
                        "langpacks-en", "glibc-langpack-en", "NetworkManager-wifi", "kexec-tools"],
}


class EditionError(Exception):
    """A problem in an edition, a fragment or bases.yaml, in plain words."""


def _yaml():
    try:
        import yaml  # noqa: PLC0415  (build-time only)
    except ImportError as exc:  # pragma: no cover
        raise EditionError("PyYAML is needed to read the editions (python3-pyyaml)") from exc
    return yaml


def read_yaml(path: Path) -> dict:
    try:
        doc = _yaml().safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise
    except Exception as exc:  # yaml.YAMLError and friends
        raise EditionError(f"{path.relative_to(ROOT) if path.is_relative_to(ROOT) else path}: {exc}") from exc
    if not isinstance(doc, dict):
        raise EditionError(f"{path}: expected a mapping at the top")
    return doc


def version(root: Path = ROOT) -> str:
    return (root / "VERSION").read_text().strip()


def short_version(root: Path = ROOT) -> str:
    return ".".join(version(root).split(".")[:2])


def editions(root: Path = ROOT) -> list[str]:
    return sorted(p.stem for p in (root / "editions").glob("*.yaml") if p.stem != "bases")


def load_edition(edition: str, root: Path = ROOT) -> dict:
    path = root / "editions" / f"{edition}.yaml"
    if not re.fullmatch(r"[a-z0-9-]+", edition) or not path.is_file():
        raise EditionError(f"No edition {edition!r} (editions: {', '.join(editions(root))})")
    doc = read_yaml(path)
    unknown = set(doc) - set(EDITION_KEYS)
    if unknown:
        raise EditionError(f"editions/{edition}.yaml: unknown keys {sorted(unknown)}")
    if doc.get("id") != edition:
        raise EditionError(f"editions/{edition}.yaml: id must be {edition!r}")
    if doc.get("base") not in BASES:
        raise EditionError(f"editions/{edition}.yaml: base must be one of {BASES}")
    if doc.get("family") not in FAMILIES:
        raise EditionError(f"editions/{edition}.yaml: family must be one of {FAMILIES}")
    if doc.get("desktop", "none") not in ("none", "plasma"):
        raise EditionError(f"editions/{edition}.yaml: desktop must be none or plasma")
    return doc


# ---------------------------------------------------------------------------------------------- the bases
def base_info(base: str, arch: str, root: Path = ROOT, fips_modules: str | None = None) -> dict:
    """Everything about one base for one architecture: release, vendor, container, repositories (URLs with the
    architecture filled in; `ks_arch` gives the kickstart's form with $basearch)."""
    if arch not in ARCHES:
        raise EditionError(f"Unknown architecture {arch!r} (one of {', '.join(ARCHES)})")
    bases = read_yaml(root / "editions" / "bases.yaml")
    fedora = bases["fedora"]
    if base == "fedora":
        release = str(fedora["release"])
        info = {
            "base": "fedora", "release": release, "major": release, "vendor": "fedora", "vendor_name": "Fedora",
            "tag": f"fedora{release}", "container": fedora["container"], "arches": fedora["arches"],
            "platform_id": fedora["platform_id"].format(release=release), "id_like": fedora["id_like"],
            "docker_gpg": fedora["docker_gpg"], "release_base_packages": list(fedora["release_base_packages"]),
            "release_package": "fedora-release", "replaced_packages": [],
            "branding_exclude": list(fedora["branding_exclude"]), "fips_modules": "n/a", "validated": None,
            "generic_logos_from_fedora": False, "fedora_release": release,
            "anaconda_product": "Fedora", "efi_dir": "fedora",
        }
        raw_repos = fedora["repos"]
        fmt = {"release": release, "major": release}
    elif base == "el":
        el = bases["el"]
        vendor = el["vendor"]
        if vendor not in bases.get("vendors", {}):
            raise EditionError(f"editions/bases.yaml: el.vendor {vendor!r} has no entry under vendors:")
        vd = bases["vendors"][vendor]
        major = str(el["major"])
        mode = fips_modules or os.environ.get("QUORATE_EL_FIPS_MODULES") or el.get("fips_modules", "current")
        if mode not in ("current", "validated"):
            raise EditionError("fips_modules must be current or validated")
        validated = vd.get("validated") if mode == "validated" else None
        if mode == "validated" and not validated:
            raise EditionError(f"{vendor} has no validated FIPS module set in editions/bases.yaml")
        release = str(validated["release"]) if validated else major
        mirror = (validated["mirror"] if validated else vd["mirror"]).format(release=release, major=major)
        info = {
            "base": "el", "release": release, "major": major, "vendor": vendor, "vendor_name": vd["name"],
            "tag": f"{vendor}{release}", "container": vd["container"].format(major=major), "arches": el["arches"],
            "platform_id": el["platform_id"].format(major=major), "id_like": el["id_like"],
            "docker_gpg": el["docker_gpg"], "release_base_packages": list(vd["replaced_packages"]),
            "release_package": vd["release_package"], "replaced_packages": list(vd["replaced_packages"]),
            "branding_exclude": list(vd["replaced_packages"]) + list(vd["branding_exclude"]), "fips_modules": mode, "validated": validated,
            "generic_logos_from_fedora": bool(el.get("generic_logos_from_fedora")),
            "fedora_release": str(fedora["release"]),
            "anaconda_product": vd["anaconda_product"], "efi_dir": vd["efi_dir"],
        }
        raw_repos = []
        for r in vd["repos"]:
            entry = {"name": r["name"], "baseurl": vd["repo_path"].replace("{mirror}", mirror).replace(
                "{path}", r["path"]), "gpgkey": vd["gpgkey"]}
            if r.get("base"):
                entry["base"] = True
            if validated:
                entry["excludepkgs"] = list(validated["exclude_from_base"])
            raw_repos.append(entry)
        raw_repos += el["repos"]
        if validated:
            raw_repos.insert(0, dict(validated["repo"]))
            for r in raw_repos:   # the certified repository is the installer's base source; BaseOS a repo
                r.pop("base", None)
            raw_repos[0]["base"] = True
        fmt = {"release": release, "major": major}
    else:
        raise EditionError(f"Unknown base {base!r}")
    if arch not in info["arches"]:
        raise EditionError(f"{base} is not built for {arch} (editions/bases.yaml)")
    info["arch"] = arch
    info["repos"] = [fill_repo(r, dict(fmt, arch=arch)) for r in raw_repos]
    info["ks_repos"] = [fill_repo(r, dict(fmt, arch="$basearch")) for r in raw_repos]
    return info


def fill_repo(repo: dict, fmt: dict) -> dict:
    out = {}
    for key, value in repo.items():
        out[key] = value.format(**fmt) if isinstance(value, str) else value
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", out.get("name", "")):
        raise EditionError(f"repository without a usable name: {repo}")
    if not (out.get("baseurl") or out.get("metalink") or out.get("mirrorlist")):
        raise EditionError(f"repository {out['name']}: needs baseurl, metalink or mirrorlist")
    return out


# ---------------------------------------------------------------------------------------------- selectors
def tags_for(edition: dict, arch: str, offline: bool) -> set[str]:
    return {"common", edition["base"], edition["family"], "desktop" if edition.get("desktop", "none") != "none"
            else "server", arch, "offline" if offline else "online", edition["id"]}


def known_tags(root: Path = ROOT) -> set[str]:
    return {"common", "server", "desktop", "online", "offline", *BASES, *FAMILIES, *ARCHES, *editions(root)}


def selected(value, tags: set[str], where: str, known: set[str], text: bool = False):
    """A list (or text) key's value for these tags: a plain value, or {selector: value} for matching selectors."""
    if value is None:
        return "" if text else []
    if isinstance(value, dict):
        parts = []
        for selector, item in value.items():
            words = str(selector).split("+")
            bad = [w for w in words if w not in known]
            if bad:
                raise EditionError(f"{where}: unknown selector {selector!r} (use {', '.join(sorted(known))})")
            if all(w in tags for w in words):
                parts.append(item)
        if text:
            return "\n".join(str(p).rstrip("\n") for p in parts if p)
        out = []
        for p in parts:
            out += selected(p, tags, where, known)
        return out
    if text:
        if not isinstance(value, str):
            raise EditionError(f"{where}: expected text")
        return value
    if isinstance(value, str):
        return [value]
    if not isinstance(value, list):
        raise EditionError(f"{where}: expected a list")
    return list(value)


def unique(items):
    out, seen = [], set()
    for item in items:
        key = json.dumps(item, sort_keys=True) if isinstance(item, dict) else item
        if key not in seen:
            seen.add(key)
            out.append(item)
    return out


# ---------------------------------------------------------------------------------------------- merging
def allow_missing_default() -> bool:
    return os.environ.get("QUORATE_ALLOW_MISSING_FRAGMENTS", "") not in ("", "0", "no", "false")


def fragment_refs(edition: dict, arch: str) -> list[str]:
    names = []
    for entry in edition.get("fragments") or []:
        if isinstance(entry, str):
            names.append(entry)
            continue
        if not isinstance(entry, dict) or "name" not in entry:
            raise EditionError(f"editions/{edition['id']}.yaml: fragment entries are names or {{name, arch}}")
        if arch in (entry.get("arch") or ARCHES):
            names.append(entry["name"])
    return unique(names)


def load_fragment(name: str, root: Path = ROOT) -> dict | None:
    path = root / "editions" / "fragments" / f"{name}.yaml"
    if not path.is_file():
        return None
    doc = read_yaml(path)
    if doc.get("area") != name:
        raise EditionError(f"editions/fragments/{name}.yaml: area must be {name!r}")
    unknown = [k for k in doc if k not in FRAGMENT_KEYS and not str(k).startswith("x-")]
    if unknown:
        raise EditionError(f"editions/fragments/{name}.yaml: unknown keys {unknown} "
                           f"(keys: {', '.join(FRAGMENT_KEYS)}; own extensions start with x-)")
    return doc


def merge(edition_id: str, arch: str, offline: bool = False, allow_missing: bool | None = None,
          root: Path = ROOT, fips_modules: str | None = None) -> dict:
    """The build plan of one edition for one architecture."""
    if allow_missing is None:
        allow_missing = allow_missing_default()
    ed = load_edition(edition_id, root)
    if arch not in ed.get("arches", ARCHES):
        raise EditionError(f"{edition_id} is not built for {arch}")
    base = base_info(ed["base"], arch, root, fips_modules)
    tags = tags_for(ed, arch, offline)
    known = known_tags(root)
    plan = {key: [] for key in FRAGMENT_LIST_KEYS}
    plan.update({"posts": [], "posts_nochroot": [], "addons": [], "commands": [], "fragments": [], "missing": [],
                 "skipped": [], "notes": []})
    driver_pack = None      # x-driver-pack (S7's fragment): what the offline image's AI driver pack holds
    for name in fragment_refs(ed, arch):
        frag = load_fragment(name, root)
        if frag is None:
            plan["missing"].append(name)
            continue
        if frag.get("editions") and edition_id not in frag["editions"]:
            plan["skipped"].append(name)
            continue
        plan["fragments"].append(name)
        where = f"editions/fragments/{name}.yaml"
        driver_pack = _driver_pack(frag.get("x-driver-pack"), tags, known, where) or driver_pack
        for key in FRAGMENT_LIST_KEYS:
            plan[key] += selected(frag.get(key), tags, f"{where} {key}", known)
        for key, target in (("kickstart_post", "posts"), ("kickstart_post_nochroot", "posts_nochroot"),
                            ("kickstart_addons", "addons"), ("kickstart_commands", "commands")):
            text = selected(frag.get(key), tags, f"{where} {key}", known, text=True).strip("\n")
            if text.strip():
                plan[target].append((name, text))
    if plan["missing"] and not allow_missing:
        raise EditionError(f"{edition_id}: missing fragments: {', '.join(plan['missing'])} (editions/fragments/"
                           f"<name>.yaml; QUORATE_ALLOW_MISSING_FRAGMENTS=1 builds without them)")

    # What the edition itself adds: its release identity, the base's branding swap, FIPS.
    packages = plan["packages"] + [f"quorate-release-{edition_id}"]
    excludes = plan["exclude"] + base["branding_exclude"]
    security = ed.get("security") or {}
    boot_args = list(plan["boot_args"])
    if security.get("fips"):
        if ed["base"] != "el":
            raise EditionError(f"{edition_id}: FIPS mode is only built on the EL base")
        boot_args.insert(0, "fips=1")
        if base["validated"]:
            packages += base["validated"]["pin"]
    repos = base["repos"] + [fill_repo(r, {"arch": arch, "release": base["release"], "major": base["major"]})
                             for r in plan["repos"]]
    ks_repos = base["ks_repos"] + [fill_repo(r, {"arch": "$basearch", "release": base["release"],
                                                 "major": base["major"]}) for r in plan["repos"]]
    names = [r["name"] for r in repos]
    if len(set(names)) != len(names) or "quorate" in names:
        raise EditionError(f"{edition_id}: repository names must be unique and not 'quorate': {names}")

    excludes = unique(excludes)
    dropped = [p for p in packages if not p.startswith("@") and any(fnmatch.fnmatchcase(p, e) for e in excludes)]
    if dropped:
        plan["notes"].append(f"excluded by a fragment: {', '.join(unique(dropped))}")
    packages = unique(p for p in packages if p not in dropped)
    groups = [p for p in packages if p.startswith("@")]
    packages = groups + [p for p in packages if not p.startswith("@")]
    for name, text in plan["commands"]:
        for line in text.splitlines():
            word = line.split()[0] if line.split() else ""
            if word in TEMPLATE_COMMANDS:
                raise EditionError(f"editions/fragments/{name}.yaml kickstart_commands: {word!r} is set by the "
                                   f"template (use firewall_services, services_enable, boot_args, ...)")
    defaults = ed.get("defaults") or {}
    volid = f"{ed['volid']}-{arch}"
    if len(volid) > 32 or not re.fullmatch(r"[A-Za-z0-9_-]+", volid):
        raise EditionError(f"{edition_id}: volume id {volid!r} must be at most 32 letters, digits, - or _")
    stacks = unique(plan["stacks"])
    return {
        "edition": edition_id, "name": ed["name"], "variant": ed.get("variant", ed["name"]),
        "family": ed["family"], "desktop": ed.get("desktop", "none"), "arch": arch, "offline": offline,
        "version": version(root), "short_version": short_version(root),
        "base": base, "fragments": plan["fragments"], "missing": plan["missing"], "skipped": plan["skipped"],
        "notes": plan["notes"],
        "packages": packages, "exclude": excludes,
        "services_enable": unique(plan["services_enable"]),
        "services_disable": unique(s for s in plan["services_disable"] if s not in plan["services_enable"]),
        "firewall_services": unique(plan["firewall_services"]),
        "stacks": stacks, "boot_args": unique(boot_args),
        "installer_packages": unique([f"quorate-release-{edition_id}"] + [p for p in ("generic-logos",)
                                                                           if p in packages]
                                     + plan["installer_packages"]),
        "installer_adds": INSTALLER_ADDS[(ed["base"], arch)],
        "repos": repos, "ks_repos": ks_repos,
        "posts": plan["posts"], "posts_nochroot": plan["posts_nochroot"], "addons": plan["addons"],
        "commands": plan["commands"],
        "hostname": defaults.get("hostname", "quorate"), "domain": defaults.get("domain", ""),
        "selinux": security.get("selinux", "enforcing"), "fips": bool(security.get("fips")),
        "crypto_policy": security.get("crypto_policy", "FIPS" if security.get("fips") else ""),
        "volid": volid, "product": "Quorate OS", "driver_pack": driver_pack if offline else None,
        "iso": f"Quorate-{short_version(root)}-{edition_id}-{arch}{'-offline' if offline else ''}.iso",
    }


def _driver_pack(value, tags: set[str], known: set[str], where: str) -> dict | None:
    """x-driver-pack: {selector: {profiles: [...], include_nvidia: bool}}; the matching selectors, later ones win."""
    if not value:
        return None
    if not isinstance(value, dict):
        raise EditionError(f"{where} x-driver-pack: expected a mapping of selectors")
    out = None
    for selector, item in value.items():
        if not isinstance(item, dict):
            continue                    # notes beside the selectors (licence_files: what the pack must carry)
        words = str(selector).split("+")
        bad = [w for w in words if w not in known]
        if bad:
            raise EditionError(f"{where} x-driver-pack: unknown selector {selector!r}")
        if all(w in tags for w in words):
            if not item.get("profiles"):
                raise EditionError(f"{where} x-driver-pack {selector}: needs profiles")
            out = {"profiles": [str(x) for x in item["profiles"]], "include_nvidia": bool(item.get("include_nvidia"))}
    return out


# ---------------------------------------------------------------------------------------------- kickstart
def ks_repo_line(repo: dict, base_source: bool) -> str:
    if base_source:
        if repo.get("metalink"):
            return f"url --metalink={repo['metalink']}"
        if repo.get("mirrorlist"):
            return f"url --mirrorlist={repo['mirrorlist']}"
        return f"url --url={repo['baseurl']}"
    line = f"repo --name={repo['name']}"
    if repo.get("metalink"):
        line += f" --metalink={repo['metalink']}"
    elif repo.get("mirrorlist"):
        line += f" --mirrorlist={repo['mirrorlist']}"
    else:
        line += f" --baseurl={repo['baseurl']}"
    if repo.get("excludepkgs"):
        line += " --excludepkgs=" + ",".join(repo["excludepkgs"])
    return line


def sources_block(plan: dict) -> str:
    lines, base_done = [], False
    for repo in plan["ks_repos"]:
        is_base = bool(repo.get("base")) and not base_done
        base_done = base_done or is_base
        lines.append(ks_repo_line(repo, is_base))
    if not base_done:
        raise EditionError("no base package source (a repository with base: true)")
    lines.append("repo --name=quorate --baseurl=file:///run/install/repo/quorate-repo")
    return "\n".join(lines)


def env_lines(plan: dict) -> str:
    values = {"QUORATE_EDITION": plan["edition"], "QUORATE_FAMILY": plan["family"], "QUORATE_BASE": plan["base"]["base"],
              "QUORATE_BASE_RELEASE": plan["base"]["release"], "QUORATE_ARCH": plan["arch"],
              "QUORATE_OFFLINE": "1" if plan["offline"] else "0", "QUORATE_VERSION": plan["version"],
              "QUORATE_DOMAIN": plan["domain"]}
    return "export " + " ".join(f"{k}={shlex.quote(v)}" for k, v in values.items())


def fips_post(plan: dict) -> str:
    if not plan["fips"]:
        return ""
    return f"""# FIPS mode from the install: the installer ran with fips=1 (so Anaconda made the system's keys and set the
# FIPS crypto policy); check it, and say so in the install log if anything is off.
if [ "$(cat /proc/sys/crypto/fips_enabled 2>/dev/null)" != 1 ]; then
  echo "! The installer was not in FIPS mode (fips=1 missing from its boot line): the system's keys were not made in FIPS mode"
fi
if [ "$(update-crypto-policies --show 2>/dev/null)" != {shlex.quote(plan['crypto_policy'])} ]; then
  update-crypto-policies --no-reload --set {shlex.quote(plan['crypto_policy'])} || echo "! could not set the {plan['crypto_policy']} crypto policy"
fi
grep -qw fips=1 /proc/cmdline /etc/kernel/cmdline 2>/dev/null || grubby --update-kernel=ALL --args=fips=1 || :
update-crypto-policies --show"""


def render_kickstart(plan: dict, template: str | None = None, root: Path = ROOT) -> str:
    template = template if template is not None else (root / "kickstart" / "quorate.ks.in").read_text()
    base = plan["base"]
    about = {
        "fedora": f"Fedora {base['release']} and its updates from the Fedora mirrors, Docker CE from Docker's "
                  f"repository",
        "el": f"{base['vendor_name']} {base['release']} (BaseOS, AppStream, CRB, extras) and EPEL from their "
              f"mirrors, Docker CE from Docker's repository for RHEL",
    }[base["base"]]
    if base.get("validated"):
        about += ", the FIPS-certified kernel and OpenSSL from TuxCare's repository"
    posts = []
    for name, text in plan["posts"]:
        posts.append(f"%post --log=/root/quorate-ks-post-{name}.log\n# from editions/fragments/{name}.yaml\n"
                     f"{env_lines(plan)}\n{text}\n%end\n")
    posts_nochroot = []
    for name, text in plan["posts_nochroot"]:
        posts_nochroot.append(f"%post --nochroot --log=/tmp/quorate-ks-post-{name}.log\n# from editions/fragments/"
                              f"{name}.yaml\n{env_lines(plan)}\n{text}\n"
                              f"cp /tmp/quorate-ks-post-{name}.log \"${{ANA_INSTALL_PATH:-/mnt/sysroot}}/root/\" "
                              f"2>/dev/null || :\n%end\n")
    addons = [f"# from editions/fragments/{name}.yaml\n{text}" for name, text in plan["addons"]]
    commands = [f"# from editions/fragments/{name}.yaml\n{text}" for name, text in plan["commands"]]
    bootloader = (f'bootloader --append="{" ".join(plan["boot_args"])}"' if plan["boot_args"] else
                  "# (no extra kernel arguments)")
    disabled = (" --disabled=" + ",".join(plan["services_disable"])) if plan["services_disable"] else ""
    title = (f"Quorate {plan['short_version']} {plan['name'].replace('Quorate ', '', 1)} ({plan['edition']}, "
             f"{base['vendor_name']} {base['release']}, {plan['arch']}{', offline' if plan['offline'] else ''})")
    fill = {
        "TITLE": title, "EDITION": plan["edition"],
        "FRAGMENTS": ", ".join(plan["fragments"]) + (f" (missing: {', '.join(plan['missing'])})"
                                                     if plan["missing"] else ""),
        "HOSTNAME": plan["hostname"], "SELINUX": plan["selinux"],
        "FIREWALL_SERVICES": ",".join(plan["firewall_services"]) or "ssh",
        "BOOTLOADER": bootloader, "COMMANDS": "\n".join(commands),
        "SOURCES_ABOUT": about, "SOURCES": sources_block(plan),
        "SERVICES_ENABLED": ",".join(plan["services_enable"]), "SERVICES_DISABLED": disabled,
        "PACKAGES": "\n".join(plan["packages"] + [f"-{e}" for e in plan["exclude"]]),
        "ADDONS": "\n".join(addons), "ENV": env_lines(plan), "FIPS_POST": fips_post(plan),
        "FRAGMENT_POSTS": "\n".join(posts), "FRAGMENT_POSTS_NOCHROOT": "\n".join(posts_nochroot),
    }
    text = template
    for key, value in fill.items():
        text = text.replace(f"@@{key}@@", value)
    left = re.findall(r"@@[A-Z_]+@@", text)
    if left:
        raise EditionError(f"kickstart template: nothing fills {sorted(set(left))}")
    text = re.sub(r"\n{3,}", "\n\n", text)
    if plan["offline"]:
        text = offline_kickstart(text)
    return text


def offline_kickstart(text: str) -> str:
    mod = _load_build_module("offline-ks.py", "quorate_offline_ks")
    return mod.offline(text)


def _load_build_module(filename: str, name: str):
    loader = importlib.machinery.SourceFileLoader(name, str(Path(__file__).with_name(filename)))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------------------------------- build files
def dnf_repo_text(repo: dict, lorax: bool = False) -> str:  # noqa: ARG001 (lorax: same format)
    lines = [f"[{repo['name']}]", f"name=Quorate build: {repo['name']}"]
    for key in ("baseurl", "metalink", "mirrorlist"):
        if repo.get(key):
            lines.append(f"{key}={repo[key]}")
    lines += ["enabled=1", f"gpgcheck={1 if repo.get('gpgkey') else 0}", "repo_gpgcheck=0",
              "skip_if_unavailable=False"]
    if repo.get("gpgkey"):
        lines.append(f"gpgkey={repo['gpgkey']}")
    if repo.get("excludepkgs"):
        lines.append("excludepkgs=" + ",".join(repo["excludepkgs"]))
    return "\n".join(lines) + "\n"


def offline_images(plan: dict, root: Path = ROOT, allow_missing: bool | None = None) -> list[tuple[str, str, str]]:
    """(ref, fetch from, archive) for the edition's stacks on this architecture."""
    if allow_missing is None:
        allow_missing = allow_missing_default()
    mod = _load_build_module("offline-images.py", "quorate_offline_images")
    return mod.plan(root / "src" / "stacks", plan["stacks"], plan["edition"], plan["arch"],
                    os.environ.get("QUORATE_DOCKERHUB_MIRROR", ""), allow_missing=allow_missing)


def write_plan(plan: dict, out: Path, root: Path = ROOT) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for sub in ("repos", "lorax-repos"):
        (out / sub).mkdir(exist_ok=True)
        for old in (out / sub).glob("*.repo"):
            old.unlink()
    for repo in plan["repos"]:
        (out / "repos" / f"{repo['name']}.repo").write_text(dnf_repo_text(repo))
    # The installer image (lorax) needs only the base's own repositories, without fragment or Docker sources, and
    # without the vendor's branding: lorax's templates ask for providers (redhat-release-eula, system-logos) and
    # would otherwise take the vendor's package over quorate-release.
    base_names = {r["name"] for r in plan["base"]["repos"]} - {"docker-ce-stable", "epel"}
    for repo in plan["repos"]:
        if repo["name"] in base_names:
            lorax_repo = dict(repo, excludepkgs=unique(list(repo.get("excludepkgs") or [])
                                                       + plan["base"]["branding_exclude"]))
            (out / "lorax-repos" / f"{repo['name']}.repo").write_text(dnf_repo_text(lorax_repo, lorax=True))
    (out / "quorate.ks").write_text(render_kickstart(plan, root=root))
    (out / "packages.txt").write_text("\n".join(p for p in plan["packages"]) + "\n")
    (out / "excludes.txt").write_text("\n".join(plan["exclude"]) + "\n")
    (out / "installer-adds.txt").write_text("\n".join(plan["installer_adds"]) + "\n")
    (out / "stacks.txt").write_text("\n".join(plan["stacks"]) + "\n")
    images = offline_images(plan, root)
    (out / "images.tsv").write_text("".join(f"{a}\t{b}\t{c}\n" for a, b, c in images))
    (out / "plan.json").write_text(json.dumps(plan, indent=2) + "\n")
    base = plan["base"]
    env = {
        "EDITION": plan["edition"], "EDITION_NAME": plan["name"], "VARIANT": plan["variant"],
        "FAMILY": plan["family"], "DESKTOP": plan["desktop"], "ARCH": plan["arch"],
        "BASE": base["base"], "BASE_RELEASE": base["release"], "BASE_MAJOR": base["major"], "BASE_TAG": base["tag"],
        "VENDOR": base["vendor"], "VENDOR_NAME": base["vendor_name"], "VENDOR_RELEASE_PKG": base["release_package"],
        "RELEASE_BASE_PKGS": " ".join(base["release_base_packages"]),
        "REPLACED_PKGS": " ".join(base["replaced_packages"]),
        "CONTAINER": base["container"], "DOCKER_GPG": base["docker_gpg"], "FIPS_MODULES": base["fips_modules"],
        "GENERIC_LOGOS_FROM_FEDORA": "1" if base["generic_logos_from_fedora"] and "generic-logos"
                                     in plan["packages"] else "",
        "FEDORA_RELEASE": base["fedora_release"], "ANACONDA_PRODUCT": base["anaconda_product"],
        "EFI_DIR": base["efi_dir"], "PLATFORM_ID": base["platform_id"], "ID_LIKE": base["id_like"],
        "QUORATE_VERSION": plan["version"], "SHORT_VERSION": plan["short_version"], "PRODUCT": plan["product"],
        "VOLID": plan["volid"], "ISO_NAME": plan["iso"], "BOOT_ARGS": " ".join(plan["boot_args"]),
        "INSTALLER_PKGS": " ".join(plan["installer_packages"]), "MISSING_FRAGMENTS": " ".join(plan["missing"]),
        "FRAGMENTS": " ".join(plan["fragments"]), "IMAGE_COUNT": str(len(images)),
        "DRIVER_PACK_PROFILES": ",".join((plan.get("driver_pack") or {}).get("profiles") or []),
        "DRIVER_PACK_NVIDIA": "1" if (plan.get("driver_pack") or {}).get("include_nvidia") else "",
    }
    (out / "env.sh").write_text("".join(f"{k}={shlex.quote(str(v))}\n" for k, v in env.items()))


def describe(plan: dict) -> str:
    b = plan["base"]
    lines = [
        f"{plan['name']} ({plan['edition']}) {plan['arch']}{' offline' if plan['offline'] else ''}",
        f"  base       {b['vendor_name']} {b['release']} ({b['base']}, FIPS modules: {b['fips_modules']}), "
        f"build container {b['container']}",
        f"  iso        {plan['iso']}  (volume id {plan['volid']})",
        f"  fragments  {', '.join(plan['fragments'])}",
    ]
    if plan["missing"]:
        lines.append(f"  MISSING    {', '.join(plan['missing'])}")
    if plan["skipped"]:
        lines.append(f"  skipped    {', '.join(plan['skipped'])} (not for this edition)")
    lines += [
        f"  packages   {len(plan['packages'])}: {' '.join(plan['packages'])}",
        f"  exclude    {' '.join(plan['exclude'])}",
        f"  services   {','.join(plan['services_enable'])}",
        f"  firewall   {','.join(plan['firewall_services'])}",
        f"  boot args  {' '.join(plan['boot_args']) or '-'}",
        f"  stacks     {', '.join(plan['stacks']) or '-'}",
        f"  repos      {', '.join(r['name'] for r in plan['repos'])}, quorate",
    ]
    lines += [f"  note       {n}" for n in plan["notes"]]
    return "\n".join(lines)


# ---------------------------------------------------------------------------------------------- image repository
# R1-012: an image's Quorate repository holds only the Quorate packages its edition names (the kickstart's packages
# and the installer's), with the Quorate packages those need; never the rest of what the build made (the other
# editions' identities and desktops, debuginfo, and CIPHER outside the editions that carry it).
CIPHER_PACKAGE = "quorate-cipher"


def repo_roots(plan: dict, with_cipher: bool = False) -> list[str]:
    """The package names an edition's image asks for: its %packages lines (no groups, excludes or globs) and the
    installer's own packages (lorax --installpkgs). CIPHER only where the edition names it, or with with_cipher."""
    names = [p for p in list(plan["packages"]) + list(plan.get("installer_packages") or [])
             if p and p[0] not in "@-" and not any(ch in p for ch in "*?[")]
    if with_cipher:
        names.append(CIPHER_PACKAGE)
    return unique(names)


def _debug_package(name: str) -> bool:
    return name.endswith(("-debuginfo", "-debugsource")) or "-debuginfo-" in name


def select_rpms(roots: list[str], rpms: list[dict], *, cipher_allowed: bool, where: str = "") -> list[dict]:
    """The built packages an image's repository gets: those the roots name, then what they require among the built
    packages, until nothing new is needed. `rpms` entries: {"name", "file", "provides", "requires"} (names only).
    A requirement already met by a chosen package adds nothing (quorate-release-identity: the edition's own
    identity package, not the other editions'). CIPHER pulled in where it is not allowed is an error."""
    usable = [r for r in rpms if not _debug_package(r["name"])]
    by_name: dict[str, list[dict]] = {}
    by_provide: dict[str, list[dict]] = {}
    for r in usable:
        by_name.setdefault(r["name"], []).append(r)
        for prov in [r["name"], *r.get("provides", [])]:
            by_provide.setdefault(prov, []).append(r)
    chosen: dict[str, dict] = {}
    provided: set[str] = set()
    why: dict[str, str] = {}

    def take(r: dict, reason: str) -> None:
        if r["file"] in chosen:
            return
        chosen[r["file"]] = r
        why[r["file"]] = reason
        provided.update([r["name"], *r.get("provides", [])])
        queue.append(r)

    queue: list[dict] = []
    for name in roots:                      # named packages first, so their provides settle the shared ones
        for r in by_name.get(name, []):
            take(r, "named")
    for name in roots:
        if name not in by_name and name not in provided:
            for r in by_provide.get(name, []):
                take(r, f"provides {name}")
    while queue:
        r = queue.pop(0)
        for req in r.get("requires", []):
            if req in provided or req.startswith("rpmlib("):
                continue
            for cand in by_provide.get(req, []):
                take(cand, f"{r['name']} requires {req}")
    picked = sorted(chosen.values(), key=lambda r: r["name"])
    if not cipher_allowed:
        bad = [r for r in picked if r["name"] == CIPHER_PACKAGE]
        if bad:
            raise EditionError(f"{where or 'this image'}: {CIPHER_PACKAGE} would go into the image's repository "
                               f"({why[bad[0]['file']]}), but this edition does not carry CIPHER (R1-012)")
    for r in picked:
        r["why"] = why[r["file"]]
    return picked


def rpm_headers(directory: Path) -> list[dict]:
    """Name, provides and requires (names only) of every RPM file in a directory, read with rpm -qp."""
    import subprocess
    out = []
    for f in sorted(directory.glob("*.rpm")):
        res = subprocess.run(["rpm", "-qp", "--nosignature", "--nodigest", "--qf",
                              "N %{NAME}\n[P %{PROVIDENAME}\n][R %{REQUIRENAME}\n]", str(f)],
                             capture_output=True, text=True)
        if res.returncode != 0:
            raise EditionError(f"rpm -qp {f.name}: {res.stderr.strip()}")
        info = {"name": "", "file": str(f), "provides": [], "requires": []}
        for line in res.stdout.splitlines():
            key, _, val = line.partition(" ")
            if key == "N":
                info["name"] = val
            elif key == "P":
                info["provides"].append(val)
            elif key == "R":
                info["requires"].append(val)
        out.append(info)
    return out


def spec_packages(base: str, root: Path = ROOT, release: str | None = None) -> list[dict]:
    """What rpms/*.spec make on a base (fedora or el), read with rpmspec (no build): the same shape as
    rpm_headers(), with the package name as "file". For listings and tests; the build reads the real packages."""
    import shutil
    import subprocess
    if not shutil.which("rpmspec"):
        raise EditionError("rpmspec is not installed (rpm-build)")
    if base == "el":
        rel = release or "10.3"
        rel = rel if "." in rel else f"{rel}.0"           # the spec's releasever_minor needs a minor version
        defs = ["--undefine", "fedora", "--define", f"rhel {rel.split('.')[0]}", "--define", f"el_vendor_version {rel}"]
    else:
        rel = release or "45"
        defs = ["--undefine", "rhel", "--define", f"fedora {rel}"]
    defs += ["--define", f"quorate_version {version(root)}", "--define", "_sourcedir /nonexistent"]
    out = []
    for spec in sorted((root / "rpms").glob("*.spec")):
        res = subprocess.run(["rpmspec", "-q", *defs, "--qf", "N %{NAME}\n[P %{PROVIDENAME}\n][R %{REQUIRENAME}\n]",
                              str(spec)], capture_output=True, text=True)
        if res.returncode != 0:
            raise EditionError(f"rpmspec {spec.name}: {res.stderr.strip()}")
        cur = None
        for line in res.stdout.splitlines():
            key, _, val = line.partition(" ")
            if key == "N":
                cur = {"name": val, "file": val, "provides": [], "requires": [], "spec": spec.name}
                out.append(cur)
            elif cur is not None and key == "P":
                cur["provides"].append(val)
            elif cur is not None and key == "R":
                cur["requires"].append(val)
    return out


def image_repo(plan: dict, rpms: list[dict], with_cipher: bool = False) -> list[dict]:
    """The packages of `rpms` that go into this plan's image repository."""
    carries = CIPHER_PACKAGE in plan["packages"]
    return select_rpms(repo_roots(plan, with_cipher), rpms, cipher_allowed=carries or with_cipher,
                       where=f"{plan['edition']} {plan['arch']}{' offline' if plan['offline'] else ''}")


# ---------------------------------------------------------------------------------------------- RPM sources
def spec_sources(spec: Path) -> list[str]:
    """The repository paths named by a spec's first line: `# quorate-source: <path>[,<path>...]`."""
    first = spec.read_text(encoding="utf-8").splitlines()[0] if spec.read_text().strip() else ""
    m = re.fullmatch(r"#\s*quorate-source:\s*(.+?)\s*", first)
    if not m:
        raise EditionError(f"{spec.name}: the first line must be '# quorate-source: <path>[,<path>...]'")
    paths = [p.strip() for p in m.group(1).split(",") if p.strip()]
    for p in paths:
        if p.startswith("/") or ".." in Path(p).parts:
            raise EditionError(f"{spec.name}: source paths are relative to the repository root: {p}")
    return paths


def _skip_junk(info: tarfile.TarInfo):
    parts = Path(info.name).parts
    if "__pycache__" in parts or ".pytest_cache" in parts or info.name.endswith((".pyc", ".pyo")):
        return None
    info.uid = info.gid = 0
    info.uname = info.gname = "root"
    return info


def spec_tar(spec: Path, sources_dir: Path, root: Path = ROOT) -> tuple[Path, list[str]]:
    """SOURCES/<spec name>-src.tar with the spec's source paths (relative to the repository root). Paths that do
    not exist (yet) are left out and returned; none existing is an error."""
    paths = spec_sources(spec)
    present = [p for p in paths if (root / p).exists()]
    missing = [p for p in paths if p not in present]
    if not present:
        raise EditionError(f"{spec.name}: none of its source paths exist: {', '.join(paths)}")
    sources_dir.mkdir(parents=True, exist_ok=True)
    target = sources_dir / f"{spec.stem}-src.tar"
    with tarfile.open(target, "w", format=tarfile.GNU_FORMAT) as tar:
        for p in present:
            tar.add(root / p, arcname=p, filter=_skip_junk)
    return target, missing


# ---------------------------------------------------------------------------------------------- comps
def merge_comps(out: Path, inputs: list[Path]) -> int:
    """Union of the <group>, <environment>, <category> and <langpacks> of several comps files, by id."""
    root = ET.Element("comps")
    seen: dict[tuple[str, str], ET.Element] = {}
    for path in inputs:
        tree = ET.parse(path)
        for child in tree.getroot():
            ident = child.findtext("id") or child.tag
            key = (child.tag, ident)
            if key in seen:
                if child.tag == "group":    # same group in two repositories: join the package lists
                    plist = seen[key].find("packagelist")
                    names = {p.text for p in plist.findall("packagereq")} if plist is not None else set()
                    for req in child.findall("packagelist/packagereq"):
                        if req.text not in names and plist is not None:
                            plist.append(req)
                continue
            seen[key] = child
            root.append(child)
    ET.ElementTree(root).write(out, encoding="utf-8", xml_declaration=True)
    return len(seen)


# ---------------------------------------------------------------------------------------------- command line
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="editions.py", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    for name in ("show", "kickstart", "plan"):
        p = sub.add_parser(name)
        p.add_argument("edition")
        p.add_argument("--arch", default=os.uname().machine if os.uname().machine in ARCHES else "x86_64")
        p.add_argument("--offline", action="store_true")
        p.add_argument("--allow-missing", action="store_true", default=None)
        p.add_argument("--fips-modules", choices=("current", "validated"))
        if name == "plan":
            p.add_argument("--out", required=True)
    for name in ("repo-select", "repo-list"):
        p = sub.add_parser(name)
        p.add_argument("edition")
        p.add_argument("--arch", default=os.uname().machine if os.uname().machine in ARCHES else "x86_64")
        p.add_argument("--offline", action="store_true")
        p.add_argument("--plan", help="plan.json made by `plan` (instead of merging the edition again)")
        p.add_argument("--with-cipher", action="store_true")
        if name == "repo-select":
            p.add_argument("--rpms", required=True, help="the folder with every package the build made")
    p = sub.add_parser("spec-sources")
    p.add_argument("spec")
    p = sub.add_parser("spec-tar")
    p.add_argument("spec")
    p.add_argument("sources_dir")
    p = sub.add_parser("merge-comps")
    p.add_argument("out")
    p.add_argument("inputs", nargs="+")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "list":
            for ed in editions():
                doc = load_edition(ed)
                print(f"{ed:18} {doc['name']:22} base={doc['base']:7} arches={','.join(doc['arches'])}")
            return 0
        if args.cmd in ("show", "kickstart", "plan"):
            plan = merge(args.edition, args.arch, args.offline, args.allow_missing, fips_modules=args.fips_modules)
            if plan["missing"]:
                print(f"editions: {args.edition}: building without the missing fragments: "
                      f"{', '.join(plan['missing'])}", file=sys.stderr)
            if args.cmd == "show":
                print(describe(plan))
            elif args.cmd == "kickstart":
                sys.stdout.write(render_kickstart(plan))
            else:
                write_plan(plan, Path(args.out))
                print(describe(plan))
            return 0
        if args.cmd in ("repo-select", "repo-list"):
            plan = (json.loads(Path(args.plan).read_text()) if args.plan
                    else merge(args.edition, args.arch, args.offline, allow_missing=True))
            if args.cmd == "repo-select":
                for r in image_repo(plan, rpm_headers(Path(args.rpms)), args.with_cipher):
                    print(r["file"])
            else:
                for r in image_repo(plan, spec_packages(plan["base"]["base"], release=plan["base"]["release"]),
                                    args.with_cipher):
                    print(f"{r['name']:36} {r['why']}")
            return 0
        if args.cmd == "spec-sources":
            print("\n".join(spec_sources(Path(args.spec))))
            return 0
        if args.cmd == "spec-tar":
            target, missing = spec_tar(Path(args.spec), Path(args.sources_dir))
            for m in missing:
                print(f"editions: {Path(args.spec).name}: {m} does not exist (yet): left out", file=sys.stderr)
            print(target)
            return 0
        if args.cmd == "merge-comps":
            n = merge_comps(Path(args.out), [Path(p) for p in args.inputs])
            print(f"{n} groups/environments/categories")
            return 0
    except EditionError as exc:
        print(f"editions: {exc}", file=sys.stderr)
        return 2
    return 1


if __name__ == "__main__":
    sys.exit(main())

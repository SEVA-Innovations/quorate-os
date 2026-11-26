"""Tests for the kickstart build/editions.py makes from kickstart/quorate.ks.in: python3 -m pytest tests/

What every edition's installer is told: sources, packages, services, firewall, FIPS, the fragments' %post and
%addon blocks. No root, Docker or network."""
import importlib.machinery
import importlib.util
import re
import shutil
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
EDITIONS = ["consumer-server", "consumer-desktop", "dod-server", "dod-desktop"]


def load(path: Path, name: str):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


ed = load(ROOT / "build/editions.py", "quorate_editions_ks")


def ks(edition, arch="x86_64", offline=False, root=ROOT, **kw):
    return ed.render_kickstart(ed.merge(edition, arch, offline, allow_missing=True, root=root, **kw), root=root)


def packages(text):
    block = text[text.index("%packages\n") + 10:]
    return block[:block.index("%end")].splitlines()


def commands(text):
    """The top-level commands (before %packages), without comments."""
    head = text[:text.index("%packages")]
    return [l for l in head.splitlines() if l.strip() and not l.startswith("#")]


@pytest.fixture
def repo(tmp_path):
    for part in ("editions", "kickstart", "VERSION", "build"):
        src = ROOT / part
        (shutil.copytree if src.is_dir() else shutil.copy)(src, tmp_path / part)
    shutil.copytree(ROOT / "src/stacks", tmp_path / "src/stacks")
    return tmp_path


@pytest.mark.parametrize("edition", EDITIONS)
@pytest.mark.parametrize("arch", ["x86_64", "aarch64"])
def test_every_kickstart_is_complete(edition, arch):
    text = ks(edition, arch)
    assert "@@" not in text
    assert text.count("# BEGIN sources") == 1 and text.count("# END sources") == 1
    cmds = [c.split()[0] for c in commands(text)]
    for c in ("graphical", "lang", "keyboard", "network", "selinux", "firewall", "firstboot", "url", "services"):
        assert cmds.count(c) == 1, c
    assert not re.search(r"^(user|rootpw)\b", text, re.M)       # the installer asks for the administrator
    assert "selinux --enforcing" in text
    assert "repo --name=quorate --baseurl=file:///run/install/repo/quorate-repo" in text
    pk = packages(text)
    assert pk[:2] == ["@core", "@standard"] and f"quorate-release-{edition}" in pk and "quorate-os" in pk
    # %packages comes before any other section (the first %end closes it)
    assert text.index("%packages") < text.index("%post") and text.index("%end") > text.index("%packages")
    assert text.count("%post") == text.count("%end") - 1      # every section is closed (%packages has one)
    assert f"export QUORATE_EDITION={edition} " in text


def test_consumer_server_is_quorate_1_on_fedora():
    text = ks("consumer-server")
    pk = packages(text)
    for line in ("-fedora-release*", "-fedora-logos", "quorate-release", "quorate-logos", "-generic-logos", "docker-ce", "-podman",
                 "tailscale", "cockpit-files", "nginx"):
        assert line in pk, line
    assert "url --metalink=https://mirrors.fedoraproject.org/metalink?repo=fedora-45&arch=$basearch&protocol=https" in text
    assert "repo --name=docker-ce-stable --baseurl=https://download.docker.com/linux/fedora/45/$basearch/stable" in text
    services = re.search(r"^services --enabled=(\S+)", text, re.M).group(1).split(",")
    assert {"sshd", "cockpit.socket", "docker", "tailscaled", "quorate-images", "firewalld"} <= set(services)
    assert "firewall --enabled --service=ssh,cockpit,mdns" in text
    assert "fips=1" not in text and "update-crypto-policies" not in text


@pytest.mark.parametrize("edition", ["dod-server", "dod-desktop"])
def test_dod_kickstarts_are_fips_and_el(edition):
    text = ks(edition)
    assert re.search(r'^bootloader --append="fips=1( [^"]*)?"$', text, re.M)
    assert "update-crypto-policies --no-reload --set FIPS" in text and "fips_enabled" in text
    pk = packages(text)
    assert "tailscale" not in pk and "tailscaled" not in text
    for line in ("-almalinux-release", "-almalinux-logos", "-almalinux-repos", "-almalinux-gpg-keys", "-podman",
                 "epel-release", "quorate-logos-dod", "crypto-policies-scripts"):
        assert line in pk, line
    assert "url --url=https://repo.almalinux.org/almalinux/10/BaseOS/$basearch/os/" in text
    for name in ("appstream", "crb", "extras", "epel", "docker-ce-stable"):
        assert f"repo --name={name} " in text
    assert "firewall --enabled --service=ssh,cockpit\n" in text


def test_the_reference_kickstart_matches_the_template_shape():
    """kickstart/quorate.ks is a made copy (consumer-server, x86_64) for reading; the build makes its own."""
    ref = (ROOT / "kickstart/quorate.ks").read_text()
    assert "Made by build/editions.py" in ref
    assert commands(ref) == commands(ks("consumer-server"))
    assert packages(ref)[:4] == packages(ks("consumer-server"))[:4]
    assert ref == ks("consumer-server"), "kickstart/quorate.ks is stale: build/editions.py kickstart consumer-server > kickstart/quorate.ks"


def test_fragment_post_addon_and_commands(repo):
    frag = {"area": "compliance", "editions": ["dod-server", "dod-desktop"],
            "packages": {"el": ["scap-security-guide", "aide"]},
            "services_enable": ["auditd"], "services_disable": {"dod": ["kdump"]},
            "firewall_services": ["https"],
            "kickstart_commands": "timesource --ntp-disable",
            "kickstart_addons": "%addon com_redhat_oscap\n  content-type = scap-security-guide\n"
                                "  profile = xccdf_org.ssgproject.content_profile_cui\n%end",
            "kickstart_post": {"dod": "aide --init || :"},
            "kickstart_post_nochroot": "cp /tmp/x \"$ANA_INSTALL_PATH/root/\" || :"}
    (repo / "editions/fragments/compliance.yaml").write_text(yaml.safe_dump(frag, sort_keys=False))
    text = ks("dod-server", root=repo)
    assert "scap-security-guide" in packages(text) and "aide" in packages(text)
    assert re.search(r"^services --enabled=\S*auditd\S* --disabled=kdump$", text, re.M)
    assert "firewall --enabled --service=ssh,cockpit,https" in text
    assert "# from editions/fragments/compliance.yaml\ntimesource --ntp-disable" in text
    assert text.index("%addon com_redhat_oscap") > text.index("%end")          # after %packages
    post = text[text.index("%post --log=/root/quorate-ks-post-compliance.log"):]
    assert "export QUORATE_EDITION=dod-server" in post and "aide --init || :" in post
    nochroot = text[text.index("%post --nochroot --log=/tmp/quorate-ks-post-compliance.log"):]
    assert "cp /tmp/x" in nochroot and nochroot.index("%end") > 0
    # the fragment is for DOD editions only: nothing of it reaches the consumer kickstart
    assert "aide" not in ks("consumer-server", root=repo)


def test_boot_args_from_fragments(repo):
    (repo / "editions/fragments/gb10.yaml").write_text(yaml.safe_dump(
        {"area": "gb10", "boot_args": {"aarch64": ["nvidia-drm.modeset=1"]}}))
    dod = re.search(r'^bootloader --append="([^"]*)"$', ks("dod-server", "aarch64", root=repo), re.M).group(1).split()
    con = re.search(r'^bootloader --append="([^"]*)"$', ks("consumer-server", "aarch64", root=repo), re.M).group(1).split()
    assert {"fips=1", "nvidia-drm.modeset=1"} <= set(dod) and "nvidia-drm.modeset=1" in con and "fips=1" not in con
    assert "nvidia" not in ks("consumer-server", "x86_64", root=repo)


def test_a_template_value_nobody_fills_is_an_error():
    plan = ed.merge("consumer-server", "x86_64", allow_missing=True)
    with pytest.raises(ed.EditionError, match="nothing fills"):
        ed.render_kickstart(plan, template="@@NOPE@@\n# BEGIN sources\n@@SOURCES@@\n# END sources\n")


def test_no_secrets_or_personal_paths_in_any_kickstart():
    pattern = re.compile(r"(tskey-|BEGIN (RSA|OPENSSH) PRIVATE|password\s*[:=]|/home/|/root/\.ssh)", re.I)
    for edition in EDITIONS:
        for offline in (False, True):
            assert not pattern.search(ks(edition, offline=offline)), edition

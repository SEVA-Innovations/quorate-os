"""quorate-update (src/quorate/update.py), the release number every build stamps on its packages, and
build/release-packages.sh (the packages branch)."""

import io
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

import coretools  # noqa: F401  (puts src/ on sys.path)
from quorate import update as U

ROOT = Path(__file__).resolve().parents[1]


class FakeRun:
    """Records commands; answers from a table of (prefix tuple) -> (returncode, stdout, stderr)."""

    def __init__(self, answers=None):
        self.calls = []
        self.answers = answers or {}

    def __call__(self, cmd, env=None, check=False, text=True, capture_output=True):
        self.calls.append((cmd, env or {}))
        rc, out, err = 0, "", ""
        for prefix, ans in self.answers.items():
            if tuple(cmd[:len(prefix)]) == prefix:
                rc, out, err = ans
                break
        if check and rc:
            raise subprocess.CalledProcessError(rc, cmd, out, err)
        return subprocess.CompletedProcess(cmd, rc, out, err)


def machine(tmp_path, platform="platform:el10", edition="dod-desktop", answers=None):
    (tmp_path / "etc/quorate").mkdir(parents=True)
    (tmp_path / "etc/os-release").write_text(f'ID=quorate\nID_LIKE="rhel centos fedora"\nPLATFORM_ID="{platform}"\n')
    (tmp_path / "etc/quorate/edition").write_text(edition + "\n")
    run = FakeRun(answers)
    return U.Updater(root=str(tmp_path), run=run, out=io.StringIO(), arch="x86_64"), run


def repo(path: Path) -> Path:
    (path / "repodata").mkdir(parents=True)
    (path / "repodata/repomd.xml").write_text("<repomd/>")
    return path


def test_conf_defaults_and_changes(tmp_path):
    u, _ = machine(tmp_path)
    c = u.conf()
    assert c["SOURCE"] == "github" and c["BRANCH"] == "packages"
    assert c["REPOSITORY"] == "https://github.com/SEVA-Innovations/quorate-os.git"
    u.set_conf("SOURCE", "media")
    assert u.conf()["SOURCE"] == "media"
    shipped = (ROOT / "src/files/etc/quorate/update.conf").read_text()
    (tmp_path / "etc/quorate/update.conf").write_text(shipped)
    assert u.conf()["SOURCE"] == "github" and u.conf()["AUTO_CHECK"] == "yes"


@pytest.mark.parametrize("pid,base,family", [("platform:f45", "fedora45", "fedora"), ("platform:el10", "el10", "el")])
def test_platform(tmp_path, pid, base, family):
    u, _ = machine(tmp_path, platform=pid)
    assert u.platform() == (base, family)


def test_media_layouts(tmp_path):
    u, _ = machine(tmp_path)
    r5 = tmp_path / "stick5"
    repo(r5 / "x86_64/el/quorate-repo")
    repo(r5 / "x86_64/fedora/quorate-repo")
    repo(r5 / "aarch64/el/quorate-repo")
    assert u.media_repo_candidates(r5, "el10", "el") == [r5 / "x86_64/el/quorate-repo"]
    assert u.media_repo_candidates(r5, "fedora45", "fedora") == [r5 / "x86_64/fedora/quorate-repo"]
    r4 = tmp_path / "stick4"
    repo(r4 / "quorate-repo-almalinux10")
    repo(r4 / "quorate-repo-fedora45")
    assert u.media_repo_candidates(r4, "el10", "el") == [r4 / "quorate-repo-almalinux10"]
    ed = tmp_path / "edition-iso"
    repo(ed / "quorate-repo")
    assert u.media_repo_candidates(ed, "el10", "el") == [ed / "quorate-repo"]


def test_find_media_mounted_stick(tmp_path):
    u, _ = machine(tmp_path)
    stick = tmp_path / "run/media/jim/Quorate-2-Master-x86_64-r5"
    repo(stick / "x86_64/el/quorate-repo")
    (tmp_path / "proc").mkdir()
    (tmp_path / "proc/mounts").write_text("/dev/sda1 /run/media/jim/Quorate-2-Master-x86_64-r5 iso9660 ro 0 0\n")
    top, r = u.find_media(None)
    assert top == stick and r == stick / "x86_64/el/quorate-repo"


def test_find_media_none(tmp_path):
    u, _ = machine(tmp_path, answers={("blkid",): (2, "", "")})
    with pytest.raises(U.UpdateError, match="no Quorate stick"):
        u.find_media(None)


def test_ks_packages():
    ks = "%pre\necho\n%end\n%packages --exclude-weakdeps\n@core\nquorate-os\n-generic-logos\n# x\nbolt\n%end\n"
    assert U.parse_ks_packages(ks) == ["quorate-os", "bolt"]


def test_edition_list_from_stick_kickstart(tmp_path):
    u, _ = machine(tmp_path)
    stick = tmp_path / "stick"
    r = repo(stick / "x86_64/el/quorate-repo")
    (stick / "x86_64/el/ks").mkdir()
    (stick / "x86_64/el/ks/dod-desktop.ks").write_text("%packages\nquorate-hardware\nbolt\n%end\n")
    assert u.edition_packages(r, stick) == ["quorate-hardware", "bolt"]


def test_token_storage_and_header(tmp_path):
    u, _ = machine(tmp_path)
    with pytest.raises(U.UpdateError):
        u.store_token("not a token!")
    u.store_token("github_pat_" + "A" * 40)
    mode = stat.S_IMODE((tmp_path / "etc/quorate/update-token").stat().st_mode)
    assert mode == 0o600
    env = u.git_env()
    assert env["GIT_CONFIG_KEY_0"] == "http.https://github.com/.extraheader"
    assert env["GIT_CONFIG_VALUE_0"].startswith("AUTHORIZATION: basic ")
    assert env["GIT_TERMINAL_PROMPT"] == "0"


def test_fetch_private_without_token_says_so(tmp_path):
    u, run = machine(tmp_path, answers={("git", "-C", str(tmp_path / "var/lib/quorate/update/packages"), "fetch"):
                                        (128, "", "fatal: repository 'https://github.com/x' not found")})
    with pytest.raises(U.UpdateError, match="quorate-update --token"):
        u.fetch_github(u.conf())
    # the token never appears on a command line
    assert not any("github_pat" in " ".join(c) for c, _ in run.calls)


def test_fetch_and_repo_file(tmp_path):
    u, run = machine(tmp_path)
    repo(tmp_path / "var/lib/quorate/update/packages/el10-x86_64")
    (tmp_path / "var/lib/quorate/update/packages/.git").mkdir()
    r = u.fetch_github(u.conf())
    assert r == tmp_path / "var/lib/quorate/update/packages/el10-x86_64"
    cmds = [" ".join(c) for c, _ in run.calls]
    assert any("fetch -q --depth 1 origin packages" in c for c in cmds)
    u.write_repo_file(r)
    text = (tmp_path / "etc/yum.repos.d/quorate-update.repo").read_text()
    assert "[quorate-update]" in text and "excludepkgs=quorate-cipher" in text and "gpgcheck=0" in text
    assert "baseurl=file:///var/lib/quorate/update/packages/el10-x86_64" in text


def _github_update(tmp_path, dnf_version):
    u, run = machine(tmp_path, answers={("dnf", "--version"): (0, dnf_version, ""),
                                        ("rpm", "-qa"): (0, "quorate-os\nquorate-release\nkernel\n", "")})
    r = repo(tmp_path / "var/lib/quorate/update/packages/el10-x86_64")
    (r / "editions").mkdir()
    (r / "editions/dod-desktop.txt").write_text("# list\nquorate-os\nquorate-hardware\nbolt\nquorate-cipher\n")
    u.fetch_github = lambda conf: r
    rc = u.update("github", None, yes=True, check_only=False, quiet=False)
    return rc, [c for c, _ in run.calls]


def test_update_from_github_dnf4(tmp_path):
    rc, cmds = _github_update(tmp_path, "4.20.0")
    assert rc == 0
    install = next(c for c in cmds if c[:1] == ["dnf"] and "install" in c)
    assert install[-3:] == ["--setopt=strict=0", "quorate-hardware", "bolt"]   # cipher never from GitHub
    assert "-y" in install
    assert any(c[:1] == ["dnf"] and "upgrade" in c and "--refresh" in c for c in cmds)


def test_update_from_github_dnf5(tmp_path):
    rc, cmds = _github_update(tmp_path, "dnf5 version 5.2.17")
    install = next(c for c in cmds if c[:1] == ["dnf"] and "install" in c)
    assert "--skip-unavailable" in install


def test_update_from_media_uses_stick_once(tmp_path):
    u, run = machine(tmp_path, answers={("rpm", "-qa"): (0, "quorate-os\n", "")})
    stick = tmp_path / "stick"
    r = repo(stick / "x86_64/el/quorate-repo")
    rc = u.update("media", str(stick.relative_to(tmp_path)), yes=False, check_only=False, quiet=False)
    assert rc == 0
    up = next(c for c, _ in run.calls if c[:1] == ["dnf"] and "upgrade" in c)
    assert f"--repofrompath=quorate-update-once,file://{r}" in up
    assert not (tmp_path / "etc/yum.repos.d/quorate-update.repo").exists()   # media is this once


def test_check_only_installs_nothing(tmp_path):
    u, run = machine(tmp_path, answers={("dnf", "-q", "check-update"): (100, "quorate-os.noarch 2.0.0-1.2 quorate-update\n", "")})
    r = repo(tmp_path / "var/lib/quorate/update/packages/el10-x86_64")
    u.fetch_github = lambda conf: r
    assert u.update("github", None, yes=False, check_only=True, quiet=True) == 0
    assert not any(c[:1] == ["dnf"] and ("upgrade" in c or "install" in c) for c, _ in run.calls)
    assert "quorate-os.noarch" in (tmp_path / "var/lib/quorate/update/last-check.json").read_text()


def test_timer_check_never_fails_offline(tmp_path):
    u, _ = machine(tmp_path)

    def offline(conf):
        raise U.UpdateError("could not fetch")
    u.fetch_github = offline
    assert U.main(["--check", "--quiet"], updater=u) == 0
    assert U.main([], updater=u) == 1


def test_packaging_and_units():
    assert os.readlink(ROOT / "src/files/usr/sbin/quorate-update") == "../libexec/quorate/quorate-update"
    assert os.access(ROOT / "src/libexec/quorate-update", os.X_OK)
    timer = (ROOT / "src/files/usr/lib/systemd/system/quorate-update.timer").read_text()
    assert "OnUnitActiveSec=1d" in timer and "Persistent=true" in timer
    svc = (ROOT / "src/files/usr/lib/systemd/system/quorate-update.service").read_text()
    assert "--check --quiet" in svc                       # the timer never installs
    spec = (ROOT / "rpms/quorate-os.spec").read_text()
    assert "Requires:       git-core" in spec and spec.count("quorate-update.timer") >= 2
    assert "quorate-update.timer" in (ROOT / "editions/fragments/server.yaml").read_text()


def test_every_spec_takes_the_release_number():
    for spec in sorted((ROOT / "rpms").glob("*.spec")):
        assert re.search(r"^Release:\s+%\{\?quorate_release\}%\{!\?quorate_release:1\}%\{\?dist\}$",
                         spec.read_text(), re.M), spec.name
    assert '--define "quorate_release ${QUORATE_RELEASE:-1}"' in (ROOT / "build/inside.sh").read_text()
    b = (ROOT / "build.sh").read_text()
    assert 'QUORATE_RELEASE="1.${stamp:-$(date -u +%Y%m%d%H%M%S)}"' in b and "QUORATE_ALLOW_CIPHER_KIT QUORATE_RELEASE" in b


def test_release_numbers_sort_after_the_first_release():
    rpmdev = shutil.which("rpmdev-vercmp")
    if not rpmdev:
        pytest.skip("rpmdev-vercmp not here")
    r = subprocess.run([rpmdev, "2.0.0-1.el10", "2.0.0-1.20261127040000.el10"], capture_output=True, text=True)
    assert "<" in r.stdout


@pytest.mark.skipif(not shutil.which("createrepo_c") or not shutil.which("rpmbuild"), reason="needs rpmbuild, createrepo_c")
def test_release_packages_branch(tmp_path):
    out = tmp_path / "out"
    top = tmp_path / "rpmbuild"
    spec = tmp_path / "t.spec"
    for name in ("quorate-os", "quorate-cipher"):
        spec.write_text(f"Name: {name}\nVersion: 2.0.0\nRelease: 1.20261127000000%{{?dist}}\nSummary: t\n"
                        "License: MIT\nBuildArch: noarch\n%description\nt\n%files\n")
        subprocess.run(["rpmbuild", "-bb", "--define", f"_topdir {top}", "--define", "dist .el10", str(spec)],
                       check=True, capture_output=True)
    allr = out / "repos/almalinux10-x86_64/all-rpms"
    allr.mkdir(parents=True)
    for rpm in top.glob("RPMS/*/*.rpm"):
        shutil.copy(rpm, allr)
    dest = tmp_path / "branch"
    r = subprocess.run(["bash", str(ROOT / "build/release-packages.sh"), "--out", str(dest)],
                       env=dict(os.environ, QUORATE_OUT=str(out)), capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    files = sorted(p.name for p in (dest / "el10-x86_64").glob("*.rpm"))
    assert files and all("cipher" not in f for f in files)
    assert (dest / "el10-x86_64/repodata/repomd.xml").is_file()
    assert (dest / "el10-x86_64/editions/dod-server.txt").is_file()
    assert "Quorate packages" in (dest / "README.md").read_text()


def test_preset_enables_every_quorate_unit_the_editions_enable():
    """The kickstarts' %post runs `systemctl preset` on Quorate's units (and the packages' %systemd_post does too):
    a unit the edition enables but 80-quorate.preset does not name is switched off again (quorate-update.timer
    was, found in the Master r5 rehearsal, 30 Nov 2026)."""
    import re
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    preset = (root / "src/release/80-quorate.preset").read_text()
    enabled = set(re.findall(r"^enable (\S+)$", preset, re.M))
    for frag in (root / "editions/fragments").glob("*.yaml"):
        text = frag.read_text()
        for line in re.findall(r"systemctl preset ([^|\n]+)", text):
            for unit in line.split():
                if unit.startswith("quorate-") and unit != "quorate-fans.service":   # fans: off until chosen
                    assert unit in enabled, f"{frag.name}: {unit} is preset but 80-quorate.preset does not enable it"


def test_update_switches_the_daily_check_on(tmp_path):
    """Installs from the Master r1-r5 have quorate-update.timer off; the first update turns it on (AUTO_CHECK=yes)."""
    rc, cmds = _github_update(tmp_path, "dnf5 version 5.2.17")       # is-enabled answers "" (not enabled)
    assert ["systemctl", "enable", "--now", "quorate-update.timer"] in cmds
    u, run = machine(tmp_path / "2", answers={("systemctl", "is-enabled"): (0, "enabled\n", "")})
    r = repo(tmp_path / "2/var/lib/quorate/update/packages/el10-x86_64")
    u.fetch_github = lambda conf: r
    u.update("github", None, yes=True, check_only=False, quiet=False)
    assert not any(c[:2] == ["systemctl", "enable"] for c, _ in run.calls)
    u, run = machine(tmp_path / "3")
    u.set_conf("AUTO_CHECK", "no")
    r = repo(tmp_path / "3/var/lib/quorate/update/packages/el10-x86_64")
    u.fetch_github = lambda conf: r
    u.update("github", None, yes=True, check_only=False, quiet=False)
    assert not any(c[:1] == ["systemctl"] for c, _ in run.calls)

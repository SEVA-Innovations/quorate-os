"""Tests for the editions and their merging (build/editions.py): python3 -m pytest tests/test_build_editions.py

No root, Docker or network: they read editions/, the fragments and bases.yaml, and merge them in temporary copies."""
import importlib.machinery
import importlib.util
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]


def load(path: Path, name: str):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


ed = load(ROOT / "build/editions.py", "quorate_editions")
EDITIONS = ["consumer-server", "consumer-desktop", "dod-server", "dod-desktop"]


def plan(edition, arch="x86_64", offline=False, root=ROOT, **kw):
    return ed.merge(edition, arch, offline, allow_missing=True, root=root, **kw)


@pytest.fixture
def repo(tmp_path):
    """A copy of the parts of the repository the merger reads, to change freely."""
    for part in ("editions", "kickstart", "VERSION", "build"):
        src = ROOT / part
        (shutil.copytree if src.is_dir() else shutil.copy)(src, tmp_path / part)
    (tmp_path / "src/stacks").mkdir(parents=True)
    for stack in ("core", "monitoring", "media"):
        shutil.copytree(ROOT / "src/stacks" / stack, tmp_path / "src/stacks" / stack)
    return tmp_path


def write_fragment(root: Path, name: str, doc: dict):
    (root / "editions/fragments" / f"{name}.yaml").write_text(yaml.safe_dump(dict({"area": name}, **doc), sort_keys=False))


# ------------------------------------------------------------------------------------------------ editions
def test_the_four_editions_exist_with_their_base():
    assert ed.editions() == sorted(EDITIONS)
    bases = {e: ed.load_edition(e)["base"] for e in EDITIONS}
    assert bases == {"consumer-server": "fedora", "consumer-desktop": "fedora", "dod-server": "el",
                     "dod-desktop": "el"}
    for e in EDITIONS:
        doc = ed.load_edition(e)
        assert set(doc["arches"]) == {"x86_64", "aarch64"}
        assert doc["family"] == ("dod" if e.startswith("dod") else "consumer")
        assert doc["desktop"] == ("plasma" if e.endswith("desktop") else "none")
        assert doc["security"]["selinux"] == "enforcing"
        assert doc["security"]["fips"] is (doc["family"] == "dod")


@pytest.mark.parametrize("edition", EDITIONS)
@pytest.mark.parametrize("arch", ["x86_64", "aarch64"])
@pytest.mark.parametrize("offline", [False, True])
def test_every_edition_merges_for_every_arch(edition, arch, offline):
    p = plan(edition, arch, offline)
    assert p["fragments"][:3] == [("base-el" if edition.startswith("dod") else "base-fedora"), "core", "server"]
    assert f"quorate-release-{edition}" in p["packages"] and "quorate-os" in p["packages"]
    assert p["packages"][:2] == ["@core", "@standard"]
    assert len(p["volid"]) <= 32 and p["volid"].endswith(arch)
    assert p["iso"] == f"Quorate-2.0-{edition}-{arch}{'-offline' if offline else ''}.iso"
    assert p["installer_adds"] and "kernel" in p["installer_adds"]
    assert len(p["packages"]) == len(set(p["packages"]))


def test_the_named_fragments_of_other_areas():
    names = {e: ed.fragment_refs(ed.load_edition(e), "x86_64") for e in EDITIONS}
    assert "desktop-consumer" in names["consumer-desktop"] and "desktop-consumer" not in names["consumer-server"]
    assert "desktop-dod" in names["dod-desktop"] and "desktop-dod" not in names["dod-server"]
    for e in EDITIONS:
        assert {"branding", "network", "identity", "ai", "files", "cipher"} <= set(names[e])
        assert ("compliance" in names[e]) is e.startswith("dod")
        assert ("apps" in names[e]) is e.startswith("consumer")
        assert "gb10" not in names[e] and "gb10" in ed.fragment_refs(ed.load_edition(e), "aarch64")


# ------------------------------------------------------------------------------------------------- the bases
def test_fedora_base():
    b = ed.base_info("fedora", "x86_64")
    assert b["release"] == "45" and b["tag"] == "fedora45"
    assert [r["name"] for r in b["repos"]] == ["fedora", "updates", "docker-ce-stable"]
    assert all("protocol=https" in r.get("metalink", "protocol=https") for r in b["repos"])
    assert "linux/fedora/45/x86_64" in b["repos"][2]["baseurl"]
    assert "$basearch" in b["ks_repos"][2]["baseurl"]


def test_el_base_is_almalinux_10_by_default():   # Jim chose AlmaLinux 10 for both DOD editions (25 Nov)
    b = ed.base_info("el", "aarch64")
    assert (b["vendor"], b["major"], b["release"], b["fips_modules"]) == ("almalinux", "10", "10", "current")
    names = [r["name"] for r in b["repos"]]
    assert names == ["baseos", "appstream", "crb", "extras", "epel", "docker-ce-stable"]
    assert b["repos"][0]["baseurl"] == "https://repo.almalinux.org/almalinux/10/BaseOS/aarch64/os/"
    assert "linux/rhel/10/aarch64" in b["repos"][-1]["baseurl"]
    assert all(r["baseurl"].startswith("https://") for r in b["repos"])
    assert b["container"] == "docker.io/library/almalinux:10" and b["efi_dir"] == "almalinux"
    assert set(b["replaced_packages"]) == {"almalinux-release", "almalinux-repos", "almalinux-gpg-keys"}
    assert "almalinux-logos" in b["branding_exclude"]


def test_switching_the_el_vendor_is_one_line(repo):
    bases = repo / "editions/bases.yaml"
    text = bases.read_text()
    assert text.count("vendor: almalinux") == 1
    bases.write_text(text.replace("vendor: almalinux", "vendor: rocky"))
    diff = [a for a, b in zip(text.splitlines(), bases.read_text().splitlines()) if a != b]
    assert len(diff) == 1
    p = plan("dod-server", root=repo)
    b = p["base"]
    assert b["vendor"] == "rocky" and b["container"] == "docker.io/rockylinux/rockylinux:10"
    assert b["repos"][0]["baseurl"] == "https://dl.rockylinux.org/pub/rocky/10/BaseOS/x86_64/os/"
    assert {"rocky-release", "rocky-logos", "rocky-repos"} <= set(p["exclude"])
    # other vendors' logos/backgrounds may be excluded by the branding and desktop fragments; none may be installed
    assert not any("almalinux" in x for x in p["packages"])
    ks = ed.render_kickstart(p, root=repo)
    kept = [l for l in ks.splitlines() if "almalinux" in l and not l.startswith("-")]
    assert not kept and "dl.rockylinux.org" in ks   # only exclusions (-almalinux-logos ...) may name the other vendor


def test_el_9_is_one_line_too(repo):
    bases = repo / "editions/bases.yaml"
    text = bases.read_text()
    assert "  major: 10 " in text
    bases.write_text(text.replace("  major: 10 ", "  major: 9 "))
    b = plan("dod-desktop", root=repo)["base"]
    assert b["major"] == "9" and b["container"].endswith("almalinux:9")
    assert "/epel/9/" in b["repos"][4]["baseurl"] and "linux/rhel/9/" in b["repos"][5]["baseurl"]


def test_validated_fips_modules_pin_the_certified_release():
    p = plan("dod-server", fips_modules="validated")
    b = p["base"]
    assert b["release"] == "9.6" and b["fips_modules"] == "validated"
    first = b["repos"][0]
    assert first["name"] == "tuxcare-fips" and first.get("base") and "/fips/9.6/x86_64/" in first["baseurl"]
    baseos = [r for r in b["repos"] if r["name"] == "baseos"][0]
    assert "vault.almalinux.org/9.6/BaseOS" in baseos["baseurl"] and "kernel*" in baseos["excludepkgs"]
    assert "openssl" in baseos["excludepkgs"] and "grub2*" in baseos["excludepkgs"]
    assert "kernel-5.14.0-570.21.1.el9_6.tuxcare.1" in p["packages"]
    assert "openssl-3.2.2-6.el9_6.1.tuxcare.6" in p["packages"]
    ks = ed.render_kickstart(p)
    assert "url --url=https://repo.tuxcare.com/fips/9.6/$basearch/" in ks
    assert "--excludepkgs=kernel*,openssl,openssl-libs" in ks


def test_unknown_architecture_and_edition_are_refused():
    with pytest.raises(ed.EditionError):
        ed.base_info("fedora", "riscv64")
    with pytest.raises(ed.EditionError):
        ed.load_edition("nope")
    with pytest.raises(ed.EditionError):
        ed.load_edition("../bases")


# ------------------------------------------------------------------------------------- DOD versus consumer
def test_dod_editions_have_fips_no_tailscale_no_media():
    for e in ("dod-server", "dod-desktop"):
        p = plan(e)
        assert p["fips"] and "fips=1" in p["boot_args"] and p["crypto_policy"] == "FIPS"
        assert p["selinux"] == "enforcing"
        assert "tailscale" not in p["packages"] and "tailscaled" not in p["services_enable"]
        assert not {"media", "arr", "games", "game-servers"} & set(p["stacks"])
        assert "mdns" not in p["firewall_services"]
        assert p["domain"] == "quorate.internal"


def test_consumer_editions_keep_quorate_1():
    for e in ("consumer-server", "consumer-desktop"):
        p = plan(e)
        assert not p["fips"] and "fips=1" not in p["boot_args"]
        assert "tailscale" in p["packages"] and "tailscaled" in p["services_enable"]
        # wave 2 fragments add their stacks (identity, vault ...): Quorate 1's are all still there
        assert {"core", "monitoring", "media", "arr", "games", "network"} <= set(p["stacks"])
        assert {"ssh", "cockpit", "mdns"} <= set(p["firewall_services"])
        assert {"fedora-release*", "fedora-logos", "podman", "podman-docker"} <= set(p["exclude"])
        assert "quorate-logos" in p["packages"] and "quorate-logos" in p["installer_packages"]
        assert "generic-logos" in p["exclude"]


def test_fips_is_refused_on_fedora(repo):
    path = repo / "editions/consumer-server.yaml"
    path.write_text(path.read_text().replace("fips: false", "fips: true"))
    with pytest.raises(ed.EditionError, match="FIPS"):
        plan("consumer-server", root=repo)


# ---------------------------------------------------------------------------------------- fragment merging
def test_a_missing_fragment_is_an_error_unless_allowed(repo, monkeypatch):
    (repo / "editions/fragments/compliance.yaml").unlink(missing_ok=True)   # S4's fragment exists since wave 2
    monkeypatch.delenv("QUORATE_ALLOW_MISSING_FRAGMENTS", raising=False)
    with pytest.raises(ed.EditionError, match="missing fragments: .*compliance"):
        ed.merge("dod-server", "x86_64", root=repo)
    monkeypatch.setenv("QUORATE_ALLOW_MISSING_FRAGMENTS", "1")
    p = ed.merge("dod-server", "x86_64", root=repo)
    assert "compliance" in p["missing"]
    for name in p["missing"]:
        write_fragment(repo, name, {})
    monkeypatch.delenv("QUORATE_ALLOW_MISSING_FRAGMENTS")
    assert ed.merge("dod-server", "x86_64", root=repo)["missing"] == []


def test_selectors_pick_by_base_family_arch_and_edition(repo):
    write_fragment(repo, "ai", {"packages": {"common": ["a-all"], "el": ["a-el"], "fedora": ["a-fed"],
                                             "dod+aarch64": ["a-dod-arm"], "consumer-desktop": ["a-cd"],
                                             "desktop": ["a-desk"], "offline": ["a-off"]}})
    pk = lambda *a: [x for x in plan(*a, root=repo)["packages"] if x.startswith("a-")]  # noqa: E731
    assert pk("dod-server", "x86_64") == ["a-all", "a-el"]
    assert pk("dod-server", "aarch64") == ["a-all", "a-el", "a-dod-arm"]
    assert pk("consumer-desktop", "x86_64", True) == ["a-all", "a-fed", "a-cd", "a-desk", "a-off"]
    write_fragment(repo, "ai", {"packages": {"windows": ["x"]}})
    with pytest.raises(ed.EditionError, match="unknown selector"):
        plan("dod-server", root=repo)


def test_exclude_removes_a_package_another_fragment_asks_for(repo):
    write_fragment(repo, "branding", {"packages": {"common": ["quorate-logos"]},
                                      "exclude": {"common": ["generic-logos"]},
                                      "installer_packages": ["quorate-logos"]})
    p = plan("consumer-server", root=repo)
    assert "generic-logos" not in p["packages"] and "generic-logos" in p["exclude"]
    assert "quorate-logos" in p["packages"] and p["installer_packages"][-1] == "quorate-logos"
    assert "generic-logos" not in p["installer_packages"]
    assert any("generic-logos" in n for n in p["notes"])


def test_fragment_editions_and_unknown_keys(repo):
    write_fragment(repo, "cipher", {"editions": ["dod-server"], "packages": ["cipher-x"]})
    assert "cipher-x" in plan("dod-server", root=repo)["packages"]
    p = plan("consumer-server", root=repo)
    assert "cipher-x" not in p["packages"] and "cipher" in p["skipped"]
    write_fragment(repo, "cipher", {"packges": ["typo"]})
    with pytest.raises(ed.EditionError, match="unknown keys"):
        plan("dod-server", root=repo)
    write_fragment(repo, "cipher", {"x-cipher-notes": "own extension keys are fine"})
    plan("dod-server", root=repo)
    (repo / "editions/fragments/cipher.yaml").write_text("area: ai\n")
    with pytest.raises(ed.EditionError, match="area must be"):
        plan("dod-server", root=repo)


def test_fragment_repos_and_template_commands(repo):
    write_fragment(repo, "ai", {"repos": {"el+x86_64": [{"name": "rocm", "baseurl": "https://repo.example/rocm/{major}/{arch}/",
                                                       "gpgkey": "https://repo.example/key"}]}})
    p = plan("dod-server", root=repo)
    assert p["repos"][-1]["baseurl"] == "https://repo.example/rocm/10/x86_64/"
    assert "repo --name=rocm --baseurl=https://repo.example/rocm/10/$basearch/" in ed.render_kickstart(p, root=repo)
    assert "rocm" not in [r["name"] for r in plan("dod-server", "aarch64", root=repo)["repos"]]
    write_fragment(repo, "ai", {"repos": [{"name": "quorate", "baseurl": "https://x/"}]})
    with pytest.raises(ed.EditionError, match="unique"):
        plan("dod-server", root=repo)
    write_fragment(repo, "ai", {"kickstart_commands": "firewall --disabled"})
    with pytest.raises(ed.EditionError, match="set by the template"):
        plan("dod-server", root=repo)


def test_volume_ids_fit():
    for e in EDITIONS:
        for arch in ("x86_64", "aarch64"):
            v = plan(e, arch)["volid"]
            assert len(v) <= 32 and " " not in v


# ----------------------------------------------------------------------------------------- command line
def run(*args, env=None, root=ROOT):
    return subprocess.run([sys.executable, str(root / "build/editions.py"), *args], capture_output=True, text=True,
                          env=dict(os.environ, **(env or {})))


def test_cli_list_show_and_missing(repo):
    out = run("list")
    assert out.returncode == 0 and "dod-server" in out.stdout and "base=el" in out.stdout
    out = run("show", "dod-server", "--arch", "aarch64", env={"QUORATE_ALLOW_MISSING_FRAGMENTS": ""})
    assert out.returncode == 0 and "AlmaLinux OS 10" in out.stdout and "MISSING" not in out.stdout   # all there
    # every fragment exists since wave 2: take one away in a copy to see the "missing" handling
    (repo / "editions/fragments/files.yaml").unlink()
    out = run("show", "dod-server", "--arch", "aarch64", env={"QUORATE_ALLOW_MISSING_FRAGMENTS": "1"}, root=repo)
    assert out.returncode == 0 and "AlmaLinux OS 10" in out.stdout and "MISSING" in out.stdout
    assert "building without the missing fragments" in out.stderr
    out = run("show", "dod-server", env={"QUORATE_ALLOW_MISSING_FRAGMENTS": ""}, root=repo)
    assert out.returncode == 2 and "missing fragments" in out.stderr


def test_cli_plan_writes_what_the_build_reads(tmp_path):
    out = run("plan", "dod-server", "--arch", "x86_64", "--offline", "--out", str(tmp_path),
              env={"QUORATE_ALLOW_MISSING_FRAGMENTS": "1"})
    assert out.returncode == 0, out.stderr
    for name in ("env.sh", "plan.json", "quorate.ks", "packages.txt", "excludes.txt", "installer-adds.txt",
                 "stacks.txt", "images.tsv"):
        assert (tmp_path / name).is_file(), name
    env = dict(line.split("=", 1) for line in (tmp_path / "env.sh").read_text().splitlines())
    assert env["BASE"] == "el" and env["VENDOR"] == "almalinux" and "fips=1" in env["BOOT_ARGS"].strip("'").split()
    assert env["ISO_NAME"] == "Quorate-2.0-dod-server-x86_64-offline.iso"
    assert env["GENERIC_LOGOS_FROM_FEDORA"] in ("", "''")   # quorate-logos(-dod) replaces generic-logos on EL now
    assert sorted(p.name for p in (tmp_path / "repos").glob("*.repo")) == [
        "appstream.repo", "baseos.repo", "crb.repo", "docker-ce-stable.repo", "epel.repo", "extras.repo"]
    assert sorted(p.name for p in (tmp_path / "lorax-repos").glob("*.repo")) == [
        "appstream.repo", "baseos.repo", "crb.repo", "extras.repo"]
    lorax = (tmp_path / "lorax-repos/baseos.repo").read_text()
    assert "excludepkgs=almalinux-release,almalinux-repos,almalinux-gpg-keys,almalinux-logos" in lorax
    repo = (tmp_path / "repos/baseos.repo").read_text()
    assert "excludepkgs" not in repo
    assert "baseurl=https://repo.almalinux.org/almalinux/10/BaseOS/x86_64/os/" in repo and "gpgcheck=1" in repo
    images = (tmp_path / "images.tsv").read_text()
    assert "louislam/dockge" in images and "plex" not in images   # core + monitoring only on DOD
    ks = (tmp_path / "quorate.ks").read_text()
    assert "url --url=file:///run/install/repo/quorate-repo" in ks


def test_build_sh_info_needs_no_yaml_library():
    for edition, base, image in (("consumer-server", "fedora", "registry.fedoraproject.org/fedora:45"),
                                 ("dod-desktop", "el", "docker.io/library/almalinux:10")):
        out = subprocess.run([str(ROOT / "build.sh"), "--edition", edition, "--arch", "aarch64", "--info"],
                             capture_output=True, text=True, env=dict(os.environ, QUORATE_BUILD_IMAGE=""))
        assert out.returncode == 0, out.stdout + out.stderr
        info = dict(line.split("=", 1) for line in out.stdout.splitlines())
        assert info == {"edition": edition, "base": base, "arch": "aarch64", "image": image,
                        "iso": f"Quorate-2.0-{edition}-aarch64.iso"}


def test_a_dry_run_resolves_another_arch_without_emulation():
    inside = (ROOT / "build/inside.sh").read_text()
    assert 'FORCEARCH=(--forcearch="$ARCH")' in inside and '"${FORCEARCH[@]}"' in inside
    assert "a $ARCH image is built in an emulated container" in inside
    build = (ROOT / "build.sh").read_text()
    # a dry run for another arch needs no emulation, unless --emulate asks for that arch's own packages (the Master)
    assert '[ "$ARCH" != "$HOST_ARCH" ] && { [ -z "${QUORATE_DRY_RUN:-}" ] || [ -n "${QUORATE_EMULATE:-}" ]; }' in build
    assert "--platform" in build and "tonistiigi/binfmt --install arm64" in build


def test_the_offline_driver_pack_follows_the_ai_drivers_fragment(tmp_path):
    """x-driver-pack (S7, Jim 26 Nov): NVIDIA's driver on consumer x86_64 and aarch64 offline media, not on DOD x86_64."""
    assert plan("consumer-server", "x86_64", offline=True)["driver_pack"] == {"profiles": ["amd-halo", "nvidia"],
                                                                             "include_nvidia": True}
    assert plan("dod-server", "x86_64", offline=True)["driver_pack"] == {"profiles": ["amd-halo"],
                                                                        "include_nvidia": False}
    assert plan("dod-server", "aarch64", offline=True)["driver_pack"]["profiles"] == ["nvidia-gb10"]
    assert plan("consumer-server", "x86_64")["driver_pack"] is None            # online images carry no pack
    out = run("plan", "consumer-desktop", "--arch", "x86_64", "--offline", "--out", str(tmp_path))
    assert out.returncode == 0, out.stderr
    env = (tmp_path / "env.sh").read_text()
    assert "DRIVER_PACK_PROFILES=amd-halo,nvidia" in env and "DRIVER_PACK_NVIDIA=1" in env


def test_cipher_only_on_the_media_that_carry_it():
    """Review R1-012: the CIPHER package (proprietary) goes into an image's repository only where the edition names it
    (DOD) or with --with-cipher; a consumer build next to a kit in src/cipher/kit/ stops unless --allow-cipher-kit or
    --with-cipher; the Master leaves CIPHER out (and out of its DOD kickstarts) unless --with-cipher."""
    inside = (ROOT / "build/inside.sh").read_text()
    assert "repo-select \"$EDITION\"" in inside and "${QUORATE_WITH_CIPHER:+--with-cipher}" in inside
    assert "quorate-cipher-*" not in inside                     # no copy of every built package any more
    assert '[ "$FAMILY" != dod ] && [ -n "$KITS" ]' in inside and "QUORATE_ALLOW_CIPHER_KIT" in inside
    master = (ROOT / "build/master.sh").read_text()
    assert "ED repo-select" in master and "grep -vx 'quorate-cipher'" in master
    assert "the CIPHER package is on the medium" in master
    build = (ROOT / "build.sh").read_text()
    assert "--with-cipher) export QUORATE_WITH_CIPHER=1" in build and "--allow-cipher-kit) export" in build
    assert re.search(r"QUORATE_ALLOW_CIPHER_KIT( QUORATE_RELEASE)?; do", build)
    # the kickstarts: consumer editions never ask for the package, DOD editions do
    for e in ("consumer-server", "consumer-desktop"):
        assert "quorate-cipher" not in plan(e)["packages"]
    for e in ("dod-server", "dod-desktop"):
        assert "quorate-cipher" in plan(e)["packages"]


def test_the_consumer_build_stops_next_to_a_cipher_kit(tmp_path):
    """The kit check of build/inside.sh, run on its own: a consumer edition with a kit in the tree stops; DOD, the
    flags, or no kit go on."""
    inside = (ROOT / "build/inside.sh").read_text()
    block = inside[inside.index("KITS=$("):inside.index("step \"Quorate packages")]
    (tmp_path / "src/cipher/kit").mkdir(parents=True)
    script = tmp_path / "check.sh"
    script.write_text('set -euo pipefail\nfail() { echo "build: $*" >&2; exit 1; }\nROOT=$1; FAMILY=$2; EDITION=x\n'
                      + block + "echo go-on\n")

    def check(family, **env):
        return subprocess.run(["bash", str(script), str(tmp_path), family], capture_output=True, text=True,
                              env={"PATH": os.environ["PATH"], **env})
    assert check("consumer").returncode == 0                            # no kit
    (tmp_path / "src/cipher/kit/CIPHER-0.20.1.zip").write_bytes(b"PK")
    r = check("consumer")
    assert r.returncode == 1 and "src/cipher/kit/CIPHER-0.20.1.zip" in r.stderr and "--allow-cipher-kit" in r.stderr
    assert check("consumer", QUORATE_ALLOW_CIPHER_KIT="1").returncode == 0
    assert check("consumer", QUORATE_WITH_CIPHER="1").returncode == 0
    assert check("dod").returncode == 0


def rpm(name, requires=(), provides=()):
    return {"name": name, "file": f"/r/{name}-2.0.0-1.noarch.rpm", "requires": list(requires),
            "provides": list(provides)}


BUILT = [
    rpm("quorate-os", ["python3", "quorate-release"]),
    rpm("quorate-release", ["quorate-release-identity", "rpmlib(PayloadIsZstd)"]),
    rpm("quorate-release-consumer-server", ["quorate-release"], ["quorate-release-identity"]),
    rpm("quorate-release-consumer-desktop", ["quorate-release"], ["quorate-release-identity"]),
    rpm("quorate-desktop-consumer", ["quorate-logos", "plasma-workspace"]),
    rpm("quorate-logos", [], ["system-logos"]),
    rpm("quorate-grub2-theme"),
    rpm("quorate-cipher", ["quorate-os"]),
    rpm("quorate-os-debuginfo"),
    rpm("quorate-desktop-dod-debugsource"),
]


def test_an_image_repository_holds_what_its_edition_names_and_needs():
    names = lambda picked: sorted(r["name"] for r in picked)  # noqa: E731
    picked = ed.select_rpms(["quorate-os", "quorate-release-consumer-server", "cockpit", "@core"], BUILT,
                            cipher_allowed=False)
    # the identity named settles quorate-release-identity: the other edition's identity stays off
    assert names(picked) == ["quorate-os", "quorate-release", "quorate-release-consumer-server"]
    assert {r["why"] for r in picked} >= {"named", "quorate-os requires quorate-release"}
    picked = ed.select_rpms(["quorate-desktop-consumer", "quorate-release-consumer-desktop"], BUILT,
                            cipher_allowed=False)
    assert names(picked) == ["quorate-desktop-consumer", "quorate-logos", "quorate-release",
                             "quorate-release-consumer-desktop"]
    # by a provide, too; debuginfo and debugsource never
    assert names(ed.select_rpms(["system-logos", "quorate-os-debuginfo"], BUILT, cipher_allowed=False)) \
        == ["quorate-logos"]
    # CIPHER: only where allowed, also when something else pulls it in
    with pytest.raises(ed.EditionError, match="R1-012"):
        ed.select_rpms(["quorate-cipher"], BUILT, cipher_allowed=False, where="consumer-server x86_64")
    pulls = BUILT + [rpm("quorate-extra", ["quorate-cipher"])]
    with pytest.raises(ed.EditionError, match="quorate-extra requires quorate-cipher"):
        ed.select_rpms(["quorate-extra"], pulls, cipher_allowed=False)
    assert "quorate-cipher" in names(ed.select_rpms(["quorate-cipher"], BUILT, cipher_allowed=True))


def test_repo_roots_and_with_cipher():
    p = plan("consumer-server")
    roots = ed.repo_roots(p)
    assert "quorate-os" in roots and "quorate-release-consumer-server" in roots and "quorate-logos" in roots
    assert not [r for r in roots if r.startswith(("@", "-"))] and "quorate-cipher" not in roots
    assert "quorate-cipher" in ed.repo_roots(p, with_cipher=True)


@pytest.mark.skipif(not shutil.which("rpmspec"), reason="rpmspec (rpm-build) is not installed")
@pytest.mark.parametrize("arch", ["x86_64", "aarch64"])
@pytest.mark.parametrize("offline", [False, True])
def test_each_image_repository(arch, offline, capsys):
    """What each image's Quorate repository holds, from rpms/*.spec as rpmspec reads them for the base (printed with
    pytest -s): the edition's own identity, logos and desktop, CIPHER only on DOD, nothing of the other editions."""
    specs = {base: ed.spec_packages(base) for base in ("fedora", "el")}
    for edition in EDITIONS:
        p = plan(edition, arch, offline)
        picked = ed.image_repo(p, specs[p["base"]["base"]])
        names = [r["name"] for r in picked]
        with capsys.disabled():
            print(f"\n{edition} {arch}{' offline' if offline else ''}: {' '.join(names)}")
        family, desktop = edition.split("-")
        assert [n for n in names if n.startswith("quorate-release-")] == [f"quorate-release-{edition}"]
        assert {"quorate-os", "quorate-release", "quorate-cockpit-branding"} <= set(names)
        assert ("quorate-logos-dod" in names) == (family == "dod") and ("quorate-logos" in names) == (family != "dod")
        assert ("quorate-cipher" in names) == (family == "dod")
        assert ("quorate-desktop-consumer" in names) == (edition == "consumer-desktop")
        assert ("quorate-desktop-dod" in names) == (edition == "dod-desktop")
        assert ("quorate-notices" in names) == (family == "dod")
        assert not [n for n in names if "debug" in n]
        if family == "consumer":
            assert "quorate-cipher" in [r["name"] for r in ed.image_repo(p, specs[p["base"]["base"]], with_cipher=True)]


def test_the_master_script_dry_run(tmp_path):
    out = subprocess.run(["bash", str(ROOT / "build/master.sh"), "--arch", "aarch64", "--dry-run"], capture_output=True,
                         text=True, env=dict(os.environ, QUORATE_OUT=str(tmp_path)))
    assert out.returncode == 0, out.stderr
    for name in ("Quorate Server", "Quorate Desktop", "Quorate DOD Server", "Quorate DOD Desktop", "fips=1",
                 "Quorate-2.0-Master-aarch64.iso", "MISSING"):
        assert name in out.stdout, name


def test_the_dual_arch_master_dry_run(tmp_path):
    """M5 (wave 4): one stick for both architectures. Every installer is its own lorax boot.iso nested on the medium,
    so the EL installer's FIPS check (dracut fips.sh: /run/install/repo/images/pxeboot/vmlinuz against the HMAC in its
    install.img) always sees the kernel of the installer that booted, on x86_64 and aarch64 alike."""
    out = subprocess.run(["bash", str(ROOT / "build/master.sh"), "--arch", "both", "--dry-run"], capture_output=True,
                         text=True, env=dict(os.environ, QUORATE_OUT=str(tmp_path), QUORATE_MASTER_SUFFIX="-r5"))
    assert out.returncode == 0, out.stderr
    assert "Quorate-2.0-Master-x86_64-aarch64-r5.iso, volume Quorate-2-Master-r5" in out.stdout
    for arch in ("x86_64", "aarch64"):
        for base in ("fedora", "el"):
            assert f"/{arch}/{base}" in out.stdout
    assert out.stdout.count("fips=1") == 4                                   # the DOD entries of both architectures
    assert "nvidia-drm.modeset=1" in out.stdout                               # the GB10's arguments on aarch64
    bad = subprocess.run(["bash", str(ROOT / "build/master.sh"), "--arch", "both", "--dry-run"], capture_output=True,
                         text=True, env=dict(os.environ, QUORATE_OUT=str(tmp_path),
                                             QUORATE_MASTER_SUFFIX="-a-suffix-far-too-long-for-it"))
    assert bad.returncode != 0 and "longer than 32" in bad.stderr


def test_the_master_nests_every_installer_and_points_its_kickstarts_at_the_stick():
    master = (ROOT / "build/master.sh").read_text()
    # GRUB: one grub.cfg for every GRUB that reads it; the CPU picks the menu; kernels from inside each installer
    assert 'if [ "$grub_cpu" = "arm64" ]; then' in master and "loopback $(loopname" in master
    assert "linux ($loop)/images/pxeboot/vmlinuz inst.stage2=$iso" in master
    assert 'iso="hd:LABEL=$VOLID:/$a/$base/installer.iso"' in master
    # every entry: an updates image (identity + the hardware fixes) and no GPT root auto-discovery
    assert "inst.updates=hd:LABEL=$VOLID:/$a/$base/updates/$upd.img" in master
    assert 'NOAUTO="rd.systemd.gpt_auto=0 systemd.gpt_auto=0"' in master
    assert "build/hardware-updates.sh" in master and "/usr/share/quorate/installer-updates/" in master
    # the kickstarts read the stick (/run/install/isodir/<arch>/<base>), never the nested installer's own tree
    assert 's|/run/install/repo\\b|/run/install/isodir/$a/$base|g' in master
    assert "a medium path was not moved to this installer's folder" in master
    # both architectures' shim and GRUB on one EFI system partition
    assert "esp_of" in master and "BOOTX64.EFI and BOOTAA64.EFI" in master
    # CIPHER: only in the EL repository the DOD entries install from, and only with a real kit; marked SEVA-only
    assert "the CIPHER package is in a consumer repository" in master and "holds no CIPHER kit" in master
    assert "SEVA-INNOVATIONS-ONLY.txt" in master
    # firmware from the base's own repositories, signatures checked
    assert "signature check failed" in master and "repo --name=quorate-firmware" in master

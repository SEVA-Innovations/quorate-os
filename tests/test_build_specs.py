"""Tests for the RPM specs and the per-spec source convention (blueprint 3.8a): python3 -m pytest tests/

Every spec in rpms/ names its sources on its first line; the build tars them and builds every spec on both bases.
No rpmbuild needed: these read the specs and run the tarring."""
import importlib.machinery
import importlib.util
import re
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPECS = sorted((ROOT / "rpms").glob("*.spec"))


def load(path: Path, name: str):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


ed = load(ROOT / "build/editions.py", "quorate_editions_specs")


@pytest.mark.parametrize("spec", SPECS, ids=lambda p: p.name)
def test_every_spec_names_its_sources_on_the_first_line(spec):
    paths = ed.spec_sources(spec)
    assert paths
    text = spec.read_text()
    assert re.search(rf"^Source0:\s+({re.escape(spec.stem)}|%\{{name\}})-src\.tar$", text, re.M)
    assert "%setup -q -c -T" in text and "tar -xf %{SOURCE0}" in text
    assert any((ROOT / p).exists() for p in paths)


def test_the_source_line_is_checked(tmp_path):
    bad = tmp_path / "x.spec"
    bad.write_text("Name: x\n")
    with pytest.raises(ed.EditionError, match="first line"):
        ed.spec_sources(bad)
    bad.write_text("# quorate-source: ../etc\nName: x\n")
    with pytest.raises(ed.EditionError, match="relative"):
        ed.spec_sources(bad)
    bad.write_text("# quorate-source: does/not/exist\n")
    with pytest.raises(ed.EditionError, match="none of its source paths exist"):
        ed.spec_tar(bad, tmp_path / "SOURCES")


def test_spec_tar_packs_the_paths_from_the_repository_root(tmp_path):
    root = tmp_path / "repo"
    (root / "src/quorate/modules/__pycache__").mkdir(parents=True)
    (root / "src/quorate/__init__.py").write_text("")
    (root / "src/quorate/modules/network.py").write_text("x = 1\n")
    (root / "src/quorate/modules/__pycache__/network.cpython-314.pyc").write_bytes(b"junk")
    (root / "src/files/etc").mkdir(parents=True)
    (root / "src/files/etc/a.conf").write_text("a\n")
    spec = root / "rpms/demo.spec"
    spec.parent.mkdir()
    spec.write_text("# quorate-source: src/quorate, src/files,src/not-yet\nName: demo\n")
    target, missing = ed.spec_tar(spec, tmp_path / "SOURCES", root=root)
    assert target == tmp_path / "SOURCES/demo-src.tar" and missing == ["src/not-yet"]
    with tarfile.open(target) as tar:
        names = set(tar.getnames())
        assert {"src/quorate/__init__.py", "src/quorate/modules/network.py", "src/files/etc/a.conf"} <= names
        assert not [n for n in names if "__pycache__" in n or n.endswith(".pyc")]
        assert {m.uid for m in tar.getmembers()} == {0}


# ------------------------------------------------------------------------------------------------ quorate-os
def test_quorate_os_packages_the_python_package_generically():
    spec = (ROOT / "rpms/quorate-os.spec").read_text()
    assert ed.spec_sources(ROOT / "rpms/quorate-os.spec")[0] == "src/quorate"
    assert "%global pydir %{_prefix}/lib/quorate/python" in spec
    assert "cp -a src/quorate %{buildroot}%{pydir}/quorate" in spec       # whatever files A1 puts there
    assert "python3 -m compileall" in spec                               # must compile on EL 9's Python 3.9 too
    assert "%files -f %{_builddir}/quorate-os.files" in spec            # file list made from what is installed
    for keep in ("cp -a src/stacks %{buildroot}%{_datadir}/quorate/stacks",
                 "cp -a src/cockpit/quorate %{buildroot}%{_datadir}/cockpit/quorate", "cp -a src/files/. %{buildroot}/"):
        assert keep in spec


def test_quorate_os_pulls_tailscale_only_on_fedora():
    spec = (ROOT / "rpms/quorate-os.spec").read_text()
    block = re.search(r"^%if !0%\{\?rhel\}\n(.*?)^%endif", spec, re.M | re.S).group(1)
    assert "Requires:       tailscale" in block
    outside = spec.replace(block, "")
    assert not re.search(r"^Requires:.*tailscale", outside, re.M)
    assert "download.docker.com/linux/rhel/" in spec                     # Docker's RHEL repository on EL


# ------------------------------------------------------------------------------------------- quorate-release
def subpackages(spec_text, rhel: bool):
    """The %package names in the %if 0%{?rhel} branch (rhel) or the %else branch."""
    m = re.search(r"^%if 0%\{\?rhel\}\n(%package .*?)^%else\n(.*?)^%endif", spec_text, re.M | re.S)
    part = m.group(1) if rhel else m.group(2)
    return re.findall(r"^%package (\S+)", part, re.M)


def test_one_identity_subpackage_per_edition_of_each_base():
    spec = (ROOT / "rpms/quorate-release.spec").read_text()
    by_base = {"el": [], "fedora": []}
    for e in ed.editions():
        by_base[ed.load_edition(e)["base"]].append(e)
    assert sorted(subpackages(spec, True)) == sorted(by_base["el"])
    assert sorted(subpackages(spec, False)) == sorted(by_base["fedora"])
    for e in ed.editions():
        assert f"%post {e} -p <lua>" in spec and f'posix.symlink("os-release.d/os-release-{e}"' in spec
        assert f"%files {e}\n%{{_prefix}}/lib/os-release.d/os-release-{e}" in spec
    assert spec.count("Conflicts:      quorate-release-identity") == 4


def test_the_el_release_package_replaces_the_vendors():
    spec = (ROOT / "rpms/quorate-release.spec").read_text()
    el = re.search(r"^Requires:       quorate-release-identity.*?\n%if 0%\{\?rhel\}\n(.*?)^%else", spec, re.M | re.S).group(1)
    for provide in ("system-release = %{el_vendor_version}", "system-release(releasever) = %{rhel}",
                    "redhat-release = %{el_vendor_version}", "redhat-release-eula", "base-module(platform:el%{rhel})"):
        assert f"Provides:       {provide}" in el
    for pkg in ("release", "repos", "gpg-keys"):
        assert f"Obsoletes:      %{{el_vendor}}-{pkg} < 100" in el
    assert "efi_dir = @@EFI_DIR@@" in (ROOT / "src/release/el/anaconda-product.conf").read_text()
    assert "grep -v '^enable tailscaled'" in spec                        # no Tailscale preset on DOD editions
    assert "vendor names left in quorate-release" in spec


def test_os_release_templates():
    fedora = (ROOT / "src/release/os-release").read_text()
    el = (ROOT / "src/release/el/os-release").read_text()
    for text, like in ((fedora, "ID_LIKE=fedora"), (el, 'ID_LIKE="rhel centos fedora"')):
        assert 'NAME="Quorate OS"' in text and "ID=quorate" in text and like in text
        assert "VARIANT_ID=@@EDITION@@" in text and "QUORATE_EDITION=@@EDITION@@" in text
        assert not re.search(r"alma|rocky|red hat", text, re.I)        # no vendor marks in the identity
    assert 'PLATFORM_ID="platform:el@@BASE_MAJOR@@"' in el and 'VERSION_ID="@@BASE_VERSION@@"' in el


def test_bases_yaml_values_reach_the_build():
    inside = (ROOT / "build/inside.sh").read_text()
    for define in ("el_vendor $VENDOR", "el_vendor_version $VENDOR_VERSION", "el_anaconda_product $ANACONDA_PRODUCT",
                   "el_efi_dir $EFI_DIR", "quorate_version $QUORATE_VERSION"):
        assert f'--define "{define}"' in inside
    assert 'for spec in "$ROOT"/rpms/*.spec' in inside and "spec-tar" in inside

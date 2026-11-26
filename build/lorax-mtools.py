#!/usr/bin/python3
"""Container builds only: make lorax/mkefiboot write the EFI boot image (FAT) with mtools instead of a loop mount.

Some build hosts (CI sandboxes, VMs with minimal kernels) cannot loop-mount vfat. The image is the same either way:
mkfs.fat formats a file of the size lorax asks for, and mcopy copies the files in. Applied by build/inside.sh to the
throwaway build container (QUORATE_IN_CONTAINER=1); never to a Fedora machine's own lorax.
"""
import pathlib
import pylorax.imgutils as iu

MARK = "# quorate: mtools mkfsimage"
PATCH = '''

''' + MARK + '''
_quorate_orig_mkfsimage = mkfsimage


def mkfsimage(fstype, rootdir, outfile, size=None, mkfsargs=None, mountargs="", graft=None):
    if fstype not in ("msdos", "vfat"):
        return _quorate_orig_mkfsimage(fstype, rootdir, outfile, size, mkfsargs, mountargs, graft)
    import shutil
    import subprocess
    import tempfile
    graft = graft or {}
    if not size:
        size = estimate_size(rootdir, graft, fstype)
    stage = tempfile.mkdtemp(prefix="quorate-fat.")
    try:
        if rootdir:
            copytree(rootdir, stage, False)
        do_grafts(graft, stage, False)
        with open(outfile, "wb") as fh:
            fh.truncate(size)
        runcmd(["mkfs.fat"] + list(mkfsargs or []) + [outfile])
        entries = [str(p) for p in pathlib.Path(stage).iterdir()]
        if entries:
            env = dict(os.environ, MTOOLS_SKIP_CHECK="1")
            subprocess.run(["mcopy", "-s", "-p", "-Q", "-i", outfile] + entries + ["::/"], check=True, env=env)
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    runcmd(["sync"])
'''

path = pathlib.Path(iu.__file__)
text = path.read_text()
if MARK not in text:
    if "import pathlib" not in text:
        text = "import pathlib\n" + text
    path.write_text(text + PATCH)
    for pyc in path.parent.glob("__pycache__/imgutils.*.pyc"):
        pyc.unlink()
    print(f"patched {path}: FAT images via mtools")

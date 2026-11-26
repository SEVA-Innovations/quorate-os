# The CIPHER kit in Quorate

`quorate-cipher` (rpms/quorate-cipher.spec) installs the CIPHER release zip that is in `src/cipher/kit/` at build
time to `/usr/share/quorate/cipher/`. The cipher module (`src/quorate/modules/cipher.py`) installs it into
`/srv/cipher` at the first setup and runs it with CIPHER's own scripts.

CIPHER is SEVA Innovations' proprietary software. The zip is never committed (`src/cipher/kit/.gitignore`), and an
image with this package in it is for SEVA Innovations' own use: do not publish it.

    build/cipher-images.sh --kit /path/to/CIPHER-0.20.1.zip --no-images    # just the kit, for an online image
    build/cipher-images.sh --kit /path/to/CIPHER-0.20.1.zip --arch x86_64  # the kit and CIPHER's images (offline)

Without a kit the package still builds (so builds without CIPHER keep working) and holds only this file; the
Control Center then asks for a kit. See docs/decisions/cipher.md.

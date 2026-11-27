# Updates: Quorate from GitHub, or from a stick (quorate-update)

Jim, 26 Nov: "add the option to just update the current version and have the [dnf] update direct to the github
from now on". An installed Quorate gets new Quorate packages without a reinstall: from the Quorate repository on
GitHub when it is online, or from a Quorate stick.

## How it works

* **The packages branch.** Every release, `build/release-packages.sh --commit` takes the Quorate packages the
  builds made (`out/repos/<base tag>-<arch>/all-rpms`) and makes them the only content of the branch `packages`
  in this repository: one dnf repository per base and architecture (`fedora45-x86_64`, `el10-x86_64`, and the
  aarch64 ones when built) plus `editions/<edition>.txt`, the packages each edition installs. One commit, no history:
  each release replaces the last (`git push --force origin packages`), so old packages do not pile up in the
  repository. CIPHER's kit package (SEVA's proprietary software) never goes there.
* **quorate-update** (in quorate-os; `/usr/sbin/quorate-update`, code in `src/quorate/update.py`):
  * `sudo quorate-update`: fetches the branch (shallow, into `/var/lib/quorate/update/packages`), points
    `/etc/yum.repos.d/quorate-update.repo` at this machine's repository, installs the packages the edition gained
    since it was installed (from `editions/<edition>.txt`), then `dnf upgrade --refresh` (Quorate's packages and,
    when online, the base's own updates - what Jim knows as apt-get update/upgrade).
  * `quorate-update.timer` (daily, every edition) runs `quorate-update --check --quiet`: fetch only, never
    installs. After it, a plain `sudo dnf upgrade` installs what it fetched.
  * `sudo quorate-update --from media [FOLDER]`: this once from a Quorate stick: the Master r5
    (`<arch>/<fedora|el>/quorate-repo`), the Master r1-r4 (`quorate-repo-<base tag>`) or an edition image
    (`quorate-repo`); a plugged-in stick that is not mounted is mounted read-only by its label. The edition's
    package list comes from the stick's kickstart. Nothing is downloaded from GitHub; base packages come from the
    base's mirrors when online (repositories that cannot be reached are skipped).
  * `sudo quorate-update --token`: the repository is private, so machines need a **read-only** token: GitHub,
    Settings, Developer settings, Fine-grained tokens, resource owner SEVA-Innovations, only this repository,
    permission Contents: Read-only. Stored in `/etc/quorate/update-token` (0600). git gets it as an HTTP header in
    its environment, never on a command line.
  * `--source github|media|off` changes `SOURCE` in `/etc/quorate/update.conf`; `--status [--json]`.
* **Release numbers.** Every package's Release is `1.<UTC time of the commit built>` (`QUORATE_RELEASE`, set by
  build.sh; the build's own time when the tree has uncommitted changes), so each release is newer than the last
  and than the 2.0.0-1 packages of the Masters r1-r4 (`1.el10` < `1.20261127040000.el10`). Build every base of a
  release from the same commit.

## Choices

* **Built packages on a branch, not built on each machine.** Building from source on every machine would put
  compilers, Qt development packages (the DOD banner) and librsvg on every server, and a DOD system with a compiler
  is a configuration-management finding. GitHub Actions is not available to the organisation (billing), so the
  packages are built with the release, where the ISO is built, and pushed with it.
* **Unsigned, like the media.** Quorate's own repositories on the media were already `gpgcheck=0`; the branch is
  the same packages, fetched over HTTPS with a token. Signing (a SEVA release key, `gpgcheck=1`) is the next step
  for DOD (NIST 800-171 3.4.8/3.14.1 evidence); it needs a key Jim creates and keeps.
* **DOD.** The channel is the same on every edition (Jim tests DOD Desktop on the 495 Max). An accredited, air-gapped
  DOD system sets `SOURCE=media` or `off` and takes updates from a stick that went through its media process.
* **CIPHER** stays on its own path (stick or the Control Center's kit upload): `excludepkgs=quorate-cipher` in the
  GitHub repository file, and the branch never carries it.

## Not done yet

* A Control Center page for updates (today: the command and the timer).
* Signed packages.
* The aarch64 repositories on the branch (they need the emulated aarch64 builds).

# Quorate packages

Quorate 2.0.0-1.20261130233428, built from `e2437c8` (branch main). One dnf repository per base and architecture
(`fedora45-*`: the consumer editions; `el10-*`: the DOD editions), with `editions/<edition>.txt`: the packages
each edition installs. Installed Quorate machines fetch this branch with `quorate-update` (daily check:
quorate-update.timer) and upgrade from it with `sudo quorate-update` or `sudo dnf upgrade`.

This branch is made by `build/release-packages.sh --commit` and replaced at every release (no history). CIPHER's
kit package is never here: CIPHER comes from a Quorate stick or the Control Center's kit upload.

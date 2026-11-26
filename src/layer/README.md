# The Quorate layer for DGX OS (GB10)

Quorate on top of the system NVIDIA ships on the DGX Spark and the other GB10 machines (DGX OS 7, Ubuntu 24.04,
arm64). Nothing is wiped: DGX OS keeps its kernel, NVIDIA driver, CUDA, Docker and container toolkit. You get the
Quorate Control Center (Cockpit > Quorate), the setup engine, the app stacks and the gateway (every app at
`https://<app>.<domain>`, with this machine's own certificates).

This is the supported way to run Quorate on a GB10. The other way, a Quorate installer for aarch64 with NVIDIA's
kernel (`build/aarch64/`), wipes the machine and is experimental.

## Before you start

* A machine with DGX OS 7 (any GB10 box: DGX Spark, ASUS Ascent GX10, Dell Pro Max with GB10, ...), signed in as
  your normal DGX OS user (the one in the `sudo` group).
* The internet, for the Ubuntu packages (Cockpit, nginx) and, for Quorate Server, Tailscale.
* If CIPHER runs on the machine: pick a quiet moment. The layer finds it and moves it behind the Quorate gateway,
  with a copy of its settings and automatic rollback; `--keep-cipher-port` leaves it exactly as it is (see below).

## Install

Copy `quorate-layer_2.0.0_all.deb` to the machine, then:

```
sudo apt install ./quorate-layer_2.0.0_all.deb          # only puts files in place; changes nothing else
sudo quorate-layer install --edition consumer-server --dry-run    # shows every change, makes none
sudo quorate-layer install --edition consumer-server               # asks once, then does it
```

Use `--edition dod-server` for Quorate DOD Server. Then open `https://<the machine's address>:9090` in a browser,
sign in with your DGX OS user and pick **Quorate** to finish the setup.

What `install` does:

* Installs Cockpit, nginx, openssl and a few tools from Ubuntu (Tailscale from Tailscale's own repository, Quorate
  Server only). Every install is simulated first: if apt would remove anything, or touch the kernel, the NVIDIA
  driver, CUDA, Docker or the network-card drivers, it stops and changes nothing. It never upgrades the system.
* Writes `/etc/quorate/edition` and `/etc/quorate/layer.json` (what it did, so `uninstall` can take it back), gives
  Cockpit's sign-in page the Quorate look (`/etc/cockpit/branding`), switches nginx's default site off, starts
  Quorate Heal (every 2 minutes).
* Firewall: if ufw is on, it opens the Control Center (9090) and the gateway's ports. If ufw is off, it stays off.

What it never touches: DGX OS's kernel and NVIDIA packages, Docker's settings (`/etc/docker`), the network settings,
the hostname, and CIPHER with `--keep-cipher-port` (below).

## If CIPHER runs on this machine

By default (Jim's decision, 26 Nov 2026) the layer takes the existing CIPHER over: it puts CIPHER behind the gateway
(`https://cipher.<domain>`, one certificate for everything). See what it would do first:

```
sudo quorate-layer install --edition consumer-server --dry-run        # the adoption plan, nothing changed
sudo quorate-layer install --edition consumer-server
```

That copies CIPHER's `.env` (to `<cipher>/backups/` and `/var/lib/quorate/layer/`), sets
`CIPHER_HTTP_PORT=127.0.0.1:8190` (CIPHER's own setting), restarts CIPHER with its own script, and waits until it
answers there. Then the gateway takes ports 80/443 and also answers for the machine's plain address with CIPHER, so
`http://<machine>/` keeps working for the people who use it. If CIPHER does not come back, or the gateway does not
start, everything is put back as it was by itself (the old `.env`, byte for byte) and CIPHER is started again; the
rest of the layer stays installed and the next `install` tries again. If CIPHER does not answer when you install,
it is left as it is (a warning says so). CIPHER is restarted once (about a minute).

To leave CIPHER exactly as it is (its folder, settings and containers not changed, started or stopped):

```
sudo quorate-layer install --edition consumer-server --keep-cipher-port
```

CIPHER then keeps port 80; the Quorate gateway uses 443 only (8443 if CIPHER uses 443 too), and the CA certificate for
phones and laptops is at `https://<machine>/quorate-ca.crt`. Either way Quorate Heal leaves CIPHER's containers alone
(CIPHER has its own self-repair). `--adopt-cipher` insists on the move (an error when there is no CIPHER).

## Check and remove

```
quorate-layer status                       # what is installed and running (--json for details)
sudo quorate-layer uninstall               # takes the layer off; CIPHER goes back on its own ports if it was moved
sudo quorate-layer uninstall --remove-packages   # also removes the packages the layer installed
sudo apt remove quorate-layer              # then the files
```

`uninstall` keeps Quorate's data (`/etc/quorate`: settings, secrets, certificates) unless you add `--purge`. Apps
you set up in the Control Center keep running until you switch them off there.

## Good to know

* The DOD edition on DGX OS gives you the DOD apps, groups and FIPS-only TLS in the gateway, but DGX OS itself is not
  in FIPS mode and its crypto is not FIPS-validated. Do not rely on it for CUI.
* NVIDIA supports DGX OS on these machines; the layer changes nothing NVIDIA ships, so DGX OS updates (Software
  Updater, DGX Dashboard) keep working as before. Quorate's Updates page does not manage DGX OS's updates.
* Everything was built and tested in Ubuntu 24.04 containers (amd64, and arm64 under emulation), not on a real
  GB10 yet. Try `--dry-run` first.

#!/bin/bash
# Quorate hardware (quorate-hardware): USB4 / Thunderbolt in the initramfs, so a system installed on a USB4 NVMe
# enclosure finds its disk. Linux's USB4 connection manager resets the host router at start (thunderbolt.host_reset,
# on by default), so the PCIe tunnel the firmware booted from is torn down and the enclosure comes back as a new
# device that someone has to authorize before its NVMe disk appears: the same udev rule and helper as on the
# running system do it here, with the same policy (/etc/quorate/hardware.conf, copied in).
#   Fedora 45: the thunderbolt driver is a module (CONFIG_USB4=m): it goes in.
#   EL 10: it is built into the kernel (CONFIG_USB4=y): instmods skips built-in modules without an error.
# Nothing here touches FIPS: the fips dracut module and boot= keep working as they are.

check() {
    # Always, host-only images too: a Quorate disk moved into a USB4 enclosure later still starts, and the cost is
    # a rule, two small scripts and (Fedora) the thunderbolt module.
    return 0
}

depends() {
    echo udev-rules
    return 0
}

installkernel() {
    hostonly='' instmods thunderbolt
}

install() {
    inst_rules 90-quorate-usb4.rules
    inst_script /usr/libexec/quorate/quorate-usb4-authorize
    inst_simple /usr/lib/quorate/hardware/quorate-hw-lib.sh
    [[ -f /etc/quorate/hardware.conf ]] && inst_simple /etc/quorate/hardware.conf
    [[ -f /etc/quorate/edition ]] && inst_simple /etc/quorate/edition
    inst_multiple cat mkdir
}

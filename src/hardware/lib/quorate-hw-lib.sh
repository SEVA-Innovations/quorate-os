# Quorate hardware (quorate-hardware): what quorate-usb4-authorize and quorate-hw-power share. POSIX sh, no tools
# beyond the shell, cat and mkdir: it also runs in the initramfs (dracut module 90quorate-usb4) and in the
# installer. Decisions: docs/decisions/hardware.md.
#
# Settings: /etc/quorate/hardware.conf (KEY=value; "auto" or missing = Quorate's default for this edition).
# QUORATE_HW_ROOT (tests) puts every path under another folder; QUORATE_HW_KMSG replaces /dev/kmsg.

QHW_ROOT=${QUORATE_HW_ROOT:-}
QHW_CONF=$QHW_ROOT/etc/quorate/hardware.conf
QHW_KMSG=${QUORATE_HW_KMSG:-/dev/kmsg}

# qhw_trim TEXT: without surrounding blanks and quotes
qhw_trim() {
    _t=$1
    while :; do case $_t in *" "|*"	") _t=${_t%?} ;; *) break ;; esac; done
    while :; do case $_t in " "*|"	"*) _t=${_t#?} ;; *) break ;; esac; done
    case $_t in
        \"*\") _t=${_t#\"}; _t=${_t%\"} ;;
        \'*\') _t=${_t#\'}; _t=${_t%\'} ;;
    esac
    printf '%s\n' "$_t"
}

# qhw_conf KEY DEFAULT: the value of KEY in hardware.conf (the last one wins), else DEFAULT
qhw_conf() {
    _key=$1
    _val=$2
    if [ -r "$QHW_CONF" ]; then
        while IFS= read -r _line || [ -n "$_line" ]; do
            _line=$(qhw_trim "$_line")
            case $_line in
                "#"*) ;;
                "$_key="*|"$_key "*=*|"$_key	"*=*)
                    _v=${_line#*=}
                    _v=${_v%%#*}
                    _v=$(qhw_trim "$_v")
                    [ -n "$_v" ] && _val=$_v
                    ;;
            esac
        done < "$QHW_CONF"
    fi
    printf '%s\n' "$_val"
}

# qhw_read FILE: its first line (empty when missing)
qhw_read() {
    _r=
    [ -r "$1" ] && IFS= read -r _r < "$1"
    printf '%s\n' "$_r"
}

# qhw_installer: true in the installer (lorax writes /.buildstamp into the installer's runtime and its initramfs;
# the boot line has inst.stage2= or inst.repo=)
qhw_installer() {
    [ -e "$QHW_ROOT/.buildstamp" ] && return 0
    _cmd=$(qhw_read "$QHW_ROOT/proc/cmdline")
    case " $_cmd " in
        *" inst.stage2="*|*" inst.repo="*) return 0 ;;
    esac
    return 1
}

# qhw_os KEY: a value from os-release (the initramfs has initrd-release behind /etc/os-release)
qhw_os() {
    _o=
    for _f in "$QHW_ROOT/etc/os-release" "$QHW_ROOT/usr/lib/os-release"; do
        [ -r "$_f" ] || continue
        while IFS= read -r _line || [ -n "$_line" ]; do
            case $_line in "$1="*) _o=$(qhw_trim "${_line#*=}") ;; esac
        done < "$_f"
        break
    done
    printf '%s\n' "$_o"
}

# qhw_base: fedora | el | unknown
qhw_base() {
    _like=" $(qhw_os ID_LIKE) $(qhw_os ID) "
    case $_like in
        *" rhel "*|*" centos "*|*" almalinux "*|*" rocky "*) echo el ;;
        *" fedora "*) echo fedora ;;
        *) echo unknown ;;
    esac
}

# qhw_edition: the Quorate edition id (/etc/quorate/edition, else os-release VARIANT_ID), or empty
qhw_edition() {
    _e=$(qhw_trim "$(qhw_read "$QHW_ROOT/etc/quorate/edition")")
    [ -n "$_e" ] || _e=$(qhw_os VARIANT_ID)
    case $_e in
        consumer-server|consumer-desktop|dod-server|dod-desktop) echo "$_e" ;;
        *) echo "" ;;
    esac
}

# qhw_family: dod | consumer (installer: by its base; installed: by the edition, else by the base)
qhw_family() {
    if ! qhw_installer; then
        case $(qhw_edition) in
            dod-*) echo dod; return ;;
            consumer-*) echo consumer; return ;;
        esac
    fi
    if [ "$(qhw_base)" = el ]; then echo dod; else echo consumer; fi
}

# qhw_usb4_policy: all | protected | manual (USB4_AUTHORIZE, "auto": consumer all, DOD protected)
qhw_usb4_policy() {
    _p=$(qhw_conf USB4_AUTHORIZE auto)
    case $_p in
        all|protected|manual) echo "$_p" ;;
        *) if [ "$(qhw_family)" = dod ]; then echo protected; else echo all; fi ;;
    esac
}

# qhw_sleep_policy: allow | never, and why (SLEEP; "auto": the installer and the server editions never sleep)
qhw_sleep_policy() {
    _s=$(qhw_conf SLEEP auto)
    case $_s in
        allow|never) echo "$_s set in /etc/quorate/hardware.conf"; return ;;
    esac
    if qhw_installer; then
        echo "never the installer (suspending in the middle of an install can lose its USB stick)"
        return
    fi
    case $(qhw_edition) in
        *-server) echo "never $(qhw_edition) (a server stays awake)" ;;
        *-desktop) echo "allow $(qhw_edition)" ;;
        *) echo "allow no Quorate edition found" ;;
    esac
}

# qhw_log LEVEL TAG TEXT: to the kernel log (journal; also works in the initramfs) and to stderr
qhw_log() {
    printf '<%s>%s: %s\n' "$1" "$2" "$3" >> "$QHW_KMSG" 2>/dev/null || :
    printf '%s: %s\n' "$2" "$3" >&2
}

# qhw_event FILE TEXT: one line in /run/quorate/hardware/FILE (what the report and the Control Center show)
qhw_event() {
    _d=$QHW_ROOT/run/quorate/hardware
    [ -d "$_d" ] || mkdir -p "$_d" 2>/dev/null || return 0
    printf '%s\n' "$2" >> "$_d/$1" 2>/dev/null || :
}

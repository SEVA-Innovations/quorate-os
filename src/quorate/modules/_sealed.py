"""The DOD editions' device vault: a sealed store kept by this server's own OpenSSL (the FIPS provider in FIPS mode).

Each secret is one CMS AuthEnvelopedData file (RFC 5083): AES-256-GCM for the content, its key wrapped with
RSA-OAEP-SHA-256 for this server's vault key (RSA 3072). Everything goes through the `openssl` command, so in FIPS
mode only the system's FIPS module does the cryptography (the validated one with the "validated" EL stream). The
plain text only ever travels on stdin/stdout, never on a command line or in a temporary file.

  /etc/quorate/vault/sealed.key   private key, root 0600 in a 0700 folder (on an encrypted disk: S4)
  /etc/quorate/vault/sealed.crt   the matching certificate (writing needs only this)
  /var/lib/quorate/vault/sealed/<id>.cms
  /var/lib/quorate/vault/escrow.p8   the key again, encrypted with the recovery key (PBES2, AES-256, 600 000
                                      PBKDF2-SHA-256 rounds), for backups: shown once in the Control Center
"""

from __future__ import annotations

import re
from typing import Any

from quorate.errors import SetupError

KEY_DIR = "/etc/quorate/vault"
KEY = f"{KEY_DIR}/sealed.key"
CERT = f"{KEY_DIR}/sealed.crt"
DATA_DIR = "/var/lib/quorate/vault/sealed"
ESCROW = "/var/lib/quorate/vault/escrow.p8"
ID = re.compile(r"^[a-z0-9][a-z0-9-]{3,63}$")


class SealedStore:
    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx

    def p(self, path: str) -> str:
        return str(self.ctx.path(path))

    def ready(self) -> bool:
        return self.ctx.exists(KEY) and self.ctx.exists(CERT)

    def ensure_key(self) -> bool:
        """This server's vault key, made once. True when it was made now."""
        ctx = self.ctx
        if self.ready():
            return False
        if ctx.which("openssl") is None:
            raise SetupError("openssl is not installed, so the device vault cannot seal anything.")
        ctx.mkdir(KEY_DIR, 0o700)
        ctx.mkdir(DATA_DIR, 0o700)
        proc = ctx.run(["openssl", "req", "-x509", "-newkey", "rsa:3072", "-sha384", "-nodes", "-days", "36500",
                        "-subj", "/O=Quorate/CN=Quorate device vault", "-addext", "keyUsage=critical,keyEncipherment",
                        "-keyout", self.p(KEY), "-out", self.p(CERT)], check=False, timeout=120)
        if proc.returncode != 0:
            raise SetupError("Could not make the device vault's key (openssl: "
                             f"{(proc.stderr or '').strip().splitlines()[-1:] or proc.returncode}).")
        for path, mode in ((KEY, 0o600), (CERT, 0o644)):
            if ctx.exists(path):
                ctx.path(path).chmod(mode)
        return True

    def _file(self, item_id: str) -> str:
        if not ID.match(item_id or ""):
            raise SetupError("That is not a device vault item (a bug in Quorate).")
        return f"{DATA_DIR}/{item_id}.cms"

    def seal(self, item_id: str, plain: str) -> None:
        ctx = self.ctx
        if not self.ready():
            raise SetupError("The device vault has no key yet: press Apply in Setup (Device vault).")
        ctx.mkdir(DATA_DIR, 0o700)
        target = self._file(item_id)
        proc = ctx.run(["openssl", "cms", "-encrypt", "-aes-256-gcm", "-recip", self.p(CERT),
                        "-keyopt", "rsa_padding_mode:oaep", "-keyopt", "rsa_oaep_md:sha256",
                        "-keyopt", "rsa_mgf1_md:sha256", "-outform", "PEM", "-out", self.p(target)],
                       input=plain, check=False, timeout=60)
        if proc.returncode != 0:
            ctx.remove(target)
            raise SetupError("The device vault could not seal the password (openssl cms failed).")
        if ctx.exists(target):
            ctx.path(target).chmod(0o600)

    def unseal(self, item_id: str) -> str:
        ctx = self.ctx
        target = self._file(item_id)
        if not ctx.exists(target):
            raise SetupError("That password is not in the device vault any more.")
        proc = ctx.run(["openssl", "cms", "-decrypt", "-inform", "PEM", "-in", self.p(target),
                        "-inkey", self.p(KEY), "-recip", self.p(CERT)], check=False, timeout=60)
        if proc.returncode != 0:
            raise SetupError("The device vault could not open that password (wrong key or damaged file).")
        return proc.stdout

    def remove(self, item_id: str) -> bool:
        return self.ctx.remove(self._file(item_id))

    def escrow(self, passphrase: str) -> None:
        """The private key again, encrypted with a recovery key, next to the sealed files (so a backup of
        /var/lib/quorate/vault and the recovery key bring the vault back on a new server)."""
        ctx = self.ctx
        proc = ctx.run(["openssl", "pkcs8", "-topk8", "-v2", "aes-256-cbc", "-v2prf", "hmacWithSHA256",
                        "-iter", "600000", "-in", self.p(KEY), "-passout", "stdin", "-out", self.p(ESCROW)],
                       input=passphrase + "\n", check=False, timeout=120)
        if proc.returncode != 0:
            raise SetupError("Could not write the vault's recovery copy (openssl pkcs8 failed).")
        if ctx.exists(ESCROW):
            ctx.path(ESCROW).chmod(0o600)

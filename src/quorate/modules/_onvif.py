"""Setting the vault's generated account on an ONVIF camera (CIPHER's cameras speak ONVIF).

The administrator gives the camera's current admin credentials once; Quorate then calls the camera's device service
(ONVIF Core, tds) with a WS-Security UsernameToken (password digest: SHA-1 of nonce + created + password, as the
ONVIF specification requires): CreateUsers for the new account (SetUser when it is there), then GetDeviceInformation
signed in as the new account to check it works. The old account is left alone: switching it off is the
administrator's step, once the new one is in the vault.

Over plain HTTP the new password crosses the network unencrypted (ONVIF puts it in the message body), so DOD
editions refuse http:// cameras and consumer editions warn.
"""

from __future__ import annotations

import base64
import hashlib
import os
import re
import time
from typing import Any
from xml.sax.saxutils import escape

from quorate.errors import SetupError

NS = {"s": "http://www.w3.org/2003/05/soap-envelope",
      "tds": "http://www.onvif.org/ver10/device/wsdl", "tt": "http://www.onvif.org/ver10/schema",
      "wsse": "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd",
      "wsu": "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd"}
DIGEST = ("http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0"
          "#PasswordDigest")
B64 = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-soap-message-security-1.0#Base64Binary"


def security_header(username: str, password: str, nonce: bytes | None = None, created: str | None = None) -> str:
    nonce = nonce if nonce is not None else os.urandom(16)
    created = created or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    digest = base64.b64encode(hashlib.sha1(nonce + created.encode() + password.encode()).digest()).decode()
    return (f'<wsse:Security xmlns:wsse="{NS["wsse"]}" xmlns:wsu="{NS["wsu"]}" s:mustUnderstand="1">'
            f"<wsse:UsernameToken><wsse:Username>{escape(username)}</wsse:Username>"
            f'<wsse:Password Type="{DIGEST}">{digest}</wsse:Password>'
            f'<wsse:Nonce EncodingType="{B64}">{base64.b64encode(nonce).decode()}</wsse:Nonce>'
            f"<wsu:Created>{created}</wsu:Created></wsse:UsernameToken></wsse:Security>")


def envelope(body: str, username: str, password: str) -> bytes:
    return (f'<?xml version="1.0" encoding="UTF-8"?><s:Envelope xmlns:s="{NS["s"]}" xmlns:tds="{NS["tds"]}" '
            f'xmlns:tt="{NS["tt"]}"><s:Header>{security_header(username, password)}</s:Header>'
            f"<s:Body>{body}</s:Body></s:Envelope>").encode()


def user_xml(tag: str, username: str, password: str, level: str = "Administrator") -> str:
    return (f"<tds:{tag}><tds:User><tt:Username>{escape(username)}</tt:Username>"
            f"<tt:Password>{escape(password)}</tt:Password><tt:UserLevel>{level}</tt:UserLevel>"
            f"</tds:User></tds:{tag}>")


def device_url(address: str, https: bool) -> str:
    address = (address or "").strip()
    if re.match(r"^https?://", address):
        return address.rstrip("/") + ("" if "/onvif/" in address else "/onvif/device_service")
    if not re.match(r"^[A-Za-z0-9.\-\[\]:]+$", address):
        raise SetupError("Camera address: a name or IP address (optionally :port), or a full ONVIF URL.")
    return f"{'https' if https else 'http'}://{address}/onvif/device_service"


class Camera:
    def __init__(self, url: str, transport: Any = None, timeout: float = 15) -> None:
        from quorate.modules._keycloak import urllib_transport
        self.url = url
        self.transport = transport or _insecure_ok_transport(urllib_transport)
        self.timeout = timeout

    def call(self, body: str, username: str, password: str) -> tuple[int, str]:
        headers = {"Content-Type": 'application/soap+xml; charset=utf-8'}
        try:
            status, _, raw = self.transport("POST", self.url, headers, envelope(body, username, password),
                                            self.timeout)
        except SetupError:
            raise SetupError(f"The camera does not answer at {self.url}.") from None
        return status, (raw or b"").decode(errors="replace")

    @staticmethod
    def fault(text: str) -> str:
        m = re.search(r"<(?:\w+:)?Text[^>]*>([^<]+)<", text) or re.search(r"<(?:\w+:)?Value>([^<]+)<", text)
        return m.group(1).strip() if m else "no reason given"

    def set_account(self, current_user: str, current_password: str, username: str, password: str) -> str:
        """Create (or change) `username` as an administrator; "created" or "changed". Raises SetupError."""
        status, text = self.call(user_xml("CreateUsers", username, password), current_user, current_password)
        how = "created"
        if status == 401 or "NotAuthorized" in text:
            raise SetupError("The camera did not accept its current user name and password.")
        if status != 200:
            if "UsernameClash" in text or "Clash" in text:
                status, text = self.call(user_xml("SetUser", username, password), current_user, current_password)
                how = "changed"
            if status != 200:
                raise SetupError(f"The camera refused the new account ({self.fault(text)}).")
        status, text = self.call("<tds:GetDeviceInformation/>", username, password)
        if status != 200 or "GetDeviceInformationResponse" not in text:
            raise SetupError("The camera took the new account but does not let it sign in; it is in the vault, "
                             "check it on the camera's own page.")
        return how


def _insecure_ok_transport(inner: Any) -> Any:
    """Cameras use self-signed certificates: for https:// the certificate is not checked (the digest still keeps
    the old password off the network; the new one is protected by TLS against passive listeners)."""
    import ssl
    import urllib.error
    import urllib.request

    def transport(method: str, url: str, headers: dict, body: bytes | None, timeout: float):
        if not url.startswith("https://"):
            return inner(method, url, headers, body, timeout)
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        request = urllib.request.Request(url, data=body, method=method, headers=headers)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=context))
        try:
            with opener.open(request, timeout=timeout) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers or {}), exc.read() or b""
        except (urllib.error.URLError, OSError) as exc:
            raise SetupError(str(exc)) from None
    return transport

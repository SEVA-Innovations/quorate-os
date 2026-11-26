"""The form a module declares (blueprint 3.3), and the engine's checking of the choices sent for it.

A module's schema(ctx) returns {"summary", "group", "fields": [...]} (the engine adds id, title, optional,
default_enabled). Before apply() is called the engine runs validate(): every input field is checked and converted
(toggle -> bool, number -> int/float, text stripped, hostname lower-cased), defaults are filled in, required fields
are enforced (only when their `when` holds), and select values must be one of the options. Problems raise
SetupError("<label>: <what is wrong>"). Keys that are not fields are passed through unchanged.

Extra field keys the engine understands (U1's wizard may ignore them):
  pattern      a regular expression the whole (non-empty) value must match; "error" is the message
  min / max    for numbers;   min_length / max_length   for text and passwords
  save: false  never saved in setup.json (one-time codes); password and secret_reveal fields are never saved
  locked: true the value is fixed (shown, not changeable): the default is always used
  strict: false  a select value outside the options is passed on (the module says what is wrong, e.g. a disk
               that is gone)
"""

from __future__ import annotations

import ipaddress
import re
from typing import Any

from quorate.errors import SetupError

GROUPS = ("Basics", "Storage", "Connect", "People", "Apps", "AI", "Security", "Advanced")
INPUT_TYPES = {"toggle", "text", "password", "number", "select", "multiselect", "ip", "cidr", "hostname", "email",
               "list", "table"}
DISPLAY_TYPES = {"info", "warning", "qr", "action", "secret_reveal"}
NEVER_SAVED = {"password", "secret_reveal"}
HOSTNAME = re.compile(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*$")
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
TRUE = {"1", "true", "yes", "on"}


# ------------------------------------------------------------------------------------------------- building
def field(key: str, type: str, label: str, **extra: Any) -> dict:
    """field("domain", "hostname", "Name for the apps", default="quorate.home.arpa", help="...")"""
    if type not in INPUT_TYPES | DISPLAY_TYPES:
        raise ValueError(f"unknown field type {type!r}")
    return {"key": key, "type": type, "label": label, **extra}


def option(value: Any, label: str, **extra: Any) -> dict:
    return {"value": value, "label": label, **extra}


def info(text: str, key: str = "", **extra: Any) -> dict:
    return {"key": key, "type": "info", "label": text, **extra}


def warning(text: str, key: str = "", **extra: Any) -> dict:
    return {"key": key, "type": "warning", "label": text, **extra}


# ------------------------------------------------------------------------------------------------- checking
def visible(fld: dict, values: dict) -> bool:
    """Whether a field's `when` holds (the same rules as the Control Center's evalWhen in ui/fields.js):
    {"key", "equals"} | {"key", "in": [...]} | {"key", "truthy": bool} | [conditions: all hold] | {"any": [...]} |
    {"not": condition}. For a list value (multiselect), "equals" means "contains" and "in" "contains any of"."""
    return when_holds(fld.get("when"), values)


def when_holds(cond: Any, values: dict) -> bool:
    if not cond:
        return True
    if isinstance(cond, list):
        return all(when_holds(c, values) for c in cond)
    if not isinstance(cond, dict):
        return True
    if "not" in cond:
        return not when_holds(cond["not"], values)
    if "any" in cond:
        return any(when_holds(c, values) for c in cond["any"] or [])
    value = values.get(cond.get("key"))
    if "equals" in cond:
        return cond["equals"] in value if isinstance(value, list) else value == cond["equals"]
    if "in" in cond:
        options = cond["in"] or []
        return any(v in options for v in value) if isinstance(value, list) else value in options
    if "truthy" in cond:
        return bool(value) == bool(cond["truthy"])
    return True


def _empty(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == {}


def _convert(fld: dict, value: Any) -> Any:
    t, label = fld["type"], fld.get("label") or fld.get("key")
    if t == "toggle":
        return value.strip().lower() in TRUE if isinstance(value, str) else bool(value)
    if t == "number":
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise SetupError(f"{label}: needs a number") from None
        number = int(number) if number.is_integer() and not fld.get("float") else number
        if "min" in fld and number < fld["min"]:
            raise SetupError(f"{label}: at least {fld['min']}")
        if "max" in fld and number > fld["max"]:
            raise SetupError(f"{label}: at most {fld['max']}")
        return number
    if t in ("multiselect", "list"):
        if isinstance(value, str):
            value = [v.strip() for v in value.split(",") if v.strip()]
        if not isinstance(value, list):
            raise SetupError(f"{label}: needs a list")
        value = [v.strip() if isinstance(v, str) else v for v in value]
        if t == "multiselect" and fld.get("options"):
            allowed = [o["value"] for o in fld["options"]]
            bad = [v for v in value if v not in allowed]
            if bad:
                raise SetupError(f"{label}: {', '.join(map(str, bad))} is not one of the choices")
        return value
    if t == "table":
        if not isinstance(value, list) or not all(isinstance(r, dict) for r in value):
            raise SetupError(f"{label}: needs rows")
        return [validate({"fields": fld.get("columns", [])}, row) for row in value]
    if t == "select":
        allowed = [o["value"] for o in fld.get("options", [])]
        if allowed and value not in allowed and fld.get("strict", True):
            raise SetupError(f"{label}: {value!r} is not one of the choices")
        return value
    if not isinstance(value, str):
        value = str(value)
    if t != "password":
        value = value.strip()
    if t == "hostname":
        value = value.lower().rstrip(".")
        if not HOSTNAME.match(value):
            raise SetupError(f"{label}: use letters, digits and '-' (and '.' between parts)")
    elif t == "email" and not EMAIL.match(value):
        raise SetupError(f"{label}: that is not an email address")
    elif t == "ip":
        try:
            value = str(ipaddress.ip_address(value))
        except ValueError:
            raise SetupError(f"{label}: that is not an IP address") from None
    elif t == "cidr":
        if "/" not in value:
            raise SetupError(f"{label}: add the prefix, e.g. 192.168.1.10/24")
        try:
            value = str(ipaddress.ip_interface(value))
        except ValueError:
            raise SetupError(f"{label}: write it as address/prefix, e.g. 192.168.1.10/24") from None
    if "min_length" in fld and len(value) < fld["min_length"]:
        raise SetupError(f"{label}: needs {fld['min_length']} or more characters")
    if "max_length" in fld and len(value) > fld["max_length"]:
        raise SetupError(f"{label}: at most {fld['max_length']} characters")
    if fld.get("pattern") and not re.fullmatch(fld["pattern"], value):
        raise SetupError(fld.get("error") or f"{label}: that does not look right")
    return value


def validate(schema: dict, choices: dict | None) -> dict:
    """The choices checked and converted, with defaults filled in (see the module docstring)."""
    out = dict(choices or {})
    fields = [f for f in schema.get("fields", []) if f.get("key") and f.get("type") in INPUT_TYPES]
    for fld in fields:                              # defaults first, so `when` sees them
        key = fld["key"]
        if fld.get("locked") and "default" in fld:
            out[key] = fld["default"]
        elif _empty(out.get(key)) and "default" in fld and fld["type"] != "password":
            out[key] = fld["default"]
    for fld in fields:
        key = fld["key"]
        value = out.get(key)
        if not visible(fld, out):
            continue
        if _empty(value):
            if fld.get("required"):
                raise SetupError(f"{fld.get('label') or key}: this is needed")
            if fld["type"] == "toggle":
                out[key] = False
            continue
        out[key] = _convert(fld, value)
    return out


def secret_keys(schema: dict) -> set[str]:
    """Keys never saved: password and secret_reveal fields, and fields with save: false."""
    return {f["key"] for f in schema.get("fields", []) if f.get("key")
            and (f.get("type") in NEVER_SAVED or f.get("save") is False)}


def sanitize(schema: dict, values: dict) -> dict:
    """The values without what must never be saved (also inside table rows)."""
    drop = secret_keys(schema) | {"enabled"}
    out = {}
    for key, value in values.items():
        if key in drop:
            continue
        fld = next((f for f in schema.get("fields", []) if f.get("key") == key), None)
        if fld and fld.get("type") == "table" and isinstance(value, list):
            value = [sanitize({"fields": fld.get("columns", [])}, row) if isinstance(row, dict) else row
                     for row in value]
        out[key] = value
    return out

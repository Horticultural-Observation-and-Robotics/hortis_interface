"""
Settings specifications: describe a setting once, get validation and a web form for free.

A plugin (and the system settings page) declares its settings as ``{name: spec}``. The web page
draws the form from the spec and the server validates what comes back against it, so plugin
code only ever sees clean, typed values. This replaces chip_interface's ``label/type/set_to``
entries that mixed UI metadata into the stored values.

Spec keys common to every type
------------------------------
    type         int | float | bool | choice | string | text | list   (required)
    default      value used when nothing is stored
    label        form label (default: the name, prettified)
    description  help text under the field
    group        fields with the same group are drawn together under that heading
    live         True: a running plugin is told about the change (settings_changed) instead
                 of being restarted
    suggest      a list the page offers as you type: "serial_ports", "switches", or a list of
                 strings
    unit         shown after the input (e.g. "s", "mm")

Per type
--------
    int, float   min, max, step
    choice       choices: [values]  (or [[value, label], ...])
    string       allow_empty (default True), max_length, placeholder,
                 pattern (a regular expression the whole value must match), pattern_hint
    text         like string, drawn as a multi-line box
    list         a list of items. Either
                   item:   {spec}            a list of scalars, e.g. trigger times
                 or
                   fields: {name: spec}      a list of objects, drawn as a table
                   key:    "id"              optional field that must be unique per item
                 min_items, max_items
"""

from __future__ import annotations

import copy
import math
import re
from typing import Any, Dict, List, Tuple

TYPES = {"int", "float", "bool", "choice", "string", "text", "list"}


class SettingsError(ValueError):
    """Raised with a {field: message} dict when values don't match their spec."""

    def __init__(self, errors: Dict[str, str]):
        self.errors = errors
        super().__init__("; ".join(f"{k}: {v}" for k, v in errors.items()))


def check_spec(spec: Dict[str, dict], where: str = "settings") -> None:
    """Raise ValueError if a spec itself is malformed (a programming error in a plugin)."""
    for name, s in spec.items():
        t = s.get("type")
        if t not in TYPES:
            raise ValueError(f"{where}.{name}: unknown type {t!r} (use one of {sorted(TYPES)})")
        if t == "choice" and not s.get("choices"):
            raise ValueError(f"{where}.{name}: a choice needs 'choices'")
        if t == "list":
            if "fields" in s:
                check_spec(s["fields"], f"{where}.{name}")
            elif "item" in s:
                check_spec({"item": s["item"]}, f"{where}.{name}")
            else:
                raise ValueError(f"{where}.{name}: a list needs 'fields' or 'item'")
        if "default" in s:
            try:
                coerce(s, s["default"])
            except ValueError as e:
                raise ValueError(f"{where}.{name}: default is invalid: {e}") from None


def defaults(spec: Dict[str, dict]) -> Dict[str, Any]:
    return {name: copy.deepcopy(s.get("default", _empty(s))) for name, s in spec.items()}


def _empty(s: dict) -> Any:
    return {"int": 0, "float": 0.0, "bool": False, "string": "", "text": "", "list": [],
            "choice": _choice_values(s)[0] if s.get("choices") else None}.get(s["type"])


def _choice_values(s: dict) -> List[Any]:
    return [c[0] if isinstance(c, (list, tuple)) else c for c in s.get("choices", [])]


def coerce(s: dict, value: Any) -> Any:
    """Convert one value to its spec's type, or raise ValueError with a short reason."""
    t = s["type"]
    if t == "bool":
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)) and value in (0, 1):
            return bool(value)
        if isinstance(value, str) and value.strip().lower() in ("true", "on", "1", "yes"):
            return True
        if isinstance(value, str) and value.strip().lower() in ("false", "off", "0", "no", ""):
            return False
        raise ValueError("must be true or false")

    if t in ("int", "float"):
        if isinstance(value, bool):
            raise ValueError("must be a number")
        try:
            num = float(value) if not isinstance(value, (int, float)) else value
        except (TypeError, ValueError):
            raise ValueError("must be a number") from None
        if isinstance(num, float) and not math.isfinite(num):
            raise ValueError("must be a finite number")
        if t == "int":
            if float(num) != int(num):
                raise ValueError("must be a whole number")
            num = int(num)
        else:
            num = float(num)
        if "min" in s and num < s["min"]:
            raise ValueError(f"must be at least {s['min']}")
        if "max" in s and num > s["max"]:
            raise ValueError(f"must be at most {s['max']}")
        return num

    if t == "choice":
        values = _choice_values(s)
        if value in values:
            return value
        # Accept "5" for 5 when the choices are numbers (HTML forms send strings).
        for v in values:
            if str(v) == str(value):
                return v
        raise ValueError(f"must be one of {values}")

    if t in ("string", "text"):
        if value is None:
            value = ""
        if not isinstance(value, (str, int, float)) or isinstance(value, bool):
            raise ValueError("must be text")
        value = str(value)
        if t == "string":
            value = value.strip()
        if not value and not s.get("allow_empty", True):
            raise ValueError("can't be empty")
        if "max_length" in s and len(value) > s["max_length"]:
            raise ValueError(f"at most {s['max_length']} characters")
        if value and "pattern" in s and not re.fullmatch(s["pattern"], value):
            raise ValueError(s.get("pattern_hint", f"must match {s['pattern']}"))
        return value

    if t == "list":
        if not isinstance(value, list):
            raise ValueError("must be a list")
        if "min_items" in s and len(value) < s["min_items"]:
            raise ValueError(f"needs at least {s['min_items']} item(s)")
        if "max_items" in s and len(value) > s["max_items"]:
            raise ValueError(f"at most {s['max_items']} item(s)")
        out = []
        if "item" in s:
            for i, v in enumerate(value):
                try:
                    out.append(coerce(s["item"], v))
                except ValueError as e:
                    raise ValueError(f"item {i + 1}: {e}") from None
            return out
        key = s.get("key")
        seen = set()
        for i, item in enumerate(value):
            if not isinstance(item, dict):
                raise ValueError(f"item {i + 1}: must be an object")
            clean, errors = validate(s["fields"], item, partial=False)
            if errors:
                field, msg = next(iter(errors.items()))
                raise ValueError(f"item {i + 1}, {field}: {msg}")
            if key:
                k = clean.get(key)
                if k in seen:
                    raise ValueError(f"item {i + 1}: {key} {k!r} is used twice")
                seen.add(k)
            out.append(clean)
        return out

    raise ValueError(f"unknown type {t}")


def validate(spec: Dict[str, dict], values: Dict[str, Any], partial: bool = True,
             base: Dict[str, Any] | None = None) -> Tuple[Dict[str, Any], Dict[str, str]]:
    """
    Validate `values` against `spec`.

    partial=True: only the given names are checked and merged over `base` (or the defaults);
    unknown names are errors. partial=False: missing names take their defaults.
    Returns (clean_values, errors). clean_values is complete (every name in spec).
    """
    result = copy.deepcopy(base) if base is not None else defaults(spec)
    for name in spec:
        result.setdefault(name, copy.deepcopy(spec[name].get("default", _empty(spec[name]))))
    errors: Dict[str, str] = {}
    for name, value in (values or {}).items():
        if name not in spec:
            if partial:
                errors[name] = "unknown setting"
            continue
        try:
            result[name] = coerce(spec[name], value)
        except ValueError as e:
            errors[name] = str(e)
    return result, errors


def load_stored(spec: Dict[str, dict], stored: Dict[str, Any] | None) -> Tuple[Dict[str, Any], List[str]]:
    """Values for a spec from a stored file: invalid or unknown entries fall back to defaults
    (so a plugin update that changes a setting never stops the server). Returns
    (values, warnings)."""
    values = defaults(spec)
    warnings = []
    for name, value in (stored or {}).items():
        if name not in spec:
            continue
        try:
            values[name] = coerce(spec[name], value)
        except ValueError as e:
            warnings.append(f"stored {name} ignored ({e}); using the default")
    return values, warnings


def public_spec(spec: Dict[str, dict]) -> Dict[str, dict]:
    """The spec as sent to the web page (JSON-safe copy)."""
    return copy.deepcopy(spec)

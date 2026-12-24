"""Anmeldung durch ein vorgeschaltetes Portal. Das Portal unterschreibt jeden einzelnen Aufruf mit einem gemeinsamen Schlüssel."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from pathlib import Path

HEADER = "x-docguard-portal"
ROLES = {"1": "leser", "2": "pruefer", "3": "admin"}
MAX_AGE = 60


def load_key(path: str) -> bytes:
    """Fehlt der Schlüssel, startet der Dienst nicht. Sonst fiele die Anmeldung unbemerkt auf eine schwächere zurück."""
    try:
        key = Path(path).read_text(encoding="ascii").strip().encode()
    except (OSError, ValueError) as e:
        raise SystemExit(f"Portalschlüssel nicht lesbar: {path}") from e
    if len(key) < 32:
        raise SystemExit("Portalschlüssel ist zu kurz (mindestens 32 Zeichen).")
    return key


def sign(key: bytes, stamp: int, who: str, role: str, method: str, path: str) -> str:
    return hmac.new(key, f"v1\n{stamp}\n{who}\n{role}\n{method}\n{path}".encode(), hashlib.sha256).hexdigest()


def header(key: bytes, pid: str, name: str, role: str, method: str, path: str, stamp: int | None = None) -> str:
    """Gegenstück zum Portalmodul, für Tests."""
    stamp = int(time.time()) if stamp is None else stamp
    who = base64.urlsafe_b64encode(json.dumps({"id": pid, "name": name}).encode()).decode().rstrip("=")
    return f"v1:{stamp}:{who}:{role}:{sign(key, stamp, who, role, method, path)}"


def verify(key: bytes, value: str, method: str, path: str) -> tuple[str, str, str] | None:
    """Liefert (Portalkennung, Name, Rolle) oder None. Unterschrieben sind Zeit, Person, Rolle, Methode und Adresse."""
    try:
        version, stamp, who, role, mac = value.split(":")
        if version != "v1" or role not in ROLES or abs(time.time() - int(stamp)) > MAX_AGE \
                or not hmac.compare_digest(sign(key, int(stamp), who, role, method, path).encode(), mac.encode()):
            return None
        d = json.loads(base64.urlsafe_b64decode(who + "=" * (-len(who) % 4)))
        pid, name = d["id"], d["name"]
        return (pid, name, ROLES[role]) if isinstance(pid, str) and pid and isinstance(name, str) else None
    except (ValueError, KeyError, TypeError):
        return None

"""Prüf-Engine: Datei hinein, Bericht heraus. Alle Zugänge nutzen nur scan_file()."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

from . import RULES_VERSION, __version__, kaefig, limits as L, report
from .policy import LABEL, NOT_SCANNABLE

ROOT = Path(__file__).resolve().parent.parent


def scan_file(path: Path, name: str | None = None, timeout: float = L.TIMEOUT_SECONDS) -> tuple[dict, str]:
    """Liefert (Bericht als dict, Bericht als HTML)."""
    path, start = Path(path).resolve(), time.monotonic()
    size = path.stat().st_size
    base = {"file": name or path.name, "size": size, "sha256": _sha256(path),
            "scanned_at": datetime.now().astimezone().strftime("%d.%m.%Y %H:%M:%S %z"),
            "version": __version__, "rules_version": RULES_VERSION}
    with tempfile.TemporaryDirectory(prefix="docguard-", ignore_cleanup_errors=True) as tmp:
        tmp = Path(tmp)
        if size > L.MAX_FILE_BYTES:
            data = _failed(f"Datei ist größer als {L.MAX_FILE_BYTES // 1024 // 1024} MB")
        elif size == 0:
            data = _failed("Datei ist leer")
        else:
            data = _run(path, tmp, timeout)
        rep = {**base, **data, "duration_s": round(time.monotonic() - start, 1)}
        return rep, report.html(rep, tmp)


def _run(path, tmp, timeout):
    try:
        kaefig.run([sys.executable, "-m", "docguard.worker", str(path), str(tmp)], timeout, cwd=ROOT,
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return _failed(f"Prüfung nach {timeout:g} Sekunden abgebrochen")
    except OSError as e:
        return _failed(str(e))
    try:
        return json.loads((tmp / "result.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _failed("Prüfprozess ist abgestürzt oder hat zu viel Speicher gebraucht")


def _failed(reason):
    return {"findings": [], "errors": [reason], "visible_text": "", "pages": None, "page_images": {},
            "not_covered": ["Gesamtes Dokument"], "status": NOT_SCANNABLE, "level": "", "label": LABEL[NOT_SCANNABLE]}


def _sha256(path):
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while block := fh.read(1 << 20):
            h.update(block)
    return h.hexdigest()

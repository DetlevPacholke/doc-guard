"""Prüft genau eine Datei in einem eigenen Prozess. Aufruf nur durch engine.py."""
import json
import sys
from pathlib import Path

from . import limits as L
from .model import NotScannable, ScanResult
from .policy import decide
from .scanners.image import is_image
from .scanners.mail import is_mail


def _offline(event, args):
    """Zweite Sicherung: Der Prüfprozess darf keine Verbindung nach außen öffnen."""
    if event == "socket.getaddrinfo" or event == "socket.connect" and not (
            isinstance(args[1], tuple) and args[1][0] in ("127.0.0.1", "::1")):
        raise OSError("Netzzugriff ist im Prüfprozess gesperrt")


def main(src: Path, out: Path) -> None:
    try:
        with src.open("rb") as fh:
            head = fh.read(1024)
        if is_image(head):
            from .scanners import image as scanner
        elif head[4:12] in (b"ftypheic", b"ftypheix", b"ftypmif1", b"ftypavif"):
            raise NotScannable("HEIC und AVIF werden nicht unterstützt. Bitte als JPG oder PNG speichern")
        elif is_mail(head):
            if b"%PDF-" in head:
                raise NotScannable("Datei ist zugleich E-Mail und PDF")
            from .scanners import mail as scanner
        elif b"%PDF-" in head:
            from .scanners import pdf as scanner
        elif head[:4] == b"PK\x03\x04":
            from .scanners import docx as scanner
        elif head[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
            raise NotScannable("Altes Office-Format oder Outlook-Nachricht (.msg). E-Mails bitte als .eml speichern")
        else:
            raise NotScannable("Dateityp wird nicht unterstützt (nur PDF, DOCX, Bilder und E-Mails als .eml)")
        r = scanner.scan(src, out)
    except NotScannable as e:
        r = ScanResult(errors=[str(e)])
    except Exception as e:  # jeder unerwartete Fehler verhindert die Freigabe
        r = ScanResult(errors=[f"Interner Prüffehler ({type(e).__name__})"])
    verdict = decide(r)
    data = {**r.to_dict(), **verdict}
    (out / "result.json").write_text(json.dumps(data, ensure_ascii=True), encoding="utf-8")


if __name__ == "__main__":
    sys.addaudithook(_offline)
    main(Path(sys.argv[1]), Path(sys.argv[2]))

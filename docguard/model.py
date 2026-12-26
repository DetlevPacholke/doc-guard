"""Einheitliches Befundformat."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

# Klassen von Befunden. Die Bedeutung für das Ergebnis steht in policy.py.
HIDDEN = "versteckter_text"        # für Menschen unsichtbar, für Maschinen lesbar
UNICODE = "unsichtbare_zeichen"
VISIBLE_AI = "sichtbare_ki_anweisung"
SIDE = "nebeninhalt"               # Metadaten, Kommentare, gelöschter Text usw.
UNVERIFIED = "nicht_verifizierbar" # Inhalt vorhanden, aber hier nicht prüfbar
LEAK = "datenabfluss"              # Adresse mit Lücke, über die eine KI Daten nach außen geben könnte
REMOTE = "verweisbefehl"           # Schreibweise, aus der eine KI einen Verweis oder ein Bild erzeugen könnte
INFO = "info"
ORIGIN = "herkunft"                # Angaben zur Herkunft, ohne Einfluss auf das Ergebnis


@dataclass
class Finding:
    kind: str
    technique: str                  # verständliche Bezeichnung
    where: str
    text: str = ""
    chars: int = 0                  # Zahl betroffener Buchstaben und Ziffern
    page: int | None = None
    boxes: list = field(default_factory=list)  # Anteile der Seite: x0, y0, x1, y1
    signals: list = field(default_factory=list)
    severity: str = ""


@dataclass
class ScanResult:
    findings: list[Finding] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    visible_text: str = ""
    pages: int | None = None
    page_images: dict = field(default_factory=dict)  # Seite -> Dateiname
    not_covered: list[str] = field(default_factory=list)

    def to_dict(self):
        return asdict(self)


class NotScannable(Exception):
    """Datei kann nicht vollständig geprüft werden. Führt nie zur Freigabe."""


def alnum(text: str) -> int:
    return sum(c.isalnum() for c in text)

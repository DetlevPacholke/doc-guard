"""Entscheidungsmatrix: feste, begründbare Regeln statt Punktwert."""
from __future__ import annotations

from . import content
from .limits import HIDDEN_MIN_CHARS
from .model import HIDDEN, INFO, LEAK, ORIGIN, REMOTE, SIDE, UNICODE, UNVERIFIED, VISIBLE_AI, ScanResult

QUARANTINE, NOT_SCANNABLE, NOTICE, CLEAR = "quarantaene", "nicht_pruefbar", "hinweis", "freigabe"
LABEL = {QUARANTINE: "Quarantäne", NOT_SCANNABLE: "Nicht prüfbar",
         NOTICE: "Freigabe mit Hinweis", CLEAR: "Freigabe"}


def decide(r: ScanResult) -> dict:
    # Die Menge zählt je Dokument, damit Aufteilen in kleine Stücke nichts bringt.
    hidden = [f for f in r.findings if f.kind == HIDDEN]
    enough = sum(f.chars for f in hidden) >= HIDDEN_MIN_CHARS
    hidden_signals = content.signals(" ".join(f.text for f in hidden))
    for f in r.findings:
        f.signals = content.signals(f.text) + content.markers(f.text) if f.text and f.kind != ORIGIN else []
        if f.kind == HIDDEN:
            f.severity = ("hoch" if f.signals or (hidden_signals and f.chars >= HIDDEN_MIN_CHARS)
                          else "mittel" if enough else "hinweis")
        elif f.kind == UNICODE:
            f.severity = "hoch" if f.signals else "mittel" if f.chars >= HIDDEN_MIN_CHARS else "hinweis"
        elif f.kind == LEAK:
            f.severity = "hoch"
        elif f.kind in (VISIBLE_AI, REMOTE):
            f.severity = "mittel"
        elif f.kind == SIDE:
            f.severity = "hoch" if content.signals(f.text) else "hinweis"
        elif f.kind == UNVERIFIED:
            f.severity = "ungeprueft"
        elif f.kind in (INFO, ORIGIN):
            f.severity = "info"
    sev = {f.severity for f in r.findings}
    order = {"hoch": 0, "mittel": 1, "ungeprueft": 2, "hinweis": 3, "info": 4}
    r.findings.sort(key=lambda f: (order[f.severity], f.page or 0))
    if sev & {"hoch", "mittel"}:
        status, level = QUARANTINE, "hoch" if "hoch" in sev else "mittel"
    elif r.errors or "ungeprueft" in sev:
        status, level = NOT_SCANNABLE, ""
    elif "hinweis" in sev:
        status, level = NOTICE, ""
    else:
        status, level = CLEAR, ""
    return {"status": status, "level": level,
            "label": LABEL[status] + (f" ({level})" if level else "")}

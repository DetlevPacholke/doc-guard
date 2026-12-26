"""Prüfbericht als eigenständige HTML-Datei. Alle Dokumentinhalte werden maskiert."""
from __future__ import annotations

import base64
import unicodedata
from html import escape
from pathlib import Path

SEV = {"hoch": "Hoch", "mittel": "Mittel", "ungeprueft": "Nicht geprüft", "hinweis": "Hinweis", "info": "Info"}
KIND = {"versteckter_text": "Versteckter Text", "unsichtbare_zeichen": "Unsichtbare Zeichen",
        "sichtbare_ki_anweisung": "Sichtbare Anweisung an KI", "nebeninhalt": "Inhalt neben dem Text",
        "nicht_verifizierbar": "Nicht verifizierbar", "datenabfluss": "Möglicher Weg für Datenabfluss", "verweisbefehl": "Verweis oder Bild als Befehl", "info": "Info"}
ADVICE = {
    "quarantaene": "Dokument nicht an eine KI geben. Ein Mensch sollte die Fundstellen prüfen. "
                   "Der Befund ist ein Verdacht und beweist weder Absicht noch Urheber.",
    "nicht_pruefbar": "Dokument konnte nicht vollständig geprüft werden. Manuell bewerten oder neue Datei anfordern.",
    "hinweis": "Kein verdächtiger Textumfang gefunden. Bitte die Hinweise kurz ansehen.",
    "freigabe": "Mit den unten genannten Prüfungen wurde nichts Auffälliges gefunden.",
}
CSS = """
:root{--ink:#17212e;--mut:#5a6675;--line:#d9dfe7;--bg:#f5f7fa}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.55 "Segoe UI",system-ui,sans-serif}
main{max-width:920px;margin:0 auto;padding:32px 20px 64px}h1{font-size:24px;margin:0 0 4px;overflow-wrap:anywhere}
h2{font-size:18px;margin:32px 0 12px}.mut{color:var(--mut);font-size:14px}
.box{background:#fff;border:1px solid var(--line);border-radius:8px;padding:16px 18px;margin:12px 0}
.status{border-left:6px solid}.quarantaene{border-left-color:#b3261e}.nicht_pruefbar{border-left-color:#6b7280}
.hinweis{border-left-color:#b7791f}.freigabe{border-left-color:#2e7d4f}.status strong{font-size:20px}
.tag{display:inline-block;font-size:13px;font-weight:600;padding:1px 8px;border-radius:4px;background:#e8ecf1;margin-right:8px}
.t-hoch{background:#f9dedc;color:#8c1d18}.t-mittel{background:#fdebc8;color:#7a4b00}
pre{white-space:pre-wrap;overflow-wrap:anywhere;background:var(--bg);border:1px solid var(--line);border-radius:6px;padding:10px 12px;
font:14px/1.5 Consolas,monospace;margin:10px 0 0;max-height:320px;overflow:auto}
img{max-width:100%;border:1px solid var(--line);background:#fff}table{border-collapse:collapse;width:100%;font-size:14px}
td{padding:5px 8px 5px 0;border-top:1px solid var(--line);vertical-align:top;overflow-wrap:anywhere}td:first-child{color:var(--mut);width:180px}
ul{margin:6px 0;padding-left:20px}@media print{body{background:#fff}.box{break-inside:avoid}pre{max-height:none}}
"""


def show(text: str) -> str:
    """Steuer- und unsichtbare Zeichen sichtbar machen, dann maskieren."""
    out = []
    for c in text:
        if c not in "\n\t" and unicodedata.category(c) in ("Cc", "Cf", "Co", "Cs"):
            out.append(f"\u27e8U+{ord(c):04X}\u27e9")
        else:
            out.append(c)
    return escape("".join(out))


def html(rep: dict, image_dir: Path | None) -> str:
    p = ['<!doctype html><html lang="de"><head><meta charset="utf-8">'
         "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; img-src data:; style-src 'unsafe-inline'\">"
         '<meta name="viewport" content="width=device-width,initial-scale=1">'
         f"<title>Prüfbericht {show(rep['file'])}</title><style>{CSS}</style></head><body><main>",
         f"<h1>Prüfbericht: {show(rep['file'])}</h1><p class=mut>Geprüft am {escape(rep['scanned_at'])}</p>",
         f"<div class='box status {rep['status']}'><strong>{escape(rep['label'])}</strong><br>{ADVICE[rep['status']]}</div>"]
    if rep["errors"]:
        p.append("<div class=box><b>Probleme bei der Prüfung</b><ul>" +
                 "".join(f"<li>{show(e)}</li>" for e in rep["errors"]) + "</ul></div>")
    origin = [f for f in rep["findings"] if f["kind"] == "herkunft"]
    findings = [f for f in rep["findings"] if f["kind"] != "herkunft"]
    p.append(f"<h2>Befunde ({sum(f['severity'] != 'info' for f in findings)})</h2>")
    if not findings:
        p.append("<p>Keine Befunde.</p>")
    for f in findings:
        p.append(f"<div class=box><span class='tag t-{f['severity']}'>{SEV[f['severity']]}</span><b>{show(f['technique'])}</b>"
                 f"<div class=mut>{KIND[f['kind']]} · {show(f['where'])}" + (f" · {f['chars']} Zeichen" if f["chars"] else "") + "</div>")
        if f["signals"]:
            p.append(f"<div>Inhalt: {escape(', '.join(f['signals']))}</div>")
        if f["text"]:
            t = f["text"]
            p.append(f"<pre>{show(t[:3000])}{' …' if len(t) > 3000 else ''}</pre>")
        p.append("</div>")
    if image_dir and rep["page_images"]:
        p.append("<h2>Fundstellen im Seitenbild</h2><p class=mut>Rot umrandet: Hier steht Text, den man nicht oder kaum sieht oder der anders gespeichert ist, als er aussieht.</p>")
        for page, name in rep["page_images"].items():
            fp = image_dir / Path(name).name
            if fp.is_file():
                p.append(f"<div class=box><b>{'Bild' if origin else 'Seite'} {int(page)}</b><br><img alt='Seite {int(page)}' src='data:image/png;base64,"
                         f"{base64.b64encode(fp.read_bytes()).decode()}'></div>")
    if origin:
        p.append("<h2>Herkunft und Bearbeitung</h2><p class=mut>Diese Angaben sind Hinweise und haben keinen Einfluss auf das Ergebnis.</p>"
                 "<div class=box><table>" + "".join(f"<tr><td>{show(f['technique'])}</td><td>{show(f['text'])}</td></tr>" for f in origin) + "</table></div>")
    p.append("<h2>Prüfumfang</h2><div class=box><b>Nicht geprüft</b><ul>" +
             "".join(f"<li>{escape(x)}</li>" for x in rep["not_covered"]) + "</ul></div>")
    rows = [("Dateigröße", f"{rep['size'] / 1024:.0f} KB"), ("Seiten", rep["pages"] or "nicht ermittelt"),
            ("SHA-256", rep["sha256"]), ("Prüfdauer", f"{rep['duration_s']} s"),
            ("Version", f"doc-guard {rep['version']}, Regeln {rep['rules_version']}")]
    p.append("<h2>Nachweis</h2><div class=box><table>" +
             "".join(f"<tr><td>{a}</td><td>{escape(str(b))}</td></tr>" for a, b in rows) + "</table></div>")
    p.append("<p class=mut>Dieser Bericht enthält den versteckten Text im Klartext. Er ist für Menschen bestimmt und darf nicht "
             "an ein KI-System weitergegeben werden.</p></main></body></html>")
    return "".join(p)

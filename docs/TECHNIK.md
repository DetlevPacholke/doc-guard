# Technische Dokumentation

Dieses Dokument beschreibt den Detektor, auf dem die Schleuse aufsetzt. Zur Schleuse: [SCHLEUSE.md](SCHLEUSE.md).

Stand: doc-guard 2.3.0, Regeln 2026-12-26a

## 1. Überblick

doc-guard vergleicht, was in einer Datei gespeichert ist, mit dem, was ein Mensch sieht. Text, den nur eine Maschine liest, ist ein Befund,
auch wenn er keine Anweisung enthält. Zusätzlich sucht das Programm nach Anweisungen, die sich an eine KI richten.

```
Weboberfläche (web.py) ─┐
                        ├─> engine.scan_file() ──> eigener Prozess: worker.py
Kommandozeile ──────────┘          ^                        │
(__main__.py)                      │              scanners/pdf | docx | image
                                   │                        │
                                   │              ocr, content, unicode_, origin
                                   │                        │
                       report.html() <── result.json <── policy.decide()
```

Ablauf für eine Datei:

1. `engine.py` prüft die Größe, bildet die SHA-256-Prüfsumme und legt einen temporären Ordner an.
2. `worker.py` läuft als eigener Prozess. Es erkennt den Dateityp am Inhalt, nicht an der Endung, und ruft den passenden Scanner auf.
3. Der Scanner liefert ein `ScanResult` mit Befunden, Fehlern, sichtbarem Text und nicht geprüften Punkten.
4. `policy.py` stuft die Befunde ein und bestimmt den Status.
5. `report.py` erzeugt daraus eine eigenständige HTML-Datei. Der temporäre Ordner wird gelöscht.

## 2. Module

| Datei | Aufgabe |
|---|---|
| `engine.py` | Einziger Einstieg: `scan_file(path, name=None, timeout=900) -> (dict, html)` |
| `worker.py` | Prüft genau eine Datei, schreibt `result.json` |
| `model.py` | `Finding`, `ScanResult`, `NotScannable`, Befundklassen |
| `policy.py` | Entscheidungsmatrix |
| `content.py` | Regeln für KI-Anweisungen (Deutsch, Englisch) |
| `limits.py` | Alle Grenzwerte und Schwellen |
| `ocr.py` | Texterkennung, blasser Text, Vergleich von Textebene und Bild |
| `origin.py` | Herkunftsangaben bei Bildern |
| `scanners/pdf.py` | PDF: Sichtbarkeit, OCR-Abgleich, Struktur |
| `scanners/docx.py` | DOCX: wirksame Formatierung, Nebeninhalte, Bilder |
| `scanners/image.py` | Bilddateien und Bilder aus DOCX |
| `scanners/mail.py` | E-Mails: Aufbau, Kopfzeilen, Anhänge, Adressen entfernen |
| `scanners/html_.py` | Sichtbarer und verborgener Text einer HTML-Mail |
| `scanners/unicode_.py` | Unsichtbare und umkehrende Zeichen |
| `report.py` | HTML-Bericht |
| `web.py`, `static/` | Lokale Weboberfläche |
| `kaefig.py` | Schranken für den Prüfprozess |
| `schleuse/` | Schleuse, siehe SCHLEUSE.md |

## 3. Datenmodell

`Finding`: `kind`, `technique`, `where`, `text`, `chars` (Buchstaben und Ziffern), `page`, `boxes` (Anteile der Seite: x0, y0, x1, y1),
`signals` (getroffene Textregeln), `severity`.

`ScanResult`: `findings`, `errors`, `visible_text`, `pages`, `page_images`, `not_covered`.

Der JSON-Bericht enthält diese Felder sowie `file`, `size`, `sha256`, `scanned_at`, `version`, `rules_version`, `duration_s`, `status`,
`level` und `label`.

## 4. Entscheidungsmatrix

| Befundklasse | Bedeutung | Stufe |
|---|---|---|
| `versteckter_text` | Für Menschen unsichtbar | **hoch** mit KI-Anweisung, **mittel** ab 10 Zeichen im Dokument, sonst Hinweis |
| `unsichtbare_zeichen` | Unsichtbare Unicode-Zeichen | **hoch** mit KI-Anweisung, **mittel** ab 10 Zeichen, sonst Hinweis |
| `sichtbare_ki_anweisung` | Sichtbar, an eine KI gerichtet | **mittel** |
| `nebeninhalt` | Metadaten, Kommentare, QR-Codes, Anhängsel | **hoch** mit KI-Anweisung, sonst Hinweis |
| `datenabfluss` | Nur E-Mail: Adresse mit Lücke für Daten, als Bild oder zusammen mit einem Markdown-Verweis | **hoch** |
| `verweisbefehl` | Nur E-Mail: Bild- oder Verweisbefehl im Mailtext | **mittel** |
| `nicht_verifizierbar` | Vorhanden, aber nicht prüfbar | ungeprüft |
| `info`, `herkunft` | Angaben ohne Einfluss | info |

Der Status folgt in dieser Reihenfolge:

1. Stufe hoch oder mittel: `quarantaene`
2. Fehler oder „ungeprüft“: `nicht_pruefbar`
3. Hinweis: `hinweis`
4. Sonst: `freigabe`

Die 10 Zeichen zählen über das ganze Dokument, damit Aufteilen in kleine Stücke nichts bringt.

## 5. PDF-Prüfung

**Render-Differenz.** Jede Seite wird mit 144 dpi zweimal gerendert: mit und ohne Textobjekte. Ein Zeichen gilt als sichtbar, wenn sich die
Bildpunkte in seinem Rahmen in Richtung seiner eigenen Farbe ändern (Mindestkontrast 24 von 255) und genug von ihm zu sehen ist. So fallen
weiße, transparente, verdeckte, abgeschnittene und abgeschaltete Texte mit demselben Verfahren auf. Eigene Prüfungen gibt es für Text
außerhalb der Seite, Schrift unter 2,5 pt und Text unter anderem Text.

**OCR-Abgleich.** Jede Seite wird mit 200 dpi gelesen und wortweise mit der Textebene verglichen:

- Sichtbare Schrift, die anders gespeichert ist, als sie aussieht, wird gemeldet. Das trifft manipulierte Zeichenzuordnungen.
- Die unsichtbare Textebene eines Scans muss zum Bild passen. Text auf leerer Fläche oder mit abweichendem Wortlaut ist ein Befund.
- Schräge und senkrechte Wörter werden nach passendem Drehen des Bildes erneut verglichen, höchstens 4 Drehlagen je Seite.
- Gemeldet werden Folgen ab 3 abweichenden Wörtern mit zusammen mindestens 10 Zeichen. Einzelne Abweichungen gelten als Lesefehler.

**Struktur.** Metadaten, Anmerkungen, Formularfelder, Anhänge und JavaScript über pikepdf.

## 6. DOCX-Prüfung

Der Scanner liest das OOXML direkt und bestimmt für jeden Textlauf die wirksame Formatierung aus Vorgaben, Formatvorlagen und direkten
Angaben. Gemeldet werden ausgeblendeter Text, Schriftfarbe wie Hintergrund, Mikroschrift, gestauchte Schrift, Zeilen fast ohne Höhe,
Textfelder außerhalb der Seite und abweichender Ersatztext. Hinzu kommen Kommentare, gelöschter Text, Alternativtexte, Metadaten, Makros
und eingebettete Dateien. Eingebettete Rasterbilder durchlaufen die Bildprüfung.

Das Dokument wird nicht gerendert. Text unter einem Bild oder einer Form fällt deshalb nicht auf.

## 7. Bildprüfung

| Prüfung | Verfahren |
|---|---|
| Sichtbarer Text | OCR, danach Textregeln |
| Blasser Text | Hintergrund schätzen, Abweichungen verstärken, erneut lesen |
| Durchsichtige Bereiche | Bild ohne Transparenz und auf schwarzem Grund lesen |
| Verkleinerungstrick | Verkleinern um 2, 3, 4 und auf 2048, 1568, 1024, 768 und 512 Bildpunkte (lange Seite), jeweils mit mehreren Verfahren, und mit fairer Mittelung vergleichen. Dazu eine Suche nach eingestreuten Bildpunkten, die von der Zielgröße unabhängig ist |
| QR-Codes und Barcodes | zxing-cpp |
| Metadaten | EXIF, XMP, PNG-Textfelder, JPEG-Kommentare, private Blöcke |
| Angehängte Daten | Alles hinter dem Bildende (JPEG, PNG, WEBP, BMP) |

Mehrseitige TIFF und animierte GIF werden bis 50 Einzelbilder geprüft. HEIC und AVIF sind nicht unterstützt.

**Herkunft** (`origin.py`), ohne Einfluss auf den Status: C2PA-Nachweis, Quellenangabe in den Metadaten, Spuren von Generatoren und
Bildbearbeitung, Kamera, GPS und abweichendes Vorschaubild. Bei C2PA wird geprüft, ob Signatur und Bild zusammenpassen. Der Aussteller wird
nicht gegen eine Vertrauensliste geprüft.

## 7a. E-Mail-Prüfung

Erkannt wird eine Mail an ihren Kopfzeilen. `mail.py` zerlegt sie mit dem Python-Modul `email` und lädt nichts nach.

| Teil | Verfahren |
|---|---|
| Von, An, Kopie, Betreff | Textregeln und unsichtbare Zeichen, sichtbar für die KI. Weitere Kopfzeilen nur geprüft, nicht weitergegeben |
| HTML | `html_.py` bestimmt je Textstelle die wirksame Formatierung aus `<style>`, `style=` und alten Attributen |
| Text und HTML nebeneinander | Weitergegeben wird nur HTML, weil Mailprogramme das zeigen. Weicht der reine Text stark ab, ist das ein Befund |
| Bilder im Text | `cid:` und `data:` laufen durch die Bildprüfung. Bilder aus dem Netz werden nur vermerkt |
| Anhänge | PDF, DOCX, Bilder, einfacher Text und angehängte Mails (bis 5 Ebenen) mit den vorhandenen Prüfungen |

**Verborgen** sind `display`, `visibility`, `opacity`, Größe null, Schrift unter 2,5 pt, Schriftfarbe wie Hintergrund und Text außerhalb der
Ansicht. Kurzer Vorschautext am Anfang (bis 250 Zeichen) und ausgeblendete Wiederholungen des sichtbaren Textes sind in Rundmails üblich und
geben nur einen Hinweis. Beides gilt nicht, sobald eine Textregel anschlägt. Unverständliche Formatregeln, die Farbe, Größe oder Anzeige
betreffen, führen zu „nicht prüfbar“.

**Adressen entfernen** (`defuse()`): Webadressen, Markdown-Verweise und HTML-Marken werden durch `[Link entfernt]` oder `[Bild entfernt]` ersetzt.
Das geschieht bei jeder Mail, unabhängig vom Befund. Text auf Hintergrundbildern wird nicht weitergegeben, weil offen ist, ob man ihn sieht.
Welche Domains vorkamen, steht im Bericht.

**Grenze:** Eine sichtbare Mail, die eine KI in normalem Geschäftston steuert, wird nicht erkannt. Ihr fehlen dann nur die Adressen.

## 8. Texterkennung

Genutzt wird die in Windows eingebaute OCR (`Windows.Media.Ocr`). Bevorzugt wird Deutsch, sonst Englisch, sonst die Sprache des Benutzerprofils.
Die Engine liefert keinen Vertrauenswert. Ersatz dafür:

- `quality()`: Anteil der Zeichen in Wörtern, die nach Sprache aussehen. Schwelle 0,75.
- `agreement()`: Übereinstimmung mit einer zweiten Lesung bei 1,25-facher Größe. Schwelle 0,8.

Bei schlechtem Ergebnis liest `read()` erneut: in anderer Größe, entrauscht und um 90, 180 und 270 Grad gedreht.

Fehlt die OCR, gelten Scans und Bilder als „nicht prüfbar“. Für ein anderes Betriebssystem müssen `_engine()` und `_recognize()` in `ocr.py` ersetzt werden.

## 9. Web-Schnittstelle

Sie dient der eigenen Oberfläche und ist keine öffentliche API.

| Aufruf | Zweck | Token |
|---|---|---|
| `GET /` | Oberfläche | nein |
| `GET /api/jobs` | Liste der Prüfungen | ja |
| `POST /api/jobs` | Datei hochladen (Feld `file`), Antwort 202 mit `id` | ja |
| `DELETE /api/jobs/{id}` | Bericht löschen, 409 während der Prüfung | ja |
| `GET /report/{id}` | HTML-Bericht | nein |
| `GET /report/{id}/json` | JSON-Bericht | nein |

Der Token steht in der Seite, wird bei jedem Start neu erzeugt und als Kopfzeile `X-Token` gesendet. Berichte sind nur über ihre zufällige
Kennung mit 128 Bit erreichbar. Zwei Prüfungen laufen gleichzeitig.

Ablage je Prüfung: `daten/<id>/` mit `job.json`, `report.json` und `report.html`. Der Ordner lässt sich mit `DOCGUARD_DATA` ändern.

## 10. Kommandozeile

`python -m docguard scan <Datei oder Ordner> ... [--out berichte]`

| Rückgabewert | Bedeutung |
|---|---|
| 0 | Alles freigegeben, auch mit Hinweis |
| 1 | Mindestens eine Datei in Quarantäne |
| 2 | Mindestens eine Datei nicht prüfbar, keine passenden Dateien gefunden oder falscher Aufruf |

`python -m docguard web [--port 8781] [--no-browser]`

## 11. Sicherheit

**Umgesetzt**

- Eigener Prozess je Datei mit Zeitgrenze von 15 Minuten, 4 GB Speichergrenze (Windows) und Netzsperre auf Python-Ebene
- Grenzen: 50 MB je Datei, 300 PDF-Seiten, 250 MB entpackt, 5000 ZIP-Einträge, 60 Millionen Bildpunkte, je E-Mail 200 Teile, 50 Anhänge und
  5 Ebenen
- XML ohne externe Entitäten und ohne Netzzugriff
- Bericht maskiert alle Inhalte, erlaubt kein JavaScript und wird abgeschottet ausgeliefert (CSP, `sandbox`)
- Webdienst nur auf 127.0.0.1, mit Prüfung des Hostnamens und Token gegen fremde Webseiten
- Hochgeladene Kopien werden nach der Prüfung gelöscht

**Offen**

- Der Prüfprozess hat die Rechte des Benutzers und läuft nicht in einem Container.
- Der Detektor kennt keine Benutzer, Rollen oder Protokolle, die Schleuse schon. Wer am Rechner angemeldet ist, kann die Berichte lesen.
- Berichte liegen unverschlüsselt auf der Festplatte und werden nicht automatisch gelöscht.

## 12. Bekannte Lücken

- Weicht nur ein einzelnes Wort oder eine Zahl vom Bild ab, wird das nicht gemeldet.
- Handschrift und sehr kleine Schrift in Bildern werden nicht zuverlässig gelesen.
- Umschriebene Anweisungen und andere Sprachen als Deutsch und Englisch können die Textregeln umgehen.
- DOCX ohne Bildvergleich, EMF- und WMF-Bilder ohne Textprüfung.
- Eingebettete Dateien und PDF-Anhänge werden gemeldet, aber nicht geprüft.
- Bilder in PDFs werden als Teil der gerenderten Seite geprüft. Verkleinerungstrick, Transparenz und Metadaten einzelner PDF-Bilder fehlen.
- E-Mails: MSG, winmail.dat, ZIP und Office-Dateien außer DOCX sind „nicht prüfbar“. HTML wird nicht gezeichnet, sich überdeckende Bereiche fallen
  nicht auf. Die Echtheit des Absenders und die Ziele von Links werden nicht geprüft. Zerlegt geschriebene Adressen (`beispiel[.]de`) bleiben stehen.
- Keine Steganografie-Prüfung und keine Erkennung von KI-Bildern oder Fälschungen anhand des Bildinhalts.

## 13. Tests

| Datei | Inhalt |
|---|---|
| `tests/test_engine.py` | 73 erzeugte PDF- und DOCX-Dateien, Textregeln, Unicode, Zeitgrenze, Bericht |
| `tests/test_image.py` | 45 erzeugte Bilder, Herkunft, kein Netzzugriff bei C2PA |
| `tests/test_mail.py` | 59 erzeugte E-Mails, verborgenes HTML, Entfernen von Adressen, Aufwandsgrenzen |
| `tests/test_web.py` | Ablauf, Zugriffsschutz, Größengrenze |
| `tests/test_schleuse.py` | Rechte, Zustände, Umgehungsversuche, Verschlüsselung, Weg bis zum MCP-Client |
| `tests/test_betrieb.py` | Betrieb hinter HTTPS-Proxy mit Pfad, MCP von einem anderen Rechner, Selbsttest |
| `tests/test_verwaltung.py` | Portalanmeldung, Optionen, Übersicht, Sammelaktionen, Textprüfung, CSV |

Letzter Lauf am 26.12.2026: alle 160 Tests bestanden.

| Korpus | Angriffe | Harmlos | Nicht prüfbar |
|---|---|---|---|
| PDF und DOCX | 44 von 44 erkannt | 21 von 21 freigegeben | 8 von 8 |
| Bilder | 19 von 19 erkannt | 21 von 21 freigegeben | 5 von 5 |
| E-Mails | 41 von 41 erkannt | 11 von 11 freigegeben, davon 3 mit Hinweis | 7 von 7 |

Zusätzlich geprüft, nicht im Projekt enthalten: 14 fremde PDFs (9 freigegeben, 5 Fachartikel mit zitierten Anweisungen in Quarantäne),
57 vorhandene Bilder ohne Fehlalarm und 8 Verkleinerungsangriffe auf Fotos, alle erkannt. Die Fehlalarmquote an echten Bewerbungen,
Angeboten und E-Mails ist noch nicht gemessen.

Richtwerte zur Dauer auf dem Entwicklungsrechner: PDF mit 21 Seiten 16 Sekunden, Foto mit 9 Millionen Bildpunkten etwa 10 Sekunden.

## 14. Abhängigkeiten

| Paket | Zweck |
|---|---|
| pypdfium2, pikepdf | PDF rendern und Struktur lesen |
| lxml | DOCX lesen |
| numpy, pillow | Bildverarbeitung |
| fastapi, uvicorn, python-multipart | Weboberfläche |
| zxing-cpp | QR-Codes und Barcodes |
| c2pa-python | Herkunftsnachweise |
| winrt-* | Windows-OCR |
| cryptography, pywin32 | Schleuse: Verschlüsselung, Windows-DPAPI |
| mcp | Schleuse: MCP-Server |

Feste Versionen stehen in `requirements.txt`, Testpakete in `requirements-dev.txt`.

## 15. Erweitern

**Neues Dateiformat:** Modul in `scanners/` mit `scan(path, image_dir) -> ScanResult` anlegen, Erkennung in `worker.py` ergänzen, Endung in
`docguard/__init__.py`, `static/index.html` und `static/app.js` eintragen, Testdateien ergänzen.

**Neue Textregel:** Muster in `content.py` ergänzen, dazu je einen Treffer und einen harmlosen Satz in `test_regeln_treffen` und
`test_regeln_schweigen`.

**Neue Befundklasse:** Konstante in `model.py`, Einstufung in `policy.py`, Bezeichnung in `report.py`.

**Schleuse:** Sie setzt auf `scan_file()` auf. An eine KI geht nur `visible_text` freigegebener Dokumente, nie der Bericht.

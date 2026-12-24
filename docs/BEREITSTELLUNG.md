# Bereitstellung im Netz

Für den Dauerbetrieb der Schleuse auf einem Windows-Rechner hinter einem Reverse Proxy mit HTTPS. Zum Ausprobieren genügt `schleuse.bat`.

## 1. Voraussetzungen

- **Windows 10 oder 11**, Python 3.12 oder neuer, 8 GB Arbeitsspeicher empfohlen (zwei Prüfungen gleichzeitig, je höchstens 4 GB)
- Windows-Sprachpaket Deutsch oder Englisch mit Texterkennung (OCR)
- Internetzugang nur für die Installation der Pakete, danach nicht mehr

**Windows Server:** Selbsttest und alle automatischen Tests laufen auf Windows Server 2025 (GitHub Actions). Ein Dauerbetrieb dort und ältere Versionen
sind nicht getestet. Der Selbsttest zeigt, ob die Texterkennung vorhanden ist.

**Linux:** nicht getestet und so nicht einsatzbereit. Es fehlen dort Texterkennung (Scans und Bilder blieben alle in Quarantäne), Speichergrenze und Schutz der
Schlüsseldatei durch das Betriebssystem. Nötig wären eine andere OCR in `docguard/ocr.py` (`_engine`, `_recognize`), neue Schwellenwerte samt vollem Testlauf
und ein Container ohne Netzzugang.

## 2. Zielbild

```
Browser / KI im LAN ──┐
                      ├─ HTTPS 443 ─> Reverse Proxy ─ HTTP 127.0.0.1:8780 ─> Schleuse ─> verschlüsselte Ablage
SSL-Portal ───────────┘              (gleicher Rechner)
```

- Die Schleuse lauscht weiterhin nur auf 127.0.0.1. Ins Netz geht allein der Reverse Proxy mit HTTPS.
- Nur die **Schleuse** (Port 8780) wird freigegeben. Der **Detektor** (`start.bat`, Port 8781) hat keine Anmeldung und darf nie ins Netz.

## 3. Schritte

Befehle in PowerShell. `C:\doc-guard` steht für den Programmordner. Er sollte nicht auf dem Desktop und nicht in einem synchronisierten Ordner liegen.

**Schritt 1: Einrichten und prüfen**

```powershell
cd C:\doc-guard
py -3 -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m docguard selbsttest
.venv\Scripts\python -m pytest -q
```

Beides muss ohne Fehler durchlaufen. Die Tests brauchen einige Minuten.

**Schritt 2: Dienstkonto anlegen**

Die Schleuse unter einem eigenen Windows-Konto ohne Administratorrechte betreiben. KI-Programme dürfen nicht unter diesem Konto laufen. Erst dadurch kann eine KI
auf demselben Rechner die Ablage nicht entschlüsseln. Das Konto braucht Leserechte am Programmordner und als einziges normales Konto Zugriff auf den Ablageordner.

**Schritt 3: Umgebung festlegen**

| Variable | Beispiel | Zweck |
|---|---|---|
| `DOCGUARD_SCHLEUSE` | `D:\schleuse-daten` | Ablageordner |
| `DOCGUARD_PUBLIC_URL` | `https://schleuse.firma.lan` | Adresse von außen. Lässt den Rechnernamen zu und schaltet das Cookie auf „nur HTTPS“ |

Ohne `DOCGUARD_PUBLIC_URL` antwortet die Schleuse über den Proxy mit Fehler 400. Beide Werte sind keine Geheimnisse.

**Schritt 4: Als Dienst starten**

Aufgabenplanung, Auslöser „Beim Start“, unter dem Dienstkonto, unabhängig von der Anmeldung, ohne Zeitlimit, mit Neustart bei Fehler. Gestartet wird:

```powershell
C:\doc-guard\.venv\Scripts\python.exe -m docguard schleuse --no-browser
```

Arbeitsordner ist `C:\doc-guard`. `schleuse.bat` eignet sich nicht für den Dienst, weil sie bei Fehlern auf eine Taste wartet.

Den Selbsttest danach **als Aufgabe unter dem Dienstkonto** wiederholen und die Ausgabe in eine Datei leiten. Texterkennung und Schlüsselschutz hängen vom Konto ab.
Im Test lief er unter dem Konto „Lokaler Dienst“ fehlerfrei.

**Schritt 5: Reverse Proxy mit HTTPS**

Jeder übliche Proxy passt (Caddy, IIS mit ARR, nginx). Anforderungen:

- Kopfzeile `Host` unverändert weitergeben
- Uploads bis 55 MB erlauben
- Kopfzeilen `Authorization`, `X-CSRF` und `Cookie` durchlassen, Antwort-Kopfzeilen wie `Content-Security-Policy` nicht verändern
- Inhalte und Zugangsschlüssel nicht mitschreiben
- Bei Betrieb unter einem Pfad (`/schleuse/`) den Pfad vor der Weitergabe entfernen und Aufrufe ohne Schrägstrich am Ende umleiten

Beispiel für Caddy mit eigener Zertifizierungsstelle (nicht getestet):

```
schleuse.firma.lan {
    tls internal
    request_body {
        max_size 55MB
    }
    reverse_proxy 127.0.0.1:8780
}
```

Die Firewall öffnet nur Port 443, und nur für das nötige Netz. Port 8780 bleibt geschlossen.

**Schritt 6: Ersteinrichtung**

Beim ersten Start legt die Schleuse die Datei `einrichtungscode.txt` in die Ablage. Damit legen Sie im Browser den ersten Administrator an, danach wird die Datei gelöscht. Legen Sie gleich einen zweiten an: Verliert der einzige sein Passwort, gibt es keinen Weg zurück.
Diesen Schritt vor der Freigabe im Portal abschließen.

**Schritt 7: Abnahme**

- [ ] Selbsttest unter dem Dienstkonto ohne Fehler
- [ ] Schleuse läuft nach einem Neustart des Rechners ohne Anmeldung
- [ ] Anmeldung, Upload, Bericht, Freigabe und Löschen im Browser von einem anderen Rechner aus
- [ ] Datei mit verstecktem Text landet in Quarantäne. Testdateien erzeugt `tests/corpus.py`, zum Beispiel `A_weiss.pdf`
- [ ] `http://<rechner>:8780` und `:8781` sind von einem anderen Rechner aus nicht erreichbar
- [ ] KI-Zugang liest ein freigegebenes Dokument und bekommt ein gesperrtes nicht
- [ ] Konto der KI kann den Ablageordner nicht öffnen
- [ ] Sicherung und Wiederherstellung einmal geprobt

## 4. SSL-Portal

| Art | Bewertung |
|---|---|
| **VPN-Tunnel** | Einfachster Weg. Der Client erreicht die Schleuse wie im LAN |
| **Reverse Proxy im Portal** | Gut. Das Portal sollte auf den Proxy des Zielrechners mit HTTPS zugreifen. `DOCGUARD_PUBLIC_URL` ist die Adresse, die in der Kopfzeile `Host` ankommt |
| **Umgeschriebene Webseite (ohne Client)** | Unsicher, vorab testen. Solche Portale verändern Seiten, Cookies und Kopfzeilen |

Vorbereitet ist: Die Oberfläche nutzt nur relative Adressen und lief im Test hinter einem HTTPS-Proxy mit vorangestelltem Pfad. Mit einem echten Portal wurde nicht getestet.

- Es ist nur **eine** öffentliche Adresse vorgesehen. Unterscheiden sich die Namen im LAN und im Portal, den Proxy den `Host` vereinheitlichen lassen oder `create_app` erweitern.
- Mehrstufige Anmeldung (MFA) am Portal verlangen. Die Schleuse selbst hat nur Name und Passwort.
- Eine Portal-Anmeldung vor `/v1` blockiert Programme und KI. Deshalb KI-Zugänge im LAN lassen oder dafür eine eigene Regel einrichten.

## 5. KI anbinden

KI auf einem **anderen Rechner**: Dort genügen Python, das Paket `mcp==2.4.1` und die einzelne Datei `docguard/schleuse/mcp_server.py`.

| Variable | Wert |
|---|---|
| `DOCGUARD_URL` | `https://schleuse.firma.lan`, ohne `/v1`. Andere Rechner nur über HTTPS |
| `DOCGUARD_TOKEN` | Zugangsschlüssel mit Recht „Lesen“, aus einem Geheimnisspeicher |
| `SSL_CERT_FILE` | Nur falls nötig: Datei mit dem Stammzertifikat der eigenen Zertifizierungsstelle |

Den Schlüssel nie in Konfigurationsdateien, Chat oder Git schreiben. KI auf **demselben** Rechner: siehe [SCHLEUSE.md](SCHLEUSE.md), Abschnitt 2.

Für jede KI einen eigenen Zugang mit eigenem Bereich anlegen.

## 6. Betrieb

- **Umzug auf einen anderen Rechner:** nicht möglich. Die Ablage ist an das Windows-Konto gebunden.
- **Sicherung:** Dienst anhalten, ganzen Ablageordner kopieren, Dienst starten. Wiederherstellen geht nur unter demselben Windows-Konto. Setzt ein Administrator dessen Passwort
  zurück, können die Daten verloren sein. Deshalb das Verfahren vor dem echten Betrieb proben.
- **Aktualisieren:** Dienst anhalten, Ablage sichern, Programmordner ersetzen, Pakete installieren, Selbsttest und Tests, Dienst starten.
- **Nur eine Instanz** je Ablage starten.
- **Datenschutz:** Berichte enthalten versteckten Text im Klartext, dazu personenbezogene Daten. Aufbewahrungsfrist unter „Verwaltung“ festlegen.
- **Sperre nach Fehlversuchen:** Fünf falsche Passwörter sperren einen Namen für fünf Minuten. Wer Namen kennt, kann damit stören. Am Proxy eine zusätzliche Bremse vorsehen.

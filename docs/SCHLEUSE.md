# Schleuse

Dokumente erreichen eine KI nur als geprüfter, freigegebener Text. Die KI bekommt weder die Datei noch den Prüfbericht.

```
Mensch oder Programm ──> Eingang ──> Prüfung ──> unauffällig ──> freigegeben ──> REST / MCP ──> KI
                                        └──> auffällig oder nicht prüfbar ──> Quarantäne ──> Mensch entscheidet
```

## 1. Einrichten

1. `schleuse.bat` starten. Im Fenster steht ein Einrichtungscode, bis zur Einrichtung auch in `einrichtungscode.txt` in der Ablage.
2. Im Browser (<http://127.0.0.1:8780/>) mit diesem Code den ersten Administrator anlegen.
3. Unter „Verwaltung“ einen Zugang mit dem Recht „Lesen“ anlegen. Der Schlüssel wird nur einmal angezeigt.
4. Den Schlüssel sicher ablegen, siehe Abschnitt 2.

Solange das Fenster offen ist, läuft die Schleuse.

## 2. KI anbinden (MCP)

Schlüssel einmal speichern, im Projektordner. Die Eingabe bleibt verdeckt, abgelegt wird per Windows-DPAPI für das eigene Konto:

```powershell
powershell -ExecutionPolicy Bypass -File .\mcp-start.ps1 -Speichern
```

Eintrag für ein MCP-fähiges Programm. `PROJEKT` ist der Ordner mit `schleuse.bat`:

```json
{
  "mcpServers": {
    "schleuse": {
      "command": "powershell",
      "args": ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "PROJEKT\\mcp-start.ps1"]
    }
  }
}
```

Mehrere Zugänge unterscheidet `-Name`, beim Speichern und im Eintrag. Wer schon einen Geheimnisspeicher nutzt, startet stattdessen
`python -m docguard mcp` mit der Umgebungsvariablen `DOCGUARD_TOKEN`. Den Schlüssel nie offen in die Konfiguration schreiben.

Der Speicherort schützt nicht vor Programmen, die unter demselben Windows-Konto Befehle ausführen dürfen. Der Zugang kann aber nur freigegebene Texte lesen.

| Werkzeug | Zweck |
|---|---|
| `liste_dokumente(ab)` | Freigegebene Dokumente des Bereichs |
| `lies_dokument(kennung, teil)` | Sichtbarer Text, in Teilen zu 40.000 Zeichen |

Beide Werkzeuge lesen nur. Einreichen über MCP gibt es absichtlich nicht: Dafür müsste die KI die ungeprüfte Datei schon in der Hand haben.

**Wichtig:** Die Schleuse schützt nur, wenn die KI keinen anderen Weg zu den Originalen hat. Dateien nicht zusätzlich in den Chat hochladen und
nicht in Ordnern ablegen, auf die das KI-Programm zugreift.

## 3. REST

Adresse `http://127.0.0.1:8780`, Kopfzeile `Authorization: Bearer <Schlüssel>`.

| Aufruf | Recht | Ergebnis |
|---|---|---|
| `POST /v1/dokumente` (Feld `file`) | Einreichen | 202 mit `id` |
| `GET /v1/dokumente?ab=0` | beide | Einreichen: eigene Dokumente mit Zustand. Lesen: freigegebene des Bereichs |
| `GET /v1/dokumente/{id}` | beide | Zustand oder Angaben |
| `GET /v1/dokumente/{id}/text` | Lesen | `text` und Angaben |

Fehler: 401 Schlüssel ungültig, 403 Recht fehlt, 404 nicht vorhanden, 413 zu groß, 415 Dateityp nicht zugelassen, 429 zu viele wartende Dokumente. Mit „Lesen“ sehen unbekannte,
fremde und gesperrte Dokumente gleich aus (404).

## 4. Zustände

| Zustand | Bedeutung | Text für die KI |
|---|---|---|
| `wartet`, `laeuft` | Noch nicht geprüft | nein |
| `quarantaene` | Auffällig oder nicht prüfbar, ein Mensch entscheidet | nein |
| `freigegeben` | Automatisch bei „Freigabe“ und „Freigabe mit Hinweis“, sonst durch einen Menschen | ja |
| `abgelehnt` | Von einem Menschen gesperrt | nein |

Jede Entscheidung braucht eine Begründung. Eine Freigabe lässt sich zurücknehmen, bereits abgerufene Texte nicht. „Erneut prüfen“ sperrt sofort und
prüft mit den aktuellen Regeln. Nach einem Absturz werden offene Prüfungen beim nächsten Start wiederholt.

Ist der sichtbare Text selbst eine Anweisung an eine KI, gelangt er nach einer menschlichen Freigabe zur KI. Deshalb zeigt die Oberfläche vorher genau diesen Text.

## 5. Rollen und Bereiche

| Rolle | Darf |
|---|---|
| Leser | Freigegebene Dokumente und deren Text ansehen. Keine Berichte, keine Hinweise auf gesperrte Dokumente |
| Prüfer | Hochladen, Dokumente ansehen, entscheiden, Übersicht, Textprüfung, CSV-Liste, Original laden (wird protokolliert) |
| Administrator | Zusätzlich löschen, Benutzer, Zugänge und Optionen verwalten, System prüfen, Protokoll lesen und laden |

Bereiche trennen die Zugänge von Programmen und KI, zum Beispiel `Personal` und `Vergabe`. Ein Benutzer ohne eingetragene Bereiche
sieht alle. Mit Bereichen gilt die Grenze überall: Liste, Bericht, Entscheidung, Hochladen, Übersicht und CSV. Fremde Dokumente sehen aus wie nicht vorhanden.

**Optionen** (Verwaltung, „Regeln und Optionen“). Sie können die Freigabe nur strenger machen, nie lockerer:

| Option | Wirkung |
|---|---|
| Vier-Augen-Freigabe | Zwei verschiedene Personen müssen zustimmen. Erneut prüfen verwirft die erste Zustimmung |
| Bereiche ohne automatische Freigabe | Jedes Dokument wartet auf einen Menschen |
| Eigene Suchbegriffe | Ein Treffer im sichtbaren Text oder Dateinamen hält das Dokument zurück |
| Größte Datei, Dateitypen | Begrenzt die Annahme (413, 415). Wer die Dateitypen schon einmal gespeichert hat, muss EML nach der Aktualisierung selbst anhaken |
| Aufbewahrung | Löscht entschiedene Dokumente nach der Frist |

Sammelaktionen gibt es für Ablehnen, Erneut prüfen und Löschen. Freigeben geht absichtlich nur einzeln. Zugänge für Programme können ein Ablaufdatum haben.

**Anmeldung über ein Portal.** Ist `DOCGUARD_PORTAL_KEY` gesetzt (Datei mit mindestens 32 Zeichen), nimmt die Schleuse die Kopfzeile `X-DocGuard-Portal` an:
`v1:Zeit:Person:Rolle:HMAC-SHA256`. Person ist `{"id","name"}` in Base64url, Rolle 1 Leser, 2 Prüfer, 3 Administrator. Unterschrieben wird
`v1\nZeit\nPerson\nRolle\nMETHODE\nPfad?Abfrage`, gültig 60 Sekunden. Eine ungültige Angabe wird mit 401 abgewiesen und fällt nie auf die eigene Anmeldung zurück.
Die Rolle bestimmt das Portal bei jedem Aufruf, Bereiche und Sperren bestimmt die Schleuse. Wer den Schlüssel lesen kann, kann sich als jeder ausgeben.
`DOCGUARD_PORTAL_HOME` setzt das Ziel des Links „Zum Portal“, ohne Angabe fehlt der Link.

## 6. Sicherheit

**Umgesetzt**

- Originale, Berichte und Texte liegen mit AES-256-GCM verschlüsselt in `%LOCALAPPDATA%\doc-guard\schleuse` (änderbar mit `DOCGUARD_SCHLEUSE`).
  Der Schlüssel ist per Windows-DPAPI an das Windows-Konto gebunden. Dateinamen, Bereiche, Begründungen und Protokoll stehen unverschlüsselt in `schleuse.db`.
- Ausgabeordner und Originale sind getrennt. REST und MCP lesen nur die Ausgabe.
- Passwörter als scrypt-Hash, Zugangsschlüssel und Sitzungen als SHA-256-Hash. Fünf Fehlversuche sperren einen Namen für fünf Minuten.
- Schutz gegen fremde Webseiten durch `SameSite`-Cookie, CSRF-Kopfzeile und Prüfung des Hostnamens. Der Dienst lauscht nur auf 127.0.0.1, von außen ist HTTPS Pflicht.
- Vor der Ausgabe werden Steuer-, Richtungs- und unsichtbare Zeichen entfernt. Auffällige Dateinamen werden ersetzt.
- Der Prüfprozess hat höchstens 4 GB Speicher, darf kaum Unterprozesse starten, endet samt Unterprozessen nach 15 Minuten und
  sperrt Netzverbindungen auf Python-Ebene.
- Das Protokoll ist verkettet und versiegelt. Nachträgliche Änderungen und Lücken fallen auf.

**Grenzen**

- Ein Programm, das unter demselben Windows-Konto läuft und Befehle ausführen darf, könnte die Ablage entschlüsseln. Das betrifft auch KI-Agenten mit
  Zugriff auf die Kommandozeile. Für echte Trennung die Schleuse unter einem eigenen Windows-Konto oder auf einem eigenen Rechner betreiben.
- Während der Prüfung liegt die Datei kurz unverschlüsselt im Temp-Ordner.
- Der Prüfprozess ist kein Container. Eine Sicherheitslücke in einer der Bibliotheken könnte seine Schranken umgehen, auch die Netzsperre.
- Werden die jüngsten Einträge am Ende des Protokolls gelöscht, fällt das nicht auf.
- Kein eigenes TLS. Für den Betrieb im Netz braucht es einen Reverse Proxy mit HTTPS, siehe [BEREITSTELLUNG.md](BEREITSTELLUNG.md).
- Alle Lücken der Prüfung gelten auch hier, siehe [TECHNIK.md](TECHNIK.md), Abschnitt 12.

## 7. Sicherung und Löschen

Eine Sicherung braucht den ganzen Ordner und lässt sich nur mit demselben Windows-Konto öffnen. Ohne `schluessel.dat` sind die Inhalte verloren.

Automatisches Löschen ist ab Werk aus. Unter „Verwaltung“ lässt sich eine Frist für freigegebene und abgelehnte Dokumente setzen. Das Protokoll bleibt erhalten
und enthält Kennung, Zeitpunkt, Namen der Benutzer und Begründungen.

## 8. Aufbau

| Datei | Aufgabe |
|---|---|
| `docguard/schleuse/tresor.py` | Verschlüsselte Dateien |
| `docguard/schleuse/ablage.py` | Datenbank, Zustände, Benutzer, Zugänge, Protokoll |
| `docguard/schleuse/server.py` | Oberfläche und REST |
| `docguard/schleuse/portal.py` | Unterschriebene Anmeldung durch ein Portal |
| `docguard/schleuse/mcp_server.py` | MCP-Server, kennt nur REST |
| `docguard/schleuse/static/` | Prüfoberfläche |
| `docguard/kaefig.py` | Schranken für den Prüfprozess |

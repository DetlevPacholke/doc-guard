# Sicherheitslücken melden

Bitte **kein** öffentliches Issue anlegen. Nutzen Sie auf GitHub den Reiter **Security** und dort **Report a vulnerability**.
Die Meldung ist dann nur für die Betreuer sichtbar.

Hilfreich sind Version, Windows-Version, Schritte zum Nachstellen und eine **selbst erzeugte** Beispieldatei. Schicken Sie keine echten Bewerbungen,
Angebote oder andere Dokumente mit personenbezogenen Daten.

## Was als Lücke zählt

- Text aus einem gesperrten Dokument, einem Bericht oder Original gelangt über REST oder MCP nach außen
- Freigabe ohne die nötigen Rechte, Umgehen der Anmeldung oder der Bereichsgrenzen
- Ausbruch aus dem Prüfprozess durch eine präparierte Datei
- Versteckter Text in einem unterstützten Format, der automatisch freigegeben wird

Die bekannten Lücken stehen in [docs/TECHNIK.md](docs/TECHNIK.md), Abschnitt 12, und in [docs/SCHLEUSE.md](docs/SCHLEUSE.md), Abschnitt 6.
Neue Umgehungen, die dort noch nicht stehen, sind willkommen.

## Unterstützte Versionen

Korrekturen gibt es nur für die neueste Version. Das Projekt wird ohne zugesagte Reaktionszeit betreut.

---

**English:** Please do not open a public issue. Use **Security → Report a vulnerability** on GitHub. Only attach files you created yourself, never real documents.

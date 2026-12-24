# Mitmachen

Fehler und Vorschläge bitte als Issue, Sicherheitslücken nur über [SECURITY.md](SECURITY.md).

1. Regeln in [AGENTS.md](AGENTS.md) lesen. Sie gelten für Menschen und KI-Assistenten.
2. Einrichten und testen:

   ```powershell
   py -3 -m venv .venv
   .venv\Scripts\python -m pip install -r requirements-dev.txt
   .venv\Scripts\python -m pytest -q
   ```

3. Zu jeder neuen Erkennung gehören ein Angriff und ein harmloses Gegenstück im Testbestand.

**Keine echten Dokumente** in Issues, Tests oder Commits. Testdaten werden erzeugt. Beiträge stehen unter der Apache-Lizenz 2.0.

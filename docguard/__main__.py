"""Kommandozeile: python -m docguard web | scan <Datei oder Ordner> ... | schleuse | mcp | selbsttest"""
from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import EXTENSIONS
from .engine import scan_file


def main(argv=None) -> int:
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="docguard", description="Findet verdeckte KI-Anweisungen in PDF, DOCX, Bildern und E-Mails.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan", help="Dateien oder Ordner prüfen")
    s.add_argument("paths", nargs="+", type=Path)
    s.add_argument("--out", type=Path, default=Path("berichte"), help="Ordner für Berichte (Vorgabe: berichte)")
    w = sub.add_parser("web", help="Weboberfläche auf diesem Rechner starten")
    w.add_argument("--port", type=int, default=8781)
    w.add_argument("--no-browser", action="store_true")
    g = sub.add_parser("schleuse", help="Schleuse mit Prüfoberfläche und REST-Zugang starten")
    g.add_argument("--port", type=int, default=8780)
    g.add_argument("--no-browser", action="store_true")
    sub.add_parser("mcp", help="MCP-Server für KI-Programme (wird vom KI-Programm gestartet)")
    sub.add_parser("selbsttest", help="Prüft, ob doc-guard auf diesem Rechner richtig arbeitet")
    a = ap.parse_args(argv)
    if a.cmd == "selbsttest":
        from .schleuse.server import data_dir
        from .selbsttest import run
        return run(data_dir())
    if a.cmd == "mcp":
        from .schleuse.mcp_server import main as mcp
        mcp()
        return 0
    if a.cmd == "schleuse":
        from .schleuse.server import serve
        serve(a.port, not a.no_browser)
        return 0
    if a.cmd == "web":
        from .web import serve
        serve(a.port, not a.no_browser)
        return 0

    files = []
    for p in a.paths:
        if p.is_dir():
            files += sorted(f for f in p.rglob("*") if f.suffix.lower() in EXTENSIONS and not f.name.startswith("~$"))
        elif p.is_file():
            files.append(p)
        else:
            ap.error(f"nicht gefunden: {p}")
    if not files:
        print("Keine passenden Dateien gefunden (PDF, DOCX, JPG, PNG, WEBP, TIFF, GIF, BMP, EML).")
        return 2
    a.out.mkdir(parents=True, exist_ok=True)
    worst = 0
    with ThreadPoolExecutor(2) as pool:
        for f, (rep, html) in zip(files, pool.map(scan_file, files)):
            stem = f"{f.stem}_{rep['sha256'][:8]}"
            (a.out / f"{stem}.html").write_text(html, encoding="utf-8")
            (a.out / f"{stem}.json").write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"{rep['label']:<22} {f}")
            worst = max(worst, {"freigabe": 0, "hinweis": 0, "quarantaene": 1, "nicht_pruefbar": 2}[rep["status"]])
    print(f"Berichte: {a.out.resolve()}")
    return worst


if __name__ == "__main__":
    raise SystemExit(main())

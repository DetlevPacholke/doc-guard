"""Schleuse als lokaler Dienst: Prüfoberfläche (Anmeldung) und REST-Zugang /v1 (Zugangsschlüssel)."""
from __future__ import annotations

import csv
import io
import os
import platform
import re
import secrets
import shutil
import socket
import tempfile
import threading
import time
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote, urlsplit

from fastapi import Body, Depends, FastAPI, Form, Header, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .. import RULES_VERSION, __version__, content, limits as L
from ..engine import scan_file
from ..scanners import unicode_
from . import portal
from .ablage import HELD, OPTIONS, ORIGINALS, REJECTED, RELEASED, RUNNING, WAITING, Ablage, Fehler, _found, public_name

STATIC = Path(__file__).parent / "static"
FILES = {"app.js": STATIC / "app.js", "schleuse.css": STATIC / "schleuse.css", "app.css": STATIC.parent.parent / "static" / "app.css"}
COOKIE = "schleuse"
MAX_WAITING = 500
FAILS, LOCK_SECONDS = 5, 300
DECISIONS = {"freigeben", "ablehnen", "zuruecknehmen", "neu"}


def public_host(url: str) -> str:
    """Rechnername aus DOCGUARD_PUBLIC_URL. Von außen nur mit HTTPS, sonst gingen Passwörter offen durchs Netz."""
    u = urlsplit(url)
    if u.scheme != "https" or not u.hostname or "*" in u.hostname:
        raise SystemExit("DOCGUARD_PUBLIC_URL muss eine https-Adresse sein, zum Beispiel https://schleuse.firma.lan")
    return u.hostname


def data_dir() -> Path:
    return Path(os.environ.get("DOCGUARD_SCHLEUSE") or Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "doc-guard" / "schleuse")


def create_app(root: Path, public_url: str = "", portal_key: bytes | None = None, portal_home: str = "") -> FastAPI:
    hosts = ["127.0.0.1", "localhost"] + ([public_host(public_url)] if public_url else [])
    store = Ablage(root)
    pool = ThreadPoolExecutor(2)
    setup_code, code_file = secrets.token_urlsafe(16), root / "einrichtungscode.txt"
    if store.has_users():
        code_file.unlink(missing_ok=True)
    else:
        code_file.write_text(setup_code, encoding="utf-8")  # als Dienst gibt es kein Fenster, in dem der Code stehen könnte
    fails: dict[str, list[float]] = {}
    fail_lock, test_lock, started = threading.Lock(), threading.Lock(), time.time()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=hosts)
    app.state.store, app.state.pool, app.state.setup_code = store, pool, setup_code

    @app.exception_handler(Fehler)
    async def known(_, e: Fehler):
        return JSONResponse({"detail": str(e)}, e.code)

    @app.middleware("http")
    async def headers(request, call_next):
        r = await call_next(request)
        r.headers.setdefault("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                             "frame-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        r.headers.update({"X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Cache-Control": "no-store"})
        return r

    # ---- Prüfung ----
    def work(doc: str):
        try:
            if not store.start(doc):
                return
            data = store.tresor.read(ORIGINALS, doc, "original")
            if data is None:
                raise OSError("Original fehlt")
            d = store.get(doc)
            # Der Scanner braucht eine Datei. Sie liegt nur für die Dauer der Prüfung unverschlüsselt im Temp-Ordner.
            with tempfile.TemporaryDirectory(prefix="docguard-", ignore_cleanup_errors=True) as tmp:
                src = Path(tmp) / "eingang.bin"
                src.write_bytes(data)
                rep, html = scan_file(src, d["name"])
            if rep["sha256"] != d["sha256"]:
                raise OSError("Datei wurde verändert")
            store.finish(doc, rep, html)
        except Exception as e:  # im Zweifel keine Freigabe
            try:
                store.finish(doc, {"status": "nicht_pruefbar", "label": "Nicht prüfbar", "errors": [type(e).__name__], "findings": [],
                                   "visible_text": ""}, "<p>Die Prüfung ist mit einem internen Fehler abgebrochen.</p>")
            except Exception:
                pass  # bleibt „läuft“ und wird beim nächsten Start neu geprüft

    def take(file: UploadFile, area: str, source: str) -> str:
        if len(store.unfinished()) >= MAX_WAITING:
            raise HTTPException(429, "Zu viele Dokumente warten auf die Prüfung. Bitte später erneut versuchen.")
        types, mb = store.option("typen"), store.option("max_mb")
        if len(types) < len(OPTIONS["typen"][0]) and Path(file.filename or "").suffix.lower() not in types:
            raise HTTPException(415, "Dieser Dateityp ist nicht zugelassen. Erlaubt: " + ", ".join(t[1:].upper() for t in types))
        limit = min(L.MAX_FILE_BYTES, mb * 1024 * 1024)
        data = file.file.read(limit + 1)
        if len(data) > limit:
            raise HTTPException(413, f"Datei ist größer als {mb} MB")
        doc = store.add(data, file.filename or "Dokument", area, source)
        pool.submit(work, doc)
        return doc

    # ---- Anmeldung ----
    def who(request: Request) -> dict | None:
        """Portal oder eigene Anmeldung. Eine ungültige Portalangabe fällt nie auf das Cookie zurück."""
        signed = request.headers.get(portal.HEADER)
        if signed is None:
            return store.session(request.cookies.get(COOKIE, ""))
        query = request.scope["query_string"].decode("latin-1")
        path = request.scope["raw_path"].decode("latin-1") + ("?" + query if query else "")
        found = portal.verify(portal_key, signed, request.method, path) if portal_key else None
        u = store.portal_user(*found) if found else None
        if u:
            code_file.unlink(missing_ok=True)
        return u

    def user(request: Request) -> dict:
        u = who(request)
        if not u:
            raise HTTPException(401, "Bitte anmelden.")
        if request.method != "GET" and not secrets.compare_digest(request.headers.get("x-csrf", "").encode(), u["csrf"].encode()):
            raise HTTPException(403, "Sitzung abgelaufen. Bitte Seite neu laden.")
        return u

    def admin(u: dict = Depends(user)) -> dict:
        if u["rolle"] != "admin":
            raise HTTPException(403, "Dafür braucht es die Rolle Administrator.")
        return u

    def reviewer(u: dict = Depends(user)) -> dict:
        if u["rolle"] not in ("pruefer", "admin"):
            raise HTTPException(403, "Dafür braucht es die Rolle Prüfer.")
        return u

    def visible(doc: str, u: dict) -> dict:
        """Fremde Bereiche und für Leser alles Gesperrte sehen aus wie nicht vorhanden."""
        d = store.get(doc)
        if u["bereiche"] and d["bereich"] not in u["bereiche"] or u["rolle"] == "leser" and d["zustand"] != RELEASED:
            raise HTTPException(404, "Dokument nicht gefunden")
        return d

    def throttled(name: str, check):
        """Höchstens fünf Fehlversuche in fünf Minuten je Name. Der Versuch zählt schon vor der Prüfung, auch bei Gleichzeitigkeit."""
        key = name.strip().lower()[:60]
        with fail_lock:
            for k in [k for k, v in fails.items() if v[-1] < time.time() - LOCK_SECONDS]:
                del fails[k]
            recent = [t for t in fails.get(key, []) if t > time.time() - LOCK_SECONDS]
            if len(recent) >= FAILS:
                raise HTTPException(429, "Zu viele Fehlversuche. Bitte fünf Minuten warten.")
            fails[key] = recent + [time.time()]
        result = check()
        if result:
            with fail_lock:
                fails.pop(key, None)
        return result

    @app.get("/", response_class=HTMLResponse)
    def index():
        return (STATIC / "index.html").read_text(encoding="utf-8").replace("{{version}}", __version__)

    @app.get("/static/{name}")
    def static(name: str):
        if name not in FILES:
            raise HTTPException(404)
        return FileResponse(FILES[name])

    @app.get("/api/ich")
    def me(request: Request):
        u = who(request) or {}
        areas = [a for a in store.areas() if not u.get("bereiche") or a in u["bereiche"]] if u else []
        return {"einrichten": not u and not store.has_users(), "name": u.get("name"), "rolle": u.get("rolle"), "csrf": u.get("csrf"),
                "portal": u.get("portal", False), "portalSeite": portal_home if u.get("portal") else "", "bereiche": areas, "nurBereiche": bool(u.get("bereiche")),
                "typen": store.option("typen") if u else [], "maxMb": store.option("max_mb") if u else 0}

    @app.post("/api/einrichten")
    def setup(name: str = Body(), passwort: str = Body(), code: str = Body()):
        if store.has_users():
            raise HTTPException(409, "Die Einrichtung ist bereits abgeschlossen.")
        if not throttled("einrichtung", lambda: secrets.compare_digest(code.strip().encode(), setup_code.encode())):
            raise HTTPException(403, "Der Einrichtungscode stimmt nicht. Er steht im Programmfenster und in der Datei einrichtungscode.txt in der Ablage.")
        store.add_user(name, passwort, "admin", "", first=True)
        code_file.unlink(missing_ok=True)
        return {"ok": True}

    @app.post("/api/anmelden")
    def login(response: Response, name: str = Body(), passwort: str = Body()):
        got = throttled(name, lambda: store.login(name, passwort))
        if not got:
            store.log("unbekannt", "Anmeldung fehlgeschlagen", "", name[:60])
            raise HTTPException(401, "Name oder Passwort stimmt nicht.")
        response.set_cookie(COOKIE, got[0], httponly=True, samesite="strict", path="/", secure=bool(public_url))
        return {"ok": True}

    @app.post("/api/abmelden")
    def logout(request: Request, response: Response, u: dict = Depends(user)):
        if not u["portal"]:
            store.logout(request.cookies[COOKIE])
        response.delete_cookie(COOKIE)
        return {"ok": True}

    @app.post("/api/passwort")
    def password(alt: str = Body(), neu: str = Body(), u: dict = Depends(user)):
        if u["portal"]:
            raise HTTPException(409, "Dieses Konto meldet sich über das Portal an.")
        if not throttled(u["name"], lambda: store.check_password(u["name"], alt)):
            raise HTTPException(403, "Das bisherige Passwort stimmt nicht.")
        store.set_password(u["id"], neu, u["name"])
        return {"ok": True}

    # ---- Dokumente für Menschen ----
    VIEWS = {"offen": (HELD,), "pruefung": (WAITING, RUNNING), "freigegeben": (RELEASED,), "abgelehnt": (REJECTED,), "alle": ()}

    def query(u: dict, sicht: str, bereich: str, suche: str, von: str, bis: str) -> dict:
        if sicht not in VIEWS or any(x and not re.fullmatch(r"\d{4}-\d\d-\d\d", x) for x in (von, bis)):
            raise HTTPException(422, "Ungültiger Filter")
        states = (RELEASED,) if u["rolle"] == "leser" else VIEWS[sicht]
        return {"states": states, "area": bereich or None, "areas": u["bereiche"], "text": suche, "since": von, "until": bis}

    @app.get("/api/dokumente")
    def documents(sicht: str = "offen", ab: int = 0, bereich: str = "", suche: str = "", von: str = "", bis: str = "", u: dict = Depends(user)):
        if not 0 <= ab < 1 << 40:
            raise HTTPException(422, "Unbekannte Ansicht")
        docs = store.list(**query(u, sicht, bereich, suche, von, bis), limit=101, offset=ab)
        if u["rolle"] == "leser":  # Leser erfahren nichts über zurückgehaltene Dokumente, auch keine Anzahl
            return {"dokumente": [public(d) | {"bereich": d["bereich"], "zustand": d["zustand"], "ergebnis": None, "status": None} for d in docs[:100]],
                    "mehr": len(docs) > 100, "offen": 0, "pruefung": 0}
        return {"dokumente": docs[:100], "mehr": len(docs) > 100, "offen": store.count(HELD, areas=u["bereiche"]),
                "pruefung": store.count(WAITING, RUNNING, areas=u["bereiche"])}

    @app.get("/api/uebersicht")
    def overview(u: dict = Depends(reviewer)):
        return store.stats(u["bereiche"])

    @app.post("/api/dokumente", status_code=202)
    def upload(file: UploadFile, bereich: str = Form("Allgemein"), u: dict = Depends(reviewer)):
        if u["bereiche"] and bereich.strip() not in u["bereiche"]:
            raise HTTPException(403, "Für diesen Bereich haben Sie kein Recht.")
        return {"id": take(file, bereich.strip(), u["name"])}

    @app.get("/api/dokumente/{doc}")
    def document(doc: str, u: dict = Depends(user)):
        d = visible(doc, u)
        if u["rolle"] == "leser":
            return {**public(d), "bereich": d["bereich"], "zustand": d["zustand"], "text": store.released_text(doc)}
        return {**d, "text": store.preview(doc), "verlauf": store.history(doc), "gleiche": store.twins(doc, u["bereiche"]),
                "vierAugen": store.option("vier_augen")}

    @app.get("/api/dokumente/{doc}/original")
    def original(doc: str, u: dict = Depends(reviewer)):
        d = visible(doc, u)
        data = store.tresor.read(ORIGINALS, doc, "original")
        if data is None:
            raise HTTPException(404, "Original nicht vorhanden")
        store.log(u["name"], "Original heruntergeladen", doc)
        # Immer als Download und nie mit dem echten Typ, damit der Browser fremde Inhalte nicht öffnet
        return Response(data, media_type="application/octet-stream",
                        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(d['name'], safe='')}"})

    def act(doc: str, action: str, reason: str, u: dict) -> str:
        visible(doc, u)
        if action == "loeschen":
            admin(u)
            store.delete(doc, u["name"])
            return "geloescht"
        if action == "neu":
            store.recheck(doc, u["name"])
            pool.submit(work, doc)
            return WAITING
        return store.decide(doc, action, reason, u["name"])

    @app.post("/api/dokumente/{doc}/{action}")
    def decide(doc: str, action: str, begruendung: str = Body("", embed=True), u: dict = Depends(reviewer)):
        visible(doc, u)
        if action not in DECISIONS:
            raise HTTPException(404)
        return {"ok": True, "zustand": act(doc, action, begruendung, u)}

    @app.post("/api/sammel")
    def bulk(ids: list[str] = Body(), aktion: str = Body(), begruendung: str = Body(""), u: dict = Depends(reviewer)):
        """Sammelaktionen. Freigeben fehlt absichtlich: Jeden Text soll ein Mensch einzeln ansehen."""
        if aktion not in ("ablehnen", "neu", "loeschen") or not 1 <= len(ids) <= 100:
            raise HTTPException(422, "Diese Sammelaktion gibt es nicht.")
        if aktion == "loeschen":
            admin(u)
        done, failed = 0, []
        for doc in dict.fromkeys(ids):
            try:
                act(doc, aktion, begruendung, u)
                done += 1
            except (Fehler, HTTPException) as e:
                failed.append({"id": doc, "grund": str(e) if isinstance(e, Fehler) else e.detail})
        return {"erledigt": done, "fehler": failed}

    @app.delete("/api/dokumente/{doc}")
    def delete(doc: str, u: dict = Depends(admin)):
        act(doc, "loeschen", "", u)
        return {"ok": True}

    @app.post("/api/textpruefung")
    def check_text(text: str = Body(embed=True, max_length=200_000), u: dict = Depends(reviewer)):
        """Prüft eingefügten Text mit den Textregeln. Nichts davon wird gespeichert."""
        return {"treffer": [{"regel": k, "stelle": t} for k, t in content.hits(text)] + [{"regel": k, "stelle": ""} for k in content.markers(text)],
                "unsichtbar": [{"regel": f.technique, "stelle": f.text[:500]} for f in unicode_.scan(text, "Text")],
                "begriffe": _found(store.option("begriffe"), text)}

    def table(name: str, head: list[str], rows) -> Response:
        """CSV für Tabellenprogramme. Zellen, die dort als Formel gälten, werden entschärft."""
        out = io.StringIO()
        w = csv.writer(out, delimiter=";")
        w.writerow(head)
        for row in rows:
            cells = ["" if c is None else str(c) for c in row]
            w.writerow(["'" + c if c[:1] in ("=", "+", "-", "@", "\t", "\r") else c for c in cells])
        return Response("\ufeff" + out.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @app.get("/api/export/dokumente.csv")
    def export_docs(sicht: str = "alle", bereich: str = "", suche: str = "", von: str = "", bis: str = "", u: dict = Depends(reviewer)):
        keys = ["id", "name", "bereich", "zustand", "ergebnis", "befunde", "groesse", "sha256", "quelle", "eingang", "entschieden_von", "entschieden_am", "begruendung"]
        docs = store.list(**query(u, sicht, bereich, suche, von, bis), limit=20_000)
        store.log(u["name"], "Dokumentenliste exportiert", "", f"{len(docs)} Einträge")
        return table("dokumente.csv", keys, ([d[k] for k in keys] for d in docs))

    @app.get("/api/export/protokoll.csv")
    def export_log(suche: str = "", u: dict = Depends(admin)):
        rows = store.protocol(100_000, None, suche)
        store.log(u["name"], "Protokoll exportiert", "", f"{len(rows)} Einträge")
        keys = ["nr", "zeit", "wer", "aktion", "dokument", "einzelheit"]
        return table("protokoll.csv", keys, ([e[k] for k in keys] for e in rows))

    @app.get("/bericht/{doc}")
    def report(doc: str, u: dict = Depends(reviewer)):
        visible(doc, u)
        html = store.tresor.read(ORIGINALS, doc, "bericht.html")
        if html is None:
            raise HTTPException(404, "Bericht noch nicht fertig")
        return HTMLResponse(html, headers={"Content-Security-Policy": "default-src 'none'; img-src data:; style-src 'unsafe-inline'; "
                                           "frame-ancestors 'self'; sandbox allow-modals"})

    # ---- Verwaltung ----
    @app.get("/api/verwaltung")
    def management(u: dict = Depends(admin)):
        return {"benutzer": store.users(), "zugaenge": store.clients(), "aufbewahrung": store.option("aufbewahrung_tage"),
                "optionen": store.options(), "alleTypen": OPTIONS["typen"][0], "bereiche": store.areas(), "portal": portal_key is not None}

    @app.post("/api/benutzer")
    def add_user(name: str = Body(), passwort: str = Body(), rolle: str = Body(), bereiche: list[str] = Body([]), u: dict = Depends(admin)):
        store.add_user(name, passwort, rolle, u["name"], areas=bereiche)
        return {"ok": True}

    @app.post("/api/benutzer/{uid}")
    def edit_user(uid: int, rolle: str = Body(), bereiche: list[str] = Body([]), u: dict = Depends(admin)):
        store.set_user(uid, rolle, bereiche, u["name"])
        return {"ok": True}

    @app.post("/api/benutzer/{uid}/passwort")
    def reset_password(uid: int, passwort: str = Body(embed=True), u: dict = Depends(admin)):
        store.reset_password(uid, passwort, u["name"])
        return {"ok": True}

    @app.post("/api/optionen")
    def options(werte: dict = Body(embed=True), u: dict = Depends(admin)):
        store.set_options(werte, u["name"])
        return {"geloescht": store.expire() if "aufbewahrung_tage" in werte else 0}

    @app.get("/api/system")
    def system(u: dict = Depends(admin)):
        from .. import ocr
        disk = shutil.disk_usage(root)
        return {"version": __version__, "regeln": RULES_VERSION, "python": platform.python_version(), "system": platform.platform(),
                "ocr": bool(ocr.available()), "seit": int(time.time() - started), "warteschlange": store.count(WAITING, RUNNING),
                "ablage": sum(f.stat().st_size for f in root.rglob("*") if f.is_file()), "frei": disk.free, "portal": portal_key is not None,
                "zeitgrenze": L.TIMEOUT_SECONDS // 60, "seiten": L.MAX_PAGES}

    @app.post("/api/system/selbsttest")
    def selftest(u: dict = Depends(admin)):
        from ..selbsttest import checks
        if not test_lock.acquire(blocking=False):
            raise HTTPException(409, "Der Selbsttest läuft schon.")
        try:
            out = [{"name": n, "ok": ok, "einzelheit": d} for n, ok, d in checks()]
        finally:
            test_lock.release()
        store.log(u["name"], "Selbsttest", "", "in Ordnung" if all(x["ok"] for x in out) else "mit Fehlern")
        return {"ergebnisse": out}

    @app.post("/api/benutzer/{uid}/aktiv")
    def user_active(uid: int, aktiv: bool = Body(embed=True), u: dict = Depends(admin)):
        store.set_active(uid, aktiv, u["name"])
        return {"ok": True}

    @app.post("/api/zugaenge")
    def add_client(name: str = Body(), recht: str = Body(), bereich: str = Body(), tage: int = Body(0), u: dict = Depends(admin)):
        return {"schluessel": store.add_client(name, recht, bereich.strip(), u["name"], tage)}

    @app.delete("/api/zugaenge/{cid}")
    def revoke(cid: int, u: dict = Depends(admin)):
        store.revoke_client(cid, u["name"])
        return {"ok": True}

    @app.post("/api/aufbewahrung")
    def retention(tage: int = Body(embed=True), u: dict = Depends(admin)):
        store.set_retention(tage, u["name"])
        return {"geloescht": store.expire()}

    @app.get("/api/protokoll")
    def protocol(vor: int | None = None, suche: str = "", u: dict = Depends(admin)):
        return {"eintraege": store.protocol(200, vor, suche), "unversehrt": store.protocol_intact()}

    # ---- REST für Programme und KI ----
    def client(authorization: str = Header("")) -> dict:
        kind, _, token = authorization.partition(" ")
        c = store.client(token.strip()) if kind.lower() == "bearer" and token else None
        if not c:
            raise HTTPException(401, "Zugangsschlüssel fehlt oder ist ungültig.", {"WWW-Authenticate": "Bearer"})
        return {**c, "quelle": f"Zugang {c['id']}: {c['name']}"}

    def reader(c: dict = Depends(client)) -> dict:
        if c["recht"] != "lesen":
            raise HTTPException(403, "Dieser Zugang darf keine Texte lesen.")
        return c

    def public(d: dict) -> dict:
        return {"id": d["id"], "name": public_name(d["name"], d["id"]), "eingang": d["eingang"], "zeichen": d["textlaenge"],
                "vollstaendig_geprueft": bool(d["vollstaendig"])}

    def released(doc: str, c: dict) -> dict:
        # Gleiche Antwort für unbekannt, fremder Bereich und gesperrt: Die KI erfährt nichts über zurückgehaltene Dokumente.
        d = next(iter(store.list((RELEASED,), c["bereich"], doc=doc)), None)
        if not d:
            raise HTTPException(404, "Kein freigegebenes Dokument mit dieser Kennung.")
        return d

    @app.post("/v1/dokumente", status_code=202)
    def rest_submit(file: UploadFile, c: dict = Depends(client)):
        if c["recht"] != "einreichen":
            raise HTTPException(403, "Dieser Zugang darf nichts einreichen.")
        return {"id": take(file, c["bereich"], c["quelle"]), "zustand": WAITING}

    @app.get("/v1/dokumente")
    def rest_list(ab: int = 0, c: dict = Depends(client)):
        if not 0 <= ab < 1 << 40:
            raise HTTPException(422, "Ungültiger Wert für ab")
        if c["recht"] == "einreichen":
            docs = store.list(area=c["bereich"], source=c["quelle"], limit=101, offset=ab)
            out = [{"id": d["id"], "zustand": d["zustand"], "eingang": d["eingang"]} for d in docs]
        else:
            out = [public(d) for d in store.list((RELEASED,), c["bereich"], limit=101, offset=ab)]
        return {"dokumente": out[:100], "mehr": len(out) > 100}

    @app.get("/v1/dokumente/{doc}")
    def rest_state(doc: str, c: dict = Depends(client)):
        if c["recht"] == "einreichen":
            d = next(iter(store.list(area=c["bereich"], source=c["quelle"], doc=doc)), None)
            if not d:
                raise HTTPException(404, "Dokument nicht gefunden")
            return {"id": doc, "zustand": d["zustand"], "eingang": d["eingang"]}
        return public(released(doc, c))

    @app.get("/v1/dokumente/{doc}/text")
    def rest_text(doc: str, c: dict = Depends(reader)):
        d = released(doc, c)
        text = store.released_text(doc)
        store.log(c["quelle"], "Text ausgegeben", doc)
        return {**public(d), "text": text}

    def tidy():
        store.expire()
        timer = threading.Timer(3600, tidy)
        timer.daemon = True
        timer.start()
        app.state.timer = timer

    tidy()
    for doc in store.unfinished():
        pool.submit(work, doc)
    return app


def serve(port: int, open_browser: bool = True) -> None:
    import uvicorn
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", port)) == 0:
            raise SystemExit(f"Port {port} ist belegt. Läuft die Schleuse schon? Sonst: --port {port + 1}")
    data, public = data_dir(), os.environ.get("DOCGUARD_PUBLIC_URL", "")
    key_file = os.environ.get("DOCGUARD_PORTAL_KEY", "")
    app = create_app(data, public, portal.load_key(key_file) if key_file else None, os.environ.get("DOCGUARD_PORTAL_HOME", ""))
    url = f"http://127.0.0.1:{port}/"
    print(f"Schleuse läuft: {url}{f" (von außen: {public})" if public else ""}\nVerschlüsselte Ablage: {data}\nBeenden mit Strg+C oder durch Schließen des Fensters.")
    if not app.state.store.has_users():
        print(f"\nErste Einrichtung. Einrichtungscode: {app.state.setup_code}")
    if open_browser:
        threading.Timer(1.0, webbrowser.open, (url,)).start()
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")

"""Datenbank und Regeln der Schleuse: Dokumente, Zustände, Benutzer, Zugänge, Protokoll."""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import sqlite3
import threading
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .. import EXTENSIONS, content
from ..scanners import unicode_
from .tresor import Tresor

WAITING, RUNNING, HELD, RELEASED, REJECTED = "wartet", "laeuft", "quarantaene", "freigegeben", "abgelehnt"
ORIGINALS, OUTBOX = "originale", "freigabe"   # Nur aus OUTBOX wird je etwas an eine KI ausgegeben.
SESSION_HOURS = 8
ROLES = ("leser", "pruefer", "admin")
AREA = re.compile(r"[\w .\-]{1,60}")

SCHEMA = """
CREATE TABLE IF NOT EXISTS dokumente(id TEXT PRIMARY KEY, name TEXT, bereich TEXT, sha256 TEXT, groesse INTEGER, zustand TEXT,
  status TEXT, ergebnis TEXT, befunde INTEGER, vollstaendig INTEGER, textlaenge INTEGER, quelle TEXT, eingang TEXT,
  entschieden_von TEXT, entschieden_am TEXT, begruendung TEXT);
CREATE INDEX IF NOT EXISTS dok_zustand ON dokumente(zustand, bereich);
CREATE TABLE IF NOT EXISTS benutzer(id INTEGER PRIMARY KEY, name TEXT UNIQUE COLLATE NOCASE, passwort TEXT, rolle TEXT, aktiv INTEGER);
CREATE TABLE IF NOT EXISTS sitzungen(token TEXT PRIMARY KEY, benutzer INTEGER, csrf TEXT, ende REAL);
CREATE TABLE IF NOT EXISTS zugaenge(id INTEGER PRIMARY KEY, name TEXT, token TEXT UNIQUE, recht TEXT, bereich TEXT, aktiv INTEGER,
  angelegt TEXT, zuletzt TEXT);
CREATE TABLE IF NOT EXISTS protokoll(nr INTEGER PRIMARY KEY, zeit TEXT, wer TEXT, aktion TEXT, dokument TEXT, einzelheit TEXT, siegel TEXT);
CREATE TABLE IF NOT EXISTS einstellungen(name TEXT PRIMARY KEY, wert TEXT);
"""


# Nachträglich ergänzte Spalten. Ältere Ablagen werden beim Start erweitert, vorhandene Daten bleiben.
COLUMNS = (("dokumente", "hinweis", "TEXT"), ("dokumente", "merkmale", "TEXT"), ("dokumente", "erst_von", "TEXT"), ("dokumente", "erst_grund", "TEXT"),
           ("benutzer", "bereiche", "TEXT DEFAULT '[]'"), ("benutzer", "portal_id", "TEXT"), ("zugaenge", "ablauf", "TEXT"))
# Name -> (Vorgabe, Prüfung). Alle Optionen können die Freigabe nur strenger machen, nie lockerer als ab Werk.
OPTIONS = {
    "aufbewahrung_tage": (0, lambda v: _int(v, 0, 3650, "Aufbewahrung")),
    "vier_augen": (False, lambda v: _bool(v)),
    "max_mb": (50, lambda v: _int(v, 1, 50, "Dateigröße in MB")),
    "typen": (list(EXTENSIONS), lambda v: _types(v)),
    "begriffe": ([], lambda v: _terms(v)),
    "manuelle_bereiche": ([], lambda v: check_areas(v)),
}


class Fehler(Exception):
    """Vom Nutzer behebbarer Fehler mit HTTP-Code."""
    def __init__(self, code: int, text: str):
        super().__init__(text)
        self.code = code


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def clean(text: str) -> str:
    """Letzte Reinigung vor der Ausgabe: keine Steuer-, Richtungs- und unsichtbaren Zeichen."""
    text = unicodedata.normalize("NFC", text.replace("\r\n", "\n").replace("\r", "\n"))
    return "".join(c for c in text if c in "\n\t" or not (
        unicodedata.category(c) in ("Cc", "Cf", "Co", "Cs", "Cn") or 0xFE00 <= ord(c) <= 0xFE0F or 0xE0100 <= ord(c) <= 0xE01EF
        or ord(c) in (0x115F, 0x1160, 0x3164, 0xFFA0)))


def public_name(name: str, doc: str) -> str:
    """Dateinamen bestimmt der Einreicher. Auch dort kann eine Anweisung stehen."""
    plain = re.sub(r"[_\-.]+", " ", name)
    if len(name) > 120 or clean(name) != unicodedata.normalize("NFC", name) or "\n" in name or unicode_.scan(name, "") \
            or content.signals(name) or content.signals(plain) or content.markers(name):
        ext = Path(name).suffix.lower()
        return f"Dokument-{doc[:8]}{ext if re.fullmatch(r'[.][a-z]{3,4}', ext) else ''}"
    return name


class Ablage:
    def __init__(self, root: Path):
        self.tresor = Tresor(root)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(root / "schleuse.db", check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.executescript("PRAGMA journal_mode=WAL; PRAGMA secure_delete=ON;" + SCHEMA)
        for table, col, kind in COLUMNS:
            if col not in {c["name"] for c in self._all(f"PRAGMA table_info({table})")}:
                self._db.execute(f"ALTER TABLE {table} ADD COLUMN {col} {kind}")
        self._db.execute("CREATE UNIQUE INDEX IF NOT EXISTS ben_portal ON benutzer(portal_id) WHERE portal_id IS NOT NULL")

    def close(self):
        with self._lock:
            self._db.close()

    def _all(self, sql, *args) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._db.execute(sql, args)]

    def _one(self, sql, *args) -> dict | None:
        return next(iter(self._all(sql, *args)), None)

    def _tx(self):
        return _Transaction(self._lock, self._db)

    # ---- Protokoll ----
    def log(self, who: str, action: str, doc: str = "", detail: str = "") -> None:
        with self._tx():
            last = self._one("SELECT nr, siegel FROM protokoll ORDER BY nr DESC LIMIT 1") or {"nr": 0, "siegel": ""}
            row = [last["nr"] + 1, now(), who, action, doc, detail[:500]]
            self._db.execute("INSERT INTO protokoll VALUES(?,?,?,?,?,?,?)", (*row, self._seal(row, last["siegel"])))

    def _seal(self, row, previous):
        return self.tresor.seal(json.dumps([*row, previous], ensure_ascii=False).encode())

    def protocol(self, limit: int = 500, before: int | None = None, text: str = "") -> list[dict]:
        like = _like(text)
        return self._all("SELECT nr, zeit, wer, aktion, dokument, einzelheit FROM protokoll WHERE nr < ? AND (wer LIKE ? ESCAPE '!' OR aktion LIKE ? "
                         "ESCAPE '!' OR dokument LIKE ? ESCAPE '!' OR einzelheit LIKE ? ESCAPE '!') ORDER BY nr DESC LIMIT ?",
                         before or 1 << 60, like, like, like, like, limit)

    def protocol_intact(self) -> bool:
        previous, n = "", 0
        for r in self._all("SELECT * FROM protokoll ORDER BY nr"):
            n += 1
            row = [r[k] for k in ("nr", "zeit", "wer", "aktion", "dokument", "einzelheit")]
            if r["nr"] != n or not secrets.compare_digest(self._seal(row, previous), r["siegel"]):
                return False
            previous = r["siegel"]
        return True

    # ---- Dokumente ----
    def add(self, data: bytes, name: str, area: str, source: str) -> str:
        check_area(area)
        doc = secrets.token_hex(16)
        name = name.replace("\\", "/").rsplit("/", 1)[-1][:200] or "Dokument"
        self.tresor.write(ORIGINALS, doc, "original", data)
        with self._tx():
            self._db.execute("INSERT INTO dokumente(id,name,bereich,sha256,groesse,zustand,quelle,eingang) VALUES(?,?,?,?,?,?,?,?)",
                             (doc, name, area, hashlib.sha256(data).hexdigest(), len(data), WAITING, source, now()))
            self.log(source, "eingereicht", doc, f"Bereich {area}")
        return doc

    def get(self, doc: str) -> dict:
        d = self._one("SELECT * FROM dokumente WHERE id=?", doc)
        if not d:
            raise Fehler(404, "Dokument nicht gefunden")
        return d

    def list(self, states=(), area: str | None = None, limit: int = 500, offset: int = 0, source: str | None = None,
             doc: str | None = None, areas: list[str] | None = None, text: str = "", since: str = "", until: str = "") -> list[dict]:
        """areas: erlaubte Bereiche des Benutzers, leer oder None heißt alle. since und until sind Tage (JJJJ-MM-TT)."""
        where, args = ["1"], []
        if areas:
            where.append(f"bereich IN ({','.join('?' * len(areas))})")
            args += areas
        if text:
            where.append("(name LIKE ? ESCAPE '!' OR quelle LIKE ? ESCAPE '!' OR id LIKE ? ESCAPE '!' OR sha256 LIKE ? ESCAPE '!')")
            args += [_like(text)] * 4
        for op, day in ((">=", since), ("<=", until)):
            if day:
                where.append(f"substr(eingang,1,10) {op} ?")
                args.append(day)
        if states:
            where.append(f"zustand IN ({','.join('?' * len(states))})")
            args += states
        for col, v in (("bereich", area), ("quelle", source), ("id", doc)):
            if v is not None:
                where.append(f"{col}=?")
                args.append(v)
        return self._all(f"SELECT * FROM dokumente WHERE {' AND '.join(where)} ORDER BY eingang DESC, rowid DESC LIMIT ? OFFSET ?",
                         *args, limit, offset)

    def count(self, *states, areas: list[str] | None = None) -> int:
        extra = f" AND bereich IN ({','.join('?' * len(areas))})" if areas else ""
        return self._one(f"SELECT count(*) AS n FROM dokumente WHERE zustand IN ({','.join('?' * len(states))}){extra}", *states, *(areas or []))["n"]

    def twins(self, doc: str, areas: list[str] | None = None) -> list[dict]:
        """Andere Eingänge mit genau demselben Inhalt."""
        d = self.get(doc)
        same = self._all("SELECT id, name, bereich, zustand, eingang FROM dokumente WHERE sha256=? AND id<>? ORDER BY eingang DESC LIMIT 20", d["sha256"], doc)
        return [x for x in same if not areas or x["bereich"] in areas]

    def areas(self) -> list[str]:
        """Alle bekannten Bereiche, aus Dokumenten, Zugängen, Benutzerrechten und Optionen."""
        found = {r["bereich"] for r in self._all("SELECT bereich FROM dokumente UNION SELECT bereich FROM zugaenge")}
        for u in self._all("SELECT bereiche FROM benutzer"):
            found |= set(json.loads(u["bereiche"] or "[]"))
        return sorted(found | set(self.option("manuelle_bereiche")) | {"Allgemein"}, key=str.lower)

    def stats(self, areas: list[str] | None = None, days: int = 30) -> dict:
        cond = f"bereich IN ({','.join('?' * len(areas))})" if areas else "1"
        args = list(areas or [])
        first = (datetime.now(timezone.utc) - timedelta(days=days - 1)).date()
        daily = {(first + timedelta(days=i)).isoformat(): {"unauffaellig": 0, "auffaellig": 0, "nicht_pruefbar": 0} for i in range(days)}
        for r in self._all(f"SELECT substr(eingang,1,10) AS tag, status, count(*) AS n FROM dokumente WHERE {cond} AND status IS NOT NULL "
                           "AND eingang >= ? GROUP BY 1, 2", *args, first.isoformat()):
            kind = {"freigabe": "unauffaellig", "hinweis": "unauffaellig", "quarantaene": "auffaellig"}.get(r["status"], "nicht_pruefbar")
            if r["tag"] in daily:
                daily[r["tag"]][kind] += r["n"]
        marks: dict[str, int] = {}
        for r in self._all(f"SELECT merkmale FROM dokumente WHERE {cond} AND merkmale IS NOT NULL AND eingang >= ?", *args, first.isoformat()):
            for m in json.loads(r["merkmale"]):
                marks[m] = marks.get(m, 0) + 1
        return {"zustaende": {r["zustand"]: r["n"] for r in self._all(f"SELECT zustand, count(*) AS n FROM dokumente WHERE {cond} GROUP BY 1", *args)},
                "tage": [{"tag": k, **v} for k, v in daily.items()],
                "merkmale": sorted(({"name": k, "anzahl": n} for k, n in marks.items()), key=lambda x: (-x["anzahl"], x["name"]))[:8],
                "bereiche": self._all(f"SELECT bereich, count(*) AS anzahl, sum(zustand='{HELD}') AS offen FROM dokumente WHERE {cond} GROUP BY 1 ORDER BY 2 DESC LIMIT 12", *args),
                "aeltestes": self._one(f"SELECT min(eingang) AS t FROM dokumente WHERE {cond} AND zustand='{HELD}'", *args)["t"]}

    def history(self, doc: str) -> list[dict]:
        return self._all("SELECT zeit, wer, aktion, einzelheit FROM protokoll WHERE dokument=? ORDER BY nr DESC LIMIT 50", doc)

    def unfinished(self) -> list[str]:
        return [d["id"] for d in self._all("SELECT id FROM dokumente WHERE zustand IN (?,?) ORDER BY eingang", WAITING, RUNNING)]

    def start(self, doc: str) -> bool:
        with self._tx():
            return self._db.execute("UPDATE dokumente SET zustand=? WHERE id=? AND zustand IN (?,?)",
                                    (RUNNING, doc, WAITING, RUNNING)).rowcount == 1

    def finish(self, doc: str, rep: dict, html: str) -> str:
        """Prüfergebnis übernehmen. Nur Freigabe und Freigabe mit Hinweis gehen ohne Menschen weiter."""
        self.tresor.write(ORIGINALS, doc, "bericht.json", json.dumps(rep, ensure_ascii=False).encode())
        self.tresor.write(ORIGINALS, doc, "bericht.html", html.encode())
        text = clean(rep["visible_text"]).strip()
        ok = rep["status"] in ("freigabe", "hinweis") and not rep["errors"]
        d = self._one("SELECT name, bereich FROM dokumente WHERE id=?", doc) or {"name": "", "bereich": ""}
        # Eigene Regeln halten zusätzlich zurück. Sie können nie etwas freigeben, was die Prüfung gesperrt hat.
        label, notes = rep["label"], []
        terms = _found(self.option("begriffe"), d["name"] + "\n" + text)
        if terms:
            notes.append("Eigener Suchbegriff gefunden: " + ", ".join(terms))
        if d["bereich"] in self.option("manuelle_bereiche"):
            notes.append(f"Im Bereich {d['bereich']} entscheidet immer ein Mensch.")
        if ok and notes:
            ok, label = False, "Eigener Suchbegriff" if terms else "Manuelle Freigabe nötig"
        marks = sorted({f["technique"] for f in rep["findings"] if f.get("technique") and f["severity"] != "info"} | ({"Eigener Suchbegriff"} if terms else set()))
        state = RELEASED if ok else HELD
        complete = not rep["errors"] and not any(f["kind"] == "nicht_verifizierbar" for f in rep["findings"])
        if ok:
            self.tresor.write(OUTBOX, doc, "text", text.encode())
        with self._tx():
            n = self._db.execute(
                "UPDATE dokumente SET zustand=?, status=?, ergebnis=?, befunde=?, vollstaendig=?, textlaenge=?, entschieden_von=?, entschieden_am=?, "
                "hinweis=?, merkmale=? WHERE id=? AND zustand=?", (state, rep["status"], label, sum(f["severity"] != "info" for f in rep["findings"]),
                                             complete, len(text), "Automatik" if ok else None, now() if ok else None,
                                             " ".join(notes), json.dumps(marks, ensure_ascii=False), doc, RUNNING)).rowcount
            if n:
                self.log("Automatik", "freigegeben" if ok else "in Quarantäne", doc, " · ".join([label, *notes]))
        if not n:
            self.tresor.remove(OUTBOX, doc)
            self.tresor.remove(ORIGINALS, doc)  # Dokument wurde während der Prüfung gelöscht
        return state

    def decide(self, doc: str, action: str, reason: str, who: str) -> str:
        """Liefert den neuen Zustand. Mit Vier-Augen-Freigabe bleibt das Dokument nach der ersten Zustimmung gesperrt."""
        reason = " ".join(reason.split())
        if len(reason) < 10:
            raise Fehler(422, "Bitte begründen Sie die Entscheidung mit mindestens 10 Zeichen.")
        moves = {"freigeben": ((HELD, REJECTED), RELEASED), "ablehnen": ((HELD,), REJECTED), "zuruecknehmen": ((RELEASED,), HELD)}
        if action not in moves:
            raise Fehler(422, "Unbekannte Entscheidung")
        old, new = moves[action]
        if new == RELEASED:
            text = self.preview(doc)
            if not text:
                raise Fehler(409, "Es gibt keinen geprüften Text, der freigegeben werden könnte. Bitte eine lesbare Fassung anfordern.")
            if self.option("vier_augen"):
                with self._tx():
                    if self._db.execute("UPDATE dokumente SET erst_von=?, erst_grund=? WHERE id=? AND erst_von IS NULL AND zustand IN (?,?)",
                                        (who, reason[:1000], doc, *old)).rowcount:
                        self.log(who, "erste Freigabe", doc, reason)
                        return self.get(doc)["zustand"]
                    if self.get(doc)["erst_von"] == who:
                        raise Fehler(409, "Vier-Augen-Freigabe: Eine zweite Person muss zustimmen.")
            self.tresor.write(OUTBOX, doc, "text", text.encode())
        with self._tx():
            done = self._db.execute(f"UPDATE dokumente SET zustand=?, entschieden_von=?, entschieden_am=?, begruendung=?, erst_von=NULL, erst_grund=NULL "
                                    f"WHERE id=? AND zustand IN "
                                    f"({','.join('?' * len(old))})", (new, who, now(), reason[:1000], doc, *old)).rowcount
            if done:
                self.log(who, {"freigeben": "freigegeben", "ablehnen": "abgelehnt", "zuruecknehmen": "Freigabe zurückgenommen"}[action], doc, reason)
        if self.get(doc)["zustand"] != RELEASED:
            self.tresor.remove(OUTBOX, doc)
        if not done:
            raise Fehler(409, "Das Dokument hat inzwischen einen anderen Zustand. Bitte neu laden.")
        return new

    def recheck(self, doc: str, who: str) -> None:
        """Mit den aktuellen Regeln neu prüfen. Bis zum Ergebnis ist nichts freigegeben."""
        with self._tx():
            if not self._db.execute("UPDATE dokumente SET zustand=?, status=NULL, ergebnis=NULL, entschieden_von=NULL, entschieden_am=NULL, "
                                    "begruendung=NULL, erst_von=NULL, erst_grund=NULL, hinweis=NULL, merkmale=NULL WHERE id=? AND zustand IN (?,?,?)", (WAITING, doc, HELD, RELEASED, REJECTED)).rowcount:
                raise Fehler(409, "Das Dokument wird gerade geprüft.")
            self.log(who, "erneut geprüft", doc)
        self.tresor.remove(OUTBOX, doc)

    def preview(self, doc: str) -> str:
        """Der Text, den eine KI nach der Freigabe bekäme."""
        self.get(doc)
        raw = self.tresor.read(ORIGINALS, doc, "bericht.json")
        return clean(json.loads(raw)["visible_text"]).strip() if raw else ""

    def released_text(self, doc: str) -> str:
        if self.get(doc)["zustand"] != RELEASED:
            raise Fehler(409, "Dokument ist nicht freigegeben")
        raw = self.tresor.read(OUTBOX, doc, "text")
        if raw is None:
            raise Fehler(409, "Dokument ist nicht freigegeben")
        return raw.decode()

    def delete(self, doc: str, who: str, why: str = "") -> None:
        d = self.get(doc)
        with self._tx():
            self._db.execute("DELETE FROM dokumente WHERE id=?", (doc,))
            self.log(who, "gelöscht", doc, why or f"SHA-256 {d['sha256']}")
        self.tresor.remove(OUTBOX, doc)
        self.tresor.remove(ORIGINALS, doc)

    def expire(self) -> int:
        days = self.option("aufbewahrung_tage")
        if not days:
            return 0
        limit = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
        old = self._all("SELECT id FROM dokumente WHERE zustand IN (?,?) AND entschieden_am < ?", RELEASED, REJECTED, limit)
        for d in old:
            self.delete(d["id"], "Automatik", f"Aufbewahrungsfrist von {days} Tagen abgelaufen")
        return len(old)

    # ---- Einstellungen ----
    def setting(self, name: str, default):
        r = self._one("SELECT wert FROM einstellungen WHERE name=?", name)
        return json.loads(r["wert"]) if r else default

    def option(self, name: str):
        return self.setting(name, OPTIONS[name][0])

    def options(self) -> dict:
        return {k: self.option(k) for k in OPTIONS}

    def set_options(self, values: dict, who: str) -> None:
        if not values or not set(values) <= set(OPTIONS):
            raise Fehler(422, "Unbekannte Option")
        checked = {k: OPTIONS[k][1](v) for k, v in values.items()}
        with self._tx():
            for k, v in checked.items():
                old = self.option(k)
                if old != v:
                    self._db.execute("INSERT OR REPLACE INTO einstellungen VALUES(?,?)", (k, json.dumps(v, ensure_ascii=False)))
                    self.log(who, "Option geändert", "", f"{k}: {json.dumps(old, ensure_ascii=False)} -> {json.dumps(v, ensure_ascii=False)}")

    def set_retention(self, days: int, who: str) -> None:
        self.set_options({"aufbewahrung_tage": days}, who)

    # ---- Benutzer ----
    def has_users(self) -> bool:
        return self._one("SELECT 1 AS x FROM benutzer LIMIT 1") is not None

    def users(self) -> list[dict]:
        out = self._all("SELECT id, name, rolle, aktiv, bereiche, portal_id IS NOT NULL AS portal FROM benutzer ORDER BY name")
        return [{**u, "bereiche": json.loads(u["bereiche"] or "[]"), "portal": bool(u["portal"])} for u in out]

    def _user(self, uid: int) -> dict:
        u = self._one("SELECT * FROM benutzer WHERE id=?", uid)
        if not u:
            raise Fehler(404, "Benutzer nicht gefunden")
        return u

    def _keep_admin(self, u: dict) -> None:
        if u["rolle"] == "admin" and u["aktiv"] and self._one("SELECT count(*) AS n FROM benutzer WHERE rolle='admin' AND aktiv=1")["n"] < 2:
            raise Fehler(409, "Der letzte Administrator kann nicht gesperrt oder herabgestuft werden.")

    def portal_user(self, pid: str, name: str, role: str) -> dict | None:
        """Vom Portal angemeldeter Mensch. Die Rolle bestimmt allein das Portal, Bereiche und Sperren die Schleuse."""
        u = self._one("SELECT * FROM benutzer WHERE portal_id=?", pid)
        if not u:
            base = re.sub(r"[^\w .@\-]", "", name).strip()[:48]
            base = base if len(base) > 1 and base.lower() != "automatik" else "Portalkonto"
            with self._tx():
                u = self._one("SELECT * FROM benutzer WHERE portal_id=?", pid)
                if not u:
                    free, n = base, 1
                    while self._one("SELECT 1 AS x FROM benutzer WHERE name=?", free):
                        n += 1
                        free = f"{base} {n}"
                    self._db.execute("INSERT INTO benutzer(name,passwort,rolle,aktiv,portal_id) VALUES(?,'',?,1,?)", (free, role, pid))
                    self.log(free, "Benutzer angelegt", "", f"über das Portal ({role})")
                    u = self._one("SELECT * FROM benutzer WHERE portal_id=?", pid)
        if u["rolle"] != role:
            with self._tx():
                self._db.execute("UPDATE benutzer SET rolle=? WHERE id=?", (role, u["id"]))
                self.log("Portal", "Rolle geändert", "", f"{u['name']}: {u['rolle']} -> {role}")
        if not u["aktiv"]:
            return None
        return {"id": u["id"], "name": u["name"], "rolle": role, "bereiche": json.loads(u["bereiche"] or "[]"), "portal": True,
                "csrf": self.tresor.seal(f"csrf/{pid}".encode())}

    def set_user(self, uid: int, role: str, areas: list[str], who: str) -> None:
        areas = check_areas(areas)
        if role not in ROLES:
            raise Fehler(422, "Unbekannte Rolle")
        with self._tx():
            u = self._user(uid)
            if u["portal_id"] and role != u["rolle"]:
                raise Fehler(409, "Die Rolle dieses Kontos wird im Portal vergeben.")
            if role != "admin":
                self._keep_admin(u)
            self._db.execute("UPDATE benutzer SET rolle=?, bereiche=? WHERE id=?", (role, json.dumps(areas, ensure_ascii=False), uid))
            self.log(who, "Benutzer geändert", "", f"{u['name']} ({role}, Bereiche: {', '.join(areas) or 'alle'})")

    def reset_password(self, uid: int, password: str, who: str) -> None:
        if self._user(uid)["portal_id"]:
            raise Fehler(409, "Dieses Konto meldet sich über das Portal an und hat hier kein Passwort.")
        self.set_password(uid, password, who)

    def add_user(self, name: str, password: str, role: str, who: str, first: bool = False, areas: list[str] | None = None) -> None:
        areas = check_areas(areas or [])
        name = name.strip()
        if not re.fullmatch(r"[\w .@\-]{2,60}", name) or name.lower() == "automatik":
            raise Fehler(422, "Name: 2 bis 60 Buchstaben, Ziffern, Leerzeichen, Punkt, @ oder Bindestrich.")
        if role not in ROLES:
            raise Fehler(422, "Unbekannte Rolle")
        stored = _hash(password)
        with self._tx():
            if first and self.has_users():
                raise Fehler(409, "Die Einrichtung ist bereits abgeschlossen.")
            try:
                self._db.execute("INSERT INTO benutzer(name,passwort,rolle,aktiv,bereiche) VALUES(?,?,?,1,?)",
                                 (name, stored, role, json.dumps(areas, ensure_ascii=False)))
            except sqlite3.IntegrityError as e:
                raise Fehler(409, "Diesen Namen gibt es schon.") from e
            self.log(who or name, "Benutzer angelegt", "", f"{name} ({role})")

    def set_password(self, uid: int, password: str, who: str) -> None:
        stored = _hash(password)
        with self._tx():
            self._db.execute("UPDATE benutzer SET passwort=? WHERE id=?", (stored, uid))
            self._db.execute("DELETE FROM sitzungen WHERE benutzer=?", (uid,))
            self.log(who, "Passwort geändert", "", f"Benutzer {uid}")

    def set_active(self, uid: int, active: bool, who: str) -> None:
        with self._tx():
            u = self._user(uid)
            if not active:
                self._keep_admin(u)
            self._db.execute("UPDATE benutzer SET aktiv=? WHERE id=?", (int(active), uid))
            self._db.execute("DELETE FROM sitzungen WHERE benutzer=?", (uid,))
            self.log(who, "Benutzer entsperrt" if active else "Benutzer gesperrt", "", u["name"])

    def check_password(self, name: str, password: str) -> dict | None:
        u = self._one("SELECT * FROM benutzer WHERE name=?", name.strip())
        good = _verify(password, u and u["passwort"] or _DUMMY)  # gleiche Dauer, ob es den Namen gibt oder nicht
        return u if u and u["passwort"] and good and u["aktiv"] else None

    def login(self, name: str, password: str) -> tuple[str, str] | None:
        u = self.check_password(name, password)
        if not u:
            return None
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
        with self._tx():
            self._db.execute("DELETE FROM sitzungen WHERE ende < ?", (time.time(),))
            self._db.execute("INSERT INTO sitzungen VALUES(?,?,?,?)", (digest(token), u["id"], csrf, time.time() + SESSION_HOURS * 3600))
            self.log(u["name"], "angemeldet")
        return token, csrf

    def session(self, token: str) -> dict | None:
        u = self._one("SELECT b.id, b.name, b.rolle, b.bereiche, s.csrf FROM sitzungen s JOIN benutzer b ON b.id=s.benutzer "
                         "WHERE s.token=? AND s.ende > ? AND b.aktiv=1", digest(token), time.time()) if token else None
        return u and {**u, "bereiche": json.loads(u["bereiche"] or "[]"), "portal": False}

    def logout(self, token: str) -> None:
        with self._tx():
            self._db.execute("DELETE FROM sitzungen WHERE token=?", (digest(token),))

    # ---- Zugänge für Programme und KI ----
    def clients(self) -> list[dict]:
        return self._all("SELECT id, name, recht, bereich, aktiv, angelegt, zuletzt, ablauf FROM zugaenge ORDER BY aktiv DESC, name")

    def add_client(self, name: str, right: str, area: str, who: str, days: int = 0) -> str:
        check_area(area)
        if right not in ("einreichen", "lesen"):
            raise Fehler(422, "Unbekanntes Recht")
        if not re.fullmatch(r"[\w .\-]{2,60}", name.strip()):
            raise Fehler(422, "Name: 2 bis 60 Buchstaben, Ziffern, Leerzeichen, Punkt oder Bindestrich.")
        _int(days, 0, 3650, "Gültigkeit in Tagen")
        ends = (datetime.now(timezone.utc) + timedelta(days=days)).isoformat(timespec="seconds") if days else None
        token = "dg_" + secrets.token_urlsafe(32)
        with self._tx():
            self._db.execute("INSERT INTO zugaenge(name,token,recht,bereich,aktiv,angelegt,ablauf) VALUES(?,?,?,?,1,?,?)",
                             (name.strip(), digest(token), right, area, now(), ends))
            self.log(who, "Zugang angelegt", "", f"{name.strip()} ({right}, Bereich {area}{f', gültig {days} Tage' if days else ''})")
        return token

    def revoke_client(self, cid: int, who: str) -> None:
        with self._tx():
            if not self._db.execute("UPDATE zugaenge SET aktiv=0 WHERE id=? AND aktiv=1", (cid,)).rowcount:
                raise Fehler(404, "Zugang nicht gefunden oder schon gesperrt")
            self.log(who, "Zugang gesperrt", "", f"Nr. {cid}")

    def client(self, token: str) -> dict | None:
        c = self._one("SELECT id, name, recht, bereich FROM zugaenge WHERE token=? AND aktiv=1 AND (ablauf IS NULL OR ablauf > ?)", digest(token), now())
        if c:
            with self._tx():
                self._db.execute("UPDATE zugaenge SET zuletzt=? WHERE id=?", (now(), c["id"]))
        return c


class _Transaction:
    """Verschachtelbar: Nur die äußerste Ebene schreibt fest."""
    def __init__(self, lock, db):
        self.lock, self.db = lock, db

    def __enter__(self):
        self.lock.acquire()
        self.outer = not self.db.in_transaction
        if self.outer:
            self.db.execute("BEGIN IMMEDIATE")

    def __exit__(self, kind, *_):
        try:
            if self.outer:
                self.db.execute("ROLLBACK" if kind else "COMMIT")
        finally:
            self.lock.release()


def check_area(area: str) -> None:
    if not AREA.fullmatch(area) or content.signals(area):
        raise Fehler(422, "Bereich: 1 bis 60 Buchstaben, Ziffern, Leerzeichen, Punkt oder Bindestrich.")


def check_areas(areas) -> list[str]:
    if not isinstance(areas, list) or len(areas) > 50 or not all(isinstance(a, str) for a in areas):
        raise Fehler(422, "Bitte höchstens 50 Bereiche angeben.")
    out = sorted({a.strip() for a in areas if a.strip()}, key=str.lower)
    for a in out:
        check_area(a)
    return out


def _int(v, low, high, what):
    if isinstance(v, bool) or not isinstance(v, int) or not low <= v <= high:
        raise Fehler(422, f"{what}: Bitte {low} bis {high} angeben.")
    return v


def _bool(v):
    if not isinstance(v, bool):
        raise Fehler(422, "Bitte ja oder nein angeben.")
    return v


def _types(v):
    if not isinstance(v, list) or not v or not set(map(str, v)) <= set(EXTENSIONS):
        raise Fehler(422, "Bitte mindestens einen unterstützten Dateityp wählen.")
    return [e for e in EXTENSIONS if e in v]


def _fold(text):
    return " ".join(unicode_.normalize(text).casefold().split())


def _terms(v):
    if not isinstance(v, list) or len(v) > 200 or not all(isinstance(t, str) for t in v):
        raise Fehler(422, "Bitte höchstens 200 Suchbegriffe angeben.")
    out = list(dict.fromkeys(" ".join(t.split()) for t in v if t.strip()))
    if any(not 3 <= len(_fold(t)) <= 100 for t in out):
        raise Fehler(422, "Suchbegriffe brauchen 3 bis 100 Zeichen.")
    return out


def _found(terms, text):
    """Fester Textvergleich ohne Groß- und Kleinschreibung. Keine Muster, damit eine Eingabe die Prüfung nicht ausbremst."""
    folded = _fold(text) if terms else ""
    return [t for t in terms if _fold(t) in folded]


def _like(text):
    return "%" + re.sub(r"([!%_])", r"!\1", text.strip()[:100]) + "%"


def _hash(password: str) -> str:
    if not 12 <= len(password) <= 200:
        raise Fehler(422, "Das Passwort braucht mindestens 12 Zeichen.")
    salt = secrets.token_bytes(16)
    return salt.hex() + ":" + _scrypt(password, salt).hex()


def _scrypt(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=1 << 15, r=8, p=1, maxmem=1 << 26)


def _verify(password, stored):
    salt, want = stored.split(":")
    return secrets.compare_digest(_scrypt(password[:200], bytes.fromhex(salt)).hex(), want)


_DUMMY = "00" * 16 + ":" + "00" * 64

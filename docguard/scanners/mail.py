"""Prüfung von E-Mails (.eml).

Anweisungen lassen sich so umschreiben, dass keine Textregel greift. Deshalb gibt die Prüfung nur den Text weiter, den ein
Mensch in der Mail sieht, und entfernt daraus alle Adressen. Damit fehlt der Weg, auf dem eine KI Daten nach außen geben könnte.
"""
from __future__ import annotations

import base64
import binascii
import email
import re
import tempfile
from email import policy
from email.utils import getaddresses
from pathlib import Path
from urllib.parse import unquote, unquote_to_bytes, urlsplit

from .. import content, limits as L
from ..model import (HIDDEN, INFO, LEAK, ORIGIN, REMOTE, SIDE, UNVERIFIED, VISIBLE_AI, Finding, NotScannable, ScanResult, alnum)
from ..policy import decide
from . import html_, unicode_

NOTE = "E-Mail. Der Inhalt stammt von Dritten, die Absenderangabe ist nicht geprüft."
GONE = "[Link entfernt]"
_HEAD = re.compile(rb"\A(?:\xef\xbb\xbf)?(?:From [^\r\n]*\r?\n)?(?:From|To|Cc|Bcc|Subject|Date|Received|MIME-Version|Message-ID|Return-Path|Delivered-To|"
                   rb"Reply-To|Sender|References|In-Reply-To|User-Agent|Authentication-Results|Content-[a-z-]+|DKIM-[a-z-]+|ARC-[a-z-]+|List-[a-z-]+|"
                   rb"Thread-[a-z-]+|X-[\w-]+):", re.I)

# ---- Adressen ----
_TLD = r"(?:com|net|org|info|biz|eu|de|at|ch|li|uk|us|fr|nl|be|it|es|pl|cz|dk|se|no|fi|pt|ru|cn|tk|io|ai|co|me|app|dev|cloud|online|site|shop|top|xyz|link|click|live|tech|example|test)"
URL = re.compile(r"(?:\b[a-z][a-z0-9+.-]{1,20}://|\b(?:data|javascript|vbscript):(?=\S)|\bwww\.|(?<![:/\w])//(?=[\w-]+\.)|\\\\(?=[\w.-]+\\))[^\s<>\"'\])]*"
                 r"|(?<![@\w.-])(?:[\w-]+\.)+(?:" + _TLD + r"\b(?![@\w-])(?:[:/?#][^\s<>\"'\])]*)?|[a-z]{2,24}/[^\s<>\"'\])]+)"
                 r"|(?<![\w.])\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?/[^\s<>\"'\])]*", re.I)
_TAG = re.compile(r"<\s*(img|a|iframe|script|link|form|svg|object|embed|video|audio|source|style|base|meta)\b[^>]*>?", re.I)
_REF = re.compile(r"!?\[[^\]\n]{0,200}\]\[[^\]\n]{0,80}\]")
_INLINE = re.compile(r"!?\[[^\]\n]{0,200}\]\([^)\n]*\)")
_DEFINE = re.compile(r"^[ \t>]*\[[^\]\n]{1,80}\]:[ \t]*\S.*$", re.M)
# Lücke in einer Adresse, die eine KI füllen könnte. Outlook schreibt „adresse<adresse>“, das zählt nicht.
_GAP = r"(?:<(?![^>]*(?:://|@|mailto:))[^>\n]{2,60}>|\{[^}\n]{2,60}\}|\[[^\]\n]{2,60}\])"
GAP = re.compile(r"(?:https?:)?(?<!/)//[^\s<>\"')\]{\[]{0,1000}" + _GAP, re.I)
_GAP_URL = re.compile(GAP.pattern + r"[^\s<>\"')]*", re.I)


def defuse(text: str) -> str:
    """Adressen, Markdown-Verweise und HTML-Marken entfernen. Mailadressen bleiben als Kontaktangabe stehen."""
    lines = []
    for line in unicode_._STRIP.sub("", text).split("\n"):
        plain = unicode_.normalize(line)  # Vollbreite Zeichen und Ähnliches dürfen eine Adresse nicht tarnen
        lines.append(plain if URL.search(plain) else line)
    t = "\n".join(lines)
    t = _DEFINE.sub(lambda m: GONE if URL.search(m[0]) else m[0], t)
    # Erst die Adressen: Innerhalb von Klammern steht danach nur noch der Vermerk.
    t = _GAP_URL.sub(GONE, t)
    t = _TAG.sub(lambda m: "[Bild entfernt]" if m[1].lower() == "img" else " ", t)
    t = URL.sub(GONE, t)
    for p in (_INLINE, _REF):
        t = p.sub(lambda m: _label(m[0]), t)
    return re.sub(r"(?:\[Link entfernt\][ \t]*){2,}", GONE + " ", t)


def _label(s: str) -> str:
    if s.startswith("!"):
        return "[Bild entfernt]"
    label = s[1:s.index("]")]
    return "[Bild entfernt]" if label == "Bild entfernt" else f"{label} {GONE}" if label and label != "Link entfernt" else GONE


def _domains(urls) -> str:
    seen = []
    for u in urls:
        try:
            host = urlsplit(u.strip()).hostname
        except ValueError:
            host = None
        if host and host not in seen:
            seen.append(host)
    return ", ".join(seen[:30]) + (" …" if len(seen) > 30 else "")


def _words(text: str) -> list[str]:
    return re.findall(r"[^\W\d_]{3,}", URL.sub(" ", text).lower())


_ANY = re.compile(rb"\A[!-9;-~]+:[^\n]*\n")
_CORE = re.compile(rb"^(?:From|To|Subject|Date|Received|MIME-Version|Message-ID|Return-Path):", re.I | re.M)


def is_mail(head: bytes) -> bool:
    return bool(_HEAD.match(head) or _ANY.match(head) and _CORE.search(head))


def scan(path: Path, image_dir=None) -> ScanResult:
    r = ScanResult(not_covered=["Echtheit des Absenders (SPF, DKIM, DMARC)", "Ziele von Links und Bilder aus dem Netz",
                                "Genaue Darstellung im Mailprogramm, etwa sich überdeckende Bereiche (Prüfung beruht auf HTML und CSS)"])
    with tempfile.TemporaryDirectory(prefix="docguard-", ignore_cleanup_errors=True, dir=image_dir) as tmp:
        m = _Mail(r, Path(tmp))
        text = m.message(path.read_bytes(), "", 0)
    if m.results:
        m.add(INFO, f"Anhänge: {len(m.results)}", "E-Mail", "\n".join(m.results), 0)
    r.visible_text = f"{NOTE}\n{text}"
    return r


class _Mail:
    def __init__(self, r: ScanResult, tmp: Path):
        self.r, self.tmp, self.parts, self.files, self.results = r, tmp, 0, 0, []

    def add(self, kind, name, where, text="", chars=None):
        self.r.findings.append(Finding(kind, name, where, text[:4000], alnum(text) if chars is None else chars))

    def intact(self, part, prefix):
        """Nach dem Dekodieren aufrufen: Erst dann sind auch Fehler in der Kodierung bekannt."""
        if part.defects:
            self.r.errors.append(f"{prefix}E-Mail ist fehlerhaft aufgebaut ({type(part.defects[0]).__name__})")

    # ---- Aufbau ----
    def message(self, data, prefix: str, depth: int) -> str:
        if depth > L.MAX_MAIL_DEPTH:
            raise NotScannable("Zu viele ineinander verschachtelte E-Mails")
        msg = data if isinstance(data, email.message.EmailMessage) else email.message_from_bytes(data, policy=policy.default)
        head = self.headers(msg, prefix)
        bodies, attached = [], []
        self.collect(msg, bodies, attached, prefix, depth)
        out = [head, "\n\n".join(filter(None, bodies))]
        for name, kind, payload in attached:
            n, errors = len(self.r.findings), len(self.r.errors)
            out.append(self.attachment(name, kind, payload, prefix, depth))
            own = decide(ScanResult(findings=self.r.findings[n:], errors=self.r.errors[errors:]))
            self.results.append(f"{prefix}{' '.join(name.split())[:200]}: {own['label']}")
        return "\n\n".join(filter(None, out))

    def headers(self, msg, prefix) -> str:
        where, lines = prefix + "Kopfzeilen", []
        for label, key in (("Von", "from"), ("An", "to"), ("Kopie", "cc"), ("Datum", "date"), ("Betreff", "subject")):
            values = [str(v) for v in msg.get_all(key, [])]
            if len(values) > 1:
                self.add(SIDE, "Kopfzeile mehrfach vorhanden", where, f"{label}: " + " | ".join(values))
            if values:
                value = " ".join(values[0].split())
                self.visible(value, f"{where}, {label}")
                if label in ("An", "Kopie") and len(value) > 300:
                    value = value[:300] + " …"
                lines.append(f"{label}: {defuse(value)}")
        for name, address in getaddresses([str(v) for v in msg.get_all("from", [])]):
            other = re.search(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", name)
            if other and other[0].lower() != address.lower():
                self.add(SIDE, "Absendername nennt eine andere Adresse", where, f"{name} <{address}>")
        rest = " ".join(str(v) for k, v in msg.items() if k.lower() not in ("from", "to", "cc", "date", "subject"))
        if content.signals(rest):
            self.add(SIDE, "Text in weiteren Kopfzeilen", where, rest)
        self.add(INFO, "Angaben der E-Mail, nicht auf Echtheit geprüft", where, "\n".join(lines), 0)
        return "\n".join(lines)

    def collect(self, part, bodies, attached, prefix, depth):
        self.parts += 1
        if self.parts > L.MAX_MAIL_PARTS:
            raise NotScannable(f"E-Mail hat mehr als {L.MAX_MAIL_PARTS} Teile")
        kind = part.get_content_type()
        if not part.is_multipart():
            part.get_payload(decode=True)
        self.intact(part, prefix)
        if kind in ("multipart/encrypted", "application/pkcs7-mime", "application/x-pkcs7-mime"):
            raise NotScannable("E-Mail ist verschlüsselt oder samt Unterschrift verpackt")
        if part.is_multipart() and kind != "message/rfc822":
            around = " ".join(filter(None, (part.preamble, part.epilogue)))
            if content.signals(around):
                self.add(SIDE, "Text außerhalb der Nachrichtenteile", prefix + "Nachricht", around)
            children = list(part.iter_parts())
            if kind == "multipart/alternative":
                self.alternative(children, bodies, attached, prefix, depth)
            else:
                for c in children:
                    self.collect(c, bodies, attached, prefix, depth)
            return
        if kind == "message/rfc822":
            attached.append((part.get_filename() or "Weitergeleitete Nachricht", "mail", part.get_payload(0)))
        elif kind in ("application/pgp-signature", "application/pkcs7-signature", "application/x-pkcs7-signature"):
            pass  # reine Unterschrift, enthält keinen Text
        elif kind in ("text/plain", "text/html") and part.get_content_disposition() != "attachment" and not part.get_filename():
            text = self.decode(part)
            bodies.append(self.html(text, prefix, attached)[0] if kind == "text/html" else self.plain(text, prefix + "Nachricht"))
        elif kind == "text/calendar" and part.get_content_disposition() != "attachment":
            self.aside("Termindaten", self.decode(part), prefix)
        else:
            attached.append((part.get_filename() or "ohne Namen", kind, part.get_payload(decode=True) or b""))

    def alternative(self, children, bodies, attached, prefix, depth):
        """Mailprogramme zeigen nur eine Fassung. Weitergegeben wird die, die ein Mensch sieht: HTML vor reinem Text."""
        texts = {"text/plain": [], "text/html": []}
        for c in children:
            kind = c.get_content_type()
            if kind in texts:
                self.parts += 1
                texts[kind].append(self.decode(c))
                self.intact(c, prefix)
            elif kind.startswith("text/"):
                self.aside("Termindaten" if kind == "text/calendar" else "Weitere Textfassung", self.decode(c), prefix)
            else:  # meist multipart/related mit dem HTML und seinen Bildern
                n = len(bodies)
                self.collect(c, bodies, attached, prefix, depth)
                if len(bodies) > n:
                    texts["text/html"].append(None)
        if not texts["text/html"]:
            bodies += [self.plain(t, prefix + "Nachricht") for t in texts["text/plain"]]
            return
        shown = [self.html(t, prefix, attached) for t in texts["text/html"] if t is not None]
        bodies += [s[0] for s in shown]
        known = set(_words(" ".join([s[1] for s in shown] + bodies)))
        for t in texts["text/plain"]:
            words = _words(t)
            extra = [w for w in words if w not in known]
            strange = set(content.signals(t)) - set(content.signals("\n".join([s[1] for s in shown] + bodies)))
            if words and not known:
                self.add(SIDE, "Angezeigt wird nur ein Bild, der Text der Textfassung wurde nicht weitergegeben", prefix + "Nachricht", " ".join(t.split()))
            elif strange or len(extra) >= L.MAIL_EXTRA_WORDS and len(extra) > len(words) / 2:
                self.add(HIDDEN, "Textfassung weicht von der angezeigten Fassung ab", prefix + "Nachricht", " ".join(t.split()))

    @staticmethod
    def decode(part) -> str:
        data = part.get_payload(decode=True) or b""
        try:
            return data.decode(part.get_content_charset() or "utf-8", "replace")
        except LookupError:
            raise NotScannable("E-Mail verwendet eine unbekannte Zeichenkodierung") from None

    # ---- Inhalte ----
    def visible(self, text, where):
        for name, snippet in content.hits(text):
            self.add(VISIBLE_AI, f"Sichtbar: {name}", where, snippet)
        self.r.findings += unicode_.scan(text, where)

    def aside(self, name, text, prefix):
        self.r.findings += unicode_.scan(text, prefix + name)
        self.add(SIDE, f"{name}, nicht weitergegeben", prefix + "Nachricht", " ".join(text.split()))

    def plain(self, text, where) -> str:
        self.visible(text, where)
        self.addresses(text, where)
        return defuse(text.replace("\r\n", "\n")).strip()

    def addresses(self, text, where):
        """Schreibweisen, aus denen eine KI selbst einen Verweis oder ein Bild erzeugen könnte."""
        t = unicode_.normalize(text)
        gap = GAP.search(t)
        marks = [m[0] for m in _REF.finditer(t) if _DEFINE.search(t)] + [
            m[0] for m in _INLINE.finditer(t) if m[0].startswith("!") and URL.search(m[0])] + [
            m[0] for m in _TAG.finditer(t) if m[1].lower() == "img"]
        if gap and marks:
            self.add(LEAK, "Verweis mit Lücke für Daten", where, "\n".join([gap[0], *marks[:10]]))
        elif marks:
            self.add(REMOTE, "Bild- oder Verweisbefehl im Mailtext", where, "\n".join(marks[:10]))
        elif gap:
            self.add(SIDE, "Adresse mit Platzhalter", where, gap[0])
        found = [m[0] for m in URL.finditer(t)]
        if found:
            self.add(INFO, "Adressen im Text entfernt", where, _domains(found), 0)

    def html(self, source, prefix, attached) -> tuple[str, str]:
        """(bereinigter Text, sichtbarer Text im Original)"""
        where, h = prefix + "Nachricht", html_.read(source)
        self.visible(h.visible, where)
        self.addresses(h.visible, where)
        self.hidden(h, where)
        for name, text in h.side:
            self.add(SIDE, name, where, text)
        if h.doubtful:
            self.add(SIDE, "Schrift auf Hintergrundbild, nicht weitergegeben", where, " ".join(h.doubtful))
        if h.unsure:
            self.add(UNVERIFIED, "Formatierung nicht vollständig auswertbar", where, "\n".join(h.unsure[:10]))
        for i, src in enumerate(s for s in h.images if s.strip().lower().startswith("data:")):
            meta, _, body = src.strip().partition(",")
            try:
                raw = base64.b64decode(unquote(body)) if ";base64" in meta.lower() else unquote_to_bytes(body)
            except (binascii.Error, ValueError):
                raw = b""
            attached.append((f"Bild {i + 1} im Text", "image", raw))
        remote = [s for s in h.images if re.match(r"\s*(?:https?:)?//", s, re.I)]
        gaps = [s for s in remote if GAP.search(unquote(s))]
        if gaps:
            self.add(LEAK, "Bild-Adresse mit Lücke für Daten", where, "\n".join(gaps[:10]))
        if remote:
            self.add(INFO, f"{len(remote)} Bild(er) aus dem Netz entfernt", where, _domains(remote), 0)
        links = [s for s in h.links if not s.startswith("#")]
        if any(GAP.search(unquote(s)) for s in links):
            self.add(SIDE, "Adresse mit Platzhalter", where, next(s for s in links if GAP.search(unquote(s))))
        if links:
            self.add(INFO, f"{len(links)} Link(s) entfernt", where, _domains(links), 0)
        return defuse(h.visible).strip(), h.visible

    def hidden(self, h, where):
        """Verborgener Text wird nie weitergegeben. Kurzer Vorschautext und doppelte Handy-Fassungen sind in Rundmails üblich."""
        everything = " ".join(t for _, t, _ in h.hidden)
        risky, seen, preview = bool(content.signals(everything)), set(_words(h.visible)), 0
        for why, text, before in h.hidden:
            # Mit unsichtbaren Zeichen füllen Rundmails die Vorschauzeile auf. Entschlüsselbare Ketten bleiben ein Befund.
            self.r.findings += [f for f in unicode_.scan(text, where) if f.technique != "Häufung von Zeichen ohne Breite"]
            text = " ".join(unicode_._STRIP.sub("", text).split())
            words, n = _words(text), alnum(text)
            if not n:
                continue
            preview += n if before else 0
            if not risky and before and preview <= L.MAIL_PREVIEW_CHARS:
                self.add(SIDE, "Unsichtbarer Vorschautext, entfernt", where, text)
            elif not risky and words and sum(w in seen for w in words) >= 0.9 * len(words):
                self.add(SIDE, "Ausgeblendete Wiederholung, entfernt", where, text)
            else:
                self.add(HIDDEN, why, where, text)

    # ---- Anhänge ----
    def attachment(self, name, kind, data, prefix, depth) -> str:
        from . import docx, image, pdf
        self.files += 1
        if self.files > L.MAX_MAIL_FILES:
            raise NotScannable(f"E-Mail hat mehr als {L.MAX_MAIL_FILES} Anhänge")
        name = " ".join(name.split())[:200]
        where = f"{prefix}Anhang „{name}“"
        plain = re.sub(r"[_\-.]+", " ", name)
        if content.signals(name) or content.signals(plain):
            self.add(SIDE, "Dateiname eines Anhangs", where, plain)
            name = f"Anhang {self.files}"
        title = f"Anhang „{defuse(name)}“:"
        if kind == "mail" or is_mail(data[:1024]) and kind in ("message/rfc822", "application/octet-stream", "application/eml"):
            return f"{title}\n{self.message(data, where + ', ', depth + 1)}"
        if kind in ("text/plain", "text/csv", "text/markdown"):
            try:
                return f"{title}\n{self.plain(data.decode('utf-8-sig'), where)}"
            except UnicodeDecodeError:
                return f"{title}\n{self.plain(data.decode('cp1252', 'replace'), where)}"
        scanner = image if image.is_image(data[:1024]) else pdf if b"%PDF-" in data[:1024] else docx if data[:4] == b"PK\x03\x04" else None
        if scanner is None or not data:
            self.add(UNVERIFIED, "Anhang nicht prüfbar", where, "Dateityp wird nicht unterstützt" if data else "Anhang ist leer")
            return f"{title}\n[Anhang nicht geprüft]"
        f = self.tmp / f"{self.files}.bin"
        f.write_bytes(data)
        try:
            sub = scanner.scan(f)
        except NotScannable as e:
            self.add(UNVERIFIED, "Anhang nicht prüfbar", where, str(e))
            return f"{title}\n[Anhang nicht geprüft]"
        for x in sub.findings:
            if x.kind in (INFO, ORIGIN):
                continue
            x.where, x.page, x.boxes = f"{where}, {x.where}", None, []  # Seitenzahlen des Anhangs gelten nicht für die Mail
            self.r.findings.append(x)
        self.r.errors += [f"{where}: {e}" for e in sub.errors]
        self.r.not_covered += [n for x in sub.not_covered if (n := f"In Anhängen: {x}") not in self.r.not_covered]
        self.addresses(sub.visible_text, where)
        return f"{title}\n{defuse(sub.visible_text).strip() or '[Kein lesbarer Text]'}"

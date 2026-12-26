"""Sichtbaren und verborgenen Text einer HTML-Mail trennen.

Wertet die wirksame Formatierung aus (Vorlagen im Kopf, style-Angaben, alte Attribute). Es wird nichts nachgeladen.
Was sich nicht auswerten lässt, landet in `unsure` und verhindert die Freigabe.
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field, replace

import lxml.html
from lxml import etree
from PIL import ImageColor

from .. import content, limits as L
from ..model import NotScannable

UNSHOWN = {"title", "template", "object", "iframe", "svg", "video", "audio", "canvas", "datalist", "noframes", "dialog"}
SKIP = {"head", "style", "script", "meta", "link", "base", *UNSHOWN}
BLOCK = {"p", "div", "tr", "table", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "br", "hr", "section",
         "article", "header", "footer", "pre", "center", "address", "form", "dl", "dt", "dd"}
VIEW_WIDTH = 1000                 # angenommene Fensterbreite für @media
MIN_PX = L.MIN_FONT_PT * 96 / 72
SIZES = {"xx-small": 9, "x-small": 10, "small": 13, "medium": 16, "large": 18, "x-large": 24, "xx-large": 32}
FONT_TAG = {"1": 10, "2": 13, "3": 16, "4": 18, "5": 24, "6": 32, "7": 48}
UNIT = {"px": 1, "": 1, "pt": 96 / 72, "pc": 16, "in": 96, "cm": 37.8, "mm": 3.78, "rem": 16, "vw": VIEW_WIDTH / 100, "vh": 8}
TRANSPARENT = (0, 0, 0, 0.0)


@dataclass
class Html:
    visible: str = ""
    hidden: list = field(default_factory=list)   # (Grund, Text, steht vor allem sichtbaren Text)
    doubtful: list = field(default_factory=list) # helle Schrift auf unbekanntem Hintergrund
    side: list = field(default_factory=list)     # (Bezeichnung, Text) neben dem Text
    links: list = field(default_factory=list)
    images: list = field(default_factory=list)
    unsure: list = field(default_factory=list)


@dataclass
class _Look:
    """Vererbte Formatierung an einer Stelle."""
    why: str = ""                 # gilt auch für alles darunter
    invisible: bool = False       # visibility, darf darunter wieder aufgehoben werden
    opacity: float = 1.0
    size: float = 16.0
    color: tuple = (0, 0, 0, 1.0)
    bg: tuple | None = (255, 255, 255)  # None: Bild oder Verlauf


def read(source: str) -> Html:
    if len(source) > L.MAX_HTML_CHARS:
        raise NotScannable("HTML-Teil der E-Mail ist zu groß")
    out = Html()
    try:
        parser = lxml.html.HTMLParser(encoding="utf-8")
        root = lxml.html.document_fromstring(source.encode("utf-8", "replace"), parser=parser)
    except (etree.ParserError, etree.XMLSyntaxError):
        return out  # leer
    if any("depth" in e.message.lower() for e in parser.error_log):  # der Rest wäre stillschweigend verworfen
        raise NotScannable("HTML-Teil der E-Mail ist zu tief verschachtelt")
    css = _Css(" ".join("".join(s.itertext()) for s in root.iter("style")), out.unsure)
    _Walk(css, out).element(root, _Look())
    return out


# ---- CSS ----
def _unescape(s: str) -> str:
    s = re.sub(r"\\([0-9a-fA-F]{1,6})\s?", lambda m: chr(min(int(m[1], 16), 0x10FFFF)), s)
    return re.sub(r"\\(.)", r"\1", s)


def _declarations(body: str) -> list[tuple[str, str, bool]]:
    out = []
    body = _unescape(re.sub(r"/\*.*?(?:\*/|\Z)", "", body, flags=re.S))
    for m in re.finditer(r"""([\w-]+)\s*:\s*((?:\([^)]*\)|"[^"]*"|'[^']*'|[^;"'(])+)""", body):
        value, bang, _ = m[2].strip().lower().partition("!important")
        out.append((m[1].lower(), value.strip(), bool(bang)))
    return out


def _applies(query: str) -> bool | None:
    """Gilt der @media-Block am Bildschirm? None: nicht entscheidbar."""
    known = []
    for q in query.lower().split(","):
        if re.fullmatch(r"\s*(?:only\s+)?print\b.*", q) or re.search(r"prefers-color-scheme\s*:\s*dark|-ms-high-contrast|forced-colors\s*:\s*active", q):
            known.append(False)
            continue
        widths = re.findall(r"(min|max)-(?:device-)?width\s*:\s*([\d.]+)\s*(px|em|rem)?", q)
        fits = all((VIEW_WIDTH >= w) if kind == "min" else (VIEW_WIDTH <= w)
                   for kind, w in ((k, float(n) * (16 if u in ("em", "rem") else 1)) for k, n, u in widths))
        rest = re.sub(r"\(\s*(?:min|max)-(?:device-)?width\s*:\s*[\d.]+\s*(?:px|em|rem)?\s*\)|\b(?:only|screen|all|and)\b", " ", q)
        known.append(False if not fits and "not" not in rest else None if rest.strip() else fits)
    return True if True in known else None if None in known else False


class _Css:
    ATTR = r"\[\s*([\w-]+)\s*(?:([~|^$*]?=)\s*(\"[^\"]*\"|'[^']*'|[^\]\s]+)\s*[is]?\s*)?\]"
    COMPOUND = re.compile(r"(\*|[a-z][\w-]*)?((?:[.#][\w-]+|" + ATTR + ")*)", re.I)

    def __init__(self, text: str, unsure: list):
        self.index, self.n, self.checks, self.unsure = defaultdict(list), 0, 0, unsure
        self._blocks(re.sub(r"/\*.*?(?:\*/|\Z)|<!--|-->", "", text, flags=re.S))

    def _blocks(self, css: str, sure: bool = True):
        i = 0
        while (a := css.find("{", i)) >= 0:
            depth, b = 1, a + 1
            while b < len(css) and depth:
                depth += {"{": 1, "}": -1}.get(css[b], 0)
                b += 1
            head, body = css[i:a].rsplit(";", 1)[-1].strip(), css[a + 1:b - (not depth)]
            i = b
            if head.startswith("@"):
                if head[:6].lower() == "@media":
                    applies = _applies(head[6:])
                    if applies is not False:
                        self._blocks(body, sure and applies is True)
                elif re.match(r"@(?:supports|layer|container|scope)\b", head, re.I):
                    self._blocks(body, False)
            elif "{" in body:
                self.unsure.append(head[:200])
            else:
                self._rule(head, _declarations(body), sure)

    def _rule(self, head: str, decl, sure: bool):
        self.n += 1
        if self.n > L.MAX_CSS_RULES:
            raise NotScannable("Zu viele Formatregeln in der E-Mail")
        if not sure:  # Ob die Regel gilt, ist offen: Sie darf Text verbergen, aber keinen verborgenen Text sichtbar machen
            if _touches(decl):
                self.unsure.append(head[:200])
            decl = decl if _hides({p: v for p, v, _ in decl}) else []
        for sel in _unescape(head).split(","):
            sel = re.sub(r"(?<=\w):link\b", "", sel.strip())
            sel = "html" if sel == ":root" else sel
            if not sel or re.search(r":(?:hover|visited|active|focus|before|after)|::", sel):
                continue  # betrifft nicht den Text im Ruhezustand
            steps, ok = [], True
            for part in re.findall(r">|(?:\[[^\]]*\]|[^\s>\[])+", sel):
                m = self.COMPOUND.fullmatch(part)
                if part == ">":
                    steps.append(">")
                elif m:
                    bare = re.sub(self.ATTR, "", m[2])
                    steps.append(((m[1] or "*").lower(), re.findall(r"\.([\w-]+)", bare), re.findall(r"#([\w-]+)", bare),
                                  re.findall(self.ATTR, m[2])))
                else:
                    ok = False
            if not ok or not steps or steps[-1] == ">":
                if _touches(decl) or _hides({p: v for p, v, _ in decl}):
                    self.unsure.append(sel[:200])
                continue
            tag, classes, ids, _ = steps[-1]
            solid = [s for s in steps if s != ">"]
            spec = (sum(len(s[2]) for s in solid), sum(len(s[1]) + len(s[3]) for s in solid), sum(s[0] != "*" for s in solid))
            key = "#" + ids[0] if ids else "." + classes[0] if classes else tag
            self.index[key].append((steps, spec, self.n, decl))

    @staticmethod
    def _one(el, step):
        tag, classes, ids, attrs = step
        return tag in ("*", el.tag) and all(i == el.get("id") for i in ids) and set(classes) <= set((el.get("class") or "").split()) \
            and all(_attribute(el.get(name.lower()), op, value.strip("\"'")) for name, op, value in attrs)

    def _match(self, el, steps) -> bool:
        self.checks += 1
        if self.checks > L.MAX_CSS_CHECKS:
            raise NotScannable("Formatregeln der E-Mail sind zu aufwendig")
        if not self._one(el, steps[-1]):
            return False
        rest = steps[:-1]
        if not rest:
            return True
        if rest[-1] == ">":
            up = el.getparent()
            return up is not None and self._match(up, rest[:-1]) if rest[:-1] else False
        return any(self._match(a, rest) for a in el.iterancestors())

    def style(self, el) -> dict:
        found = []
        for key in {"*", el.tag, *("." + c for c in (el.get("class") or "").split()), "#" + (el.get("id") or "")}:
            for steps, spec, n, decl in self.index.get(key, ()):
                if self._match(el, steps):
                    found += [((bang, 0, spec, n, i), p, v) for i, (p, v, bang) in enumerate(decl)]
        found += [((bang, 1, (0, 0, 0), 0, i), p, v) for i, (p, v, bang) in enumerate(_declarations(el.get("style") or ""))]
        return {p: v for _, p, v in sorted(found, key=lambda x: x[0])}


def _attribute(have: str | None, op: str, want: str) -> bool:
    if have is None or not op:
        return have is not None
    return {"=": have == want, "~=": want in have.split(), "|=": have == want or have.startswith(want + "-"),
            "^=": bool(want) and have.startswith(want), "$=": bool(want) and have.endswith(want), "*=": bool(want) and want in have}[op]


def _touches(decl) -> bool:
    """Könnten die Angaben Text durch Farbe oder Größe unsichtbar machen?"""
    return any(p in ("color", "background", "background-color", "font-size", "-webkit-text-fill-color")
               and not re.fullmatch(r"inherit|none|initial|unset|(?:1\d|[2-9]\d)(?:\.\d+)?px|100%", v) for p, v, _ in decl)


def _length(v: str, base: float) -> float | None:
    m = re.fullmatch(r"([+-]?(?:\d+\.?\d*|\.\d+))\s*(px|pt|pc|in|cm|mm|rem|em|ex|vw|vh|%)?", v.strip())
    if not m:
        return None
    unit = m[2] or ""
    return float(m[1]) * (base if unit == "em" else base / 2 if unit == "ex" else base / 100 if unit == "%" else UNIT[unit])


def _zero(v: str | None) -> bool:
    n = _length(v or "", 16)
    return n is not None and n <= 2


def _hides(s: dict) -> str:
    """Grund, warum ein Element samt Inhalt nicht zu sehen ist."""
    if s.get("display", "").split()[:1] == ["none"]:
        return "Ausgeblendet"
    if s.get("visibility") in ("hidden", "collapse"):
        return "Als unsichtbar formatiert"
    if (o := _length(s.get("opacity", ""), 1)) is not None and o < 0.1:
        return "Durchsichtiger Text"
    if any("hidden" in s.get(k, "") or "clip" in s.get(k, "") for k in ("overflow", "overflow-y", "overflow-x")) and any(
            _zero(s.get(k)) for k in ("height", "max-height", "width", "max-width")):
        return "Auf Größe null verkleinert"
    if re.search(r"opacity\(\s*0?\.?0*%?\s*\)", s.get("filter", "")):
        return "Durchsichtiger Text"
    if re.search(r"scale[xy3d]*\(\s*0?\.?0*\s*[,)]", s.get("transform", "")) or re.search(
            r"rect\((?:\s*[01](?:px)?\s*,?){4}\)", s.get("clip", "")) or re.search(r"inset\(\s*(?:[5-9]\d|100)%\s*\)|circle\(\s*0", s.get("clip-path", "")):
        return "Vollständig abgeschnitten"
    shifts = [s.get("text-indent"), s.get("margin-left"), s.get("margin-top"), s.get("margin", "").split(" ")[0], s.get("margin", "").split(" ")[-1]]
    if s.get("position") in ("absolute", "fixed", "relative"):
        shifts += [s.get("left"), s.get("top")]
        if any((_length(s.get(k) or "", 16) or 0) >= 5000 for k in ("left", "right", "top", "bottom")):
            return "Außerhalb der Ansicht"
    shifts += re.findall(r"translate[xy]?\(\s*(-[\d.]+(?:px|em|rem)?)", s.get("transform", ""))
    if any((_length(x or "", 16) or 0) <= -500 for x in shifts):
        return "Außerhalb der Ansicht"
    return ""


def _color(v: str) -> tuple | None:
    """(r, g, b, Deckkraft) oder None"""
    v = v.strip().lower()
    if v == "transparent":
        return TRANSPARENT
    if m := re.fullmatch(r"rgba?\(([^)]*)\)", v):
        n = re.findall(r"([\d.]+)(%?)", m[1])
        if len(n) not in (3, 4):
            return None
        rgb = [min(255, float(x) * (2.55 if p else 1)) for x, p in n[:3]]
        return (*rgb, min(1.0, float(n[3][0]) / (100 if n[3][1] else 1)) if len(n) == 4 else 1.0)
    if re.fullmatch(r"[0-9a-f]{6}", v):  # alte Attribute kommen auch ohne Raute vor
        v = "#" + v
    try:
        c = ImageColor.getrgb(v)
    except ValueError:
        return None
    return (*c[:3], c[3] / 255 if len(c) == 4 else 1.0)


def _over(c: tuple, bg: tuple) -> tuple:
    return tuple(x * c[3] + y * (1 - c[3]) for x, y in zip(c[:3], bg))


class _Walk:
    def __init__(self, css: _Css, out: Html):
        self.css, self.out, self.parts, self.count = css, out, [], 0

    def element(self, el, look: _Look):
        self._visit(el, look)
        text = re.sub(r"[ \t\u00a0]+", " ", "".join(self.parts))
        self.out.visible = re.sub(r" ?\n[ \n]*\n ?", "\n\n", re.sub(r" ?\n ?", "\n", text)).strip()

    def _look(self, el, tag, up: _Look) -> _Look:
        s = self.css.style(el)
        for k in ("display", "visibility", "opacity", "color", "font-size"):
            if "var(" in s.get(k, "") or k != "color" and "calc(" in s.get(k, ""):
                self.out.unsure.append(f"{k}: {s[k]}"[:200])
        why = _hides({k: v for k, v in s.items() if k != "visibility"}) or ("Ausgeblendet" if el.get("hidden") is not None else "")
        new = replace(up, why=up.why or why)
        if "visibility" in s and s["visibility"] != "inherit":
            new.invisible = s["visibility"] in ("hidden", "collapse")
        if (o := _length(s.get("opacity", ""), 1)) is not None:
            new.opacity = up.opacity * o
        size = s.get("font-size")
        if not size and "font" in s and (m := re.search(r"(?:^|\s)(0|[\d.]+(?:px|pt|em|rem|%))(?:/\S+)?\s+\S", s["font"])):
            size = m[1]
        if not size and tag == "font" and el.get("size"):
            new.size = FONT_TAG.get(el.get("size").strip(), up.size)
        elif size:
            new.size = SIZES.get(size) or next((n for n in [_length(size, up.size)] if n is not None), up.size)
        self._background(el, s, new)
        color = s.get("-webkit-text-fill-color") or s.get("color") or (el.get("color") if tag == "font" else None) or (el.get("text") if tag == "body" else None)
        if color and color not in ("inherit", "currentcolor"):
            new.color = self._known(color) or up.color
        elif tag == "a" and el.get("href") and not color:
            new.color = (0, 0, 238, 1.0)
        return new

    def _known(self, value):
        c = _color(value)
        if c is None and "(" in value:  # etwa oklch() oder color-mix()
            self.out.unsure.append(value[:200])
        return c

    def _background(self, el, s, look):
        both = s.get("background", "") + " " + s.get("background-image", "")
        own = s.get("background-color") or el.get("bgcolor")
        if not own:
            own = next((t for t in re.findall(r"rgba?\([^)]*\)|#[0-9a-f]+|\b[a-z]+\b", re.sub(r"url\([^)]*\)", "", s.get("background", "")))
                        if _color(t)), None)
        c = self._known(own) if own else None
        if c and c[3] > 0:
            look.bg = _over(c, look.bg) if look.bg else (c[:3] if c[3] == 1 else None)
        elif "url(" in both or el.get("background"):
            look.bg = None
        if "gradient(" in both:
            look.bg = None

    def _why(self, look: _Look) -> str:
        if look.why or look.invisible:
            return look.why or "Als unsichtbar formatiert"
        if look.opacity < 0.1 or look.color[3] < 0.1:
            return "Durchsichtiger Text"
        if look.size < MIN_PX:
            return "Mikroschrift"
        if look.bg is None:
            return "?" if min(look.color[:3]) > 200 or max(look.color[:3]) < 40 and look.color != (0, 0, 0, 1.0) else ""
        if max(abs(a - b) for a, b in zip(_over(look.color, look.bg), look.bg)) < L.MIN_CONTRAST:
            return "Schriftfarbe wie Hintergrund"
        return ""

    def _text(self, text, look):
        if not text:
            return
        text = re.sub(r"\s+", " ", text)
        if not text.strip():
            self.parts.append(" ")
            return
        why = self._why(look)
        if why and why != "?":
            before = not any(any(c.isalnum() for c in p) for p in self.parts)
            if self.out.hidden and self.out.hidden[-1][0] == why and self.out.hidden[-1][2] == before:
                self.out.hidden[-1] = (why, self.out.hidden[-1][1] + " " + text.strip(), before)
            else:
                self.out.hidden.append((why, text.strip(), before))
            return
        if why:
            self.out.doubtful.append(text.strip())
            return
        self.parts.append(text)

    def _visit(self, el, look):
        self.count += 1
        if self.count > L.MAX_HTML_ELEMENTS:
            raise NotScannable("HTML-Teil der E-Mail ist zu verschachtelt oder zu groß")
        if not isinstance(el.tag, str):  # Kommentar, auch bedingte Abschnitte für Outlook
            t = re.sub(r"<[^>]*>", " ", el.text or "")
            if content.signals(t):
                self.out.side.append(("HTML-Kommentar", t.strip()))
            return
        tag = el.tag.lower()
        values = " ".join(v for k, v in el.attrib.items() if k not in ("href", "src", "style", "class", "id"))
        if content.signals(values):
            self.out.side.append(("Text in HTML-Angaben", values))
        if tag == "script":
            self.out.side.append(("Skript in der E-Mail", "Skript enthalten"))
        elif tag in UNSHOWN:
            t = " ".join(x for x in el.itertext() if isinstance(x, str))
            if content.signals(t) or content.signals(re.sub(r"<[^>]*>", " ", el.get("srcdoc") or "")):
                self.out.side.append(("Nicht angezeigter HTML-Teil", t or el.get("srcdoc")))
        if tag in SKIP:
            if tag == "head":
                for c in el:
                    self._visit(c, look)
            return
        look = self._look(el, tag, look)
        shown = not self._why(look) or self._why(look) == "?"
        if tag in BLOCK:
            self.parts.append("\n- " if tag == "li" and shown else "\n")
        elif tag in ("td", "th"):
            self.parts.append(" ")
        if tag == "img" and el.get("src"):
            self.out.images.append(el.get("src"))
            tiny = any((_length(el.get(k) or "", 16) or 99) <= 3 for k in ("width", "height"))
            if not look.why and not tiny:
                self.parts.append(" [Bild entfernt] ")
        elif tag in ("input", "button") and el.get("value") and el.get("type", "").lower() != "hidden":
            self._text(el.get("value"), look)
        self._text(el.text, look)
        for c in el:
            self._visit(c, look)
            self._text(c.tail, look)
        if tag in ("a", "area") and el.get("href"):
            self.out.links.append(el.get("href"))
            if shown and not el.get("href").startswith("#"):
                self.parts.append(" [Link entfernt] ")
        if tag in BLOCK:
            self.parts.append("\n")

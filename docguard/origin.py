"""Angaben zur Herkunft eines Bildes. Sie beeinflussen das Prüfergebnis nicht."""
from __future__ import annotations

import io
import json
import re

from PIL import ExifTags, Image, ImageOps, UnidentifiedImageError

from .model import ORIGIN, Finding

GENERATORS = re.compile(r"stable[\s_-]?diffusion|midjourney|dall[\s\-·]?e\b|comfyui|automatic1111|invokeai|adobe firefly|"
                        r"novelai|gpt-image|gpt-4o|openai|imagen \d|made with google ai|ideogram|leonardo\.ai|black forest labs", re.I)
EDITORS = re.compile(r"photoshop|lightroom|gimp|affinity|pixelmator|paint\.net|snapseed|canva|facetune|picsart|luminar|"
                     r"photopea|faceapp|capture one|coreldraw|paintshop", re.I)
SOURCES = {"compositeWithTrainedAlgorithmicMedia": "Teile des Bildes mit KI erzeugt oder bearbeitet",
           "trainedAlgorithmicMedia": "vollständig von KI erzeugt",
           "compositeSynthetic": "Montage mit synthetischen Teilen",
           "algorithmicMedia": "von einem Programm erzeugt, ohne KI-Training",
           "digitalCapture": "Aufnahme mit einer Kamera", "computationalCapture": "Aufnahme mit einer Kamera"}
MIME = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp", "TIFF": "image/tiff", "GIF": "image/gif"}


def _source(text):
    # Längste Namen zuerst, da sich die Bezeichnungen überschneiden
    return [v for k, v in SOURCES.items() if re.search(rf"digitalsourcetype/{k}\b", text, re.I)]


def note(technique, text=""):
    return Finding(ORIGIN, technique, "Herkunft", text[:1500])


def check(data: bytes, im: Image.Image, fmt: str, meta: str, keys: set) -> list[Finding]:
    """meta: gesammelte Metadaten als Text, keys: Namen der PNG-Textfelder."""
    out = _c2pa(data, fmt)
    ai = any("KI erzeugt" in f.text for f in out)
    if not out:
        for s in dict.fromkeys(_source(meta)):
            out.append(note("Angabe in den Metadaten (unsigniert)", s[0].upper() + s[1:]))
            ai |= "KI erzeugt" in s
    gen = list(dict.fromkeys(m.group(0) for m in GENERATORS.finditer(meta)))
    if "parameters" in keys or {"prompt", "workflow"} <= keys or gen:
        out.append(note("Spuren eines KI-Bildgenerators in den Metadaten", ", ".join(gen) or "Generator-Einstellungen gespeichert"))
        ai = True
    exif = im.getexif()
    camera = " ".join(str(exif.get(t, "")).strip("\0 ") for t in (271, 272)).strip()
    if camera:
        out.append(note("Kameraangabe (leicht fälschbar)", camera))
    edit = list(dict.fromkeys(m.group(0) for m in EDITORS.finditer(meta)))
    if edit:
        out.append(note("Mit Bildbearbeitung gespeichert", ", ".join(edit) + ". Das ist üblich und kein Beleg für eine Fälschung."))
    if exif.get_ifd(34853):
        out.append(note("Standortdaten (GPS) enthalten", "Vor einer Weitergabe des Bildes gegebenenfalls entfernen."))
    out += _thumbnail(im, exif)
    if not ai:
        out.append(note("Keine Angaben zu einer KI-Erzeugung gefunden",
                        "Das ist kein Beleg für ein echtes Foto: Solche Angaben fehlen oft oder gehen beim Speichern verloren."))
    return out


def _c2pa(data, fmt):
    if b"c2pa" not in data or fmt not in MIME:
        return []
    try:
        import c2pa
        # Kein Netzzugriff: weder Nachweise nachladen noch Zertifikate online abfragen
        settings = c2pa.Settings.from_dict({"verify": {"remote_manifest_fetch": False, "ocsp_fetch": False, "verify_trust": False}})
        with c2pa.Context(settings) as ctx, c2pa.Reader(MIME[fmt], io.BytesIO(data), context=ctx) as r:
            state, doc = r.get_validation_state(), json.loads(r.json())
    except Exception as e:
        if "ManifestNotFound" in type(e).__name__:
            return []
        return [note("Herkunftsnachweis (C2PA) vorhanden, aber nicht lesbar")]
    m = doc.get("manifests", {}).get(doc.get("active_manifest"), {})
    sig = m.get("signature_info", {})
    who = sig.get("issuer") or sig.get("common_name") or "unbekannt"
    if state not in ("Valid", "Trusted"):
        return [note("Herkunftsnachweis (C2PA) ungültig", f"Das Bild oder der Nachweis wurde nach dem Signieren verändert. Angegebener Aussteller: {who}")]
    what = _source(json.dumps(m))
    text = f"Signatur unversehrt. Aussteller laut Zertifikat: {who} (nicht gegen eine Vertrauensliste geprüft)."
    if what:
        text += " Angabe: " + "; ".join(what) + "."
    return [note("Herkunftsnachweis (C2PA) gefunden", text)]


def _thumbnail(im, exif):
    """Alte Vorschaubilder verraten manchmal den Zustand vor der Bearbeitung."""
    import numpy as np
    try:
        ifd = exif.get_ifd(ExifTags.IFD.IFD1)
        raw = im.info.get("exif", b"")
        start, size = ifd.get(513), ifd.get(514)
        if not start or not size:
            return []
        raw = raw[6:] if raw.startswith(b"Exif\0\0") else raw
        th = Image.open(io.BytesIO(raw[start:start + size]), formats=("JPEG",)).convert("L")
        big = im.convert("L")
        if min(th.size) < 40:
            return []
        # Kameras füllen abweichende Seitenverhältnisse mit schwarzen Balken.
        box = th.point(lambda v: 255 if v > 24 else 0).getbbox()
        ratio = big.width / big.height
        tw, h = th.size
        if box and abs((box[2] - box[0]) / (box[3] - box[1]) / ratio - 1) < abs(tw / h / ratio - 1):
            th = th.crop(box)
        if abs(th.width / th.height / ratio - 1) > 0.08:
            return [note("Vorschaubild hat ein anderes Seitenverhältnis", "Das Bild wurde vermutlich nach der Aufnahme beschnitten.")]
        a, b = (np.asarray(ImageOps.autocontrast(x.resize((32, 32), Image.BOX))).astype(float).ravel() for x in (th, big))
        if a.std() > 8 and b.std() > 8 and np.corrcoef(a, b)[0, 1] < 0.7:
            return [note("Vorschaubild zeigt ein anderes Bild", "Der Bildinhalt wurde vermutlich nach der Aufnahme verändert.")]
    except (OSError, ValueError, TypeError, SyntaxError, UnidentifiedImageError, Image.DecompressionBombError):
        pass
    return []

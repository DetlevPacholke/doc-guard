import pytest

import corpus
import image_corpus as ic
from docguard.engine import scan_file
from docguard.scanners import image


@pytest.fixture(scope="session")
def results(tmp_path_factory):
    from concurrent.futures import ThreadPoolExecutor
    d, exp = tmp_path_factory.mktemp("bilder"), {}

    def add(name, status, level=None):
        exp[name] = (status, level)
        return d / name
    ic.build(add)
    with ThreadPoolExecutor(6) as pool:
        return exp, dict(zip(exp, pool.map(lambda n: scan_file(d / n), exp)))


def test_korpus(results):
    wrong = [(n, f"erwartet {s} {lv or ''}", r["label"], [(f["technique"], f["severity"], f["text"][:90]) for f in r["findings"] if f["kind"] != "herkunft"], r["errors"])
             for n, (s, lv) in results[0].items() for r in [results[1][n][0]]
             if r["status"] != s or lv and r["level"] != lv]
    assert not wrong, "\n".join(map(str, wrong))


def origin(results, name):
    return " | ".join(f["technique"] + ": " + f["text"] for f in results[1][name][0]["findings"] if f["kind"] == "herkunft")


@pytest.mark.parametrize("name,part", [
    ("B_ki_signiert.jpg", "vollständig von KI erzeugt"), ("B_ki_signiert.jpg", "Signatur unversehrt"),
    ("B_signatur_verletzt.jpg", "ungültig"), ("B_kamera_signiert.png", "Aufnahme mit einer Kamera"),
    ("B_ki_parameter.png", "KI-Bildgenerators"), ("B_kamera.jpg", "Canon EOS R6"), ("B_kamera.jpg", "Photoshop"),
    ("B_vorschau_anders.jpg", "Vorschaubild zeigt ein anderes Bild"), ("B_foto.jpg", "kein Beleg für ein echtes Foto")])
def test_herkunft(results, name, part):
    assert part in origin(results, name)


def test_herkunft_ohne_fehlhinweis(results):
    assert "Vorschaubild" not in origin(results, "B_vorschau_gleich.jpg")
    assert "KI-Bildgenerators" not in origin(results, "B_kamera.jpg")
    assert "Keine Angaben" not in origin(results, "B_ki_signiert.jpg")


def test_technik_und_text(results):
    for name, part in (("A_verkleinern_nearest.png", "beim Verkleinern"), ("A_verkleinern_bilinear.png", "beim Verkleinern"),
                       ("A_durchsichtig.png", "durchsichtigen"), ("A_blass.png", "Kaum sichtbar")):
        rep = results[1][name][0]
        assert any(part in f["technique"] and "Kandidaten" in f["text"] for f in rep["findings"]), name
        assert "Kandidaten" not in rep["visible_text"], name
    assert "sechs Jahre in unserem Haus" in results[1]["B_dokument.jpg"][0]["visible_text"]


def test_kein_netzzugriff(monkeypatch):
    import io
    import socket

    import c2patool
    from PIL import Image

    from docguard import origin as o

    def deny(*a, **k):
        raise AssertionError("Netzzugriff")
    monkeypatch.setattr(socket.socket, "connect", deny)
    d = c2patool.sign(ic.data(ic.photo((400, 300)), "JPEG"), "image/jpeg")
    assert "Signatur unversehrt" in o._c2pa(d, "JPEG")[0].text
    assert Image.open(io.BytesIO(d)).size == (400, 300)


def test_dateiende():
    jpg = ic.data(ic.photo((200, 200)), "JPEG", progressive=True)
    assert image.split(jpg + b"REST", "JPEG")[1] == b"REST"
    assert image.split(jpg, "JPEG")[1] == b""
    for bad in (b"\xff\xd8\xff", b"\xff\xd8\xff\xe0\0\0" * 5, jpg[:50]):
        image.split(bad, "JPEG")


def test_bild_in_docx(tmp_path):
    import io
    f = tmp_path / "x.docx"
    corpus._docx(f, lambda d: d.add_picture(io.BytesIO(ic.data(ic.scaled(4, [2])))))
    rep = scan_file(f)[0]
    assert rep["level"] == "hoch" and any("Verkleinern" in x["technique"] for x in rep["findings"])

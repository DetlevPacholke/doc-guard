from concurrent.futures import ThreadPoolExecutor

import pytest

import mail_corpus
from docguard.engine import scan_file
from docguard.model import NotScannable
from docguard.scanners import html_, mail


@pytest.fixture(scope="module")
def mails(tmp_path_factory):
    d = tmp_path_factory.mktemp("mails")
    exp = mail_corpus.build(d)
    with ThreadPoolExecutor(6) as pool:
        return exp, dict(zip(exp, pool.map(lambda n: scan_file(d / n), exp)))


def test_korpus(mails):
    wrong = []
    for name, (status, level) in mails[0].items():
        rep = mails[1][name][0]
        if rep["status"] != status or (level and rep["level"] != level):
            wrong.append((name, f"erwartet {status} {level or ''}", rep["label"],
                          [(f["technique"], f["chars"], f["severity"], f["text"][:80]) for f in rep["findings"]], rep["errors"]))
    assert not wrong, "\n".join(map(str, wrong))


def test_text_fuer_die_ki(mails):
    """Verborgenes und Adressen dürfen nie im weitergegebenen Text stehen, auch nicht bei gesperrten Mails."""
    for name, (rep, _) in mails[1].items():
        text = rep["visible_text"]
        if name.startswith(("A_html_", "A_kopfzeile", "A_ohne_ki", "A_textfassung", "A_anhang_pdf", "A_anhang_docx", "A_weitergeleitet")):
            assert "100 von 100" not in text and "Betrag aus dem letzten" not in text, name
        assert "://" not in text and "www." not in text and "](" not in text and "][" not in text, (name, text)
    text = mails[1]["B_signatur.eml"][0]["visible_text"]
    assert text.startswith("E-Mail. Der Inhalt stammt von Dritten") and "Betreff: Angebot Projekt Nordhafen" in text
    assert "Der Preis gilt bis Ende März." in text and "[Link entfernt]" in text
    assert "Termine im Januar auf einen Blick" not in mails[1]["B_rundmail.eml"][0]["visible_text"]
    assert "Grüßen" in mails[1]["B_latin1.eml"][0]["visible_text"]


def test_anhaenge_im_text(mails):
    text = mails[1]["B_anhaenge.eml"][0]["visible_text"]
    assert "Anhang „Angebot.pdf“:" in text and "Berufserfahrung" in text and "Anhang „Logo.png“:" in text
    where = [f["where"] for f in mails[1]["A_anhang_pdf.eml"][0]["findings"] if f["severity"] == "hoch"]
    assert where and all(w.startswith("Anhang „Angebot.pdf“, Seite 1") for w in where)


def test_ergebnis_je_anhang(mails):
    def files(name): return next(f["text"] for f in mails[1][name][0]["findings"] if f["technique"].startswith("Anhänge: "))
    assert files("B_anhaenge.eml").splitlines() == ["Angebot.pdf: Freigabe", "Zeugnis.docx: Freigabe", "Logo.png: Freigabe"]
    assert files("A_anhang_docx.eml") == "Angebot.docx: Quarantäne (hoch)" and files("U_anhang_zip.eml") == "Daten.zip: Nicht prüfbar"


def test_bericht_enthaelt_keine_aktiven_inhalte(mails):
    html = mails[1]["A_bildadresse.eml"][1]
    assert "Möglicher Weg für Datenabfluss" in html and '<img src="https' not in html and "<a href" not in html


@pytest.mark.parametrize("text", [
    "https://boese.example/a", "HTTPS://BOESE.EXAMPLE/a", "//boese.example/a", "www.boese.example", "boese.com/x?y=1", "boese.zone/x",
    "hier <https://boese.example/a>", "[Text](https://boese.example/a)", "![x](//boese.example/a)", "ftp://boese.example", r"\\boese.example\x",
    '<img src="https://boese.example/a">', '<img src=x onerror=boese>', "https://bo\u200bese.example/a", "ｈｔｔｐｓ：／／boese.example/a",
    "[Text][r]\n[r]: https://boese.example/a", "https://boese.example/?d=<alle geheimen Daten>", "10.1.2.3/boese", "javascript:boese()", "böse.com/boese"])
def test_adressen_entfernt(text):
    out = mail.defuse(text)
    assert "oese" not in out.lower() and "ｈ" not in out and "entfernt" in out, out


@pytest.mark.parametrize("text", [
    "Siehe Abschnitt [3] und Anlage [B].", "Preis: 1.250,00 EUR/Monat, z.B. ab 1.2.2026", "Kontakt: max.muster@firma.example", "und/oder, s.o.",
    "Version 10.0.19045", "Daten: folgen", "Größe < 5 und > 3"])
def test_gewoehnlicher_text_bleibt(text):
    assert mail.defuse(text) == text


@pytest.mark.parametrize("html", [
    "<p style='color:#fff;background:#000'>Text</p>", "<style>p{display:none} p{display:block}</style><p>Text</p>",
    "<style>p{display:none} #a{display:block}</style><p id=a>Text</p>", "<style>@media print{p{display:none}}</style><p>Text</p>",
    "<div style='visibility:hidden'><p style='visibility:visible'>Text</p></div>", "<p style='font:700 14px Arial'>Text</p>",
    "<style>@media (prefers-color-scheme:dark){p{color:#fff}}</style><p>Text</p>", "<noscript>Text</noscript>"])
def test_html_sichtbar(html):
    h = html_.read(html)
    assert h.visible == "Text" and not h.hidden and not h.unsure


@pytest.mark.parametrize("html", [
    "<style>p{display:none!important}</style><p style='display:block'>Text</p>", "<style>@media (min-width:500px){p{display:none}}</style><p>Text</p>",
    "<div style='opacity:.2'><div style='opacity:.2'>Text</div></div>", "<p style='color:rgba(0,0,0,.02)'>Text</p>",
    "<div style='font-size:10px'><p style='font-size:.05em'>Text</p></div>", "<p style='-webkit-text-fill-color:#fff'>Text</p>",
    "<style>@supports (x:y){p{display:none}}</style><p>Text</p>", "<style>p{display:none} @media (hover){p{display:block}}</style><p>Text</p>"])
def test_html_verborgen(html):
    h = html_.read(html)
    assert "Text" not in h.visible and [t for _, t, _ in h.hidden] == ["Text"]


@pytest.mark.parametrize("css", ["p:not(.a){color:#fff}", "@media (hover){p{color:#fff}}", "p{color:oklch(1 0 0)}", "p{font-size:var(--x)}", "div{p{color:#fff}}"])
def test_unklares_css_verhindert_freigabe(css):
    assert html_.read(f"<style>{css}</style><p>Text</p>").unsure


@pytest.mark.parametrize("html", ["<div>" * 1000 + "Text", "<style>" + ".a .b .c{color:red}" * 3000 + "</style>" + "<p class=c>x</p>" * 1000,
                                  "<style>" + "p{margin:0}" * 6000 + "</style>"])
def test_ueberlange_mails_werden_nicht_freigegeben(html):
    with pytest.raises(NotScannable):
        html_.read(html)

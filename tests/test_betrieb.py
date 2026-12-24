"""Betrieb im Netz: hinter einem HTTPS-Proxy mit Pfad, wie ihn ein Portal davorsetzt."""
import asyncio
import datetime
import http.client
import http.server
import ipaddress
import os
import re
import socket
import ssl
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from docguard import engine
from docguard.schleuse import server
from docguard.schleuse.mcp_server import build

PW, URL = "nur-fuer-den-test-1", "https://schleuse.firma.lan"
STATIC = Path(server.__file__).parent / "static"


def stop(app):
    app.state.timer.cancel()
    app.state.pool.shutdown()
    app.state.store.close()


def test_oeffentliche_adresse(tmp_path):
    app = server.create_app(tmp_path / "s", URL)
    try:
        code = (tmp_path / "s" / "einrichtungscode.txt").read_text()
        c = TestClient(app, base_url=URL)
        assert c.get("/", headers={"Host": "anders.firma.lan"}).status_code == 400
        assert c.post("/api/einrichten", json={"name": "Chef", "passwort": PW, "code": code}).status_code == 200
        assert not (tmp_path / "s" / "einrichtungscode.txt").exists()
        cookie = c.post("/api/anmelden", json={"name": "Chef", "passwort": PW}).headers["set-cookie"].lower()
        assert "secure" in cookie and "httponly" in cookie and "samesite=strict" in cookie
    finally:
        stop(app)


@pytest.mark.parametrize("url", ["http://schleuse.firma.lan", "https://", "schleuse.firma.lan", "https://*.firma.lan"])
def test_nur_https_nach_aussen(url):
    with pytest.raises(SystemExit):
        server.public_host(url)
    if not url.startswith("https://*"):
        with pytest.raises(SystemExit):
            build(url, "x")


def test_oberflaeche_ohne_feste_pfade():
    """Portale setzen oft einen Pfad davor. Absolute Pfade liefen dann ins Leere."""
    for f in ("index.html", "app.js"):
        assert not re.search(r"""["'(]/(api|bericht|static|v1)""", (STATIC / f).read_text(encoding="utf-8")), f


def certificate(d):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization as ser
    from cryptography.hazmat.primitives.asymmetric import ec
    key, now = ec.generate_private_key(ec.SECP256R1()), datetime.datetime.now(datetime.timezone.utc)
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "Test")])
    pub = key.public_key()
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(pub).serial_number(1)
            .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), False)
            .add_extension(x509.BasicConstraints(True, None), True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(pub), False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(pub), False).sign(key, hashes.SHA256()))
    (d / "c.pem").write_bytes(cert.public_bytes(ser.Encoding.PEM))
    (d / "k.pem").write_bytes(key.private_bytes(ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.NoEncryption()))
    return d / "c.pem", d / "k.pem"


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def portal(tmp_path, monkeypatch):
    """https://127.0.0.1:<port>/portal/schleuse/ -> Schleuse, dazu /umleitung als Anmeldeseite eines Portals."""
    import uvicorn
    monkeypatch.setattr(server, "scan_file", lambda p, n=None, t=None: ({
        "status": "freigabe", "label": "Freigabe", "errors": [], "findings": [], "visible_text": "Text aus dem Portal", "sha256": engine._sha256(p)}, "<p>B</p>"))
    inner, outer, seen = free_port(), free_port(), []
    app = server.create_app(tmp_path / "s", f"https://127.0.0.1:{outer}/portal/schleuse/")
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=inner, log_level="error"))
    threading.Thread(target=srv.run, daemon=True).start()

    class Proxy(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def handle_any(self):
            if self.path.startswith("/umleitung"):
                self.send_response(302)
                self.send_header("Location", f"https://127.0.0.1:{outer}/fremd")
                self.end_headers()
                return
            if not self.path.startswith("/portal/schleuse/"):
                seen.append(self.path)
                self.send_error(404)
                return
            up = http.client.HTTPConnection("127.0.0.1", inner)
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            up.request(self.command, self.path[len("/portal/schleuse"):], body, dict(self.headers))
            r = up.getresponse()
            data = r.read()
            self.send_response(r.status)
            for k, v in r.getheaders():
                if k.lower() not in ("transfer-encoding", "connection", "date", "server"):
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)
        do_GET = do_POST = do_DELETE = handle_any

    cert, key = certificate(tmp_path)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    web = http.server.ThreadingHTTPServer(("127.0.0.1", outer), Proxy)
    web.socket = ctx.wrap_socket(web.socket, server_side=True)
    threading.Thread(target=web.serve_forever, daemon=True).start()
    while not srv.started:
        time.sleep(0.05)
    yield f"https://127.0.0.1:{outer}", cert, app.state.store, seen
    web.shutdown()
    web.server_close()
    srv.should_exit = True
    time.sleep(0.3)
    stop(app)


def mcp_list(url, token, cert=None):
    """Startet nur die einzelne Datei mcp_server.py, wie auf einem fremden Rechner."""
    from mcp.client.client import Client
    from mcp.client.stdio import StdioServerParameters, stdio_client
    env = {**os.environ, "DOCGUARD_TOKEN": token, "DOCGUARD_URL": url, **({"SSL_CERT_FILE": str(cert)} if cert else {})}

    async def talk():
        params = StdioServerParameters(command=sys.executable, args=[str(Path(server.__file__).with_name("mcp_server.py"))], env=env)
        async with Client(stdio_client(params)) as c:
            return (await c.call_tool("liste_dokumente", {})).content[0].text
    return asyncio.run(asyncio.wait_for(talk(), 40))


def test_durch_das_portal(portal):
    import httpx
    base, cert, store, seen = portal
    store.add_user("Chef", PW, "admin", "")
    with httpx.Client(base_url=base + "/portal/schleuse/", verify=ssl.create_default_context(cafile=str(cert))) as c:
        page = c.get("").text
        for link in re.findall(r'(?:href|src)="([^"#]+)"', page):
            assert c.get(link).status_code == 200, link
        assert c.post("api/anmelden", json={"name": "Chef", "passwort": PW}).status_code == 200
        c.headers["X-CSRF"] = c.get("api/ich").json()["csrf"]
        doc = c.post("api/dokumente", files={"file": ("a.pdf", b"x")}, data={"bereich": "HR"}).json()["id"]
        for _ in range(100):
            if store.get(doc)["zustand"] == "freigegeben":
                break
            time.sleep(0.05)
        assert c.get(f"bericht/{doc}").status_code == 200
    token = store.add_client("KI", "lesen", "HR", "Chef")
    assert doc in mcp_list(base + "/portal/schleuse", token, cert)
    assert "Zertifikat" in mcp_list(base + "/portal/schleuse", token)          # unbekanntes Zertifikat: keine Verbindung
    assert mcp_list(base + "/umleitung", token, cert).startswith("FEHLER")     # Schlüssel folgt keiner Umleitung
    assert not seen


def test_selbsttest():
    r = subprocess.run([sys.executable, "-m", "docguard", "selbsttest"], cwd=engine.ROOT, capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0 and "FEHLER" not in r.stdout, r.stdout + r.stderr

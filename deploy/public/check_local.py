"""Exercise the gateway with loopback listeners only. Requires Linux, nginx and openssl."""

import http.client
import os
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from render import render

HERE = Path(__file__).resolve().parent
HOST = "127.0.0.1"


class Upstream(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.headers.get("X-Forwarded-Proto") != "https":
            self.send_error(400)
        elif self.headers.get("Upgrade") == "websocket":
            self.send_response(101)
            self.send_header("Upgrade", "websocket")
            self.send_header("Connection", "Upgrade")
            self.end_headers()
        else:
            self.send_response(200)
            self.send_header("Set-Cookie", "test=fixture")
            self.end_headers()
            self.wfile.write(self.path.encode())


def free_port():
    with socket.socket() as sock:
        sock.bind((HOST, 0))
        return sock.getsockname()[1]


def verify(root, upstream):
    http_port, tls_port = free_port(), free_port()
    assert http_port != tls_port
    challenge = root / ".well-known/acme-challenge"
    challenge.mkdir(parents=True)
    (challenge / "probe").write_text("ok")
    crt = root / "fullchain.pem"
    subprocess.run([
        "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
        "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1",
        "-keyout", root / "privkey.pem", "-out", crt,
    ], check=True, stderr=subprocess.PIPE)
    assert render(HOST, 8043, "origin") == "VE_PUBLIC_ORIGIN=https://127.0.0.1:8043"
    assert "listen 443 ssl;" in render(HOST, 443, "https")
    assert "listen 8043 ssl;" in render("exam.example.edu", 8043, "https")
    sites = render(HOST, 8043, "http") + "\n" + render(HOST, 8043, "https")
    sites = (sites
             .replace("listen 80;", f"listen {HOST}:{http_port};")
             .replace("listen 8043 ssl;", f"listen {HOST}:{tls_port} ssl;")
             .replace("/var/lib/vibeeval-acme", str(root))
             .replace("/etc/letsencrypt/live/vibeeval-ip", str(root))
             .replace(":18120", f":{upstream.server_port}"))
    assert sites.count("listen ") == sites.count("listen 127.0.0.1:") == 2
    tmp = "".join(f"{name}_temp_path {root}/{name};\n" for name in
                  ("client_body", "proxy", "fastcgi", "uwsgi", "scgi"))
    conf = root / "nginx.conf"
    conf.write_text("daemon off; master_process off; pid nginx.pid; error_log stderr; "
                    "events {} http {\n" + tmp + sites + "\n}")
    nginx = os.getenv("NGINX_BIN") or shutil.which("nginx") or "/usr/sbin/nginx"
    args = [nginx, "-p", str(root), "-c", str(conf), "-e", "stderr"]
    subprocess.run([*args, "-t"], check=True)
    server = subprocess.Popen(args)
    context = ssl.create_default_context(cafile=str(crt))

    def get(path, expected, tls=True, **headers):
        client = (http.client.HTTPSConnection(HOST, tls_port, context=context, timeout=3)
                  if tls else http.client.HTTPConnection(HOST, http_port, timeout=3))
        try:
            client.request("GET", path, headers=headers)
            response = client.getresponse()
            assert response.status == expected, (path, response.status)
            return response.headers, response.read().decode()
        finally:
            client.close()

    try:
        for _ in range(60):
            if server.poll() is not None:
                raise RuntimeError("nginx stopped")
            try:
                with socket.create_connection((HOST, tls_port), timeout=1):
                    break
            except ConnectionRefusedError:
                time.sleep(.05)
        assert get("/.well-known/acme-challenge/probe", 200, False)[1] == "ok"
        assert get("/entry?mode=r2", 308, False)[0]["Location"] == "https://127.0.0.1:8043/entry?mode=r2"
        for path in ["/", "/entry?mode=r2", "/favicon.svg", "/assets/app.js", "/r2-workspace",
                     "/admin/r2", "/admin/r2/rooms", "/api/v1/admin/me", "/api/v1/admin/r2/rooms",
                     "/api/v1/sessions/current", "/api/v1/sessions/fixture/exam-access",
                     "/api/v2/attempts/current", "/r2-preview/model"]:
            headers, data = get(path, 200)
            assert data == path
            assert "secure" in headers["Set-Cookie"].lower()
        get("/api/v2/phases/test/terminal", 101, Upgrade="websocket", Connection="Upgrade")
        for path in ["/docs", "/openapi.json", "/api/v1/admin/llm", "/.env"]:
            get(path, 404)
        get("/", 404, Host="unrecognized.invalid")
        print("Gateway checks passed on loopback")
    finally:
        server.terminate()
        server.wait(timeout=5)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder, ThreadingHTTPServer((HOST, 0), Upstream) as app:
        threading.Thread(target=app.serve_forever, daemon=True).start()
        try:
            verify(Path(folder), app)
        finally:
            app.shutdown()

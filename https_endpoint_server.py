"""Serve the local HTTPS endpoint configuration expected by the game."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import json
import os
import ssl
import threading
from pathlib import Path


# ----------------------------------------------------------------------
# Endpoint configuration
# ----------------------------------------------------------------------
HOST = "127.0.0.1"
PORT = 443

BASE_DIR = Path(__file__).resolve().parent
CERT_FILE = os.environ.get("LEGENDS_HTTPS_CERT_FILE", str(BASE_DIR / "cert" / "cdn0.crt"))
KEY_FILE = os.environ.get("LEGENDS_HTTPS_KEY_FILE", str(BASE_DIR / "cert" / "cdn0.key"))


ENDPOINT_JSON = {
    "enviroment": "steam-stable1",
    "assetBundleLocation": (
        "http://127.0.0.1:80/bundles/steam-stable1/v64"
    ),
    "gameServer": (
        "http://127.0.0.1:80"
    ),
    "faqUrl": (
        "https://support.tiltingpoint.com/hc/en-us/categories/"
        "360003099559-Star-Trek-Legends-FAQ"
    ),
    "jsonLocation": "",
    "analyticsServer": "",
    "downloadUrl": "",
    "updateRequired": False,
}



# ----------------------------------------------------------------------
# HTTP request handling
# ----------------------------------------------------------------------
class EndpointHandler(BaseHTTPRequestHandler):

    def do_GET(self):
        """Return the local endpoint manifest or a not-found response."""
        if self.path.split("?", 1)[0] == (
            "/endpoints/steam-stable1/v64/"
            "steam-stable1-release-endpoint.json"
        ):
            body = json.dumps(ENDPOINT_JSON).encode("utf-8")

            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

            print(
                "[HTTPS] {} {} from {} -> 200 ({} bytes); "
                "assetBundleLocation={!r}".format(
                    self.command,
                    self.path,
                    self.client_address[0],
                    len(body),
                    ENDPOINT_JSON.get("assetBundleLocation"),
                )
            )
            return

        self.send_response(404)
        self.send_header("Content-Length", "0")
        self.end_headers()

        print(
            "[HTTPS] {} {} from {} -> 404".format(
                self.command, self.path, self.client_address[0]
            )
        )

    def do_POST(self):
        """Handle the authenticated supervisor shutdown request."""
        if self.path.split("?", 1)[0] != "/__preservation_shutdown":
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        expected = os.environ.get("LEGENDS_SUPERVISOR_TOKEN", "")
        supplied = self.headers.get("X-Preservation-Token", "")
        if not expected or not hmac.compare_digest(supplied, expected):
            self.send_response(403)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        self.send_response(202)
        self.send_header("Content-Length", "0")
        self.end_headers()
        threading.Thread(target=self.server.shutdown, daemon=True).start()

    def log_message(self, format, *args):
        """Suppress BaseHTTPRequestHandler console output; requests are logged above."""
        pass



# ----------------------------------------------------------------------
# HTTPS server startup
# ----------------------------------------------------------------------
httpd = ThreadingHTTPServer((HOST, PORT), EndpointHandler)
httpd.daemon_threads = True

context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
context.load_cert_chain(
    certfile=CERT_FILE,
    keyfile=KEY_FILE,
)

httpd.socket = context.wrap_socket(
    httpd.socket,
    server_side=True,
)

print("Local HTTPS endpoint server")
print(f"Listening on https://{HOST}:{PORT}")
print()

try:
    httpd.serve_forever()
finally:
    httpd.server_close()
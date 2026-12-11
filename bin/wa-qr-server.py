"""Tiny local page that shows the live WhatsApp bridge QR (auto-refreshing).

Usage:  python bin/wa-qr-server.py [--port 8899]

Serves http://127.0.0.1:<port>/ which re-renders the QR from
%LOCALAPPDATA%\\whatsapp-voice-transcriber\\bridge\\qr.txt every two seconds, so
the code on screen always matches the code the bridge is currently offering.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

try:
    import qrcode
except ImportError:  # pragma: no cover
    qrcode = None


def default_bridge_dir() -> Path:
    env_dir = os.environ.get("WHATSAPP_BRIDGE_DIR")
    if env_dir:
        return Path(env_dir)
    local = os.environ.get("LOCALAPPDATA")
    base = Path(local) if local else Path.home() / "AppData" / "Local"
    return base / "whatsapp-voice-transcriber" / "bridge"


PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><title>WhatsApp link</title>
{refresh}
<style>
 body{{background:#0b141a;color:#e9edef;font-family:Segoe UI,Arial,sans-serif;
      display:flex;flex-direction:column;align-items:center;justify-content:center;
      height:100vh;margin:0}}
 img{{width:min(70vh,70vw);background:#fff;padding:16px;border-radius:12px}}
 p{{opacity:.8;max-width:640px;text-align:center;line-height:1.5}}
 code{{background:#1f2c33;padding:2px 6px;border-radius:4px}}
</style></head>
<body>
{body}
</body></html>
"""


class Handler(BaseHTTPRequestHandler):
    bridge_dir: Path

    def log_message(self, *args):  # silence request spam
        pass

    def do_GET(self):  # noqa: N802
        if self.path.startswith("/qr.png"):
            qr_file = self.bridge_dir / "qr.txt"
            if qrcode is None or not qr_file.is_file():
                self.send_error(503, "QR not ready yet")
                return
            payload = qr_file.read_text(encoding="utf-8").strip()
            if not payload:
                self.send_error(503, "QR is empty")
                return
            img = qrcode.make(payload)
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            data = buf.getvalue()
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        qr_file = self.bridge_dir / "qr.txt"
        connected = False
        stats = ""
        try:
            with urllib.request.urlopen("http://127.0.0.1:8765/health", timeout=1.5) as resp:
                health = json.loads(resp.read().decode("utf-8"))
            connected = bool(health.get("connected"))
            stats = (
                f"{health.get('chats_count', 0)} chats · "
                f"{health.get('messages_count', 0)} messages indexed"
            )
        except Exception:
            pass

        if connected:
            refresh = '<meta http-equiv="refresh" content="10">'
            body = (
                f"<p style='font-size:22px'><b>&#10003; WhatsApp linked.</b></p>"
                f"<p>{stats or 'History is downloading.'}<br>"
                "You can close this tab. The bridge keeps running in the background.</p>"
            )
        elif qr_file.is_file():
            refresh = '<meta http-equiv="refresh" content="8">'
            body = (
                f'<img src="/qr.png?t={int(qr_file.stat().st_mtime)}" alt="WhatsApp QR">'
                "<p>Scan with WhatsApp on your phone &rarr; <code>Linked Devices</code> &rarr; "
                "<code>Link a Device</code><br>(code refreshes about every 20 seconds)</p>"
            )
        else:
            refresh = '<meta http-equiv="refresh" content="5">'
            body = "<p>Waiting for the bridge to emit a QR code...</p>"

        html = PAGE.format(refresh=refresh, body=body)
        payload = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8899)
    parser.add_argument("--bridge-dir", default=None)
    args = parser.parse_args()

    Handler.bridge_dir = Path(args.bridge_dir) if args.bridge_dir else default_bridge_dir()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"QR page: http://127.0.0.1:{args.port}/  (bridge dir: {Handler.bridge_dir})")
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

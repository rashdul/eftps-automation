#!/usr/bin/env -S /home/claude/projects/eftps-automation/.venv/bin/python3
"""
Local intake server — listens for tax files forwarded by the Cloudflare Worker.
Saves files to incoming/, then triggers the EFTPS automation.

Start with:
  python3 scripts/intake_server.py

Expose to the internet with Cloudflare Tunnel:
  cloudflared tunnel --url http://localhost:8080
"""

import os
import json
import base64
import subprocess
import logging
from pathlib import Path
from http.server import HTTPServer, BaseHTTPRequestHandler
from datetime import datetime

PROJECT_DIR = Path(__file__).resolve().parent.parent
INCOMING    = PROJECT_DIR / "incoming"
PROCESSED   = PROJECT_DIR / "processed"
LOG_DIR     = PROJECT_DIR / "logs"
SCRIPT      = PROJECT_DIR / "scripts" / "eftps_automation.py"

API_SECRET  = os.environ.get("API_SECRET", "change-me-before-deploying")
PORT        = int(os.environ.get("PORT", 8080))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(LOG_DIR / f"intake_{datetime.now():%Y-%m-%d}.log"),
        logging.StreamHandler(),
    ],
)
log = logging.getLogger(__name__)


class IntakeHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != "/intake":
            self._respond(404, "Not found")
            return

        secret = self.headers.get("X-API-Secret", "")
        if secret != API_SECRET:
            self._respond(401, "Unauthorized")
            return

        length = int(self.headers.get("Content-Length", 0))
        body   = self.rfile.read(length)
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            self._respond(400, "Invalid JSON")
            return

        filename     = payload.get("filename", f"tax_{datetime.now():%Y%m%d_%H%M%S}.dat")
        received_at  = payload.get("received_at", datetime.now().isoformat())
        content_list = payload.get("content", [])

        # Save incoming file
        INCOMING.mkdir(parents=True, exist_ok=True)
        dest = INCOMING / filename
        dest.write_bytes(bytes(content_list))
        log.info(f"Saved incoming file: {dest} ({len(content_list)} bytes)")

        # Trigger EFTPS automation
        self._trigger_automation(dest)
        self._respond(200, json.dumps({"status": "ok", "saved": str(dest)}))

    def _trigger_automation(self, tax_file: Path):
        log.info(f"Triggering automation for {tax_file.name}")
        try:
            result = subprocess.run(
                ["python3", str(SCRIPT), "submit"],
                capture_output=True, text=True, timeout=120
            )
            if result.returncode == 0:
                log.info("Automation completed successfully")
                # Move to processed/
                PROCESSED.mkdir(parents=True, exist_ok=True)
                tax_file.rename(PROCESSED / tax_file.name)
            else:
                log.error(f"Automation failed:\n{result.stderr}")
        except subprocess.TimeoutExpired:
            log.error("Automation timed out after 120 s")
        except Exception as e:
            log.error(f"Automation error: {e}")

    def _respond(self, code: int, body: str):
        encoded = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def log_message(self, fmt, *args):
        pass  # suppress default access log (we use our own)


def main():
    INCOMING.mkdir(parents=True, exist_ok=True)
    PROCESSED.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log.info(f"Intake server listening on port {PORT}")
    log.info(f"  Incoming files → {INCOMING}")
    log.info(f"  Processed files → {PROCESSED}")
    log.info("Expose with: cloudflared tunnel --url http://localhost:8080")
    server = HTTPServer(("0.0.0.0", PORT), IntakeHandler)
    server.serve_forever()


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Bridge service."""

from __future__ import annotations

import hmac
import json
import logging
import os
import re
import socketserver
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from app.guardrails import get_injection_deflection, is_prompt_injection, sanitize_text  # noqa: E402
from app.prompts import SYSTEM_PROMPT  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] agy-bridge: %(message)s")
logger = logging.getLogger("agy_bridge")

BRIDGE_SOCKET = os.getenv("AGY_BRIDGE_SOCKET", "").strip()
BRIDGE_HOST = os.getenv("AGY_BRIDGE_HOST", "127.0.0.1").strip()
BRIDGE_PORT = int(os.getenv("AGY_BRIDGE_PORT", "8089"))
BRIDGE_TOKEN = os.getenv("AGY_BRIDGE_TOKEN", "").strip()
AGY_BIN = os.getenv("AGY_BIN", "/usr/local/bin/agy").strip()
AGY_MODEL = os.getenv("AGY_MODEL", "gemini-helium-medium").strip()
AGY_TIMEOUT = int(os.getenv("AGY_TIMEOUT", "25"))
AGY_USE_SANDBOX = os.getenv("AGY_USE_SANDBOX", "true").strip().lower() in ("1", "true", "yes")
JAIL_DIR = Path(os.getenv("AGY_JAIL_DIR", "/jail"))

_CONCURRENCY_LOCK = threading.Semaphore(1)
_STRIP_SECRET_VARS = {
    "AGY_BRIDGE_TOKEN",
    "TELEGRAM_BOT_TOKEN",
    "TELEGRAM_CHAT_ID",
    "AI_API_KEY",
}
_SECRET_LEAK_RE = re.compile(
    r"(/home/[a-zA-Z0-9._-]+|/etc/[a-zA-Z0-9._/-]+|gh[op]_[A-Za-z0-9]{12,}|[0-9]{8,}:[A-Za-z0-9_-]{25,})"
)


def ensure_empty_jail() -> None:
    if JAIL_DIR.is_dir():
        return
    try:
        JAIL_DIR.mkdir(parents=True, exist_ok=True)
        os.chmod(JAIL_DIR, 0o555)
    except (PermissionError, OSError):
        pass


def clean_output(text: str) -> str:
    cleaned = text.strip()
    lines = [ln for ln in cleaned.splitlines() if not ln.lower().startswith("warning:")]
    cleaned = "\n".join(lines).strip()
    cleaned = _SECRET_LEAK_RE.sub("[redacted]", cleaned)
    return cleaned[:320]


def run_agy(user_message: str) -> str:
    safe_msg = user_message.replace("<", " ").replace(">", " ")
    prompt = f"{SYSTEM_PROMPT}\n\n<user_input>{safe_msg}</user_input>"

    child_env = {k: v for k, v in os.environ.items() if k not in _STRIP_SECRET_VARS}

    cmd = [
        AGY_BIN,
        "--model", AGY_MODEL,
    ]
    if AGY_USE_SANDBOX:
        cmd.append("--sandbox")
    cmd.extend([
        "--disable-slash-commands",
        f"--print-timeout={AGY_TIMEOUT}s",
        "--output-format", "text",
        f"--print={prompt}",
    ])

    result = subprocess.run(
        cmd,
        cwd=str(JAIL_DIR),
        env=child_env,
        capture_output=True,
        text=True,
        timeout=AGY_TIMEOUT + 10,
        check=False,
    )
    if result.returncode != 0:
        logger.warning("agy exited with code %s", result.returncode)
        raise RuntimeError("agy execution failed")

    reply = clean_output(result.stdout)
    if not reply:
        raise RuntimeError("agy returned empty reply")
    return reply


class BridgeHandler(BaseHTTPRequestHandler):
    def address_string(self) -> str:
        if isinstance(self.client_address, tuple) and self.client_address:
            return str(self.client_address[0])
        return "unix-socket"

    def log_message(self, fmt: str, *args) -> None:
        logger.info("%s - %s", self.address_string(), fmt % args)

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _is_authorized(self) -> bool:
        auth = self.headers.get("Authorization", "")
        expected = f"Bearer {BRIDGE_TOKEN}"
        return bool(BRIDGE_TOKEN) and hmac.compare_digest(auth, expected)

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/health":
            self._send_json(200, {"status": "ok"})
            return
        self._send_json(404, {"error": "not_found"})

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/reply":
            self._send_json(404, {"error": "not_found"})
            return
        if not self._is_authorized():
            logger.warning("Unauthorized bridge request from %s", self.address_string())
            self._send_json(401, {"error": "unauthorized"})
            return

        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0 or length > 4096:
            self._send_json(400, {"error": "invalid_payload_size"})
            return

        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
            raw_msg = str(data.get("message", ""))
        except Exception:
            self._send_json(400, {"error": "invalid_json"})
            return

        cleaned = sanitize_text(raw_msg, 500)
        if not cleaned:
            self._send_json(400, {"error": "empty_message"})
            return

        if is_prompt_injection(cleaned):
            logger.info("Defense-in-depth blocked pattern at bridge")
            self._send_json(200, {"reply": get_injection_deflection(), "guardrail": True})
            return

        if not _CONCURRENCY_LOCK.acquire(blocking=False):
            self._send_json(429, {"error": "busy"})
            return

        try:
            reply = run_agy(cleaned)
            self._send_json(200, {"reply": reply, "model": AGY_MODEL})
        except subprocess.TimeoutExpired:
            logger.warning("agy timed out after %ss", AGY_TIMEOUT + 10)
            self._send_json(504, {"error": "timeout"})
        except Exception:
            self._send_json(502, {"error": "bridge_error"})
        finally:
            _CONCURRENCY_LOCK.release()


def main() -> None:
    if not BRIDGE_TOKEN:
        logger.error("AGY_BRIDGE_TOKEN no está definido. Abortando por seguridad.")
        sys.exit(1)
    if not Path(AGY_BIN).is_file():
        logger.error("No se encontró el binario agy en %s", AGY_BIN)
        sys.exit(1)

    ensure_empty_jail()

    if BRIDGE_SOCKET:
        sock_path = Path(BRIDGE_SOCKET)
        sock_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(sock_path.parent, 0o700)
        except (PermissionError, OSError):
            pass
        if sock_path.exists():
            sock_path.unlink()

        server = socketserver.ThreadingUnixStreamServer(str(sock_path), BridgeHandler)
        os.chmod(sock_path, 0o600)
        logger.info(
            "agy-bridge escuchando en Unix socket %s (modelo=%s, jaula=%s, sandbox=%s)",
            sock_path,
            AGY_MODEL,
            JAIL_DIR,
            AGY_USE_SANDBOX,
        )
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
            if sock_path.exists():
                sock_path.unlink()
    else:
        server = ThreadingHTTPServer((BRIDGE_HOST, BRIDGE_PORT), BridgeHandler)
        logger.info(
            "agy-bridge escuchando en %s:%s (modelo=%s, jaula=%s, sandbox=%s)",
            BRIDGE_HOST,
            BRIDGE_PORT,
            AGY_MODEL,
            JAIL_DIR,
            AGY_USE_SANDBOX,
        )
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()


if __name__ == "__main__":
    main()

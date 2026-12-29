"""API FastAPI endurecida para cyber-terminal-assistant."""

from __future__ import annotations

import logging
import os
import time
from collections import defaultdict, deque

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.guardrails import (
    FREE_LIMIT_REPLY,
    MAX_FREE_MESSAGES,
    MAX_MESSAGE_CHARS,
    TOO_LONG_REPLY,
    get_injection_deflection,
    is_prompt_injection,
    sanitize_text,
)
from app.responder import STATIC_COMMANDS, _EASTER_EGGS, generate_reply, send_telegram_alert

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("cyber_terminal")

RATE_LIMIT_MAX = int(os.getenv("RATE_LIMIT_MAX_REQUESTS", "15"))
RATE_LIMIT_WINDOW_S = int(os.getenv("RATE_LIMIT_WINDOW_SECONDS", "60"))

# Rate limiter en memoria por IP (ventana deslizante) y cupo gratuito de chat libre
_rate_buckets: dict[str, deque[float]] = defaultdict(deque)
_free_msg_counts: dict[str, int] = defaultdict(int)

app = FastAPI(
    title="cyber-terminal-assistant",
    description="Terminal interactiva endurecida y asistente sarcástico de Christian Pizarro",
    version="1.0.0",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)


def _get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("X-Real-IP") or request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
    if forwarded:
        return sanitize_text(forwarded, 64)
    return request.client.host if request.client else "unknown"


def _check_rate_limit(ip: str) -> None:
    now = time.monotonic()
    bucket = _rate_buckets[ip]
    while bucket and (now - bucket[0]) > RATE_LIMIT_WINDOW_S:
        bucket.popleft()
    if len(bucket) >= RATE_LIMIT_MAX:
        raise HTTPException(
            status_code=429,
            detail="Tranquilo, vaquero. Has superado el límite de peticiones por minuto. Respira 60 segundos y vuelve.",
        )
    bucket.append(now)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "style-src 'self' 'unsafe-inline'; "
        "script-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; "
        "connect-src 'self'; "
        "frame-ancestors 'none'; "
        "base-uri 'self';"
    )
    return response


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)


class ContactRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    contact: str = Field(..., min_length=3, max_length=120)
    message: str = Field(..., min_length=3, max_length=4000)


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "cyber-terminal-assistant"}


@app.post("/api/chat")
async def chat(payload: ChatRequest, request: Request) -> dict[str, str]:
    ip = _get_client_ip(request)
    _check_rate_limit(ip)

    raw_stripped = payload.message.strip()
    if not raw_stripped:
        raise HTTPException(status_code=400, detail="Mensaje vacío.")

    # 1. Límite estricto de 500 caracteres -> respuesta sarcástica determinista (no se procesa)
    if len(raw_stripped) > MAX_MESSAGE_CHARS:
        return {"reply": TOO_LONG_REPLY, "mode": "limit"}

    cleaned = sanitize_text(raw_stripped, MAX_MESSAGE_CHARS)
    if not cleaned:
        raise HTTPException(status_code=400, detail="Mensaje vacío.")

    # Comando especial inline: contact Nombre | correo | mensaje
    if cleaned.lower().startswith("contact "):
        raw_args = cleaned[8:].strip()
        parts = [p.strip() for p in raw_args.split("|")]
        if len(parts) != 3 or not all(parts):
            return {
                "reply": (
                    "Formato de 'contact':\n"
                    "  contact Tu Nombre | user@example.com | Tu mensaje\n"
                    "(Sí, con barras verticales |. Es una terminal, hay que mantener el glamour.)"
                ),
                "mode": "command",
            }
        sent, reply = await send_telegram_alert(
            sanitize_text(parts[0], 80),
            sanitize_text(parts[1], 120),
            sanitize_text(parts[2], MAX_MESSAGE_CHARS),
            ip,
        )
        return {"reply": reply, "mode": "telegram_sent" if sent else "telegram_unconfigured"}

    # Comandos deterministas y easter eggs no consumen el cupo de 5 mensajes
    lower_cmd = cleaned.lower()
    first_word = lower_cmd.split()[0] if lower_cmd else ""
    if lower_cmd in STATIC_COMMANDS or first_word in _EASTER_EGGS:
        reply, mode = await generate_reply(cleaned)
        return {"reply": reply, "mode": mode}

    # 2. Límite de 5 mensajes libres por visitante (plan Free agotado)
    if _free_msg_counts[ip] >= MAX_FREE_MESSAGES:
        return {"reply": FREE_LIMIT_REPLY, "mode": "limit"}

    _free_msg_counts[ip] += 1

    if is_prompt_injection(cleaned):
        logger.info("Blocked prompt-injection pattern from %s", ip)
        return {"reply": get_injection_deflection(), "mode": "guardrail"}

    reply, mode = await generate_reply(cleaned)
    return {"reply": reply, "mode": mode}


@app.post("/api/contact")
async def contact(payload: ContactRequest, request: Request) -> dict[str, object]:
    ip = _get_client_ip(request)
    _check_rate_limit(ip)

    if len(payload.message.strip()) > MAX_MESSAGE_CHARS:
        return {"sent": False, "reply": TOO_LONG_REPLY}

    sent, reply = await send_telegram_alert(
        sanitize_text(payload.name, 80),
        sanitize_text(payload.contact, 120),
        sanitize_text(payload.message, MAX_MESSAGE_CHARS),
        ip,
    )
    return {"sent": sent, "reply": reply}


app.mount("/static", StaticFiles(directory="app/static"), name="static")


@app.get("/")
def index() -> FileResponse:
    return FileResponse("app/static/index.html")

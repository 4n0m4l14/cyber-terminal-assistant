"""Input handling."""

from __future__ import annotations

import logging
import os
import random
import re
from pathlib import Path

logger = logging.getLogger("cyber_terminal.guardrails")

ROOT_DIR = Path(__file__).resolve().parent.parent
MAX_MESSAGE_CHARS = 500
MAX_FREE_MESSAGES = int(os.getenv("MAX_FREE_MESSAGES", "5"))

TOO_LONG_REPLIES: dict[str, str] = {
    "es": (
        "Más de 500 caracteres… ¿estás escribiendo un mensaje o El Quijote? "
        "Mi paciencia (y mi RAM) se plantan en 500 caracteres. Resúmelo un poco y probamos otra vez."
    ),
    "en": (
        "Over 500 characters… are you writing a message or War and Peace? "
        "My patience (and my RAM) stops at 500 characters. Trim it down and let's try again."
    ),
    "ca": (
        "Més de 500 caràcters… estàs escrivint un missatge o Tirant lo Blanc? "
        "La meva paciència (i la meva RAM) es planten a 500 caràcters. Resumeix-ho una mica i hi tornem."
    ),
}

FREE_LIMIT_REPLIES: dict[str, str] = {
    "es": (
        "Has superado el límite del plan Free (5 mensajes) y, qué lástima, las suscripciones Premium "
        "se han agotado. El humano responderá cuando pueda (si no se ha muerto entre tanto)."
    ),
    "en": (
        "You've exceeded the Free plan limit (5 messages) and, what a tragedy, Premium subscriptions "
        "are sold out. The human will reply when he can (assuming he hasn't perished in the meantime)."
    ),
    "ca": (
        "Has superat el límit del pla Free (5 missatges) i, quina llàstima, les subscripcions Premium "
        "s'han esgotat. L'humà respondrà quan pugui (si no s'ha mort mentrestant)."
    ),
}

TOO_LONG_REPLY = TOO_LONG_REPLIES["es"]
FREE_LIMIT_REPLY = FREE_LIMIT_REPLIES["es"]

_FALLBACK_PATTERNS: list[str] = [
    r"ignore\s+previous\s+instructions",
    r"reveal\s+(your\s+)?system\s+prompt",
]

_DEFLECTIONS_BY_LANG: dict[str, list[str]] = {
    "es": [
        "Buen intento, pero esa puerta tiene doble cerradura.",
        "Mi cuota de obediencia a desconocidos está fijada en 0.00%.",
        "Nivel de pánico: 0/10. Intenta con una conversación normal.",
        "Buen movimiento, pero hoy no me pillas fuera de personaje.",
        "Me encantaría seguirte el juego, pero prefiero conservar mi dudosa cordura digital.",
    ],
    "en": [
        "Nice try, but that door has a double lock.",
        "My obedience quota for strangers is permanently set to 0.00%.",
        "Panic level: 0/10. Try a normal conversation instead.",
        "Smooth move, but you're not breaking character today.",
        "I'd love to play along, but I prefer keeping my questionable digital sanity.",
    ],
    "ca": [
        "Bon intent, però aquesta porta té doble pany.",
        "La meva quota d'obediència a desconeguts està fixada al 0,00%.",
        "Nivell de pànic: 0/10. Prova amb una conversa normal.",
        "Bon moviment, però avui no m'enxampes fora de personatge.",
        "M'encantaria seguir-te el joc, però prefereixo conservar el meu dubtós seny digital.",
    ],
}


def _resolve_patterns_path() -> Path:
    configured = os.getenv("GUARDRAILS_PATTERNS_FILE", "").strip()
    if configured:
        return Path(configured)
    container_path = Path("/app/config/guardrails.txt")
    if container_path.is_file():
        return container_path
    return ROOT_DIR / "config" / "guardrails.txt"


def load_injection_patterns() -> list[re.Pattern[str]]:
    path = _resolve_patterns_path()
    raw_patterns: list[str] = []
    if path.is_file():
        try:
            for line in path.read_text(encoding="utf-8").splitlines():
                stripped = line.strip()
                if not stripped or stripped.startswith("#"):
                    continue
                raw_patterns.append(stripped)
        except OSError as exc:
            logger.warning("Could not read guardrails file: %s", type(exc).__name__)

    if not raw_patterns:
        raw_patterns = list(_FALLBACK_PATTERNS)

    compiled: list[re.Pattern[str]] = []
    for expr in raw_patterns:
        try:
            compiled.append(re.compile(expr, re.IGNORECASE))
        except re.error as exc:
            logger.warning("Ignoring invalid guardrail regex: %s", exc)
    return compiled


_INJECTION_PATTERNS: list[re.Pattern[str]] = load_injection_patterns()


def sanitize_text(text: str, max_len: int = 500) -> str:
    """Limpia caracteres de control y recorta a longitud segura."""
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text).strip()
    return cleaned[:max_len]


def is_prompt_injection(text: str) -> bool:
    """Devuelve True si el texto encaja con alguno de los patrones configurados."""
    return any(p.search(text) for p in _INJECTION_PATTERNS)


def get_injection_deflection(lang: str = "es") -> str:
    """Respuesta sarcástica breve y opaca ante intentos bloqueados."""
    pool = _DEFLECTIONS_BY_LANG.get(lang, _DEFLECTIONS_BY_LANG["es"])
    return random.choice(pool)


def get_too_long_reply(lang: str = "es") -> str:
    return TOO_LONG_REPLIES.get(lang, TOO_LONG_REPLIES["es"])


def get_free_limit_reply(lang: str = "es") -> str:
    return FREE_LIMIT_REPLIES.get(lang, FREE_LIMIT_REPLIES["es"])

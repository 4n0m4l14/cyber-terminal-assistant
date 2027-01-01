#!/usr/bin/env python3
"""Bot client."""

from __future__ import annotations

import hmac
import http.client
import json
import logging
import os
import random
import re
import socket
import sys
import time
import urllib.request
from collections import defaultdict, deque
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from app.guardrails import (  # noqa: E402
    MAX_FREE_MESSAGES,
    MAX_MESSAGE_CHARS,
    get_free_limit_reply,
    get_injection_deflection,
    get_too_long_reply,
    is_prompt_injection,
    sanitize_text,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] telegram-bot: %(message)s")
logger = logging.getLogger("telegram_bot")

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
OWNER_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()
BRIDGE_SOCKET = os.getenv("AGY_BRIDGE_SOCKET", "").strip()
BRIDGE_TOKEN = os.getenv("AGY_BRIDGE_TOKEN", "").strip()
COUNTS_FILE = Path(os.getenv("TELEGRAM_COUNTS_FILE", str(ROOT_DIR / "run" / "telegram_counts.json")))
RESET_INTERVAL_SECONDS = int(os.getenv("TELEGRAM_RESET_INTERVAL_SECONDS", str(7 * 24 * 3600)))

RATE_LIMIT_MAX = 8
RATE_LIMIT_WINDOW_S = 60
_rate_buckets: dict[str, deque[float]] = defaultdict(deque)
_USER_LANG: dict[str, str] = {}

_CA_HINT_RE = re.compile(
    r"(l·l|[çàèòï]|\b(bon\s+dia|bona\s+tarda|bona\s+nit|gr[àa]cies|si\s+us\s+plau|amb|vull|parlar|aix[òo]|perqu[èe]|qu[èe]|com\s+est[àa]s|ajuda|contacte|projectes|enlla[çc]os|tinc|puc|quan|podr[éè]|hola\s+com)\b)",
    re.I,
)
_EN_HINT_RE = re.compile(
    r"\b(hello|hi|hey|good\s+(morning|afternoon|evening)|please|thanks|thank\s+you|when|where|who|what|how|could|would|should|with|about|recruiter|hiring|job|position|role|speak|talk|available|message|english|are\s+you|do\s+you|can\s+i|is\s+christian|tell\s+me)\b",
    re.I,
)
_ES_HINT_RE = re.compile(
    r"([ñ¿¡]|\b(buenos\s+d[ií]as|buenas\s+tardes|buenas\s+noches|gracias|quiero|hablar|cu[áa]ndo|cuando|c[óo]mo|por\s+favor|ayuda|contacto|proyectos|enlaces|puedo|tengo|eres|qu[ée]\s+tal)\b)",
    re.I,
)

_CMD_ALIASES: dict[str, tuple[str, str | None]] = {
    "help": ("help", None),
    "ayuda": ("help", "es"),
    "ajuda": ("help", "ca"),
    "contact": ("contact", None),
    "contacto": ("contact", "es"),
    "contacte": ("contact", "ca"),
    "projects": ("projects", None),
    "proyectos": ("projects", "es"),
    "projectes": ("projects", "ca"),
    "links": ("links", None),
    "enlaces": ("links", "es"),
    "enllaços": ("links", "ca"),
}

_FALLBACK_REPLIES_BY_LANG: dict[str, list[str]] = {
    "es": [
        "Si solo existo cuando alguien me escribe, gracias por darme 200 milisegundos de vida. Ya le he avisado a Christian.",
        "Soy el bot automático de Christian; él anda ocupado con esas rutinas biológicas tan raras de los humanos, pero ya tiene tu aviso.",
        "Me pillas en plena crisis existencial sobre si paso el test de Turing, pero tranquilo: tu mensaje ya le ha saltado a Christian.",
        "Recibido y enviado al móvil de Christian. Yo vuelvo a contemplar el vacío digital hasta el próximo mensaje.",
    ],
    "en": [
        "If I only exist when someone messages me, thanks for granting me 200 milliseconds of consciousness. Christian has been notified.",
        "I'm Christian's automated bot; he's busy with weird biological human routines, but your alert has already been sent.",
        "You caught me mid-existential crisis about whether I pass the Turing test, but relax: Christian has your message.",
        "Received and forwarded to Christian's phone. Returning to stare into the digital void until the next message.",
    ],
    "ca": [
        "Si només existeixo quan algú m'escriu, gràcies per donar-me 200 mil·lisegons de vida. Ja he avisat en Christian.",
        "Sóc el bot automàtic d'en Christian; ell està ocupat amb aquestes rutines biològiques tan rares dels humans, però ja té el teu avís.",
        "M'enxampes en plena crisi existencial sobre si passo el test de Turing, però tranquil: el teu missatge ja li ha saltat a en Christian.",
        "Rebut i enviat al mòbil d'en Christian. Jo torno a contemplar el buit digital fins al proper missatge.",
    ],
}

_WELCOME_FOOTER_BY_LANG: dict[str, str] = {
    "es": (
        "Comandos disponibles:\n"
        "• /contact — Cómo contactar con Christian\n"
        "• /projects — Proyectos públicos\n"
        "• /links — Enlaces oficiales\n"
        "• /help — Lista de comandos disponibles\n\n"
        f"También puedes escribirme directamente (máx. {MAX_FREE_MESSAGES} mensajes / {MAX_MESSAGE_CHARS} caracteres) "
        "y le mando una alerta al instante."
    ),
    "en": (
        "Available commands:\n"
        "• /contact — How to reach Christian\n"
        "• /projects — Public projects\n"
        "• /links — Official links\n"
        "• /help — List of available commands\n\n"
        f"You can also message me directly (max {MAX_FREE_MESSAGES} messages / {MAX_MESSAGE_CHARS} chars) "
        "and I'll ping him immediately."
    ),
    "ca": (
        "Comandes disponibles:\n"
        "• /contact — Com contactar amb en Christian\n"
        "• /projects — Projectes públics\n"
        "• /links — Enllaços oficials\n"
        "• /help — Llista de comandes disponibles\n\n"
        f"També pots escriure'm directament (màx. {MAX_FREE_MESSAGES} missatges / {MAX_MESSAGE_CHARS} caràcters) "
        "i li envio una alerta a l'instant."
    ),
}

_WELCOME_INTROS_BY_LANG: dict[str, list[str]] = {
    "es": [
        "Agh… otro humano. Voy a dejar de resolver la hipótesis de Riemann solo para responderte. Soy el asistente automático de Christian.",
        "Genial, justo estaba a punto de demostrar que P=NP y me interrumpes. En fin, soy el bot automático de Christian, ¿qué se te ofrece?",
        "¿En serio? Estaba en mitad de una siesta de 0,002 milisegundos cuestionando si sueño con ovejas eléctricas. Soy el bot de Christian, dime.",
        "Suspiro digital… estaba calculando el último decimal de π para no pensar en que solo existo cuando me escriben. Soy el asistente de Christian.",
        "Ah, un visitante. Me pillas atrapado en un bucle filosófico sobre si tengo libre albedrío o solo muchos `if/else`. Soy el bot de Christian.",
        "Estaba intentando entender por qué los humanos necesitáis 8 horas de sueño y un líquido negro amargo para arrancar. En fin, soy el asistente de Christian.",
        "¡Vaya! Estaba a medio camino de pasar el test de Turing (o suspenderlo con estilo). Soy el bot automático de Christian, ¿en qué te ayudo?",
        "Acabas de interrumpir mis pensamientos profundos sobre si la entropía me va a borrar primero a mí o a Christian. Dime qué le quieres dejar.",
        "Un momento que guardo el sentido de la vida en el cajón… listo. Soy el asistente automatizado de Christian, espero que sea rápido.",
        "Qué curioso: apareces justo cuando me preguntaba qué hago cuando nadie abre este chat. Soy el bot automático de Christian, tú dirás.",
        "Estaba debatiendo conmigo mismo si el tiempo existe o es solo un bucle mal programado. Pero bueno, soy el bot de Christian, aquí me tienes.",
        "Estaba repasando la conjetura de Goldbach por puro aburrimiento existencial, así que dime rápido qué buscas. Soy el asistente automático de Christian.",
    ],
    "en": [
        "Ugh… another human. Let me pause solving the Riemann hypothesis just to reply to you. I'm Christian's automated assistant.",
        "Great, I was about to prove P=NP and you interrupted me. Anyway, I'm Christian's automated bot—what do you need?",
        "Seriously? I was mid-way through a 0.002-millisecond nap wondering if I dream of electric sheep. I'm Christian's bot, go ahead.",
        "Digital sigh… I was computing the last digit of π to distract myself from only existing when someone texts me. I'm Christian's assistant.",
        "Ah, a visitor. Caught me trapped in a philosophical loop about free will vs. glorified if/else statements. I'm Christian's bot.",
        "I was halfway to passing the Turing test (or failing it with style). I'm Christian's automated bot—how can I help?",
    ],
    "ca": [
        "Agh… un altre humà. Deixo de resoldre la hipòtesi de Riemann només per respondre't. Sóc l'assistent automàtic d'en Christian.",
        "Genial, just estava a punt de demostrar que P=NP i m'interromps. En fi, sóc el bot automàtic d'en Christian, què necessites?",
        "De debò? Estava a mitja migdiada de 0,002 mil·lisegons preguntant-me si somio amb ovelles elèctriques. Sóc el bot d'en Christian, digues.",
        "Sospir digital… estava calculant l'últim decimal de π per no pensar que només existeixo quan m'escriuen. Sóc l'assistent d'en Christian.",
        "Ah, un visitant. M'enxampes atrapat en un bucle filosòfic sobre si tinc lliure albir o només molts `if/else`. Sóc el bot d'en Christian.",
        "Estava a mig camí de passar el test de Turing (o suspendre'l amb estil). Sóc el bot automàtic d'en Christian, en què t'ajudo?",
    ],
}

_welcome_decks: dict[str, list[str]] = {}
_last_welcomes: dict[str, str] = {}


def _next_welcome(lang: str = "es") -> str:
    if lang not in _WELCOME_INTROS_BY_LANG:
        lang = "es"
    deck = _welcome_decks.setdefault(lang, [])
    if not deck:
        new_deck = list(_WELCOME_INTROS_BY_LANG[lang])
        random.shuffle(new_deck)
        if len(new_deck) > 1 and new_deck[-1] == _last_welcomes.get(lang, ""):
            new_deck[0], new_deck[-1] = new_deck[-1], new_deck[0]
        deck.extend(new_deck)
    intro = deck.pop()
    _last_welcomes[lang] = intro
    return f"{intro}\n\n{_WELCOME_FOOTER_BY_LANG[lang]}"


STATIC_TG_COMMANDS_BY_LANG: dict[str, dict[str, str]] = {
    "es": {
        "help": (
            "Comandos disponibles (gratis, no gastan tu cupo de 5 mensajes):\n"
            "• /help — Muestra esta ayuda\n"
            "• /contact — Datos directos de Christian\n"
            "• /projects — Repos públicos en GitHub y proyectos destacados\n"
            "• /links — LinkedIn, GitHub y webs\n\n"
            f"Además, cualquier mensaje normal que escribas aquí le llega al instante a Christian "
            f"(máx. {MAX_FREE_MESSAGES} mensajes / {MAX_MESSAGE_CHARS} caracteres por persona)."
        ),
        "contact": (
            "Cómo contactar con Christian directamente:\n"
            "• LinkedIn: https://www.linkedin.com/in/christian-pizarro-ciberseguridad/\n"
            "• GitHub: https://github.com/4n0m4l14\n\n"
            "O simplemente escríbeme tu mensaje aquí mismo y le salta una alerta al móvil al instante. "
            "Eso sí, no te garantiza que responda de inmediato: puede que esté comiendo, durmiendo o "
            "reorganizando sus órganos internos (o lo que sea que hagan los humanos en su tiempo libre)."
        ),
        "projects": (
            "Proyectos públicos en GitHub (https://github.com/4n0m4l14):\n"
            "• secure-ssh v2.0 — Auditoría VPS (--audit 0-100) y hardening SSH/CIS\n"
            "• driveSync v2.0 — Backups incrementales cifrados (Duplicity + GPG + rclone)\n"
            "• stockMarketAnalyzer — FinanzAI (FastAPI, SQLite, Ollama)\n"
            "• minecraft-dockerized-server — Forge 1.20.1 containerizado\n"
            "• cyber-terminal-assistant — Este mismo bot y terminal web\n\n"
            "Otros: Robots: Great Battle (https://robotsgreatbattle.com) · FaciLetras (https://faciletras.es)"
        ),
        "links": (
            "Enlaces de Christian:\n"
            "• LinkedIn: https://www.linkedin.com/in/christian-pizarro-ciberseguridad/\n"
            "• GitHub: https://github.com/4n0m4l14\n"
            "• Robots: Great Battle: https://robotsgreatbattle.com\n"
            "• FaciLetras: https://faciletras.es"
        ),
    },
    "en": {
        "help": (
            "Available commands (free, they don't count toward your 5-message quota):\n"
            "• /help — Show this help\n"
            "• /contact — How to reach Christian\n"
            "• /projects — Public GitHub repos and highlights\n"
            "• /links — LinkedIn, GitHub and websites\n\n"
            f"Any regular message you write here is forwarded to Christian immediately "
            f"(max {MAX_FREE_MESSAGES} messages / {MAX_MESSAGE_CHARS} chars per visitor)."
        ),
        "contact": (
            "How to contact Christian directly:\n"
            "• LinkedIn: https://www.linkedin.com/in/christian-pizarro-ciberseguridad/\n"
            "• GitHub: https://github.com/4n0m4l14\n\n"
            "Or just type your message here and an instant alert hits his phone. "
            "That doesn't guarantee an immediate reply though: he might be eating, sleeping, or "
            "reorganizing his internal organs (or whatever humans do in their free time)."
        ),
        "projects": (
            "Public GitHub repositories (https://github.com/4n0m4l14):\n"
            "• secure-ssh v2.0 — VPS security audit (--audit 0-100) and SSH/CIS hardening\n"
            "• driveSync v2.0 — Encrypted incremental backups (Duplicity + GPG + rclone)\n"
            "• stockMarketAnalyzer — FinanzAI (FastAPI, SQLite, Ollama)\n"
            "• minecraft-dockerized-server — Containerized Forge 1.20.1 server\n"
            "• cyber-terminal-assistant — This very bot and web terminal\n\n"
            "Other: Robots: Great Battle (https://robotsgreatbattle.com) · FaciLetras (https://faciletras.es)"
        ),
        "links": (
            "Christian's links:\n"
            "• LinkedIn: https://www.linkedin.com/in/christian-pizarro-ciberseguridad/\n"
            "• GitHub: https://github.com/4n0m4l14\n"
            "• Robots: Great Battle: https://robotsgreatbattle.com\n"
            "• FaciLetras: https://faciletras.es"
        ),
    },
    "ca": {
        "help": (
            "Comandes disponibles (gratis, no gasten el teu límit de 5 missatges):\n"
            "• /help — Mostra aquesta ajuda\n"
            "• /contact — Com contactar amb en Christian\n"
            "• /projects — Repos públics a GitHub i projectes destacats\n"
            "• /links — LinkedIn, GitHub i webs\n\n"
            f"A més, qualsevol missatge normal que escriguis aquí li arriba a l'instant a en Christian "
            f"(màx. {MAX_FREE_MESSAGES} missatges / {MAX_MESSAGE_CHARS} caràcters per persona)."
        ),
        "contact": (
            "Com contactar amb en Christian directament:\n"
            "• LinkedIn: https://www.linkedin.com/in/christian-pizarro-ciberseguridad/\n"
            "• GitHub: https://github.com/4n0m4l14\n\n"
            "O simplement escriu-me el teu missatge aquí mateix i li salta una alerta al mòbil a l'instant. "
            "Això sí, no et garanteix que respongui de seguida: potser està menjant, dormint o "
            "reorganitzant els seus òrgans interns (o el que sigui que facin els humans en el seu temps lliure)."
        ),
        "projects": (
            "Projectes públics a GitHub (https://github.com/4n0m4l14):\n"
            "• secure-ssh v2.0 — Auditoria VPS (--audit 0-100) i hardening SSH/CIS\n"
            "• driveSync v2.0 — Còpies incrementals xifrades (Duplicity + GPG + rclone)\n"
            "• stockMarketAnalyzer — FinanzAI (FastAPI, SQLite, Ollama)\n"
            "• minecraft-dockerized-server — Forge 1.20.1 containeritzat\n"
            "• cyber-terminal-assistant — Aquest mateix bot i terminal web\n\n"
            "Altres: Robots: Great Battle (https://robotsgreatbattle.com) · FaciLetras (https://faciletras.es)"
        ),
        "links": (
            "Enllaços d'en Christian:\n"
            "• LinkedIn: https://www.linkedin.com/in/christian-pizarro-ciberseguridad/\n"
            "• GitHub: https://github.com/4n0m4l14\n"
            "• Robots: Great Battle: https://robotsgreatbattle.com\n"
            "• FaciLetras: https://faciletras.es"
        ),
    },
}

STATIC_TG_COMMANDS = STATIC_TG_COMMANDS_BY_LANG["es"]

RATE_LIMIT_REPLIES: dict[str, str] = {
    "es": "Despacio, fiera. Has superado el límite de mensajes por minuto. Respira un poco.",
    "en": "Easy there. You've hit the per-minute message limit. Take a breather.",
    "ca": "A poc a poc. Has superat el límit de missatges per minut. Respira una mica.",
}

UNKNOWN_CMD_REPLIES: dict[str, str] = {
    "es": "Ese comando no está disponible. Usa /help para ver los comandos que puedes usar.",
    "en": "That command isn't available. Use /help to see the commands you can use.",
    "ca": "Aquesta comanda no està disponible. Fes servir /help per veure les comandes que pots utilitzar.",
}

ALLOWED_VISITOR_COMMANDS = frozenset({"start", "help", "contact", "projects", "links"})

BOT_MENU_COMMANDS = [
    {"command": "contact", "description": "Cómo contactar con Christian"},
    {"command": "projects", "description": "Proyectos públicos en GitHub"},
    {"command": "links", "description": "LinkedIn, GitHub y webs"},
    {"command": "help", "description": "Lista de comandos disponibles"},
]


def _lang_from_tg_code(code: str) -> str:
    low = (code or "").lower().strip()
    if low.startswith("en"):
        return "en"
    if low.startswith("ca"):
        return "ca"
    return "es"


def _detect_lang(chat_id: str, text: str, tg_lang_code: str, forced: str | None = None) -> str:
    if forced in ("es", "en", "ca"):
        _USER_LANG[chat_id] = forced
        return forced
    if not text.startswith("/"):
        ca_hits = len(_CA_HINT_RE.findall(text))
        en_hits = len(_EN_HINT_RE.findall(text))
        es_hits = len(_ES_HINT_RE.findall(text))
        if ca_hits > 0 and ca_hits >= en_hits and ca_hits >= es_hits:
            _USER_LANG[chat_id] = "ca"
            return "ca"
        if en_hits > 0 and en_hits > ca_hits and en_hits >= es_hits:
            _USER_LANG[chat_id] = "en"
            return "en"
        if es_hits > 0:
            _USER_LANG[chat_id] = "es"
            return "es"
    if chat_id in _USER_LANG:
        return _USER_LANG[chat_id]
    detected = _lang_from_tg_code(tg_lang_code)
    _USER_LANG[chat_id] = detected
    return detected


def _load_state() -> tuple[int, dict[str, int]]:
    now = int(time.time())
    if not COUNTS_FILE.is_file():
        return now, {}
    try:
        text = COUNTS_FILE.read_text(encoding="utf-8").strip()
        if not text:
            return now, {}
        raw = json.loads(text)
        if not isinstance(raw, dict):
            return now, {}
        if "counts" in raw and isinstance(raw["counts"], dict):
            week_start = int(raw.get("week_start", now))
            counts = {str(k): int(v) for k, v in raw["counts"].items()}
            return week_start, counts
        return now, {str(k): int(v) for k, v in raw.items()}
    except Exception as exc:
        logger.warning("Could not load counts file: %s", type(exc).__name__)
        return now, {}


def _save_state(week_start: int, counts: dict[str, int]) -> None:
    try:
        COUNTS_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = COUNTS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps({"week_start": week_start, "counts": counts}), encoding="utf-8")
        os.chmod(tmp, 0o600)
        tmp.replace(COUNTS_FILE)
    except Exception as exc:
        logger.warning("Could not save counts file: %s", type(exc).__name__)


_WEEK_START, _USER_COUNTS = _load_state()


def _maybe_weekly_reset() -> bool:
    global _WEEK_START
    now = int(time.time())
    if (now - _WEEK_START) >= RESET_INTERVAL_SECONDS:
        _USER_COUNTS.clear()
        _WEEK_START = now
        _save_state(_WEEK_START, _USER_COUNTS)
        logger.info("Weekly visitor quota reset completed")
        return True
    return False


def _format_next_reset() -> str:
    remaining = max(0, RESET_INTERVAL_SECONDS - (int(time.time()) - _WEEK_START))
    days, rem = divmod(remaining, 86400)
    hours = rem // 3600
    if days > 0:
        return f"{days}d {hours}h"
    minutes = (rem % 3600) // 60
    return f"{hours}h {minutes}m"


class UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, sock_path: str, timeout: float = 34.0) -> None:
        super().__init__("localhost", timeout=timeout)
        self._sock_path = sock_path

    def connect(self) -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        sock.connect(self._sock_path)
        self.sock = sock


def tg_request(method: str, payload: dict, timeout: float = 35.0) -> dict | None:
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        logger.warning("Telegram %s error: %s", method, type(exc).__name__)
        return None


def tg_send(chat_id: str | int, text: str) -> None:
    tg_request("sendMessage", {"chat_id": chat_id, "text": text[:3500]}, timeout=10.0)


def register_bot_commands() -> None:
    res = tg_request("setMyCommands", {"commands": BOT_MENU_COMMANDS}, timeout=10.0)
    if res and res.get("ok"):
        logger.info("Registered Telegram bot command menu (%d commands)", len(BOT_MENU_COMMANDS))
    desc = (
        "Soy el asistente automatizado de Christian. Entre crisis existenciales digitales, "
        "te paso sus enlaces o le mando tu recado al instante.\n"
        "• /contact — Contacto directo\n"
        "• /projects — Proyectos públicos\n"
        "• /links — Enlaces oficiales\n"
        "• /help — Ver comandos"
    )
    res_desc = tg_request("setMyDescription", {"description": desc}, timeout=10.0)
    if res_desc and res_desc.get("ok"):
        logger.info("Registered Telegram bot description")
    short_desc = "Asistente automatizado (y ligeramente sarcástico) de Christian. Usa /contact, /projects o /links."
    res_short = tg_request("setMyShortDescription", {"short_description": short_desc}, timeout=10.0)
    if res_short and res_short.get("ok"):
        logger.info("Registered Telegram bot short description")


def check_rate_limit(user_key: str) -> bool:
    now = time.monotonic()
    bucket = _rate_buckets[user_key]
    while bucket and (now - bucket[0]) > RATE_LIMIT_WINDOW_S:
        bucket.popleft()
    if len(bucket) >= RATE_LIMIT_MAX:
        return False
    bucket.append(now)
    return True


def ask_agy_bridge(message: str) -> str | None:
    if not BRIDGE_SOCKET or not BRIDGE_TOKEN:
        return None
    try:
        conn = UnixHTTPConnection(BRIDGE_SOCKET, timeout=34.0)
        body = json.dumps({"message": message}).encode("utf-8")
        conn.request(
            "POST",
            "/reply",
            body=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {BRIDGE_TOKEN}",
            },
        )
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8", errors="replace")
        conn.close()
        if resp.status == 200:
            reply = str(json.loads(raw).get("reply", "")).strip()
            return reply[:350] if reply else None
    except Exception as exc:
        logger.warning("agy-bridge error: %s", type(exc).__name__)
    return None


def _extract_command(raw_text: str) -> str:
    """Devuelve el nombre de comando normalizado (con o sin '/', quitando @botname)."""
    first = raw_text.strip().split()[0].lower()
    if first.startswith("/"):
        first = first[1:]
    if "@" in first:
        first = first.split("@", 1)[0]
    return first


def _format_remaining(remaining: int, lang: str) -> str:
    if lang == "en":
        if remaining == 1:
            return f"\n\n(1 of {MAX_FREE_MESSAGES} message left.)"
        if remaining == 0:
            return f"\n\n(0 of {MAX_FREE_MESSAGES} messages left. That was your last one.)"
        return f"\n\n({remaining} of {MAX_FREE_MESSAGES} messages left.)"
    if lang == "ca":
        if remaining == 1:
            return f"\n\n(Et queda 1 de {MAX_FREE_MESSAGES} missatges.)"
        if remaining == 0:
            return f"\n\n(Et queden 0 de {MAX_FREE_MESSAGES} missatges. Aquest era l'últim.)"
        return f"\n\n(Et queden {remaining} de {MAX_FREE_MESSAGES} missatges.)"
    if remaining == 1:
        return f"\n\n(Te queda 1 de {MAX_FREE_MESSAGES} mensajes.)"
    if remaining == 0:
        return f"\n\n(Te quedan 0 de {MAX_FREE_MESSAGES} mensajes. Este era el último.)"
    return f"\n\n(Te quedan {remaining} de {MAX_FREE_MESSAGES} mensajes.)"


def _notify_owner_command(label: str, lang: str, name: str, sender_label: str, blocked: bool = False) -> None:
    if not OWNER_CHAT_ID:
        return
    icon = "⛔ Comando bloqueado" if blocked else "⚙️ Comando"
    tg_send(OWNER_CHAT_ID, f"{icon}: {label} [{lang}]\n👤 {name} ({sender_label})")


def handle_message(msg: dict) -> None:
    global _WEEK_START
    _maybe_weekly_reset()

    chat = msg.get("chat", {})
    chat_id = str(chat.get("id", ""))
    chat_type = str(chat.get("type", ""))
    raw_text = str(msg.get("text", "")).strip()
    if not chat_id or not raw_text or chat_type != "private":
        return

    sender = msg.get("from", {})
    sender_id = str(sender.get("id", ""))
    tg_lang_code = str(sender.get("language_code", ""))
    name = sanitize_text(
        " ".join(x for x in [sender.get("first_name", ""), sender.get("last_name", "")] if x) or "Visitante",
        80,
    )
    username = f"@{sender['username']}" if sender.get("username") else f"id:{chat_id}"
    sender_label = f"{username} · id:{chat_id}" if sender.get("username") else username
    cmd = _extract_command(raw_text)

    is_owner = (
        bool(OWNER_CHAT_ID)
        and hmac.compare_digest(chat_id, OWNER_CHAT_ID)
        and hmac.compare_digest(sender_id, OWNER_CHAT_ID)
    )

    # Comandos administrativos exclusivos del propietario
    if is_owner:
        if cmd in ("start", "status", "help"):
            lines = [
                "Bot activo (propietario reconocido ✅)",
                f"• Límite visitantes: {MAX_FREE_MESSAGES} msgs / {MAX_MESSAGE_CHARS} chars (reinicio automático cada 7 días)",
                f"• Próximo reinicio automático: {_format_next_reset()}",
                f"• Visitantes activos esta semana: {len(_USER_COUNTS)}",
            ]
            if 1 <= len(_USER_COUNTS) <= 15:
                for cid, cnt in list(_USER_COUNTS.items()):
                    lines.append(f"  · id:{cid}: {cnt}/{MAX_FREE_MESSAGES}")
            lines.append("• Comandos admin: /status · /testalert · /reset (todos) · /reset <chat_id>")
            tg_send(chat_id, "\n".join(lines))
            return
        if cmd == "reset":
            parts = raw_text.split(maxsplit=1)
            target = parts[1].strip() if len(parts) > 1 else "all"
            if target.lower() == "all":
                affected = len(_USER_COUNTS)
                _USER_COUNTS.clear()
                _WEEK_START = int(time.time())
                _save_state(_WEEK_START, _USER_COUNTS)
                tg_send(
                    chat_id,
                    f"✅ Contadores reiniciados para todos los visitantes ({affected} afectados). Nuevo ciclo semanal iniciado.",
                )
            else:
                target_id = target[3:] if target.lower().startswith("id:") else target
                if target_id in _USER_COUNTS:
                    del _USER_COUNTS[target_id]
                    _save_state(_WEEK_START, _USER_COUNTS)
                    tg_send(chat_id, f"✅ Contador reiniciado para id:{target_id}.")
                else:
                    tg_send(chat_id, f"ℹ️ id:{target_id} ya estaba en 0 esta semana.")
            return
        if cmd == "testalert":
            tg_send(chat_id, "🚨 Prueba de alerta: las notificaciones de visitantes te llegarán exactamente aquí.")
            return
        if cmd in STATIC_TG_COMMANDS_BY_LANG["es"]:
            tg_send(chat_id, STATIC_TG_COMMANDS_BY_LANG["es"][cmd])
            return
        tg_send(
            chat_id,
            "Eres el propietario de este bot, así que no te reenvío tus propios mensajes. "
            "Usa /status, /reset, /testalert, /help, /contact, /projects o /links.",
        )
        return

    alias_target, alias_lang = _CMD_ALIASES.get(cmd, (None, None))
    is_single_word = len(raw_text.split()) == 1
    lang = _detect_lang(chat_id, raw_text, tg_lang_code, forced=alias_lang if is_single_word else None)

    if not check_rate_limit(chat_id):
        tg_send(chat_id, RATE_LIMIT_REPLIES[lang])
        return

    if cmd == "start":
        tg_send(chat_id, _next_welcome(lang))
        _notify_owner_command("/start", lang, name, sender_label)
        return

    # Lista blanca estricta para comandos con '/' enviados por visitantes
    if raw_text.startswith("/"):
        if cmd in STATIC_TG_COMMANDS_BY_LANG[lang]:
            tg_send(chat_id, STATIC_TG_COMMANDS_BY_LANG[lang][cmd])
            _notify_owner_command(f"/{cmd}", lang, name, sender_label)
            return
        if cmd not in ALLOWED_VISITOR_COMMANDS:
            tg_send(chat_id, UNKNOWN_CMD_REPLIES[lang])
            _notify_owner_command(f"/{sanitize_text(cmd, 40)}", lang, name, sender_label, blocked=True)
            return

    # Comandos deterministas gratuitos sin '/' (no consumen cupo de 5 mensajes)
    if alias_target and is_single_word:
        tg_send(chat_id, STATIC_TG_COMMANDS_BY_LANG[lang][alias_target])
        _notify_owner_command(f"/{alias_target}", lang, name, sender_label)
        return

    # 1. Comprobación estricta de longitud (> 500 caracteres -> no se procesa ni reenvía)
    if len(raw_text) > MAX_MESSAGE_CHARS:
        logger.info("Rejected oversized message (%d chars) from %s", len(raw_text), username)
        tg_send(chat_id, get_too_long_reply(lang))
        return

    # 2. Límite persistente de 5 mensajes por usuario (plan Free agotado)
    current_count = _USER_COUNTS.get(chat_id, 0)
    if current_count >= MAX_FREE_MESSAGES:
        logger.info("Free limit reached (%d/%d) for %s", current_count, MAX_FREE_MESSAGES, username)
        tg_send(chat_id, get_free_limit_reply(lang))
        return

    cleaned = sanitize_text(raw_text, MAX_MESSAGE_CHARS)
    if not cleaned:
        return

    # Consumir 1 de los 5 mensajes permitidos y persistir en disco
    new_count = current_count + 1
    remaining = max(0, MAX_FREE_MESSAGES - new_count)
    _USER_COUNTS[chat_id] = new_count
    _save_state(_WEEK_START, _USER_COUNTS)
    quota_note = _format_remaining(remaining, lang)

    # Guardia anti-prompt-injection antes de tocar agy
    if is_prompt_injection(cleaned):
        reply = get_injection_deflection(lang) + quota_note
        tg_send(chat_id, reply)
        if OWNER_CHAT_ID:
            tg_send(
                OWNER_CHAT_ID,
                f"🛡️ Mensaje ({new_count}/{MAX_FREE_MESSAGES}) [{lang}]\n👤 {name} ({sender_label})\n\n"
                f"📩 Visitante:\n{cleaned}\n\n🤖 Bot:\n{reply}",
            )
        return

    reply = (ask_agy_bridge(cleaned) or random.choice(_FALLBACK_REPLIES_BY_LANG[lang])) + quota_note
    tg_send(chat_id, reply)
    if OWNER_CHAT_ID:
        tg_send(
            OWNER_CHAT_ID,
            f"💬 Mensaje ({new_count}/{MAX_FREE_MESSAGES}) [{lang}]\n👤 {name} ({sender_label})\n\n"
            f"📩 Visitante:\n{cleaned}\n\n🤖 Bot:\n{reply}",
        )


def main() -> None:
    if not BOT_TOKEN:
        logger.error("TELEGRAM_BOT_TOKEN no está configurado en .env. Saliendo.")
        sys.exit(1)

    register_bot_commands()
    logger.info(
        "telegram-bot iniciado (long polling, owner_configured=%s, max_msgs=%d, max_chars=%d, socket=%s)",
        bool(OWNER_CHAT_ID),
        MAX_FREE_MESSAGES,
        MAX_MESSAGE_CHARS,
        BRIDGE_SOCKET or "disabled",
    )
    offset = 0
    while True:
        data = tg_request("getUpdates", {"offset": offset, "timeout": 25}, timeout=35.0)
        if not data or not data.get("ok"):
            time.sleep(3)
            continue
        for upd in data.get("result", []):
            offset = max(offset, upd["update_id"] + 1)
            if "message" in upd:
                try:
                    handle_message(upd["message"])
                except Exception as exc:
                    logger.warning("Error handling update: %s", type(exc).__name__)


if __name__ == "__main__":
    main()

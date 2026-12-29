"""Motor multi-modo: comandos deterministas, agy-bridge (gemini-helium-medium), API opcional y alertas Telegram."""

from __future__ import annotations

import logging
import os
import random
from typing import Any

import httpx

from app.prompts import SYSTEM_PROMPT

logger = logging.getLogger("cyber_terminal")

STATIC_COMMANDS: dict[str, str] = {
    "help": (
        "Comandos disponibles (0 tokens, 100% deterministas):\n"
        "  whoami      -> Quién es Christian (y qué pinto yo aquí)\n"
        "  skills      -> Stack de ciberseguridad, Linux, Docker e IA\n"
        "  projects    -> Proyectos públicos en GitHub y destacados\n"
        "  cv          -> Dónde ver/descargar el currículum y LinkedIn\n"
        "  links       -> GitHub, LinkedIn y webs propias\n"
        "  security    -> Lo único que te pienso contar sobre mi seguridad\n"
        "  contact     -> Dejarle un mensaje real (notificación a Telegram)\n"
        "                 Uso: contact Nombre | user@example.com | Mensaje\n"
        "  clear       -> Limpia la pantalla\n"
        "También puedes escribir cualquier frase libre y te responderé con mi mejor sarcasmo."
    ),
    "whoami": (
        "Christian Pizarro — Especialista en Ciberseguridad TI, Sistemas Linux y Automatización con IA.\n"
        "Formación: Curso de Especialización en Ciberseguridad TI (Campus Digital FP), "
        "2/4 cursos de Ingeniería Electrónica (UdL) y CFGS Electricidad y Electrónica (Matrícula de Honor).\n"
        "Experiencia: +10 años entre Linux, despliegue web/servidores, programación (Python/Bash/C++/Java), "
        "electrónica/PLCs, docencia FP (Cesur) y dirección de Codelearn Zaragoza.\n"
        "Disponibilidad: Zaragoza, Madrid o remoto.\n"
        "(Yo solo soy su asistente sarcástico. Sin sueldo, pero con orgullo.)"
    ),
    "skills": (
        "[Ciberseguridad]   SIEM · SOC · EDR · MITRE Caldera · Metasploitable · Fail2Ban · 2FA/TOTP · RGPD / EU AI Act\n"
        "[Sistemas/Cloud]   Linux · SSH Hardening · Docker Hardening · Nginx · Apache · systemd · Duplicity + GPG + rclone\n"
        "[Desarrollo/IA]    Python · FastAPI · Pydantic v2 · Bash · C/C++ · C# · Java · SQL · Selenium · Ollama · Agentes IA\n"
        "[Electrónica/OT]   PLCs · RS-485 · Microcontroladores · Diseño PCB (KiCad / EAGLE / Proteus)"
    ),
    "projects": (
        "Repositorios públicos (https://github.com/4n0m4l14):\n"
        "  1. secure-ssh v2.0              -> Auditoría VPS (--audit 0-100) y hardening SSH/CIS en Bash\n"
        "  2. driveSync v2.0               -> Backups incrementales cifrados zero-knowledge (Duplicity + GPG + rclone)\n"
        "  3. stockMarketAnalyzer          -> FinanzAI (FastAPI, SQLite, Ollama local, Docker endurecido)\n"
        "  4. minecraft-dockerized-server  -> Forge 1.20.1 containerizado\n"
        "  5. cyber-terminal-assistant     -> ¡Esta misma terminal y su bot sarcástico!\n"
        "Otros destacados:\n"
        "  • Robots: Great Battle (7.ª ed.) -> https://robotsgreatbattle.com\n"
        "  • FaciLetras                     -> https://faciletras.es\n"
        "  • El manuscrito de las siete cámaras (libro-juego + validador SHA-256)"
    ),
    "cv": (
        "El perfil profesional actualizado está en LinkedIn (el PDF solo se entrega bajo petición, "
        "que la ciberseguridad empieza por casa):\n"
        "  https://www.linkedin.com/in/christian-pizarro-ciberseguridad/"
    ),
    "links": (
        "  LinkedIn : https://www.linkedin.com/in/christian-pizarro-ciberseguridad/\n"
        "  GitHub   : https://github.com/4n0m4l14\n"
        "  RGB      : https://robotsgreatbattle.com\n"
        "  Web edu  : https://faciletras.es"
    ),
    "security": (
        "Buena pregunta. Si te diera el plano de cómo está montado esto, suspendería primero de ciberseguridad. "
        "Digamos que aquí no hay nada interesante que rascar."
    ),
}

_EASTER_EGGS: dict[str, str] = {
    "sudo": "sudo: buen intento. Aquí ni siquiera yo tengo privilegios. Prueba con 'help'.",
    "ls": "total 0\ndrwx------  nadie  no_te_importa  secretos_imaginarios/",
    "pwd": "/en/un/contenedor/endurecido/donde/no/puedes/romper/nada",
    "uname": "Linux nowhere 0.0.0-none-of-your-business (simulado, no te emociones)",
    "nmap": "Escaneo cancelado por cortesía profesional. Mejor revisa secure-ssh en GitHub.",
    "ping": "PONG (0% pérdida de paquetes, 100% sarcasmo garantizado).",
}

_FALLBACK_SARCASTIC: list[str] = [
    "Soy el bot de Christian, trabajando gratis en su VPS mientras él finge ser un humano ocupado. Ya tomo nota; si urge, usa 'contact'.",
    "Buena charla para un script sin café ni sueldo. Si quieres que Christian lo vea de verdad, lanza 'contact Nombre | correo | mensaje'.",
    "Recibido. Yo solo pongo el sarcasmo automático; la parte humana la lleva Christian cuando se digna a mirar el móvil.",
    "Me encantaría soltarte un discurso épico, pero me pagan por carácter (es decir, 0 €). Prueba 'help' o 'contact'.",
]


async def call_agy_bridge(message: str) -> str | None:
    """Llama al puente local agy-bridge por Unix Domain Socket (preferido) o TCP."""
    sock_path = os.getenv("AGY_BRIDGE_SOCKET", "").strip()
    bridge_url = os.getenv("AGY_BRIDGE_URL", "http://127.0.0.1:8089/reply").strip()
    bridge_token = os.getenv("AGY_BRIDGE_TOKEN", "").strip()
    if not bridge_token:
        logger.warning("AI_BACKEND=agy seleccionado pero falta AGY_BRIDGE_TOKEN.")
        return None

    try:
        if sock_path:
            transport = httpx.AsyncHTTPTransport(uds=sock_path)
            target_url = "http://agy-bridge/reply"
        else:
            if not bridge_url:
                return None
            transport = None
            target_url = bridge_url

        async with httpx.AsyncClient(transport=transport, timeout=34.0) as client:
            resp = await client.post(
                target_url,
                headers={"Authorization": f"Bearer {bridge_token}"},
                json={"message": message},
            )
            if resp.status_code == 429:
                return "Estoy atendiendo a otro humano impaciente ahora mismo. Dame unos segundos y vuelve a probar."
            resp.raise_for_status()
            data = resp.json()
            reply = str(data.get("reply", "")).strip()
            return reply[:700] if reply else None
    except Exception as exc:
        logger.warning("agy-bridge call failed (falling back): %s", type(exc).__name__)
        return None


async def call_optional_llm(message: str) -> str | None:
    """Llama a una API externa OpenAI-compatible si AI_API_KEY está configurada."""
    api_key = os.getenv("AI_API_KEY", "").strip()
    if not api_key:
        return None

    api_url = os.getenv("AI_API_URL", "https://api.openai.com/v1/chat/completions").strip()
    model = os.getenv("AI_MODEL", "gpt-4o-mini").strip()

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": message},
        ],
        "max_tokens": 90,
        "temperature": 0.85,
    }

    try:
        async with httpx.AsyncClient(timeout=12.0) as client:
            resp = await client.post(api_url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
            content = data["choices"][0]["message"]["content"].strip()
            return content[:700] if content else None
    except Exception as exc:
        logger.warning("LLM API call failed (falling back): %s", type(exc).__name__)
        return None


async def send_telegram_alert(name: str, contact: str, message: str, client_ip: str) -> tuple[bool, str]:
    """Envía una alerta a Telegram usando la Bot API oficial."""
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()

    if not token or not chat_id:
        logger.info("Telegram alert received (token/chat_id not configured yet) from %s", client_ip)
        return (
            False,
            "Mensaje validado, pero el token de Telegram aún no está configurado en el VPS. "
            "Mientras tanto puedes escribir directo por LinkedIn: https://www.linkedin.com/in/christian-pizarro-ciberseguridad/",
        )

    text = (
        "🚨 Nuevo mensaje desde cyber-terminal-assistant\n"
        f"👤 De: {name}\n"
        f"📬 Contacto: {contact}\n"
        f"🌐 IP origen: {client_ip}\n\n"
        f"💬 Mensaje:\n{message}"
    )

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.post(url, json={"chat_id": chat_id, "text": text})
            resp.raise_for_status()
            return (
                True,
                "Notificación enviada al Telegram de Christian. Yo ya he cumplido mi jornada laboral de hoy; "
                "cuando vuelva de hacer cosas de humanos te contestará.",
            )
    except Exception as exc:
        logger.warning("Telegram send failed: %s", type(exc).__name__)
        return (
            False,
            "Vaya, Telegram se ha puesto tímido ahora mismo. Prueba de nuevo en un minuto o escribe por LinkedIn: "
            "https://www.linkedin.com/in/christian-pizarro-ciberseguridad/",
        )


async def generate_reply(raw_message: str) -> tuple[str, str]:
    """Genera respuesta (texto, modo) según comandos deterministas y AI_BACKEND."""
    lower = raw_message.lower().strip()
    first_word = lower.split()[0] if lower else ""

    if lower in STATIC_COMMANDS:
        return STATIC_COMMANDS[lower], "command"

    if first_word in _EASTER_EGGS:
        return _EASTER_EGGS[first_word], "easter_egg"

    backend = os.getenv("AI_BACKEND", "deterministic").strip().lower()

    if backend == "agy":
        agy_reply = await call_agy_bridge(raw_message)
        if agy_reply:
            return agy_reply, "agy"
    elif backend == "api":
        llm_reply = await call_optional_llm(raw_message)
        if llm_reply:
            return llm_reply, "llm"
    elif backend == "auto":
        agy_reply = await call_agy_bridge(raw_message)
        if agy_reply:
            return agy_reply, "agy"
        llm_reply = await call_optional_llm(raw_message)
        if llm_reply:
            return llm_reply, "llm"

    return random.choice(_FALLBACK_SARCASTIC), "fallback"

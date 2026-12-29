"""Carga del system prompt desde archivo externo privado (sin políticas reales en Git)."""

from __future__ import annotations

import os
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
_DEFAULT_PROMPT = (
    "Eres un asistente automatizado. "
    "Responde de forma breve, educada y con humor sutil."
)


def _resolve_prompt_path() -> Path:
    configured = os.getenv("SYSTEM_PROMPT_FILE", "").strip()
    if configured:
        return Path(configured)
    container_path = Path("/app/config/system_prompt.txt")
    if container_path.is_file():
        return container_path
    return ROOT_DIR / "config" / "system_prompt.txt"


def load_system_prompt() -> str:
    path = _resolve_prompt_path()
    if path.is_file():
        try:
            raw_lines = path.read_text(encoding="utf-8").splitlines()
            lines = [ln for ln in raw_lines if not ln.lstrip().startswith("#")]
            content = "\n".join(lines).strip()
            if content:
                return content
        except OSError:
            pass
    return _DEFAULT_PROMPT


SYSTEM_PROMPT: str = load_system_prompt()

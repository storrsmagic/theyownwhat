"""
api/azure_openai_client.py
==========================
Zero-dependency Azure OpenAI Chat Completions helper for They Own WHAT??
audit, entity-resolution, and public-document summarization scripts.

Reads credentials strictly from environment variables (with repo `.env`
fallback) and fails closed cleanly when not configured.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional

DEFAULT_API_VERSION = "2024-10-21"


def _load_dotenv_fallback() -> None:
    env_path = Path(__file__).resolve().parents[1] / ".env"
    if not env_path.is_file():
        return
    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k and k not in os.environ:
                os.environ[k] = v
    except OSError:
        return


def get_config() -> Dict[str, str]:
    _load_dotenv_fallback()
    return {
        "endpoint": (os.environ.get("AZURE_OPENAI_ENDPOINT") or "").strip().rstrip("/"),
        "api_key": (os.environ.get("AZURE_OPENAI_KEY") or "").strip(),
        "deployment": (os.environ.get("AZURE_OPENAI_DEPLOYMENT") or "gpt-4o-mini").strip(),
        "api_version": (os.environ.get("AZURE_OPENAI_API_VERSION") or DEFAULT_API_VERSION).strip(),
    }


def is_configured() -> bool:
    cfg = get_config()
    return bool(cfg["endpoint"] and cfg["api_key"] and cfg["deployment"])


def build_chat_url(cfg: Dict[str, str]) -> str:
    dep = urllib.parse.quote(cfg["deployment"], safe="")
    ver = urllib.parse.quote(cfg["api_version"] or DEFAULT_API_VERSION, safe="")
    return f"{cfg['endpoint']}/openai/deployments/{dep}/chat/completions?api-version={ver}"


def chat_completion(
    system_prompt: str,
    user_prompt: str,
    *,
    json_mode: bool = False,
    temperature: float = 0.1,
    max_tokens: int = 1200,
    timeout: int = 60,
) -> Optional[Dict[str, Any]]:
    """Call Azure OpenAI Chat Completions and return parsed content + usage.

    Returns ``None`` if Azure OpenAI credentials are not configured.
    """
    cfg = get_config()
    if not (cfg["endpoint"] and cfg["api_key"] and cfg["deployment"]):
        return None

    payload: Dict[str, Any] = {
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}

    url = build_chat_url(cfg)
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "api-key": cfg["api_key"],
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err = exc.read().decode("utf-8", errors="replace")[:400]
        raise RuntimeError(f"Azure OpenAI HTTP {exc.code}: {err}") from exc

    choices = body.get("choices") or []
    text = (choices[0].get("message") or {}).get("content", "") if choices else ""
    result: Dict[str, Any] = {
        "text": text,
        "model": body.get("model") or cfg["deployment"],
        "usage": body.get("usage") or {},
    }
    if json_mode and text:
        try:
            result["json"] = json.loads(text)
        except json.JSONDecodeError:
            result["json"] = None
    return result

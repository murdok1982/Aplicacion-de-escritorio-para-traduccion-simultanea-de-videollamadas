"""Configuración unificada del servidor BabelPipe (ARCHITECTURE.md §2, §6).

Contrato de precedencia: ``CLI > variables de entorno > config.toml > defaults``.
Usa los nombres canónicos ``BABELPIPE_SERVER_HOST``, ``BABELPIPE_SERVER_PORT``,
``BABELPIPE_SERVER_TOKEN``, ``BABELPIPE_PIPELINE_*``, ``BABELPIPE_MODEL_*``,
manteniendo compatibilidad temporal con los alias heredados ``BABELPIPE_HOST``,
``BABELPIPE_PORT`` y ``BABELPIPE_TOKEN`` con advertencia de migración.
"""

from __future__ import annotations

import logging
import os
import tomllib
import warnings
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

from shared.constants import MAX_FRAME_BYTES

logger = logging.getLogger("babelpipe.server.config")

ENV_PREFIX = "BABELPIPE_"
LOCAL_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1", "[::1]"})

_CANONICAL_ENV_MAP: dict[str, str] = {
    "host": "BABELPIPE_SERVER_HOST",
    "port": "BABELPIPE_SERVER_PORT",
    "token": "BABELPIPE_SERVER_TOKEN",
    "tls_certfile": "BABELPIPE_SERVER_TLS_CERT",
    "tls_keyfile": "BABELPIPE_SERVER_TLS_KEY",
    "allow_query_token": "BABELPIPE_SERVER_ALLOW_QUERY_TOKEN",
    "ws_path": "BABELPIPE_SERVER_WS_PATH",
    "max_frame_bytes": "BABELPIPE_SERVER_MAX_FRAME_BYTES",
    "max_sessions": "BABELPIPE_SERVER_MAX_SESSIONS",
    "ping_interval": "BABELPIPE_SERVER_PING_INTERVAL",
    "rate_limit_per_second": "BABELPIPE_SERVER_RATE_LIMIT",
    "health_host": "BABELPIPE_SERVER_HEALTH_HOST",
    "health_port": "BABELPIPE_SERVER_HEALTH_PORT",
    "source_lang": "BABELPIPE_PIPELINE_SOURCE_LANG",
    "target_lang": "BABELPIPE_PIPELINE_TARGET_LANG",
    "vad": "BABELPIPE_PIPELINE_VAD",
    "stt": "BABELPIPE_PIPELINE_STT",
    "translator": "BABELPIPE_PIPELINE_TRANSLATOR",
    "tts": "BABELPIPE_PIPELINE_TTS",
    "stt_path": "BABELPIPE_MODEL_STT_PATH",
    "translator_path": "BABELPIPE_MODEL_TRANSLATOR_PATH",
    "tts_path": "BABELPIPE_MODEL_TTS_PATH",
    "llm_base_url": "BABELPIPE_LLM_BASE_URL",
    "llm_model": "BABELPIPE_LLM_MODEL",
    "llm_api_key": "BABELPIPE_LLM_API_KEY",
}

_LEGACY_ENV_ALIASES: dict[str, str] = {
    "host": "BABELPIPE_HOST",
    "port": "BABELPIPE_PORT",
    "token": "BABELPIPE_TOKEN",
    "ws_path": "BABELPIPE_WS_PATH",
    "max_frame_bytes": "BABELPIPE_MAX_FRAME_BYTES",
    "max_sessions": "BABELPIPE_MAX_SESSIONS",
    "ping_interval": "BABELPIPE_PING_INTERVAL",
    "rate_limit_per_second": "BABELPIPE_RATE_LIMIT_PER_SECOND",
    "health_host": "BABELPIPE_HEALTH_HOST",
    "health_port": "BABELPIPE_HEALTH_PORT",
    "vad": "BABELPIPE_VAD",
    "stt": "BABELPIPE_STT",
    "translator": "BABELPIPE_TRANSLATOR",
    "tts": "BABELPIPE_TTS",
}


class ServerSettings(BaseModel):
    """Parámetros de frontera del servidor WebSocket, pipeline y salud."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    host: str = "127.0.0.1"
    port: int = Field(default=8765, ge=0, le=65535)
    token: SecretStr | None = None
    tls_certfile: str = ""
    tls_keyfile: str = ""
    allow_query_token: bool = False
    ws_path: str = Field(default="/ws/translate", min_length=1)
    max_frame_bytes: int = Field(default=MAX_FRAME_BYTES, gt=0)
    max_sessions: int = Field(default=32, gt=0)
    ping_interval: float | None = Field(default=20.0, gt=0)
    rate_limit_per_second: int = Field(default=200, gt=0)
    health_host: str = "127.0.0.1"
    health_port: int = Field(default=0, ge=0, le=65535)

    # Defaults de pipeline del servidor (el cliente puede negociar adaptadores por sesión)
    source_lang: str = Field(default="en", min_length=2, max_length=10)
    target_lang: str = Field(default="es", min_length=2, max_length=10)
    vad: str = Field(default="silero-vad", min_length=1, max_length=64)
    stt: str = Field(default="faster-whisper", min_length=1, max_length=64)
    translator: str = Field(default="opus-mt", min_length=1, max_length=64)
    tts: str = Field(default="kokoro", min_length=1, max_length=64)
    stt_path: str = ""
    translator_path: str = ""
    tts_path: str = ""
    llm_base_url: str = "http://127.0.0.1:11434/v1"
    llm_model: str = "llama3.2"
    llm_api_key: SecretStr = SecretStr("ollama")
    llm_allowed_hosts: tuple[str, ...] = ()
    network_rtt_ms: float = Field(default=0.0, ge=0.0, le=1000.0)
    queue_maxsize: int = Field(default=50, ge=1, le=10_000)

    @field_validator("ws_path")
    @classmethod
    def _normalize_ws_path(cls, value: str) -> str:
        if not value.startswith("/"):
            raise ValueError("ws_path debe empezar con '/'")
        return value.rstrip("/") or "/"

    @model_validator(mode="after")
    def _require_token_on_remote_host(self) -> ServerSettings:
        if self.host not in LOCAL_HOSTS and self.token is None:
            raise ValueError("token obligatorio cuando host no es localhost")
        return self

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> ServerSettings:
        """Construye la configuración desde ``BABELPIPE_*``.

        Las variables ausentes o vacías se ignoran para que los valores por
        defecto permanezcan vigentes. ``environ`` permite inyectar un mapping
        en tests sin depender del entorno del proceso.
        """
        source: Mapping[str, str] = os.environ if environ is None else environ
        values: dict[str, str] = {}
        for name in cls.model_fields:
            raw = source.get(f"{ENV_PREFIX}{name.upper()}")
            if raw is not None and raw != "":
                values[name] = raw
        return cls.model_validate(values)

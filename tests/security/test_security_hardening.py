"""Suite de seguridad: secretos, licencias, logs sin texto conversacional y fronteras."""

from __future__ import annotations

import ast
import asyncio
import logging
import re
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import SecretStr

from client.config import ConfigError, load_settings
from client.net.ws_client import WSClient, WSClientSettings
from server.config import ServerSettings
from server.health import HealthState
from server.main import create_server
from shared.constants import CHUNK_SAMPLES, STREAM_RX
from shared.protocol import Flags, encode_frame

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_no_secret_patterns_in_repository() -> None:
    secret_re = re.compile(
        r"(AKIA[0-9A-Z]{16}|-----BEGIN (?:RSA|EC|OPENSSH) PRIVATE KEY-----|ghp_[A-Za-z0-9]{20,})"
    )
    for folder in ("client", "server", "shared", "scripts", ".factory"):
        for file in (REPO_ROOT / folder).rglob("*"):
            if file.is_file() and file.suffix in {".py", ".sh", ".md", ".css", ".yml", ".yaml"}:
                text = file.read_text(encoding="utf-8", errors="ignore")
                assert not secret_re.search(text), f"posible secreto detectado en {file}"


def test_no_set_markup_or_shell_true_in_application_code() -> None:
    for folder in ("client", "server", "shared"):
        for py in (REPO_ROOT / folder).rglob("*.py"):
            text = py.read_text(encoding="utf-8")
            assert "set_markup(" not in text, f"uso prohibido de set_markup en {py}"
            tree = ast.parse(text, filename=str(py))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    for kw in node.keywords:
                        if (
                            kw.arg == "shell"
                            and isinstance(kw.value, ast.Constant)
                            and kw.value.value is True
                        ):
                            raise AssertionError(f"shell=True detectado en {py}:{node.lineno}")


@pytest.mark.asyncio
async def test_operational_logs_never_contain_secret_or_transcript(
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret = "super-secret-security-test-token"
    caplog.set_level(logging.DEBUG)
    settings = ServerSettings(
        host="127.0.0.1",
        port=0,
        token=SecretStr(secret),
        vad="deterministic",
        stt="deterministic",
        translator="deterministic",
        tts="deterministic",
        ping_interval=None,
    )
    handle = await create_server(settings, HealthState())
    try:
        client = WSClient(
            WSClientSettings(
                host="127.0.0.1",
                port=handle.port,
                token=SecretStr(secret),
                vad="deterministic",
                stt="deterministic",
                translator="deterministic",
                tts="deterministic",
                ping_interval_s=None,
            )
        )
        await client.connect()
        assert secret not in client.uri
        client.send_frame(
            encode_frame(
                stream_id=STREAM_RX,
                sequence=0,
                flags=int(Flags.FINAL),
                pcm=b"\x20\x00" * CHUNK_SAMPLES,
            )
        )
        await asyncio.sleep(0.05)
        await client.close()
    finally:
        await handle.close()

    assert secret not in caplog.text
    # Verificar que DeterministicSTT frases conocidas no se fugaron a los logs operativos
    assert "Buenos días, ¿cómo estás hoy?" not in caplog.text
    assert "Nos vemos mañana" not in caplog.text


def test_config_rejects_remote_without_tls_and_token() -> None:
    with pytest.raises(ConfigError):
        load_settings(
            env={},
            overrides={"server": {"host": "10.0.0.5", "token": SecretStr("tok"), "secure": False}},
        )
    ok = load_settings(
        env={},
        overrides={"server": {"host": "10.0.0.5", "token": SecretStr("tok"), "secure": True}},
    )
    assert ok.server.use_tls is True
    assert uuid4().version == 4

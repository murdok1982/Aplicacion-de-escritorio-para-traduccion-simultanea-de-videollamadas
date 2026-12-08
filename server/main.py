"""Servidor WebSocket real de BabelPipe conectado a ``PipelineOrchestrator``.

Un único endpoint multiplexa frames PCM binarios y eventos JSON de control.
Toda entrada externa se valida en esta frontera: token Bearer (con soporte
opcional de query token solo si ``allow_query_token=True``), TLS obligatorio en
hosts remotos, esquemas Pydantic v2 para JSON y cabecera binaria canónica para
PCM. Cada frame PCM válido atraviesa ``SessionManager`` ->
``PipelineOrchestrator`` -> ``VAD -> STT -> LanguageIntel -> Translator -> TTS``
y emite subtítulos, traducciones, eventos ``duck``, anuncios ``tts_chunk``,
audio TTS binario y ``metrics`` de vuelta al cliente.
"""

from __future__ import annotations

import argparse
import asyncio
import functools
import hmac
import logging
import re
import ssl
from collections.abc import Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from time import monotonic
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from pydantic import BaseModel, SecretStr
from websockets.asyncio.server import Server as AsyncWSServer
from websockets.asyncio.server import ServerConnection
from websockets.asyncio.server import serve as ws_serve
from websockets.exceptions import ConnectionClosed

from shared.models import (
    AudioConfigMessage,
    ConfigMessage,
    ErrorMessage,
    PingMessage,
    PongMessage,
    PttMessage,
    ReadyMessage,
    ReconnectMessage,
    ResetMessage,
    parse_control_message,
)
from shared.protocol import AudioFrame, ProtocolError, decode_frame

from .config import ServerSettings
from .health import HealthApp, HealthState, make_health_app
from .pipeline.base import PipelineError
from .session import AdapterFactoryFn, ManagedSession, SessionManager

logger = logging.getLogger("babelpipe.server")
_BEARER_LOG_RE = re.compile(r"(Authorization:\s*Bearer\s+)\S+", re.IGNORECASE)


class _BearerRedactingFilter(logging.Filter):
    """Evita que logs DEBUG de ``websockets`` expongan tokens Bearer."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
        except Exception:
            rendered = str(record.msg)
        if "bearer" in rendered.lower():
            record.msg = _BEARER_LOG_RE.sub(r"\1***", rendered)
            record.args = ()
        return True


def _ensure_ws_log_redaction() -> None:
    for name in (
        "websockets",
        "websockets.client",
        "websockets.server",
        "websockets.asyncio.client",
        "websockets.asyncio.server",
    ):
        ws_logger = logging.getLogger(name)
        if not any(isinstance(f, _BearerRedactingFilter) for f in ws_logger.filters):
            ws_logger.addFilter(_BearerRedactingFilter())


_ensure_ws_log_redaction()

RATE_LIMIT_WINDOW_SECONDS = 1.0


@dataclass
class ServerContext:
    """Estado compartido del servidor: configuración, salud y ``SessionManager``."""

    settings: ServerSettings
    health: HealthState
    sessions: SessionManager


@dataclass
class ServerHandle:
    """Servidor WS y aplicación de salud ya arrancados."""

    server: AsyncWSServer
    health_app: HealthApp
    settings: ServerSettings
    health: HealthState
    sessions: SessionManager

    @property
    def port(self) -> int:
        """Puerto real del socket (útil cuando se pidió ``port=0``)."""
        sock = next(iter(self.server.sockets), None)
        if sock is None:
            return self.settings.port
        return int(sock.getsockname()[1])

    @property
    def health_port(self) -> int:
        return self.health_app.port

    async def close(self) -> None:
        """Detiene sesiones, health-check y cierra el WebSocket sin dejar puertos."""
        await self.sessions.close_all()
        self.health_app.stop()
        self.server.close()
        await self.server.wait_closed()


def _request_path(websocket: ServerConnection) -> str:
    req: Any = getattr(websocket, "request", None)
    if req is not None:
        path = getattr(req, "path", "")
        if isinstance(path, str):
            return path
    return ""


def _request_header(websocket: ServerConnection, name: str) -> str:
    req: Any = getattr(websocket, "request", None)
    if req is not None:
        headers = getattr(req, "headers", None)
        if headers is not None:
            val = headers.get(name, "")
            return str(val)
    return ""


def _authorized(websocket: ServerConnection, settings: ServerSettings) -> bool:
    """Comprueba ``Authorization: Bearer`` (y query ``?token=`` solo si se habilita)."""
    token: SecretStr | None = settings.token
    if token is None:
        return True

    expected = token.get_secret_value()
    candidates: list[str] = []
    header = _request_header(websocket, "Authorization")
    if header.lower().startswith("bearer "):
        candidates.append(header[7:].strip())

    if settings.allow_query_token:
        path = _request_path(websocket)
        query_tokens = parse_qs(urlsplit(path).query).get("token", [])
        if query_tokens:
            logger.warning("ws_query_token_deprecated")
            candidates.extend(query_tokens)

    return any(hmac.compare_digest(expected, candidate) for candidate in candidates)


def _send_error(session: ManagedSession, code: str, message: str) -> None:
    """Encola un ``error`` acotado y sin trazas de ejecución."""
    safe = " ".join(str(message).split())[:2000] or "error"
    session.emit(ErrorMessage(code=code, message=safe))


def _rate_limited(session: ManagedSession, settings: ServerSettings, now: float) -> bool:
    """Ventana deslizante de un segundo sobre el número de mensajes."""
    window = session.recent_messages
    while window and now - window[0] >= RATE_LIMIT_WINDOW_SECONDS:
        window.popleft()
    if len(window) >= settings.rate_limit_per_second:
        return True
    window.append(now)
    return False


async def _send_loop(websocket: ServerConnection, session: ManagedSession) -> None:
    """Único escritor del socket: conserva el orden FIFO de eventos y audio TTS."""
    try:
        while True:
            item = await session.outbound_queue.get()
            if item is None:
                return
            if isinstance(item, bytes):
                await websocket.send(item)
            elif isinstance(item, BaseModel):
                await websocket.send(item.model_dump_json())
    except ConnectionClosed:
        return


async def _handle_text(
    raw: str,
    websocket: ServerConnection,
    session: ManagedSession,
    ctx: ServerContext,
) -> None:
    try:
        message = parse_control_message(raw)
    except ValueError as exc:
        _send_error(session, "SCHEMA", str(exc))
        return

    if isinstance(message, ConfigMessage):
        try:
            accepted, models = await ctx.sessions.configure_session(session, message)
        except PipelineError as exc:
            _send_error(session, exc.code, exc.message)
            return
        if not accepted:
            _send_error(session, "SESSION_LIMIT", "max_sessions alcanzado")
            await websocket.close(code=1008, reason="SESSION_LIMIT")
            return
        session.emit(ReadyMessage(models=models, session_id=message.session_id))
    elif isinstance(message, PingMessage):
        session.emit(PongMessage(ts=message.ts))
    elif isinstance(message, ResetMessage):
        await ctx.sessions.reset_session(session, message.session_id)
    elif isinstance(message, ReconnectMessage):
        merged_seq = ctx.sessions.apply_reconnect(session, message)
        session.emit(
            ReconnectMessage(
                retry_after_ms=0,
                session_id=message.session_id,
                last_seq=merged_seq,
            )
        )
    elif isinstance(message, PttMessage):
        session.ptt_active = message.active
        if not message.active and session.orchestrator is not None:
            session.orchestrator.cancel_active_tts()
    elif isinstance(message, AudioConfigMessage):
        session.audio_configured = True
    else:
        _send_error(
            session,
            "SCHEMA",
            f"mensaje '{message.type}' no aceptado desde el cliente",
        )


async def _ensure_default_session(session: ManagedSession, ctx: ServerContext) -> bool:
    """Inicializa una sesión con los defaults del servidor si llegan frames sin Config."""
    if session.configured:
        return True
    default_cfg = ConfigMessage(
        session_id=session.session_id,
        mode="rx",
        source_lang=ctx.settings.source_lang,
        target_lang=ctx.settings.target_lang,
        vad=ctx.settings.vad,
        stt=ctx.settings.stt,
        translator=ctx.settings.translator,
        tts=ctx.settings.tts,
        audio_config=AudioConfigMessage(),
    )
    try:
        accepted, _models = await ctx.sessions.configure_session(session, default_cfg)
    except PipelineError as exc:
        _send_error(session, exc.code, exc.message)
        return False
    return accepted


async def _handle_binary(
    raw: bytes,
    session: ManagedSession,
    ctx: ServerContext,
) -> None:
    try:
        frame: AudioFrame = decode_frame(raw)
    except ProtocolError as exc:
        _send_error(session, exc.code, exc.message)
        return

    if not session.configured and not await _ensure_default_session(session, ctx):
        return
    ctx.sessions.accept_frame(session, frame)


async def connection_handler(
    websocket: ServerConnection,
    *,
    ctx: ServerContext,
) -> None:
    """Handler de conexión: autentica, arranca escritor FIFO y despacha frames."""
    request_path = _request_path(websocket)
    if urlsplit(request_path).path.rstrip("/") != ctx.settings.ws_path.rstrip("/"):
        await websocket.close(code=1008, reason="INVALID_PATH")
        return
    if not _authorized(websocket, ctx.settings):
        await websocket.close(code=1008, reason="AUTH_FAILED")
        return

    session = ManagedSession(session_id=uuid4())
    sender_task = asyncio.create_task(
        _send_loop(websocket, session),
        name=f"babelpipe-srv-send-{str(session.session_id)[:8]}",
    )
    try:
        async for raw in websocket:
            if _rate_limited(session, ctx.settings, monotonic()):
                _send_error(
                    session,
                    "RATE_LIMIT",
                    "demasiados mensajes por segundo",
                )
                continue
            if isinstance(raw, bytes):
                await _handle_binary(raw, session, ctx)
            else:
                await _handle_text(raw, websocket, session, ctx)
    except ConnectionClosed:
        logger.debug("conexión WS cerrada: %s", session.session_id)
    finally:
        await ctx.sessions.drop_session(session)
        session.emit(None)
        if not sender_task.done():
            with suppress(asyncio.CancelledError):
                await asyncio.wait_for(sender_task, timeout=2.0)
            if not sender_task.done():
                sender_task.cancel()
                await asyncio.gather(sender_task, return_exceptions=True)


def _build_ssl_context(settings: ServerSettings) -> ssl.SSLContext | None:
    if not settings.tls_certfile:
        return None
    ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ssl_ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ssl_ctx.load_cert_chain(certfile=settings.tls_certfile, keyfile=settings.tls_keyfile)
    return ssl_ctx


async def create_server(
    settings: ServerSettings | None = None,
    health: HealthState | None = None,
    *,
    adapter_factory: AdapterFactoryFn | None = None,
) -> ServerHandle:
    """Arranca WS y health-check; devuelve el handle con los puertos reales."""
    current_settings = settings if settings is not None else ServerSettings.from_env()
    current_health = health if health is not None else HealthState()
    session_manager = SessionManager(
        current_settings, current_health, adapter_factory=adapter_factory
    )
    ctx = ServerContext(
        settings=current_settings,
        health=current_health,
        sessions=session_manager,
    )
    handler = functools.partial(connection_handler, ctx=ctx)
    ssl_context = _build_ssl_context(current_settings)

    server = await ws_serve(
        handler,
        current_settings.host,
        current_settings.port,
        ping_interval=current_settings.ping_interval,
        max_size=current_settings.max_frame_bytes,
        ssl=ssl_context,
    )
    health_app = make_health_app(
        current_health,
        host=current_settings.health_host,
        port=current_settings.health_port,
    )
    try:
        health_app.start()
    except BaseException:
        server.close()
        await server.wait_closed()
        raise
    current_health.set_ready(True)
    return ServerHandle(
        server=server,
        health_app=health_app,
        settings=current_settings,
        health=current_health,
        sessions=session_manager,
    )


async def run_server(settings: ServerSettings | None = None) -> None:
    """Punto de entrada asíncrono: mantiene el servidor vivo hasta cancelación."""
    handle = await create_server(settings)
    scheme = "wss" if handle.settings.tls_certfile else "ws"
    logger.info(
        "BabelPipe WS en %s://%s:%d%s | health en http://%s:%d/healthz",
        scheme,
        handle.settings.host,
        handle.port,
        handle.settings.ws_path,
        handle.settings.health_host,
        handle.health_port,
    )
    try:
        await asyncio.Future()
    finally:
        await handle.close()


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="babelpipe-server", description="BabelPipe inference server"
    )
    parser.add_argument("--config", type=Path, default=None, help="Ruta a config.toml")
    parser.add_argument("--host", type=str, default=None, help="Host de escucha")
    parser.add_argument("--port", type=int, default=None, help="Puerto WebSocket")
    parser.add_argument("--vad", type=str, default=None, help="Adaptador VAD")
    parser.add_argument("--stt", type=str, default=None, help="Adaptador STT")
    parser.add_argument("--translator", type=str, default=None, help="Adaptador Translator")
    parser.add_argument("--tts", type=str, default=None, help="Adaptador TTS")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> None:
    """Entrada CLI registrada como ``babelpipe-server``."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    args = _parse_args(argv)
    config_path: Path | None = args.config
    if config_path is None and Path("config.toml").is_file():
        config_path = Path("config.toml")
    overrides = {
        "host": args.host,
        "port": args.port,
        "vad": args.vad,
        "stt": args.stt,
        "translator": args.translator,
        "tts": args.tts,
    }
    settings = ServerSettings.from_env(config_path=config_path, overrides=overrides)
    asyncio.run(run_server(settings))


if __name__ == "__main__":
    main()

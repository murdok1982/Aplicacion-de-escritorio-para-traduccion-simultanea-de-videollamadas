"""Gestión aislada de sesiones y orquestación de pipelines en el servidor (ADR-002 / REQ-10).

Cada ``session_id`` (UUID4) posee su propio :class:`PipelineOrchestrator`, sus
propias colas acotadas, su par de idiomas, su estado VAD/STT/MT/TTS y sus
contadores de secuencia por ``stream_id``. Queda estrictamente prohibido
compartir buffers PCM o contexto conversacional entre sesiones.
"""

from __future__ import annotations

import asyncio
import logging
from collections import OrderedDict, deque
from collections.abc import AsyncIterator, Callable
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from pydantic import BaseModel

from shared.constants import CHUNK_MS, STREAM_RX, STREAM_TX
from shared.models import (
    ConfigMessage,
    DuckMessage,
    ErrorMessage,
    MetricsMessage,
    ReconnectMessage,
    StreamName,
    SubtitleMessage,
    TranslatedMessage,
    TtsChunkMessage,
)
from shared.protocol import AudioFrame, encode_frame

from .config import ServerSettings
from .health import HealthState
from .pipeline.base import AudioChunk, PipelineError
from .pipeline.factory import PipelineAdapters, build_pipeline_adapters
from .pipeline.language_intel import GlossaryProfile, LanguageIntelEngine
from .pipeline.orchestrator import PipelineEvent, PipelineOrchestrator

logger = logging.getLogger("babelpipe.server.session")

_MAX_RESUME_DEDUP_ENTRIES = 256
_STOP_TIMEOUT_S = 5.0


@dataclass
class ManagedSession:
    """Estado completamente aislado de una sesión WebSocket."""

    session_id: UUID
    mode: StreamName = "rx"
    source_lang: str = "en"
    target_lang: str = "es"
    configured: bool = False
    audio_configured: bool = False
    ptt_active: bool = False
    frames_received: int = 0
    frames_processed: int = 0
    frames_duplicate: int = 0
    frames_dropped_overrun: int = 0
    last_seq: dict[int, int] = field(default_factory=dict)
    recent_messages: deque[float] = field(default_factory=deque)
    models: tuple[str, ...] = ()
    tts_seq: int = 0
    active_clause_id: int | None = None

    inbound_queue: asyncio.Queue[AudioChunk | None] = field(
        default_factory=lambda: asyncio.Queue(maxsize=50)
    )
    outbound_queue: asyncio.Queue[BaseModel | bytes | None] = field(
        default_factory=asyncio.Queue
    )
    orchestrator: PipelineOrchestrator | None = None
    pipeline_task: asyncio.Task[None] | None = None
    _closed: bool = False

    def emit(self, message: BaseModel | bytes | None) -> None:
        """Publica en la cola FIFO de salida de esta sesión sin bloquear."""
        self.outbound_queue.put_nowait(message)

    def enqueue_chunk(self, chunk: AudioChunk, *, queue_maxsize: int) -> bool:
        """Encola un ``AudioChunk`` sin bloquear; descarta el más antiguo si se llena."""
        if self._closed:
            return False
        if self.inbound_queue.maxsize != queue_maxsize:
            self.inbound_queue = asyncio.Queue(maxsize=queue_maxsize)
        try:
            self.inbound_queue.put_nowait(chunk)
            return True
        except asyncio.QueueFull:
            with suppress(asyncio.QueueEmpty):
                self.inbound_queue.get_nowait()
            self.frames_dropped_overrun += 1
            self.inbound_queue.put_nowait(chunk)
            self.emit(
                ErrorMessage(
                    code="OVERRUN",
                    message=(
                        f"cola de entrada llena ({queue_maxsize}); "
                        "se descartó el chunk más antiguo"
                    ),
                )
            )
            return False

    async def chunk_stream(self) -> AsyncIterator[AudioChunk]:
        """Iterador asíncrono que alimenta al ``PipelineOrchestrator``."""
        while True:
            item = await self.inbound_queue.get()
            if item is None:
                return
            self.frames_processed += 1
            yield item

    def signal_end(self) -> None:
        """Señala fin de entrada de audio sin bloquear."""
        try:
            self.inbound_queue.put_nowait(None)
        except asyncio.QueueFull:
            while True:
                try:
                    self.inbound_queue.get_nowait()
                except asyncio.QueueEmpty:
                    break
            with suppress(asyncio.QueueFull):
                self.inbound_queue.put_nowait(None)

    def clear_buffers(self) -> None:
        """Vacía todas las colas y libera buffers PCM/texto de la sesión."""
        self._closed = True
        while True:
            try:
                self.inbound_queue.get_nowait()
            except asyncio.QueueEmpty:
                break
        while True:
            try:
                self.outbound_queue.get_nowait()
            except asyncio.QueueEmpty:
                break
        self.recent_messages.clear()

    async def stop_pipeline(self, *, flush: bool = False) -> None:
        """Detiene el orquestador de la sesión y limpia colas/tareas."""
        task = self.pipeline_task
        orch = self.orchestrator
        if flush and task is not None and not task.done():
            self.signal_end()
            with suppress(TimeoutError):
                await asyncio.wait_for(task, timeout=_STOP_TIMEOUT_S)
        if orch is not None:
            await orch.cancel()
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self.pipeline_task = None
        if orch is not None:
            orch.language_intel.reset()
        self.orchestrator = None


AdapterFactoryFn = Callable[[ConfigMessage, ServerSettings], PipelineAdapters]


def default_adapter_factory(
    config: ConfigMessage, settings: ServerSettings
) -> PipelineAdapters:
    """Construye los adaptadores desde ``ConfigMessage`` y ``ServerSettings``."""
    return build_pipeline_adapters(
        vad_name=config.vad,
        stt_name=config.stt,
        translator_name=config.translator,
        tts_name=config.tts,
        source_lang=config.source_lang,
        target_lang=config.target_lang,
        stt_path=settings.stt_path,
        translator_path=settings.translator_path,
        tts_path=settings.tts_path,
        llm_base_url=settings.llm_base_url,
        llm_model=settings.llm_model,
        llm_api_key=settings.llm_api_key,
        llm_allowed_hosts=settings.llm_allowed_hosts,
    )


class SessionManager:
    """Coordina sesiones activas aisladas y conserva dedup mínimo para reconexión."""

    def __init__(
        self,
        settings: ServerSettings,
        health: HealthState,
        *,
        adapter_factory: AdapterFactoryFn | None = None,
        glossary: GlossaryProfile | None = None,
    ) -> None:
        self.settings = settings
        self.health = health
        self._adapter_factory: AdapterFactoryFn = (
            adapter_factory if adapter_factory is not None else default_adapter_factory
        )
        self._glossary = glossary
        self._sessions: dict[UUID, ManagedSession] = {}
        self._resume_dedup: OrderedDict[UUID, dict[int, int]] = OrderedDict()

    @property
    def active_count(self) -> int:
        return len(self._sessions)

    def get(self, session_id: UUID) -> ManagedSession | None:
        return self._sessions.get(session_id)

    async def configure_session(
        self,
        session: ManagedSession,
        config: ConfigMessage,
    ) -> tuple[bool, list[str]]:
        """Registra/reconfigura la sesión y arranca su ``PipelineOrchestrator`` aislado.

        Devuelve ``(True, models)`` si tuvo éxito o ``(False, [])`` si alcanzó
        ``max_sessions``. Lanza :class:`PipelineError` si falta algún modelo.
        """
        old_id = session.session_id
        new_id = config.session_id
        was_registered = self._sessions.get(old_id) is session

        if new_id != old_id or not was_registered:
            if was_registered:
                self._sessions.pop(old_id, None)
            if new_id not in self._sessions and len(self._sessions) >= self.settings.max_sessions:
                return False, []
            previous = self._sessions.get(new_id)
            if previous is not None and previous is not session:
                await previous.stop_pipeline(flush=False)
                previous.clear_buffers()
                session.last_seq.update(previous.last_seq)
            elif new_id in self._resume_dedup:
                for stream_id, seq in self._resume_dedup[new_id].items():
                    session.last_seq[stream_id] = max(session.last_seq.get(stream_id, -1), seq)
            self._sessions[new_id] = session

        # Detener pipeline previo de esta conexión si lo hubiera antes de reconstruir.
        await session.stop_pipeline(flush=False)
        session._closed = False
        session.inbound_queue = asyncio.Queue(maxsize=self.settings.queue_maxsize)

        adapters = self._adapter_factory(config, self.settings)
        language_intel = LanguageIntelEngine(self._glossary)
        orchestrator = PipelineOrchestrator(
            vad=adapters.vad,
            stt=adapters.stt,
            translator=adapters.translator,
            tts=adapters.tts,
            queue_maxsize=self.settings.queue_maxsize,
            network_rtt_ms=self.settings.network_rtt_ms,
            language_intel=language_intel,
        )

        session.session_id = new_id
        session.mode = config.mode
        session.source_lang = config.source_lang
        session.target_lang = config.target_lang
        session.configured = True
        session.models = adapters.models
        session.orchestrator = orchestrator
        session.active_clause_id = None
        session.pipeline_task = asyncio.create_task(
            self._run_session_pipeline(session, orchestrator),
            name=f"babelpipe-srv-session-{str(new_id)[:8]}",
        )

        self.health.set_active_sessions(len(self._sessions))
        self.health.set_models(list(adapters.models))
        return True, list(adapters.models)

    async def reset_session(self, session: ManagedSession, target_id: UUID | None = None) -> None:
        """Reinicia una sesión existente y limpia sus contadores/buffers."""
        target = self._sessions.get(target_id) if target_id is not None else session
        if target is None:
            target = session
        if target.orchestrator is not None:
            await target.orchestrator.reset()
        target.last_seq.clear()
        target.frames_received = 0
        target.frames_processed = 0
        target.frames_duplicate = 0
        target.frames_dropped_overrun = 0
        target.tts_seq = 0
        target.active_clause_id = None
        self._resume_dedup.pop(target.session_id, None)

    def apply_reconnect(self, session: ManagedSession, msg: ReconnectMessage) -> int:
        """Sincroniza ``last_seq`` tras reconexión sin borrar la dedup de la sesión."""
        saved = self._resume_dedup.get(msg.session_id)
        stream_id = STREAM_RX if session.mode == "rx" else STREAM_TX
        if saved:
            for sid, seq in saved.items():
                session.last_seq[sid] = max(session.last_seq.get(sid, -1), seq)
        current = session.last_seq.get(stream_id, -1)
        merged = max(current, msg.last_seq)
        session.last_seq[stream_id] = merged
        return merged

    def accept_frame(self, session: ManagedSession, frame: AudioFrame) -> bool:
        """Deduplica por ``(stream_id, sequence)`` y encola el chunk en el pipeline."""
        session.frames_received += 1
        last = session.last_seq.get(frame.stream_id)
        if last is not None and frame.sequence <= last:
            session.frames_duplicate += 1
            return False
        session.last_seq[frame.stream_id] = frame.sequence

        chunk = AudioChunk(
            pcm=frame.pcm,
            sequence=frame.sequence,
            timestamp_ms=frame.sequence * CHUNK_MS,
            is_final=frame.is_final,
        )
        return session.enqueue_chunk(chunk, queue_maxsize=self.settings.queue_maxsize)

    async def drop_session(self, session: ManagedSession) -> None:
        """Cancela tareas, vacía buffers y conserva dedup mínimo para reconexión."""
        await session.stop_pipeline(flush=True)
        if session.last_seq:
            self._resume_dedup[session.session_id] = dict(session.last_seq)
            self._resume_dedup.move_to_end(session.session_id)
            while len(self._resume_dedup) > _MAX_RESUME_DEDUP_ENTRIES:
                self._resume_dedup.popitem(last=False)
        session.clear_buffers()
        if self._sessions.get(session.session_id) is session:
            self._sessions.pop(session.session_id, None)
            self.health.set_active_sessions(len(self._sessions))

    async def close_all(self) -> None:
        """Detiene y limpia todas las sesiones activas al apagar el servidor."""
        for session in list(self._sessions.values()):
            await session.stop_pipeline(flush=False)
            session.clear_buffers()
        self._sessions.clear()
        self.health.set_active_sessions(0)

    async def _run_session_pipeline(
        self, session: ManagedSession, orchestrator: PipelineOrchestrator
    ) -> None:
        """Bombea eventos del ``PipelineOrchestrator`` hacia la cola FIFO del socket."""
        try:
            async for event in orchestrator.process_session(
                session.session_id,
                session.source_lang,
                session.target_lang,
                session.chunk_stream(),
                stream_mode=session.mode,
            ):
                self._dispatch_pipeline_event(session, event)
        except asyncio.CancelledError:
            raise
        except PipelineError as exc:
            session.emit(ErrorMessage(code=exc.code, message=exc.message))
        except Exception:
            logger.exception(
                "session_pipeline_error", extra={"session_id": str(session.session_id)}
            )
            session.emit(
                ErrorMessage(code="MODEL_ERROR", message="fallo interno en el pipeline")
            )

    def _dispatch_pipeline_event(self, session: ManagedSession, event: PipelineEvent) -> None:
        """Traduce cada ``PipelineEvent`` a mensajes Pydantic / frames binarios."""
        payload: Any = event.payload
        if event.kind == "subtitle":
            session.emit(
                SubtitleMessage(
                    session_id=session.session_id,
                    stream=payload.get("stream", session.mode),
                    text=str(payload["text"]),
                    is_final=bool(payload["is_final"]),
                    latency_ms=int(payload.get("latency_ms", 0)),
                    clause_id=payload.get("clause_id"),
                )
            )
        elif event.kind == "translated":
            session.active_clause_id = payload.get("clause_id")
            session.emit(
                TranslatedMessage(
                    text=str(payload["text"]),
                    is_final=bool(payload["is_final"]),
                    lang=str(payload["lang"]),
                    clause_id=payload.get("clause_id"),
                )
            )
        elif event.kind == "duck":
            if payload.get("action") == "start":
                session.active_clause_id = payload.get("clause_id")
            session.emit(
                DuckMessage(
                    action=payload["action"],
                    stream=payload.get("stream", session.mode),
                    clause_id=payload.get("clause_id"),
                )
            )
        elif event.kind == "tts_audio":
            seq = session.tts_seq
            session.tts_seq = (session.tts_seq + 1) & 0xFFFFFFFF
            stream_id = STREAM_RX if session.mode == "rx" else STREAM_TX
            session.emit(
                TtsChunkMessage(
                    seq=seq,
                    duration_ms=CHUNK_MS,
                    stream=session.mode,
                    clause_id=session.active_clause_id,
                )
            )
            session.emit(encode_frame(stream_id=stream_id, sequence=seq, pcm=bytes(payload)))
        elif event.kind == "metrics":
            session.emit(
                MetricsMessage(
                    session_id=session.session_id,
                    clause_id=int(payload["clause_id"]),
                    capture_ms=float(payload["capture_ms"]),
                    vad_ms=float(payload["vad_ms"]),
                    stt_ms=float(payload["stt_ms"]),
                    translate_ms=float(payload["translate_ms"]),
                    tts_ms=float(payload["tts_ms"]),
                    network_ms=float(payload["network_ms"]),
                    render_ms=float(payload["render_ms"]),
                    total_ms=float(payload["total_ms"]),
                )
            )
        elif event.kind == "error":
            session.emit(
                ErrorMessage(
                    code=str(payload["code"]),
                    message=str(payload["message"]),
                )
            )

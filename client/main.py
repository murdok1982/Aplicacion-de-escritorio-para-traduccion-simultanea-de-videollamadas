"""Orquestador del modo vídeo (YouTube/VLC) de BabelPipe (TASK-017 / REQ-05).

Contrato (SPEC.md AC-08 / AC-09, ARCHITECTURE.md §2.1, §4.3 y §7 ADR-002):

* El audio multimedia se enruta a ``Translator_Rx_Sink``. El monitor de ese sink
  se captura a 48 kHz (``pcm_s16le``) y se entrega a :class:`RxStream`, que lo
  resamplea a 16 kHz y lo envía por el WebSocket al servidor de inferencia.
* Los eventos ``subtitle`` y ``translated`` se normalizan en :class:`SubtitleEvent`
  y se publican al callback ``on_subtitle`` (que TASK-018 conectará al overlay
  GTK; este módulo no importa GTK). Los eventos ``duck`` gobiernan el estado del
  :class:`~client.audio.ducking.DuckingMixer`.
* El TTS recibido se resamplea a 48 kHz y se mezcla con el original del monitor
  mediante el mezclador con ducking; la salida se escribe en el sink físico con
  ``transport.write_physical_sink_48k()``. El ducking se mantiene activo hasta
  que se han renderizado todos los chunks TTS de la cláusula, aunque el evento
  ``duck stop`` llegue antes de que el último chunk entre en la cola.
* :meth:`VideoModeOrchestrator.run` es asíncrona y se detiene de forma limpia con
  un :class:`asyncio.Event` (:meth:`VideoModeOrchestrator.stop`). :meth:`cleanup`
  descarga el grafo con ``PipeWireGraph.destroy_all()``.

La frontera de transporte es :class:`~client.audio.transport.AudioTransport`:
su lectura de monitor es el límite del grafo en modo vídeo. En producción
:class:`PipeWireRxMonitor` usa ``pw-record --target <rx_sink>.monitor`` para
capturar exactamente ese nodo; en tests se inyecta un transporte determinista.
No hay mocks en esta ruta de producción.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import inspect
import json
import logging
import math
import os
import platform
import re
import signal
import statistics
import time
import tracemalloc
import urllib.request
from collections.abc import Awaitable, Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal, cast

import numpy as np
from numpy.typing import NDArray
from pydantic import BaseModel, ConfigDict, Field, field_validator

from client.audio.backend import PipeWireBackend
from client.audio.ducking import (
    DEFAULT_DUCK_LEVEL,
    DEFAULT_RAMP_MS,
    DUCK_LEVEL_MAX,
    DUCK_LEVEL_MIN,
    DuckingMixer,
)
from client.audio.pipewire_graph import RX_SINK_NAME, PipeWireGraph
from client.audio.ptt import PushToTalk
from client.audio.resampler import resample_to_48k
from client.audio.transport import (
    AudioProcess,
    AudioTransport,
    PipeWireAudioTransport,
    ProcessRunner,
    SubprocessProcessRunner,
    TransportError,
)
from client.call_mode import (
    CallAudioSettings,
    CallModeSettings,
    CallPipelineSettings,
    run_call_mode,
)
from client.config import (
    ClientSettings,
    ConfigError,
    discover_config_path,
    load_settings,
)
from client.net.stream import RxStream
from client.net.ws_client import WSClient, WSClientSettings
from client.overlay.subtitle_window import PrivacyIndicator, SubtitleOverlay
from client.state import AppState
from client.ui.control_panel import ControlPanel
from shared.constants import CHUNK_MS, PIPEWIRE_SAMPLE_RATE, SAMPLE_RATE, STREAM_RX
from shared.models import (
    DuckMessage,
    ErrorMessage,
    SubtitleMessage,
    TranslatedMessage,
    TtsChunkMessage,
)
from shared.protocol import AudioFrame

logger = logging.getLogger("babelpipe.client.video")

CAPTURE_SAMPLES: int = PIPEWIRE_SAMPLE_RATE * CHUNK_MS // 1000
"""Un chunk canónico de 20 ms a 48 kHz (960 muestras)."""

_VOICE_RMS_THRESHOLD: float = 100.0
"""RMS en LSB a partir del cual se considera que el instante contiene voz."""

_DUCK_RELEASE_GRACE_S: float = 0.5
"""Tiempo máximo que se mantiene el ducking si no llega ningún chunk TTS."""

_NODE_NAME_RE = re.compile(r"[A-Za-z0-9_.-]{1,128}\Z")
_END = object()
_STOP_TIMEOUT_S = 5.0
_MONITOR_MAX_SAMPLES = PIPEWIRE_SAMPLE_RATE


class VideoAudioSettings(BaseModel):
    """Parámetros de audio del modo vídeo, validados en la frontera."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    duck_level: float = Field(default=DEFAULT_DUCK_LEVEL, ge=DUCK_LEVEL_MIN, le=DUCK_LEVEL_MAX)
    ramp_ms: float = Field(default=DEFAULT_RAMP_MS, gt=0.0, le=1000.0)
    rx_sink: str = Field(default=RX_SINK_NAME, min_length=1, max_length=128)

    @field_validator("rx_sink")
    @classmethod
    def _validate_sink(cls, value: str) -> str:
        if _NODE_NAME_RE.fullmatch(value) is None:
            raise ValueError("rx_sink contiene caracteres no permitidos")
        return value


class VideoPipelineSettings(BaseModel):
    """Idiomas y componentes negociados con el servidor de inferencia."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    source_lang: str = Field(default="en", min_length=2, max_length=10)
    target_lang: str = Field(default="es", min_length=2, max_length=10)
    vad: str = Field(default="mock-vad", min_length=1, max_length=64)
    stt: str = Field(default="mock-stt", min_length=1, max_length=64)
    translator: str = Field(default="mock-translator", min_length=1, max_length=64)
    tts: str = Field(default="mock-tts", min_length=1, max_length=64)


class VideoModeSettings(BaseModel):
    """Configuración estricta del orquestador de modo vídeo."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    audio: VideoAudioSettings = Field(default_factory=VideoAudioSettings)
    pipeline: VideoPipelineSettings = Field(default_factory=VideoPipelineSettings)
    capture_samples: int = Field(default=CAPTURE_SAMPLES, ge=1, le=_MONITOR_MAX_SAMPLES)
    queue_maxsize: int = Field(default=50, ge=1, le=10_000)
    create_rx_sink: bool = True


@dataclass(frozen=True, slots=True)
class SubtitleEvent:
    """Subtítulo normalizado para el overlay (texto ya escapado por GTK)."""

    text: str
    is_final: bool
    lang: str
    kind: Literal["subtitle", "translated"]
    latency_ms: int | None = None


@dataclass(slots=True)
class VideoModeMetrics:
    """Instantánea de contadores observables del modo vídeo."""

    chunks: int = 0
    subtitles: int = 0
    translated: int = 0
    duck_starts: int = 0
    duck_stops: int = 0
    tts_chunks: int = 0
    tts_samples: int = 0
    rendered_chunks: int = 0
    tts_rendered_chunks: int = 0
    errors: int = 0
    tts_latency_ms: float = 0.0

    def __getitem__(self, key: str) -> float:
        """Acceso tipo dict para informes y tests."""
        return float(getattr(self, key))


SubtitleCallback = Callable[[SubtitleEvent], None | Awaitable[None]]
MixedCallback = Callable[[bytes, int, bool], None | Awaitable[None]]
MonitorReader = Callable[[int], NDArray[np.int16]]
Clock = Callable[[], float]


class PipeWireRxMonitor:
    """Captura real del monitor de ``Translator_Rx_Sink`` con ``pw-record``.

    Es la implementación de producción del lector de monitor: no ejecuta shells,
    no usa ``sudo`` y delega la creación del proceso en el ``ProcessRunner``
    inyectable (el mismo que usan los tests de transporte para prohibir
    comandos reales).
    """

    def __init__(self, sink_name: str = RX_SINK_NAME, runner: ProcessRunner | None = None) -> None:
        if not isinstance(sink_name, str) or _NODE_NAME_RE.fullmatch(sink_name) is None:
            raise ValueError("sink_name contiene caracteres no permitidos")
        self.sink_name = sink_name
        self._runner: ProcessRunner = runner if runner is not None else SubprocessProcessRunner()
        self._process: AudioProcess | None = None
        self._running = False

    @property
    def is_running(self) -> bool:
        return self._running

    def start(self) -> None:
        """Abre ``pw-record`` sobre ``<rx_sink>.monitor`` (idempotente)."""
        if self._running:
            return
        try:
            self._process = self._runner.spawn(
                (
                    "pw-record",
                    "--format=s16",
                    f"--rate={PIPEWIRE_SAMPLE_RATE}",
                    "--channels=1",
                    "--target",
                    f"{self.sink_name}.monitor",
                )
            )
        except TransportError:
            self._process = None
            raise
        self._running = True

    def __call__(self, num_samples: int) -> NDArray[np.int16]:
        """Lee ``num_samples`` int16 LE del monitor (bloquea hasta completar)."""
        if isinstance(num_samples, bool) or not isinstance(num_samples, int):
            raise ValueError("num_samples debe ser int")
        if not 0 < num_samples <= _MONITOR_MAX_SAMPLES:
            raise ValueError(f"num_samples fuera de rango: {num_samples}")
        if not self._running or self._process is None or self._process.stdout is None:
            raise TransportError("el monitor del Rx no está iniciado; llame a start()")
        remaining = num_samples * 2
        parts: list[bytes] = []
        while remaining > 0:
            part = self._process.stdout.read(remaining)
            if not part:
                raise TransportError("el flujo del monitor de Translator_Rx_Sink terminó")
            parts.append(part)
            remaining -= len(part)
        return np.frombuffer(b"".join(parts), dtype="<i2").copy()

    def stop(self) -> None:
        """Cierra el proceso de captura; idempotente y seguro tras señal."""
        if not self._running:
            return
        self._running = False
        process = self._process
        if process is None:
            return
        if process.stdin is not None:
            with suppress(OSError):
                process.stdin.close()
        with suppress(OSError):
            process.terminate()
        if isinstance(self._runner, SubprocessProcessRunner):
            self._runner.wait(process)
        else:
            with suppress(OSError):
                process.wait(timeout=_STOP_TIMEOUT_S)
        self._process = None


def _rms_int16(samples: NDArray[np.int16]) -> float:
    """RMS en LSB int16 de un bloque PCM, para marcar el instante de voz."""
    if samples.size == 0:
        return 0.0
    values = samples.astype(np.float64)
    return float(math.sqrt(float(np.mean(np.square(values)))))


async def _invoke(callback: Callable[..., Any], *args: Any) -> None:
    """Invoca un callback síncrono o asíncrono sin bloquear el event loop."""
    result = callback(*args)
    if result is not None and inspect.isawaitable(result):
        await result


async def _consume(result: Awaitable[None]) -> None:
    """Envuelve el awaitable devuelto por un callback en una tarea controlada."""
    await result


class VideoModeOrchestrator:
    """Integra monitor Rx → WS → ducking → sink físico → callback de subtítulos."""

    def __init__(
        self,
        settings: VideoModeSettings,
        transport: AudioTransport,
        ws_client: WSClient,
        *,
        on_subtitle: SubtitleCallback | None = None,
        on_mixed: MixedCallback | None = None,
        graph: PipeWireGraph | None = None,
        monitor: MonitorReader | None = None,
        clock: Clock = time.monotonic,
    ) -> None:
        if not isinstance(settings, VideoModeSettings):
            raise ValueError("settings debe ser VideoModeSettings")
        if not isinstance(transport, AudioTransport):
            raise ValueError("transport debe ser una implementación de AudioTransport")
        if not isinstance(ws_client, WSClient):
            raise ValueError("ws_client debe ser un WSClient")
        if on_subtitle is not None and not callable(on_subtitle):
            raise ValueError("on_subtitle debe ser invocable o None")
        if on_mixed is not None and not callable(on_mixed):
            raise ValueError("on_mixed debe ser invocable o None")
        if not callable(clock):
            raise ValueError("clock debe ser invocable")

        self.settings = settings
        self._transport = transport
        self._ws_client = ws_client
        self._on_subtitle_callback = on_subtitle
        self._on_mixed_callback = on_mixed
        self._graph = graph if graph is not None else PipeWireGraph()
        self._monitor = (
            monitor
            if monitor is not None
            else cast("MonitorReader", transport.read_physical_sink_monitor_48k)
        )
        monitor_start = getattr(self._monitor, "start", None)
        monitor_stop = getattr(self._monitor, "stop", None)
        self._monitor_start = (
            cast("Callable[[], None]", monitor_start) if callable(monitor_start) else None
        )
        self._monitor_stop = (
            cast("Callable[[], None]", monitor_stop) if callable(monitor_stop) else None
        )
        self._clock = clock
        self._mixer = DuckingMixer(
            duck_level=settings.audio.duck_level, ramp_ms=settings.audio.ramp_ms
        )
        self._original_queue: asyncio.Queue[bytes | object] = asyncio.Queue(
            maxsize=settings.queue_maxsize
        )
        self._tts_queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=settings.queue_maxsize)
        self._stop = asyncio.Event()
        self._running = False
        self._monitor_started = False
        self._transport_started = False
        self._ducking = False
        self._duck_release_pending = False
        self._duck_stop_at: float | None = None
        self._tts_announced_for_clause = 0
        self._tts_rendered_for_clause = 0
        self._last_voice_ts: float | None = None
        self._metrics = VideoModeMetrics()
        self._tts_tasks: set[asyncio.Task[None]] = set()
        self._callback_tasks: set[asyncio.Task[None]] = set()

    @property
    def mixer(self) -> DuckingMixer:
        """Mezclador usado por el render (permite inspeccionar la ganancia)."""
        return self._mixer

    @property
    def metrics(self) -> VideoModeMetrics:
        """Copia de los contadores, legible mientras el stream está activo."""
        return replace(self._metrics)

    @property
    def is_running(self) -> bool:
        return self._running

    def stop(self) -> None:
        """Solicita la parada limpia mediante el ``asyncio.Event`` interno."""
        self._stop.set()
        if not self._original_queue.full():
            self._original_queue.put_nowait(_END)

    def cleanup(self) -> None:
        """Descarga los módulos creados por esta sesión (idempotente)."""
        self._graph.destroy_all()

    async def run(self) -> None:
        """Ejecuta captura, stream Rx y render hasta :meth:`stop` o error."""
        if self._running:
            raise RuntimeError("VideoModeOrchestrator.run ya está en ejecución")
        self._running = True
        self._stop.clear()
        self._ducking = False
        self._duck_release_pending = False
        self._duck_stop_at = None
        self._tts_announced_for_clause = 0
        self._tts_rendered_for_clause = 0
        self._last_voice_ts = None
        self._mixer.reset()

        rx = RxStream(
            source_rate=PIPEWIRE_SAMPLE_RATE,
            queue_maxsize=self.settings.queue_maxsize,
            on_subtitle=self._on_subtitle,
            on_translated=self._on_translated,
            on_duck=self._on_duck,
            on_tts_chunk=self._on_tts_chunk,
            on_error=self._on_error,
        )
        previous_audio = self._ws_client.on_audio_frame

        def _on_audio(frame: AudioFrame) -> None:
            if frame.stream_id == STREAM_RX:
                task = asyncio.create_task(self._on_tts_frame(frame), name="babelpipe-video-tts")
                self._tts_tasks.add(task)
                task.add_done_callback(self._tts_tasks.discard)

        self._ws_client.on_audio_frame = _on_audio

        tasks: list[asyncio.Task[Any]] = []
        try:
            if self.settings.create_rx_sink:
                await asyncio.to_thread(self._graph.create_rx_sink)
            self._transport.start()
            self._transport_started = True
            if self._monitor_start is not None:
                await asyncio.to_thread(self._monitor_start)
                self._monitor_started = True
            await self._ws_client.connect()

            tasks = [
                asyncio.create_task(rx.run(self._ws_client), name="babelpipe-video-rx"),
                asyncio.create_task(self._capture_loop(rx), name="babelpipe-video-capture"),
                asyncio.create_task(self._render_loop(), name="babelpipe-video-render"),
                asyncio.create_task(self._stop.wait(), name="babelpipe-video-stopper"),
            ]
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                if task is not tasks[3] and not task.cancelled():
                    exc = task.exception()
                    if exc is not None:
                        raise exc
        finally:
            self._stop.set()
            for task in tasks:
                task.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            for task in tuple(self._tts_tasks):
                task.cancel()
            if self._tts_tasks:
                await asyncio.gather(*tuple(self._tts_tasks), return_exceptions=True)
            self._tts_tasks.clear()
            for task in tuple(self._callback_tasks):
                task.cancel()
            if self._callback_tasks:
                await asyncio.gather(*tuple(self._callback_tasks), return_exceptions=True)
            self._callback_tasks.clear()
            self._ws_client.on_audio_frame = previous_audio
            if self._transport_started:
                self._transport.stop()
                self._transport_started = False
            if self._monitor_started and self._monitor_stop is not None:
                await asyncio.to_thread(self._monitor_stop)
                self._monitor_started = False
            self._running = False
            logger.info(
                "video_mode_stopped",
                extra={
                    "chunks": self._metrics.chunks,
                    "rendered": self._metrics.rendered_chunks,
                    "tts_chunks": self._metrics.tts_chunks,
                    "errors": self._metrics.errors,
                },
            )

    # ------------------------------------------------------------------ bucles

    async def _capture_loop(self, rx: RxStream) -> None:
        """Lee el monitor a 48 kHz y alimenta RxStream y el mezclador."""
        while not self._stop.is_set():
            samples = await asyncio.to_thread(self._monitor, self.settings.capture_samples)
            if not self._ducking and _rms_int16(samples) > _VOICE_RMS_THRESHOLD:
                # Se congela en cuanto arranca el doblaje para que la latencia
                # incluya la pausa del VAD y no el tono de cola posterior.
                self._last_voice_ts = self._clock()
            await rx.push_async(samples)
            self._metrics.chunks += 1
            original = samples.astype("<i2", copy=False).tobytes()
            try:
                self._original_queue.put_nowait(original)
            except asyncio.QueueFull:
                with suppress(asyncio.QueueEmpty):
                    self._original_queue.get_nowait()
                self._original_queue.put_nowait(original)

    async def _render_loop(self) -> None:
        """Mezcla original + TTS con ducking y escribe en el sink físico."""
        index = 0
        while not self._stop.is_set():
            item = await self._original_queue.get()
            if item is _END:
                return
            original = cast("bytes", item)
            tts = b""
            had_tts = False
            try:
                tts = self._tts_queue.get_nowait()
                had_tts = True
            except asyncio.QueueEmpty:
                pass

            mixed = await asyncio.to_thread(
                self._mixer.process,
                original,
                tts,
                ducking_active=self._ducking,
            )
            if not isinstance(mixed, bytes):
                mixed = np.asarray(mixed, dtype="<i2").tobytes()
            written = await asyncio.to_thread(self._transport.write_physical_sink_48k, mixed)
            self._metrics.rendered_chunks += 1
            if had_tts:
                # `duck stop` puede adelantarse a los frames TTS: el doblaje
                # sigue con el original atenuado hasta que todos los chunks
                # anunciados hayan sido renderizados.
                self._ducking = True
                self._metrics.tts_rendered_chunks += 1
                self._tts_rendered_for_clause += 1
            if self._duck_release_pending and self._tts_queue.empty():
                grace_expired = (
                    self._duck_stop_at is not None
                    and self._clock() - self._duck_stop_at >= _DUCK_RELEASE_GRACE_S
                )
                if (
                    self._tts_rendered_for_clause >= self._tts_announced_for_clause
                    or grace_expired
                ):
                    self._ducking = False
            if self._on_mixed_callback is not None:
                task = asyncio.create_task(
                    _invoke(self._on_mixed_callback, mixed, index, had_tts),
                    name="babelpipe-video-mixed-cb",
                )
                self._callback_tasks.add(task)
                task.add_done_callback(self._callback_tasks.discard)
            expected = len(mixed) // 2
            if written != expected:
                logger.warning(
                    "sink_short_write", extra={"written": written, "expected": expected}
                )
            index += 1

    async def _on_tts_frame(self, frame: AudioFrame) -> None:
        """Resamplea un chunk TTS a 48 kHz y lo encola para el render."""
        pcm48 = cast(
            "NDArray[np.int16]",
            await asyncio.to_thread(
                resample_to_48k, frame.pcm, SAMPLE_RATE, dtype=np.int16
            ),
        )
        try:
            self._tts_queue.put_nowait(pcm48.tobytes())
        except asyncio.QueueFull:
            with suppress(asyncio.QueueEmpty):
                self._tts_queue.get_nowait()
            self._tts_queue.put_nowait(pcm48.tobytes())
        self._metrics.tts_chunks += 1
        self._metrics.tts_samples += int(pcm48.size)
        if self._metrics.tts_latency_ms == 0.0 and self._last_voice_ts is not None:
            self._metrics.tts_latency_ms = max(
                0.0, (self._clock() - self._last_voice_ts) * 1000.0
            )

    # --------------------------------------------------------------- eventos WS

    def _on_subtitle(self, message: SubtitleMessage) -> None:
        self._metrics.subtitles += 1
        self._emit_subtitle(
            SubtitleEvent(
                text=message.text,
                is_final=message.is_final,
                lang=self.settings.pipeline.source_lang,
                kind="subtitle",
                latency_ms=message.latency_ms,
            )
        )

    def _on_translated(self, message: TranslatedMessage) -> None:
        self._metrics.translated += 1
        self._emit_subtitle(
            SubtitleEvent(
                text=message.text,
                is_final=message.is_final,
                lang=message.lang,
                kind="translated",
            )
        )

    def _emit_subtitle(self, event: SubtitleEvent) -> None:
        if self._on_subtitle_callback is None:
            return
        result = self._on_subtitle_callback(event)
        if result is not None and inspect.isawaitable(result):
            task = asyncio.create_task(_consume(result), name="babelpipe-video-subtitle-cb")
            self._callback_tasks.add(task)
            task.add_done_callback(self._callback_tasks.discard)

    def _on_duck(self, message: DuckMessage) -> None:
        if message.action == "start":
            self._duck_release_pending = False
            self._duck_stop_at = None
            self._tts_announced_for_clause = 0
            self._tts_rendered_for_clause = 0
            self._ducking = True
            self._metrics.duck_starts += 1
            return
        self._duck_release_pending = True
        self._duck_stop_at = self._clock()
        self._metrics.duck_stops += 1
        if (
            self._tts_queue.empty()
            and self._tts_rendered_for_clause >= self._tts_announced_for_clause
        ):
            self._ducking = False

    def _on_tts_chunk(self, _message: TtsChunkMessage) -> None:
        self._tts_announced_for_clause += 1

    def _on_error(self, message: ErrorMessage) -> None:
        self._metrics.errors += 1
        logger.warning("video_mode_error", extra={"code": message.code, "message": message.message})


def run_video_mode(
    settings: VideoModeSettings,
    transport: AudioTransport,
    ws_client: WSClient,
    *,
    on_subtitle: SubtitleCallback | None = None,
    on_mixed: MixedCallback | None = None,
    graph: PipeWireGraph | None = None,
    monitor: MonitorReader | None = None,
    clock: Clock = time.monotonic,
) -> VideoModeOrchestrator:
    """Fábrica del orquestador; ``run()`` y ``cleanup()`` se llaman aparte."""
    return VideoModeOrchestrator(
        settings,
        transport,
        ws_client,
        on_subtitle=on_subtitle,
        on_mixed=on_mixed,
        graph=graph,
        monitor=monitor,
        clock=clock,
    )


def _env_bool(name: str, default: bool) -> bool:
    """Interpreta un booleano de entorno de forma estricta."""
    raw = os.getenv(name)
    if raw is None:
        return default
    value = raw.strip().lower()
    if value in ("1", "true", "yes", "on"):
        return True
    if value in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"{name} debe ser un booleano, recibido {raw!r}")


def _cli_overrides(args: argparse.Namespace) -> dict[str, Any]:
    """Convierte flags CLI en capa de mayor prioridad (``CLI > env > toml > defaults``)."""
    overrides: dict[str, Any] = {}
    server: dict[str, Any] = {}
    audio: dict[str, Any] = {}
    pipeline: dict[str, Any] = {}
    if getattr(args, "host", None) is not None:
        server["host"] = args.host
    if getattr(args, "port", None) is not None:
        server["port"] = args.port
    if getattr(args, "source_lang", None) is not None:
        pipeline["source_lang"] = args.source_lang
    if getattr(args, "target_lang", None) is not None:
        pipeline["target_lang"] = args.target_lang
    if getattr(args, "vad", None) is not None:
        pipeline["vad"] = args.vad
    if getattr(args, "stt", None) is not None:
        pipeline["stt"] = args.stt
    if getattr(args, "translator", None) is not None:
        pipeline["translator"] = args.translator
    if getattr(args, "tts", None) is not None:
        pipeline["tts"] = args.tts
    if getattr(args, "duck_level", None) is not None:
        audio["duck_level"] = args.duck_level
    if getattr(args, "ptt", None) is not None:
        audio["ptt_enabled"] = args.ptt
    if getattr(args, "aec", None) is not None:
        audio["echo_cancel"] = args.aec
    if server:
        overrides["server"] = server
    if audio:
        overrides["audio"] = audio
    if pipeline:
        overrides["pipeline"] = pipeline
    return overrides


def _build_runtime_configs(
    client_settings: ClientSettings,
    *,
    tx_source_lang: str | None = None,
    tx_target_lang: str | None = None,
) -> tuple[VideoModeSettings, CallModeSettings, WSClientSettings, WSClientSettings]:
    """Construye los esquemas de vídeo, llamada y WS desde el contrato unificado."""
    video_cfg = VideoModeSettings(
        audio=VideoAudioSettings(
            duck_level=client_settings.audio.duck_level,
            rx_sink=client_settings.audio.rx_sink,
        ),
        pipeline=VideoPipelineSettings(
            source_lang=client_settings.pipeline.source_lang,
            target_lang=client_settings.pipeline.target_lang,
            vad=client_settings.pipeline.vad,
            stt=client_settings.pipeline.stt,
            translator=client_settings.pipeline.translator,
            tts=client_settings.pipeline.tts,
        ),
        create_rx_sink=_env_bool("BABELPIPE_CREATE_RX_SINK", False),
    )
    tx_src = tx_source_lang or client_settings.pipeline.target_lang
    tx_dst = tx_target_lang or client_settings.pipeline.source_lang
    call_cfg = CallModeSettings(
        audio=CallAudioSettings(
            ptt_enabled=client_settings.audio.ptt_enabled,
            echo_cancel=client_settings.audio.echo_cancel,
            duck_level=client_settings.audio.duck_level,
            mic_source=client_settings.audio.mic_source,
            physical_sink=client_settings.audio.physical_sink,
        ),
        pipeline=CallPipelineSettings(
            rx_source_lang=client_settings.pipeline.source_lang,
            rx_target_lang=client_settings.pipeline.target_lang,
            tx_source_lang=tx_src,
            tx_target_lang=tx_dst,
        ),
    )
    ws_rx = WSClientSettings(
        host=client_settings.server.host,
        port=client_settings.server.port,
        token=client_settings.server.token,
        secure=client_settings.server.use_tls,
        mode="rx",
        source_lang=client_settings.pipeline.source_lang,
        target_lang=client_settings.pipeline.target_lang,
        vad=client_settings.pipeline.vad,
        stt=client_settings.pipeline.stt,
        translator=client_settings.pipeline.translator,
        tts=client_settings.pipeline.tts,
        ping_interval_s=None,
    )
    ws_tx = WSClientSettings(
        host=client_settings.server.host,
        port=client_settings.server.port,
        token=client_settings.server.token,
        secure=client_settings.server.use_tls,
        mode="tx",
        source_lang=tx_src,
        target_lang=tx_dst,
        vad=client_settings.pipeline.vad,
        stt=client_settings.pipeline.stt,
        translator=client_settings.pipeline.translator,
        tts=client_settings.pipeline.tts,
        ping_interval_s=None,
    )
    return video_cfg, call_cfg, ws_rx, ws_tx


def collect_diagnostics(settings: ClientSettings) -> dict[str, Any]:
    """Inspecciona PipeWire, UI GTK4, extras de inferencia y salud del servidor."""
    backend = PipeWireBackend()
    pw_health = backend.health_check()

    def _has_mod(name: str) -> bool:
        return importlib.util.find_spec(name) is not None

    gtk_ok = False
    if _has_mod("gi"):
        try:
            import gi

            gi.require_version("Gtk", "4.0")
            gtk_ok = True
        except (ImportError, ValueError):
            gtk_ok = False

    inference_mods = {
        pkg: _has_mod(pkg)
        for pkg in (
            "silero_vad",
            "faster_whisper",
            "ctranslate2",
            "openai",
            "kokoro",
            "misaki",
            "pywhispercpp",
        )
    }
    server_health: dict[str, Any] = {"reachable": False}
    health_port = os.getenv("BABELPIPE_SERVER_HEALTH_PORT")
    if health_port and health_port.isdigit():
        url = f"http://{settings.server.host}:{int(health_port)}/healthz"
        try:
            with urllib.request.urlopen(url, timeout=1.5) as resp:
                server_health = {"reachable": True, "status": resp.status}
        except Exception as exc:
            server_health = {"reachable": False, "reason": type(exc).__name__}

    return {
        "platform": platform.platform(),
        "python": platform.python_version(),
        "pipewire": {
            "healthy": pw_health.healthy,
            "detail": pw_health.detail,
            "tools": pw_health.tools,
            "active_virtual_nodes": list(pw_health.active_virtual_nodes),
        },
        "ui_gtk4_available": gtk_ok,
        "inference_packages": inference_mods,
        "server": {
            "host": settings.server.host,
            "port": settings.server.port,
            "tls": settings.server.use_tls,
            "token_configured": settings.server.token is not None,
            "healthz": server_health,
        },
        "config": {
            "source_lang": settings.pipeline.source_lang,
            "target_lang": settings.pipeline.target_lang,
            "vad": settings.pipeline.vad,
            "stt": settings.pipeline.stt,
            "translator": settings.pipeline.translator,
            "tts": settings.pipeline.tts,
            "duck_level": settings.audio.duck_level,
            "echo_cancel": settings.audio.echo_cancel,
            "ptt_enabled": settings.audio.ptt_enabled,
        },
    }


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return ordered[idx]


async def run_benchmark(clauses: int = 10, network_rtt_ms: float = 0.0) -> dict[str, Any]:
    """Ejecuta un benchmark real sobre el orquestador determinista y mide percentiles."""
    from uuid import uuid4

    from server.pipeline.base import AudioChunk
    from server.pipeline.orchestrator import PipelineOrchestrator
    from server.pipeline.stt import DeterministicSTT
    from server.pipeline.translator import DeterministicTranslator
    from server.pipeline.tts import DeterministicTTS
    from server.pipeline.vad import EnergyVAD
    from shared.constants import CHUNK_SAMPLES

    if clauses <= 0:
        raise ValueError("clauses debe ser > 0")

    # Genera 1.0 s de voz sintética + 0.3 s de silencio a 16 kHz por cláusula
    t_voice = np.arange(SAMPLE_RATE, dtype=np.float64) / SAMPLE_RATE
    voice = np.rint(0.5 * 32767.0 * np.sin(2.0 * math.pi * 220.0 * t_voice)).astype("<i2")
    silence = np.zeros(int(SAMPLE_RATE * 0.3), dtype="<i2")
    clause_pcm = np.concatenate((voice, silence)).tobytes()
    stride = CHUNK_SAMPLES * 2
    chunks = [
        AudioChunk(
            pcm=clause_pcm[off : off + stride],
            sequence=idx,
            timestamp_ms=idx * CHUNK_MS,
        )
        for idx, off in enumerate(range(0, len(clause_pcm) - stride + 1, stride))
    ]

    orchestrator = PipelineOrchestrator(
        vad=EnergyVAD(),
        stt=DeterministicSTT(),
        translator=DeterministicTranslator(source_lang="en", target_lang="es"),
        tts=DeterministicTTS(),
        queue_maxsize=256,
        network_rtt_ms=network_rtt_ms,
    )

    stages = (
        "capture_ms",
        "vad_ms",
        "stt_ms",
        "translate_ms",
        "tts_ms",
        "network_ms",
        "render_ms",
        "total_ms",
    )
    samples_by_stage: dict[str, list[float]] = {name: [] for name in stages}
    first_subtitle_ms: list[float] = []
    first_tts_ms: list[float] = []
    overruns = 0

    tracemalloc.start()
    try:
        for _ in range(clauses):
            async def _gen() -> Any:
                for ch in chunks:
                    yield ch

            t0 = time.perf_counter()
            sub_t: float | None = None
            tts_t: float | None = None
            async for event in orchestrator.process_session(uuid4(), "en", "es", _gen()):
                if event.kind == "subtitle" and sub_t is None:
                    sub_t = (time.perf_counter() - t0) * 1000.0
                elif event.kind == "tts_audio" and tts_t is None:
                    tts_t = (time.perf_counter() - t0) * 1000.0
                elif event.kind == "error" and event.payload.get("code") == "OVERRUN":
                    overruns += 1
                elif event.kind == "metrics":
                    for stage in stages:
                        samples_by_stage[stage].append(float(event.payload[stage]))
            if sub_t is not None:
                first_subtitle_ms.append(sub_t)
            if tts_t is not None:
                first_tts_ms.append(tts_t)
        _current_mem, peak_mem = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    totals = samples_by_stage["total_ms"]
    jitter_ms = statistics.pstdev(totals) if len(totals) > 1 else 0.0
    summary = {
        "profile": "A_deterministic_in_process",
        "clauses": clauses,
        "network_rtt_ms": network_rtt_ms,
        "overruns": overruns,
        "jitter_ms": round(jitter_ms, 3),
        "peak_traced_memory_kb": round(peak_mem / 1024.0, 2),
        "first_subtitle_ms": {
            "p50": round(_percentile(first_subtitle_ms, 50), 3),
            "p95": round(_percentile(first_subtitle_ms, 95), 3),
        },
        "first_tts_ms": {
            "p50": round(_percentile(first_tts_ms, 50), 3),
            "p95": round(_percentile(first_tts_ms, 95), 3),
        },
        "stages_ms": {
            stage: {
                "p50": round(_percentile(vals, 50), 3),
                "p90": round(_percentile(vals, 90), 3),
                "p95": round(_percentile(vals, 95), 3),
                "p99": round(_percentile(vals, 99), 3),
            }
            for stage, vals in samples_by_stage.items()
        },
    }
    return summary


async def _serve(orchestrator: VideoModeOrchestrator) -> None:
    """Arranca el daemon y detiene el grafo en señales SIGINT/SIGTERM."""
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with suppress(NotImplementedError, RuntimeError, ValueError):
            loop.add_signal_handler(sig, orchestrator.stop)
    task = asyncio.create_task(orchestrator.run(), name="babelpipe-video-daemon")
    try:
        await task
    finally:
        orchestrator.stop()
        if not task.done():
            task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        orchestrator.cleanup()


async def _serve_call(
    call_cfg: CallModeSettings,
    transport: AudioTransport,
    ws_rx: WSClient,
    ws_tx: WSClient,
    *,
    ptt: PushToTalk,
    overlay: SubtitleOverlay | None,
) -> None:
    """Arranca el modo llamada bidireccional y maneja SIGINT/SIGTERM."""
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with suppress(NotImplementedError, RuntimeError, ValueError):
            loop.add_signal_handler(sig, stop_event.set)

    def _on_sub(msg: SubtitleMessage) -> None:
        if overlay is not None and not overlay.closed:
            overlay.show(msg.text, is_final=msg.is_final)

    await run_call_mode(
        call_cfg,
        transport,
        ws_rx,
        ws_tx,
        on_subtitle=_on_sub,
        ptt=ptt,
        stop_event=stop_event,
    )


def _create_ui(
    settings: ClientSettings, *, no_ui: bool, mode: Literal["video", "call"]
) -> tuple[SubtitleOverlay | None, ControlPanel | None]:
    if no_ui:
        return None, None
    overlay = SubtitleOverlay(headless=None)
    privacy: PrivacyIndicator = (
        "LOCAL_PRIVATE"
        if settings.server.host in {"127.0.0.1", "localhost", "::1"}
        else "REMOTE_AUDIO_TX"
    )
    overlay.set_privacy_status(privacy)
    panel = ControlPanel(headless=None, settings=settings)
    panel.update_telemetry(mode=mode)
    return overlay, panel


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="babelpipe-client",
        description="BabelPipe — Traducción simultánea universal sobre PipeWire",
    )
    parser.add_argument(
        "mode",
        nargs="?",
        choices=("setup", "teardown", "video", "call", "diagnostics", "benchmark"),
        help="Modo de ejecución explícito",
    )
    legacy = parser.add_mutually_exclusive_group()
    legacy.add_argument(
        "--setup", action="store_true", help="Crea nodos virtuales (alias de setup)"
    )
    legacy.add_argument(
        "--run", action="store_true", help="Ejecuta modo vídeo (alias de video)"
    )
    legacy.add_argument(
        "--teardown", action="store_true", help="Descarga nodos virtuales (alias de teardown)"
    )

    parser.add_argument("--config", type=Path, default=None, help="Ruta a config.toml")
    parser.add_argument("--host", type=str, default=None, help="Host del servidor WS")
    parser.add_argument("--port", type=int, default=None, help="Puerto del servidor WS")
    parser.add_argument("--source-lang", type=str, default=None, help="Idioma origen Rx")
    parser.add_argument("--target-lang", type=str, default=None, help="Idioma destino Rx")
    parser.add_argument(
        "--tx-source-lang", type=str, default=None, help="Idioma origen Tx (llamada)"
    )
    parser.add_argument(
        "--tx-target-lang", type=str, default=None, help="Idioma destino Tx (llamada)"
    )
    parser.add_argument("--vad", type=str, default=None, help="Adaptador VAD")
    parser.add_argument("--stt", type=str, default=None, help="Adaptador STT")
    parser.add_argument("--translator", type=str, default=None, help="Adaptador Translator")
    parser.add_argument("--tts", type=str, default=None, help="Adaptador TTS")
    parser.add_argument(
        "--duck-level", type=float, default=None, help="Ducking (0.10-0.15)"
    )
    parser.add_argument(
        "--ptt", dest="ptt", action="store_true", default=None, help="Activa Push-to-Talk"
    )
    parser.add_argument(
        "--no-ptt", dest="ptt", action="store_false", help="Desactiva Push-to-Talk"
    )
    parser.add_argument("--aec", dest="aec", action="store_true", default=None, help="Activa AEC")
    parser.add_argument("--no-aec", dest="aec", action="store_false", help="Desactiva AEC")
    parser.add_argument(
        "--no-ui", action="store_true", help="Ejecuta en modo headless sin ventanas GTK"
    )
    parser.add_argument(
        "--json", action="store_true", help="Salida JSON en diagnostics/benchmark"
    )
    parser.add_argument(
        "--clauses", type=int, default=10, help="Número de cláusulas en benchmark"
    )
    return parser


def _resolve_mode(args: argparse.Namespace) -> str:
    if args.mode:
        return str(args.mode)
    if args.setup:
        return "setup"
    if args.teardown:
        return "teardown"
    if args.run:
        return "video"
    raise SystemExit(
        "Especifica un modo: setup | teardown | video | call | diagnostics | benchmark "
        "(o --setup / --run / --teardown)."
    )


def main(argv: Sequence[str] | None = None) -> int:
    """CLI: setup / teardown / video / call / diagnostics / benchmark."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    mode = _resolve_mode(args)

    try:
        client_settings = load_settings(
            config_path=discover_config_path(args.config),
            overrides=_cli_overrides(args),
        )
    except ConfigError as exc:
        logger.error("config_error", extra={"detail": str(exc)})
        return 2

    if mode == "setup":
        graph = PipeWireGraph(
            rx_sink_name=client_settings.audio.rx_sink,
            tx_source_name=client_settings.audio.tx_source,
            register_handlers=False,
        )
        graph.create_rx_sink()
        graph.create_tx_source()
        logger.info("nodes_ready", extra={"modules": list(graph.loaded_module_ids)})
        return 0

    if mode == "teardown":
        graph = PipeWireGraph(
            rx_sink_name=client_settings.audio.rx_sink,
            tx_source_name=client_settings.audio.tx_source,
            register_handlers=False,
        )
        graph.destroy_all()
        return 0

    if mode == "diagnostics":
        report = collect_diagnostics(client_settings)
        if args.json:
            print(json.dumps(report, indent=2, ensure_ascii=False))
        else:
            print(f"BabelPipe Diagnostics | Python {report['python']} | {report['platform']}")
            print(f"PipeWire: {report['pipewire']['healthy']} ({report['pipewire']['detail']})")
            print(f"GTK4 available: {report['ui_gtk4_available']}")
            srv = report["server"]
            print(f"Server: {srv['host']}:{srv['port']} tls={srv['tls']}")
        return 0

    if mode == "benchmark":
        bench = asyncio.run(run_benchmark(clauses=args.clauses))
        print(json.dumps(bench, indent=2, ensure_ascii=False))
        return 0

    app_state = AppState.load()
    _ = app_state  # disponible para persistencia de perfil activo

    video_cfg, call_cfg, ws_rx_settings, ws_tx_settings = _build_runtime_configs(
        client_settings,
        tx_source_lang=args.tx_source_lang,
        tx_target_lang=args.tx_target_lang,
    )

    if mode == "call":
        overlay, panel = _create_ui(client_settings, no_ui=args.no_ui, mode="call")
        transport = PipeWireAudioTransport(
            mic_source=client_settings.audio.mic_source,
            physical_sink=client_settings.audio.physical_sink,
        )
        ptt = PushToTalk(enabled=client_settings.audio.ptt_enabled)
        ws_rx = WSClient(ws_rx_settings)
        ws_tx = WSClient(ws_tx_settings)
        try:
            asyncio.run(
                _serve_call(
                    call_cfg,
                    transport,
                    ws_rx,
                    ws_tx,
                    ptt=ptt,
                    overlay=overlay,
                )
            )
        finally:
            if overlay is not None:
                overlay.close()
            if panel is not None:
                panel.close()
        return 0

    # mode == "video"
    overlay, panel = _create_ui(client_settings, no_ui=args.no_ui, mode="video")
    graph = PipeWireGraph(
        rx_sink_name=client_settings.audio.rx_sink,
        tx_source_name=client_settings.audio.tx_source,
        register_handlers=False,
    )
    transport = PipeWireAudioTransport(
        mic_source=client_settings.audio.mic_source,
        physical_sink=client_settings.audio.physical_sink,
    )
    monitor = PipeWireRxMonitor(video_cfg.audio.rx_sink)
    client = WSClient(ws_rx_settings)

    def _on_sub_event(ev: SubtitleEvent) -> None:
        if overlay is not None and not overlay.closed:
            overlay.show(ev.text, is_final=ev.is_final)

    orchestrator = run_video_mode(
        video_cfg,
        transport,
        client,
        on_subtitle=_on_sub_event,
        graph=graph,
        monitor=monitor,
    )
    try:
        asyncio.run(_serve(orchestrator))
    finally:
        if overlay is not None:
            overlay.close()
        if panel is not None:
            panel.close()
    return 0


if __name__ == "__main__":  # pragma: no cover - punto de entrada del script
    raise SystemExit(main())


__all__ = [
    "CAPTURE_SAMPLES",
    "PipeWireRxMonitor",
    "SubtitleEvent",
    "VideoAudioSettings",
    "VideoModeMetrics",
    "VideoModeOrchestrator",
    "VideoModeSettings",
    "VideoPipelineSettings",
    "collect_diagnostics",
    "main",
    "run_benchmark",
    "run_video_mode",
]

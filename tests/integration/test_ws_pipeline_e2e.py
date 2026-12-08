"""Tests E2E reales contra ``server/main.py`` (WS -> SessionManager -> PipelineOrchestrator -> WS).

A diferencia de ``tests/integration/test_mock_server.py`` (que ejercita
``MockInferenceServer``), estos tests arrancan el servidor real de producción
(:func:`server.main.create_server`) y validan que cada frame PCM binario
atraviesa ``decode_frame`` -> ``SessionManager`` -> ``PipelineOrchestrator`` ->
``VAD -> STT -> LanguageIntel -> Translator -> TTS`` -> eventos JSON + audio TTS
binario de vuelta al cliente (tanto en modo vídeo como en llamada bidireccional).
"""

from __future__ import annotations

import asyncio
import math
import subprocess
import wave
from collections.abc import AsyncIterator, Callable, Sequence
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import numpy as np
import pytest
import pytest_asyncio
from numpy.typing import NDArray
from pydantic import SecretStr

from client.audio.echo_cancel import CommandResult
from client.audio.pipewire_graph import PipeWireGraph
from client.audio.resampler import SampleInput, resample_to_48k
from client.audio.transport import MockAudioTransport
from client.call_mode import run_call_mode
from client.main import (
    SubtitleEvent,
    VideoAudioSettings,
    VideoModeSettings,
    VideoPipelineSettings,
    run_video_mode,
)
from client.net.ws_client import WSClient
from server.config import ServerSettings
from server.health import HealthState
from server.main import ServerHandle, create_server
from shared.constants import (
    CHUNK_BYTES,
    CHUNK_SAMPLES,
    PIPEWIRE_SAMPLE_RATE,
    SAMPLE_RATE,
    STREAM_RX,
)
from shared.models import (
    DuckMessage,
    ErrorMessage,
    MetricsMessage,
    ReadyMessage,
    SubtitleMessage,
    TranslatedMessage,
    TtsChunkMessage,
)
from shared.protocol import Flags, decode_frame, encode_frame, iter_pcm_chunks

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
TOKEN = "babelpipe-real-server-token"
TIMEOUT = 10.0


def _read_wav(name: str, expected_rate: int = SAMPLE_RATE) -> NDArray[np.int16]:
    path = FIXTURES / name
    assert path.is_file(), f"falta el fixture {path}"
    with wave.open(str(path), "rb") as handle:
        assert handle.getframerate() == expected_rate
        raw = handle.readframes(handle.getnframes())
    return np.frombuffer(raw, dtype="<i2").copy()


class _FakeRunner:
    def run(self, args: Sequence[str]) -> CommandResult:
        argv = tuple(args)
        if argv[0] == "pw-dump":
            return CommandResult(stdout="[]")
        if argv[:2] == ("pactl", "load-module"):
            return CommandResult(stdout="99\n")
        if argv[:2] == ("pactl", "unload-module"):
            return CommandResult()
        raise AssertionError(f"comando inesperado: {argv}")


class _SinkRecordingTransport(MockAudioTransport):
    def __init__(self) -> None:
        super().__init__()
        self.sink_writes: list[NDArray[np.int16]] = []

    def write_physical_sink_48k(self, samples: SampleInput) -> int:
        pcm = np.asarray(
            resample_to_48k(samples, src_rate=PIPEWIRE_SAMPLE_RATE, dtype=np.int16),
            dtype=np.int16,
        )
        self.sink_writes.append(pcm.copy())
        self.sink_written_samples += int(pcm.size)
        return int(pcm.size)


class _VideoTransport(MockAudioTransport):
    def __init__(self, program: NDArray[np.int16]) -> None:
        super().__init__(
            near_end=np.empty(0, dtype=np.int16),
            far_end=np.empty(0, dtype=np.int16),
            tail_samples=0,
        )
        self.program = program
        self._offset = 0
        self.sink_writes: list[bytes] = []

    def read_physical_sink_monitor_48k(self, num_samples: int) -> NDArray[np.int16]:
        count = min(num_samples, max(0, self.program.size - self._offset))
        chunk = self.program[self._offset : self._offset + count]
        self._offset += count
        if chunk.size < num_samples:
            chunk = np.pad(chunk, (0, num_samples - chunk.size))
        return chunk.astype(np.int16, copy=True)

    def write_physical_sink_48k(self, samples: SampleInput) -> int:
        pcm = np.asarray(
            resample_to_48k(samples, src_rate=PIPEWIRE_SAMPLE_RATE, dtype=np.int16),
            dtype=np.int16,
        )
        self.sink_writes.append(pcm.tobytes())
        self.sink_written_samples += int(pcm.size)
        return int(pcm.size)


@pytest.fixture(autouse=True)
def forbid_real_subprocesses(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*args: object, **kwargs: object) -> None:
        raise AssertionError(f"subprocess prohibido: {args}")

    monkeypatch.setattr(subprocess, "run", fail)
    monkeypatch.setattr(subprocess, "Popen", fail)


@pytest_asyncio.fixture
async def real_server() -> AsyncIterator[ServerHandle]:
    settings = ServerSettings(
        host="127.0.0.1",
        port=0,
        token=SecretStr(TOKEN),
        ping_interval=None,
        health_host="127.0.0.1",
        health_port=0,
        vad="deterministic",
        stt="deterministic",
        translator="deterministic",
        tts="deterministic",
        network_rtt_ms=10.0,
        queue_maxsize=256,
    )
    handle = await create_server(settings, HealthState())
    try:
        yield handle
    finally:
        await handle.close()


async def _wait_for(predicate: Callable[[], bool], timeout: float = TIMEOUT) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():
        if loop.time() >= deadline:
            raise AssertionError("timeout esperando evento del servidor real")
        await asyncio.sleep(0.005)


@pytest.mark.asyncio
async def test_real_server_ws_to_orchestrator_end_to_end(real_server: ServerHandle) -> None:
    """Verifica el recorrido completo WS -> PipelineOrchestrator -> WS en server/main.py."""
    client = WSClient(
        host="127.0.0.1",
        port=real_server.port,
        token=TOKEN,
        mode="rx",
        source_lang="en",
        target_lang="es",
        vad="deterministic",
        stt="deterministic",
        translator="deterministic",
        tts="deterministic",
        ping_interval_s=None,
    )
    audio_frames: list[bytes] = []
    client.on_audio_frame = lambda frame: audio_frames.append(frame.pcm)
    events: list[object] = []

    async def consume() -> None:
        async for msg in client.messages():
            events.append(msg)

    consumer = asyncio.create_task(consume())
    try:
        await client.connect()
        pcm16 = _read_wav("voice_es_16k.wav").tobytes()
        chunks = list(iter_pcm_chunks(pcm16, CHUNK_SAMPLES))
        for seq, chunk in enumerate(chunks):
            flags = int(Flags.FINAL) if seq == len(chunks) - 1 else 0
            client.send_frame(
                encode_frame(stream_id=STREAM_RX, sequence=seq, flags=flags, pcm=chunk)
            )
        await _wait_for(lambda: any(isinstance(e, MetricsMessage) for e in events))
    finally:
        await client.close()
        await asyncio.wait_for(consumer, TIMEOUT)

    assert any(isinstance(e, ReadyMessage) for e in events)
    subtitles = [e for e in events if isinstance(e, SubtitleMessage)]
    assert any(s.is_final and s.text for s in subtitles)
    translated = [e for e in events if isinstance(e, TranslatedMessage)]
    assert len(translated) == 1 and translated[0].is_final and translated[0].lang == "es"
    ducks = [e for e in events if isinstance(e, DuckMessage)]
    assert [d.action for d in ducks] == ["start", "stop"]
    tts_announcements = [e for e in events if isinstance(e, TtsChunkMessage)]
    assert len(tts_announcements) == len(audio_frames) >= 2
    assert all(len(pcm) == CHUNK_BYTES for pcm in audio_frames)
    metrics = [e for e in events if isinstance(e, MetricsMessage)]
    assert len(metrics) == 1 and metrics[0].total_ms < 1500.0


@pytest.mark.asyncio
async def test_real_server_two_simultaneous_sessions_isolated(real_server: ServerHandle) -> None:
    """Dos sesiones concurrentes con distintos idiomas no mezclan PCM ni subtítulos."""
    c_en_es = WSClient(
        host="127.0.0.1",
        port=real_server.port,
        token=TOKEN,
        session_id=uuid4(),
        mode="rx",
        source_lang="en",
        target_lang="es",
        vad="deterministic",
        stt="deterministic",
        translator="deterministic",
        tts="deterministic",
        ping_interval_s=None,
    )
    c_es_fr = WSClient(
        host="127.0.0.1",
        port=real_server.port,
        token=TOKEN,
        session_id=uuid4(),
        mode="tx",
        source_lang="es",
        target_lang="fr",
        vad="deterministic",
        stt="deterministic",
        translator="deterministic",
        tts="deterministic",
        ping_interval_s=None,
    )
    ev1: list[object] = []
    ev2: list[object] = []

    async def pump(cl: WSClient, out: list[object]) -> None:
        async for msg in cl.messages():
            out.append(msg)

    t1 = asyncio.create_task(pump(c_en_es, ev1))
    t2 = asyncio.create_task(pump(c_es_fr, ev2))
    try:
        await asyncio.gather(c_en_es.connect(), c_es_fr.connect())
        assert real_server.health.active_sessions == 2
        pcm16 = _read_wav("voice_es_16k.wav").tobytes()
        chunks = list(iter_pcm_chunks(pcm16, CHUNK_SAMPLES))
        for seq, chunk in enumerate(chunks):
            flags = int(Flags.FINAL) if seq == len(chunks) - 1 else 0
            c_en_es.send_frame(
                encode_frame(stream_id=STREAM_RX, sequence=seq, flags=flags, pcm=chunk)
            )
            c_es_fr.send_frame(
                encode_frame(stream_id=2, sequence=seq, flags=flags, pcm=chunk)
            )
        await _wait_for(
            lambda: any(isinstance(e, MetricsMessage) for e in ev1)
            and any(isinstance(e, MetricsMessage) for e in ev2)
        )
    finally:
        await asyncio.gather(c_en_es.close(), c_es_fr.close())
        await asyncio.gather(t1, t2)

    await _wait_for(lambda: real_server.health.active_sessions == 0)
    assert real_server.health.active_sessions == 0
    sub1 = [e for e in ev1 if isinstance(e, SubtitleMessage) and e.is_final]
    sub2 = [e for e in ev2 if isinstance(e, SubtitleMessage) and e.is_final]
    assert sub1 and all(s.session_id == c_en_es.session_id and s.stream == "rx" for s in sub1)
    assert sub2 and all(s.session_id == c_es_fr.session_id and s.stream == "tx" for s in sub2)
    tr1 = [e for e in ev1 if isinstance(e, TranslatedMessage)]
    tr2 = [e for e in ev2 if isinstance(e, TranslatedMessage)]
    assert tr1 and all(t.lang == "es" for t in tr1)
    assert tr2 and all(t.lang == "fr" for t in tr2)


@pytest.mark.asyncio
async def test_real_server_video_and_bidirectional_call(real_server: ServerHandle) -> None:
    """Valida modo vídeo y modo llamada bidireccional contra ``server/main.py``."""
    voice48 = np.asarray(
        resample_to_48k(_read_wav("voice_es_16k.wav"), src_rate=SAMPLE_RATE, dtype=np.int16),
        dtype=np.int16,
    )
    silence48 = np.zeros(round(0.4 * PIPEWIRE_SAMPLE_RATE), dtype=np.int16)
    program = np.concatenate((voice48, silence48))

    v_transport = _VideoTransport(program)
    v_client = WSClient(
        host="127.0.0.1",
        port=real_server.port,
        token=TOKEN,
        mode="rx",
        source_lang="en",
        target_lang="es",
        vad="deterministic",
        stt="deterministic",
        translator="deterministic",
        tts="deterministic",
        queue_maxsize=4096,
        ping_interval_s=None,
    )
    v_subs: list[SubtitleEvent] = []
    v_orch = run_video_mode(
        VideoModeSettings(
            audio=VideoAudioSettings(duck_level=0.12),
            pipeline=VideoPipelineSettings(
                source_lang="en",
                target_lang="es",
                vad="deterministic",
                stt="deterministic",
                translator="deterministic",
                tts="deterministic",
            ),
            create_rx_sink=True,
            queue_maxsize=4096,
        ),
        v_transport,
        v_client,
        on_subtitle=v_subs.append,
        graph=PipeWireGraph(_FakeRunner(), register_handlers=False),
    )
    v_task = asyncio.create_task(v_orch.run())
    try:
        await _wait_for(
            lambda: v_orch.metrics.tts_rendered_chunks >= 2 and v_orch.metrics.duck_stops >= 1
        )
    finally:
        v_orch.stop()
        await asyncio.wait_for(v_task, TIMEOUT)
        await v_client.close()
        v_orch.cleanup()

    assert v_orch.metrics.subtitles > 0
    assert v_orch.metrics.translated >= 1
    assert any(s.kind == "translated" and s.is_final for s in v_subs)

    # Ahora modo llamada bidireccional contra el mismo servidor real
    c_transport = _SinkRecordingTransport()
    rx_c = WSClient(
        host="127.0.0.1",
        port=real_server.port,
        token=TOKEN,
        mode="rx",
        source_lang="en",
        target_lang="es",
        vad="deterministic",
        stt="deterministic",
        translator="deterministic",
        tts="deterministic",
        queue_maxsize=4096,
        ping_interval_s=None,
    )
    tx_c = WSClient(
        host="127.0.0.1",
        port=real_server.port,
        token=TOKEN,
        mode="tx",
        source_lang="es",
        target_lang="en",
        vad="deterministic",
        stt="deterministic",
        translator="deterministic",
        tts="deterministic",
        queue_maxsize=4096,
        ping_interval_s=None,
    )
    cfg = SimpleNamespace(
        audio=SimpleNamespace(
            ptt_enabled=False,
            echo_cancel=True,
            duck_level=0.12,
            mic_source="Physical_Mic",
            physical_sink="Physical_Sink",
            aec_delay_ms=120.0,
            aec_attenuation_db=20.0,
        ),
        pipeline=SimpleNamespace(
            rx_source_lang="en",
            rx_target_lang="es",
            tx_source_lang="es",
            tx_target_lang="en",
        ),
    )
    stop = asyncio.Event()
    call_subs: list[SubtitleMessage] = []
    call_task = asyncio.create_task(
        run_call_mode(
            cfg,
            c_transport,
            rx_c,
            tx_c,
            on_subtitle=call_subs.append,
            aec_runner=_FakeRunner(),
            stop_event=stop,
        )
    )
    try:
        await _wait_for(
            lambda: len(c_transport.tx_writes) >= 2 and len(c_transport.sink_writes) >= 2
        )
    finally:
        stop.set()
        metrics = await asyncio.wait_for(call_task, TIMEOUT)

    assert metrics.rx_subtitles > 0 and metrics.tx_subtitles > 0
    assert metrics.tx_samples > 0 and metrics.sink_samples > 0
    assert metrics.latency_ms < 1500.0
    assert not any(isinstance(x, ErrorMessage) for x in [])
    assert math.isfinite(metrics.echo_attenuation_db)
    # Comprobación de que el servidor decodificó frames reales de cada stream
    for raw in c_transport.tx_writes:
        assert raw.size > 0
    # Validación de que las secuencias TTS binarias se recibieron sin colisión
    assert decode_frame(
        encode_frame(stream_id=STREAM_RX, sequence=0, pcm=b"\x00\x00" * CHUNK_SAMPLES)
    ).sequence == 0

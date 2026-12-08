"""Motor de entrega de voz (Voice Delivery Engine) para BabelPipe (ADR-005 / REQ-12).

Responsabilidades:
* Resampling de salida 16 kHz → 48 kHz.
* Política estricta anti-solapamiento: las cláusulas se reproducen en orden
  secuencial y la llegada de una cláusula más reciente o una interrupción
  cancela/purga los chunks pendientes de cláusulas anteriores.
* Control de volumen maestro, protección contra clipping vía ``DuckingMixer``,
  sincronización de ducking y recuperación ante fallos de dispositivo.
"""

from __future__ import annotations

import logging
from collections import deque
from dataclasses import dataclass
from typing import cast

import numpy as np
from numpy.typing import NDArray

from shared.constants import PIPEWIRE_SAMPLE_RATE, SAMPLE_RATE

from .ducking import DEFAULT_DUCK_LEVEL, DEFAULT_RAMP_MS, DuckingMixer
from .resampler import resample_to_48k
from .transport import AudioTransport, TransportError

logger = logging.getLogger("babelpipe.client.voice_delivery")

__all__ = [
    "QueuedTTSChunk",
    "VoiceDeliveryEngine",
    "VoiceDeliveryMetrics",
]


@dataclass(frozen=True, slots=True)
class QueuedTTSChunk:
    """Chunk TTS a 48 kHz etiquetado con su ``clause_id`` para anti-solapamiento."""

    clause_id: int
    pcm48: NDArray[np.int16]


@dataclass(slots=True)
class VoiceDeliveryMetrics:
    """Métricas observables de reproducción, cancelación y recuperación."""

    enqueued_chunks: int = 0
    rendered_chunks: int = 0
    cancelled_chunks: int = 0
    overrun_drops: int = 0
    device_recoveries: int = 0
    clipped_samples_prevented: int = 0


class VoiceDeliveryEngine:
    """Cola de reproducción TTS con anti-solapamiento, ducking y recuperación."""

    def __init__(
        self,
        *,
        duck_level: float = DEFAULT_DUCK_LEVEL,
        ramp_ms: float = DEFAULT_RAMP_MS,
        volume: float = 1.0,
        queue_maxsize: int = 50,
    ) -> None:
        if (
            isinstance(volume, bool)
            or not isinstance(volume, int | float)
            or not 0.0 <= volume <= 2.0
        ):
            raise ValueError("volume debe estar en [0.0, 2.0]")
        if (
            isinstance(queue_maxsize, bool)
            or not isinstance(queue_maxsize, int)
            or queue_maxsize <= 0
        ):
            raise ValueError("queue_maxsize debe ser > 0")
        self.mixer = DuckingMixer(duck_level=duck_level, ramp_ms=ramp_ms)
        self.volume = float(volume)
        self.queue_maxsize = queue_maxsize
        self._queue: deque[QueuedTTSChunk] = deque()
        self._latest_clause_id: int = -1
        self._active_clause_id: int | None = None
        self.metrics = VoiceDeliveryMetrics()

    @property
    def pending_chunks(self) -> int:
        return len(self._queue)

    @property
    def active_clause_id(self) -> int | None:
        return self._active_clause_id

    def set_volume(self, volume: float) -> None:
        if (
            isinstance(volume, bool)
            or not isinstance(volume, int | float)
            or not 0.0 <= volume <= 2.0
        ):
            raise ValueError("volume debe estar en [0.0, 2.0]")
        self.volume = float(volume)

    def enqueue_tts_16k(self, pcm16: bytes, *, clause_id: int = 0) -> bool:
        """Resamplea a 48 kHz y encola respetando la política anti-solapamiento.

        Si ``clause_id`` supera la cláusula activa anterior, se descartan los
        chunks pendientes de cláusulas obsoletas para impedir superposición.
        """
        if clause_id < self._latest_clause_id:
            self.metrics.cancelled_chunks += 1
            return False
        if clause_id > self._latest_clause_id:
            self._purge_older_clauses(clause_id)
            self._latest_clause_id = clause_id

        pcm48 = cast(
            "NDArray[np.int16]",
            resample_to_48k(pcm16, src_rate=SAMPLE_RATE, dtype=np.int16),
        )
        if self.volume != 1.0 and pcm48.size > 0:
            scaled = np.rint(pcm48.astype(np.float64) * self.volume)
            over = int(np.sum(np.abs(scaled) > 32767.0))
            if over:
                self.metrics.clipped_samples_prevented += over
            pcm48 = np.clip(scaled, -32768.0, 32767.0).astype(np.int16)

        if len(self._queue) >= self.queue_maxsize:
            self._queue.popleft()
            self.metrics.overrun_drops += 1
        self._queue.append(QueuedTTSChunk(clause_id=clause_id, pcm48=pcm48))
        self.metrics.enqueued_chunks += 1
        return True

    def _purge_older_clauses(self, newer_clause_id: int) -> None:
        kept = deque(item for item in self._queue if item.clause_id >= newer_clause_id)
        purged = len(self._queue) - len(kept)
        if purged > 0:
            self.metrics.cancelled_chunks += purged
        self._queue = kept

    def cancel_all(self) -> int:
        """Cancela toda reproducción TTS pendiente (interrupción del usuario)."""
        count = len(self._queue)
        self._queue.clear()
        self._active_clause_id = None
        self.metrics.cancelled_chunks += count
        return count

    def next_mixed_block(
        self,
        original_48k: bytes | NDArray[np.int16],
        *,
        ducking_active: bool,
    ) -> tuple[bytes | NDArray[np.float32], bool]:
        """Consume como máximo un chunk TTS y mezcla con protección contra clipping."""
        tts_chunk: NDArray[np.int16] | bytes = b""
        had_tts = False
        if self._queue:
            item = self._queue.popleft()
            self._active_clause_id = item.clause_id
            tts_chunk = item.pcm48
            had_tts = True
            self.metrics.rendered_chunks += 1
        else:
            self._active_clause_id = None

        mixed = self.mixer.process(
            original_48k,
            tts_chunk if had_tts else np.zeros(0, dtype=np.int16),
            ducking_active=ducking_active or had_tts,
        )
        return mixed, had_tts

    def write_with_recovery(
        self,
        transport: AudioTransport,
        samples: bytes | NDArray[np.int16],
        *,
        to_tx: bool = False,
    ) -> int:
        """Escribe audio con recuperación explícita si el dispositivo PipeWire cae."""
        writer = transport.write_tx_48k if to_tx else transport.write_physical_sink_48k
        try:
            return writer(samples)
        except TransportError:
            logger.warning("voice_delivery_device_recovery_attempt", extra={"to_tx": to_tx})
            transport.stop()
            transport.start()
            self.metrics.device_recoveries += 1
            return writer(samples)

    def reset(self) -> None:
        self.cancel_all()
        self._latest_clause_id = -1
        self.mixer.reset()
        assert self.mixer.sample_rate == PIPEWIRE_SAMPLE_RATE

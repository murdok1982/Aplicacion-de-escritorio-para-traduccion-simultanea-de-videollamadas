"""Tests unitarios de VoiceDeliveryEngine (anti-solapamiento, cancelación, clipping)."""

from __future__ import annotations

import numpy as np
import pytest

from client.audio.transport import MockAudioTransport, TransportError
from client.audio.voice_delivery import VoiceDeliveryEngine
from shared.constants import CHUNK_SAMPLES


def test_anti_overlap_preempts_older_clause() -> None:
    engine = VoiceDeliveryEngine(duck_level=0.12)
    pcm16 = b"\x10\x01" * CHUNK_SAMPLES

    assert engine.enqueue_tts_16k(pcm16, clause_id=1) is True
    assert engine.enqueue_tts_16k(pcm16, clause_id=1) is True
    assert engine.pending_chunks == 2

    # Llega una cláusula más reciente: purga los chunks obsoletos de clause_id=1
    assert engine.enqueue_tts_16k(pcm16, clause_id=2) is True
    assert engine.pending_chunks == 1
    assert engine.metrics.cancelled_chunks == 2

    # Un chunk tardío de la cláusula 1 se descarta inmediatamente
    assert engine.enqueue_tts_16k(pcm16, clause_id=1) is False
    assert engine.pending_chunks == 1


def test_clipping_protection_and_device_recovery() -> None:
    engine = VoiceDeliveryEngine(volume=2.0)
    loud_pcm16 = (np.full(CHUNK_SAMPLES, 30000, dtype=np.int16)).tobytes()
    engine.enqueue_tts_16k(loud_pcm16, clause_id=0)

    original = np.full(CHUNK_SAMPLES * 3, 25000, dtype=np.int16)
    mixed, had_tts = engine.next_mixed_block(original, ducking_active=True)
    assert had_tts is True
    assert isinstance(mixed, np.ndarray)
    assert float(np.max(np.abs(mixed))) <= 1.0

    # Simular recuperación de dispositivo ante fallo transitorio de transporte
    class _FlakyTransport(MockAudioTransport):
        def __init__(self) -> None:
            super().__init__()
            self.fail_once = True

        def write_physical_sink_48k(self, samples: object) -> int:
            if self.fail_once:
                self.fail_once = False
                raise TransportError("stream broken")
            return super().write_physical_sink_48k(samples)  # type: ignore[arg-type]

    transport = _FlakyTransport()
    transport.start()
    written = engine.write_with_recovery(transport, np.zeros(960, dtype=np.int16))
    assert written == 960
    assert engine.metrics.device_recoveries == 1

    with pytest.raises(ValueError):
        engine.set_volume(5.0)

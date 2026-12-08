"""Benchmarks reproducibles de latencia P50/P90/P95/P99, jitter y memoria."""

from __future__ import annotations

import pytest

from client.main import run_benchmark


@pytest.mark.asyncio
async def test_profile_a_deterministic_latency_and_memory_budget() -> None:
    report = await run_benchmark(clauses=8, network_rtt_ms=10.0)
    assert report["clauses"] == 8
    assert report["overruns"] == 0
    assert report["first_subtitle_ms"]["p95"] < 1500.0
    assert report["first_tts_ms"]["p95"] < 1500.0
    assert report["stages_ms"]["total_ms"]["p50"] < 1500.0
    assert report["stages_ms"]["total_ms"]["p95"] < 1500.0
    assert report["stages_ms"]["total_ms"]["p99"] < 1500.0
    # Memoria trazada acotada (< 25 MB para 8 cláusulas secuenciales)
    assert report["peak_traced_memory_kb"] < 25_000.0

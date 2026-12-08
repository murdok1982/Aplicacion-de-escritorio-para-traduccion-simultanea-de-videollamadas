"""Tests de integración con hardware real y modelos reales (separados del CI mock).

REGLA ESTRICTA: estos tests NUNCA se simulan con mocks ni se marcan como pasados
si falta el hardware PipeWire o los pesos de inferencia. Solo se ejecutan con
``pytest --hardware`` en un entorno preparado con PipeWire activo y extra
``inference`` instalado.
"""

from __future__ import annotations

import shutil
import subprocess

import pytest


def _require_hardware(request: pytest.FixtureRequest) -> None:
    if not request.config.getoption("--hardware"):
        pytest.skip("Requiere --hardware (PipeWire real + modelos de inferencia)")


def test_hardware_pipewire_live_environment(request: pytest.FixtureRequest) -> None:
    _require_hardware(request)
    assert shutil.which("pw-cli") is not None
    assert shutil.which("pactl") is not None
    res = subprocess.run(["pactl", "info"], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr


def test_hardware_inference_packages_available(request: pytest.FixtureRequest) -> None:
    _require_hardware(request)
    import ctranslate2  # noqa: F401
    import faster_whisper  # noqa: F401
    import kokoro  # noqa: F401
    import misaki  # noqa: F401
    import silero_vad  # noqa: F401

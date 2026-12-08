"""Configuración global de pytest para BabelPipe.

Registra ``--mock`` y ``--hardware`` y garantiza al inicio de la sesión que
los 7 fixtures WAV sintéticos existan en ``tests/fixtures/`` (sin depender del
orden alfabético de ejecución de los tests tras un checkout limpio).
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
_FIXTURES_DIR = _ROOT / "tests" / "fixtures"
_GENERATOR = _ROOT / "scripts" / "generate-fixtures.py"
_EXPECTED_WAVS = (
    "tone_1k_48k.wav",
    "tone_1k_16k.wav",
    "silence_16k.wav",
    "noise_16k.wav",
    "voice_es_16k.wav",
    "two_clauses_16k.wav",
    "echo_48k.wav",
)


def pytest_addoption(parser: pytest.Parser) -> None:
    """Añade las opciones ``--mock`` y ``--hardware`` para aislar pruebas reales."""
    parser.addoption(
        "--mock",
        action="store_true",
        default=True,
        help="Ejecuta los tests de PipeWire con un CommandRunner en memoria (sin hardware)",
    )
    parser.addoption(
        "--hardware",
        action="store_true",
        default=False,
        help="Habilita las pruebas en tests/integration_hardware/ que requieren hardware real",
    )


@pytest.fixture(scope="session", autouse=True)
def ensure_wav_fixtures() -> None:
    """Genera los fixtures WAV deterministas si falta cualquiera tras un checkout."""
    missing = any(not (_FIXTURES_DIR / name).is_file() for name in _EXPECTED_WAVS)
    if not missing:
        return
    result = subprocess.run(
        [sys.executable, str(_GENERATOR)],
        cwd=_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.fixture
def mock_mode(request: pytest.FixtureRequest) -> None:
    """Marca los tests simulados; el modo mock es el valor por defecto."""
    assert request.config.getoption("--mock") is True, (
        "El modo mock está desactivado: los tests no deben ejecutar comandos reales"
    )

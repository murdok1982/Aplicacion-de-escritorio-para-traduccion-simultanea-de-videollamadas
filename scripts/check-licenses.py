#!/usr/bin/env python3
"""Gate automatizado de licencias y atribuciones de BabelPipe (SPEC §5 / Fase 7).

Verifica:
1. 0 paquetes vetados (NLLB-200, XTTS v2, F5-TTS, Piper, espeak, phonemizer)
   en ``uv.lock`` (sección ``[[package]]``) y en ``pyproject.toml``.
2. Presencia de ``exclude-dependencies`` en ``pyproject.toml``.
3. Presencia de atribuciones obligatorias en ``NOTICE`` (Opus-MT CC-BY-4.0,
   Kokoro-82M Apache-2.0, Qwen3-TTS Apache-2.0, Silero VAD MIT, Misaki MIT).
"""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

VETOED_PACKAGES: frozenset[str] = frozenset(
    {
        "nllb",
        "nllb-200",
        "xtts",
        "xtts-v2",
        "f5-tts",
        "piper",
        "piper-tts",
        "espeak",
        "espeak-ng",
        "espeakng-loader",
        "phonemizer",
        "phonemizer-fork",
    }
)

REQUIRED_NOTICE_TOKENS: tuple[str, ...] = (
    "Opus-MT",
    "CC BY 4.0",
    "Kokoro",
    "Apache-2.0",
    "Qwen3-TTS",
    "Silero VAD",
    "faster-whisper",
    "CTranslate2",
    "Misaki",
)

_PKG_NAME_RE = re.compile(r"^([A-Za-z0-9_.-]+)")


def _norm_pkg(spec: str) -> str:
    match = _PKG_NAME_RE.match(spec.strip())
    return match.group(1).lower().replace("_", "-") if match else spec.strip().lower()


def check_licenses(root: Path = ROOT) -> dict[str, object]:
    """Ejecuta el gate de licencias y devuelve un informe estructurado."""
    violations: list[str] = []

    pyproject_path = root / "pyproject.toml"
    lock_path = root / "uv.lock"
    notice_path = root / "NOTICE"

    if not pyproject_path.is_file():
        violations.append("Falta pyproject.toml")
        pyproject: dict[str, object] = {}
    else:
        with pyproject_path.open("rb") as handle:
            pyproject = tomllib.load(handle)

    project = pyproject.get("project", {})
    if isinstance(project, dict):
        deps = list(project.get("dependencies", []))
        opt = project.get("optional-dependencies", {})
        if isinstance(opt, dict):
            for group_deps in opt.values():
                if isinstance(group_deps, list):
                    deps.extend(group_deps)
        for dep in deps:
            name = _norm_pkg(str(dep))
            if name in VETOED_PACKAGES:
                violations.append(
                    f"LICENSE_VIOLATION: dependencia vetada en pyproject.toml: {name}"
                )

    uv_cfg = pyproject.get("tool", {})
    if isinstance(uv_cfg, dict):
        uv_section = uv_cfg.get("uv", {})
        excludes = (
            uv_section.get("exclude-dependencies", []) if isinstance(uv_section, dict) else []
        )
        excluded_set = {_norm_pkg(str(x)) for x in excludes}
        for req_excl in ("phonemizer", "phonemizer-fork", "espeakng-loader"):
            if req_excl not in excluded_set:
                violations.append(
                    f"Falta '{req_excl}' en [tool.uv].exclude-dependencies de pyproject.toml"
                )

    locked_packages: list[str] = []
    if not lock_path.is_file():
        violations.append("Falta uv.lock")
    else:
        with lock_path.open("rb") as handle:
            lock_data = tomllib.load(handle)
        packages = lock_data.get("package", [])
        if isinstance(packages, list):
            for pkg in packages:
                if not isinstance(pkg, dict):
                    continue
                name = str(pkg.get("name", "")).strip()
                norm = name.lower().replace("_", "-")
                locked_packages.append(name)
                if norm in VETOED_PACKAGES:
                    violations.append(f"LICENSE_VIOLATION: paquete vetado en uv.lock: {name}")

    if not notice_path.is_file():
        violations.append("Falta NOTICE")
    else:
        notice_text = notice_path.read_text(encoding="utf-8")
        for token in REQUIRED_NOTICE_TOKENS:
            if token not in notice_text:
                violations.append(f"Falta atribución obligatoria '{token}' en NOTICE")

    return {
        "ok": len(violations) == 0,
        "locked_packages_count": len(locked_packages),
        "vetoed_checked": sorted(VETOED_PACKAGES),
        "violations": violations,
    }


def main() -> int:
    report = check_licenses()
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

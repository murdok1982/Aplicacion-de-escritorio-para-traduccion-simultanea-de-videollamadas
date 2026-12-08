"""Abstracción multiplataforma de backend de audio (ADR-001 / ADR-006 / REQ-09).

Define la interfaz común :class:`AudioBackend` e implementa :class:`PipeWireBackend`
para Linux + PipeWire/WirePlumber. Las implementaciones futuras
(:class:`WindowsAudioBackend` WASAPI y :class:`MacOSAudioBackend` CoreAudio)
declaran explícitamente el contrato y lanzan :class:`NotImplementedError`
para nunca simular compatibilidad no validada.
"""

from __future__ import annotations

import json
import re
import shutil
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Literal

import numpy as np
from numpy.typing import NDArray

from shared.constants import PIPEWIRE_SAMPLE_RATE

from .pipewire_graph import (
    RX_SINK_NAME,
    TX_SOURCE_NAME,
    CommandRunner,
    PipeWireError,
    PipeWireGraph,
    SubprocessCommandRunner,
)
from .resampler import SampleInput, resample_to_48k
from .transport import AudioTransport, PipeWireAudioTransport

__all__ = [
    "AudioBackend",
    "AudioDevice",
    "BackendHealth",
    "MacOSAudioBackend",
    "PipeWireBackend",
    "WindowsAudioBackend",
]

_NODE_NAME_RE = re.compile(r"[A-Za-z0-9_.-]{1,128}\Z")
_PIPEWIRE_PLACEHOLDERS = frozenset(
    {"@DEFAULT_SOURCE@", "@DEFAULT_SINK@", "@DEFAULT_MONITOR_SOURCE@"}
)


@dataclass(frozen=True, slots=True)
class AudioDevice:
    """Descriptor normalizado de dispositivo o nodo de audio."""

    id: str
    name: str
    description: str
    direction: Literal["input", "output", "monitor"]
    sample_rate: int = PIPEWIRE_SAMPLE_RATE
    channels: int = 2
    is_default: bool = False
    is_virtual: bool = False


@dataclass(frozen=True, slots=True)
class BackendHealth:
    """Resultado estructurado de ``health_check()`` del backend."""

    healthy: bool
    backend: str
    detail: str
    tools: dict[str, bool]
    active_virtual_nodes: tuple[str, ...] = ()


class AudioBackend(ABC):
    """Interfaz común de audio para desktop (Fase 2 §4.2)."""

    @abstractmethod
    def enumerate_devices(self) -> list[AudioDevice]: ...

    @abstractmethod
    def get_default_input(self) -> AudioDevice | None: ...

    @abstractmethod
    def get_default_output(self) -> AudioDevice | None: ...

    @abstractmethod
    def create_virtual_input(self, name: str = TX_SOURCE_NAME) -> list[int]: ...

    @abstractmethod
    def create_virtual_output(self, name: str = RX_SINK_NAME) -> list[int]: ...

    @abstractmethod
    def capture(self, source: str, num_samples: int) -> NDArray[np.int16]: ...

    @abstractmethod
    def playback(self, sink: str, samples: SampleInput) -> int: ...

    @abstractmethod
    def set_volume(self, target: str, volume: float) -> None: ...

    @abstractmethod
    def configure_loopback(self, source: str, sink: str) -> int: ...

    @abstractmethod
    def start(self) -> None: ...

    @abstractmethod
    def stop(self) -> None: ...

    @abstractmethod
    def health_check(self) -> BackendHealth: ...


class PipeWireBackend(AudioBackend):
    """Implementación Linux/PipeWire sobre ``PipeWireGraph`` y ``AudioTransport``."""

    def __init__(
        self,
        *,
        runner: CommandRunner | None = None,
        graph: PipeWireGraph | None = None,
        transport: AudioTransport | None = None,
    ) -> None:
        self._runner: CommandRunner = runner if runner is not None else SubprocessCommandRunner()
        self._graph = (
            graph
            if graph is not None
            else PipeWireGraph(self._runner, register_handlers=False)
        )
        self._transport: AudioTransport = (
            transport if transport is not None else PipeWireAudioTransport()
        )
        self._loopback_modules: list[int] = []

    def enumerate_devices(self) -> list[AudioDevice]:
        result = self._runner.run(("pw-dump",))
        if result.returncode != 0:
            raise PipeWireError(
                f"pw-dump falló ({result.returncode}): {result.stderr.strip() or 'sin detalle'}"
            )
        try:
            payload = json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise PipeWireError("pw-dump no devolvió JSON válido") from exc
        if not isinstance(payload, list):
            return []

        default_sink, default_source = self._read_defaults()
        devices: list[AudioDevice] = []
        for obj in payload:
            if not isinstance(obj, dict):
                continue
            info = obj.get("info")
            if not isinstance(info, dict):
                continue
            props = info.get("properties")
            if not isinstance(props, dict):
                props = {}
            media_class = str(props.get("media.class", info.get("media.class", "")))
            name = str(props.get("node.name", info.get("name", ""))).strip()
            if not name:
                continue
            if "Audio/Sink" in media_class:
                direction: Literal["input", "output", "monitor"] = "output"
            elif "Audio/Source/Virtual" in media_class or "Audio/Source" in media_class:
                direction = "input"
            else:
                continue
            desc = str(props.get("node.description", props.get("device.description", name)))
            node_id = str(obj.get("id", name))
            is_virtual = name.startswith("Translator_") or "Virtual" in media_class
            is_default = (direction == "output" and name == default_sink) or (
                direction == "input" and name == default_source
            )
            devices.append(
                AudioDevice(
                    id=node_id,
                    name=name,
                    description=desc,
                    direction=direction,
                    is_default=is_default,
                    is_virtual=is_virtual,
                )
            )
        return devices

    def _read_defaults(self) -> tuple[str, str]:
        result = self._runner.run(("pactl", "info"))
        if result.returncode != 0:
            return "", ""
        default_sink = ""
        default_source = ""
        for line in result.stdout.splitlines():
            if line.startswith("Default Sink:"):
                default_sink = line.split(":", 1)[1].strip()
            elif line.startswith("Default Source:"):
                default_source = line.split(":", 1)[1].strip()
        return default_sink, default_source

    def get_default_input(self) -> AudioDevice | None:
        devices = self.enumerate_devices()
        inputs = [d for d in devices if d.direction == "input"]
        for dev in inputs:
            if dev.is_default:
                return dev
        return inputs[0] if inputs else None

    def get_default_output(self) -> AudioDevice | None:
        devices = self.enumerate_devices()
        outputs = [d for d in devices if d.direction == "output"]
        for dev in outputs:
            if dev.is_default:
                return dev
        return outputs[0] if outputs else None

    def create_virtual_input(self, name: str = TX_SOURCE_NAME) -> list[int]:
        if name == self._graph.tx_source_name:
            return self._graph.create_tx_source()
        graph = PipeWireGraph(self._runner, tx_source_name=name, register_handlers=False)
        return graph.create_tx_source()

    def create_virtual_output(self, name: str = RX_SINK_NAME) -> list[int]:
        if name == self._graph.rx_sink_name:
            return self._graph.create_rx_sink()
        graph = PipeWireGraph(self._runner, rx_sink_name=name, register_handlers=False)
        return graph.create_rx_sink()

    def capture(self, source: str, num_samples: int) -> NDArray[np.int16]:
        if source.endswith(".monitor") or source == self._graph.rx_sink_name:
            return self._transport.read_physical_sink_monitor_48k(num_samples)
        return self._transport.read_mic_48k(num_samples)

    def playback(self, sink: str, samples: SampleInput) -> int:
        pcm = np.asarray(
            resample_to_48k(samples, src_rate=PIPEWIRE_SAMPLE_RATE, dtype=np.int16),
            dtype=np.int16,
        )
        if sink in {self._graph.tx_source_name, self._graph.tx_master_name}:
            return self._transport.write_tx_48k(pcm)
        return self._transport.write_physical_sink_48k(pcm)

    def set_volume(self, target: str, volume: float) -> None:
        if target not in _PIPEWIRE_PLACEHOLDERS and _NODE_NAME_RE.fullmatch(target) is None:
            raise ValueError(f"target PipeWire inválido: {target!r}")
        if (
            isinstance(volume, bool)
            or not isinstance(volume, int | float)
            or not 0.0 <= volume <= 1.5
        ):
            raise ValueError("volume debe estar en [0.0, 1.5]")
        pct = f"{round(float(volume) * 100)}%"
        kind = "source" if target in {TX_SOURCE_NAME, "@DEFAULT_SOURCE@"} else "sink"
        result = self._runner.run(("pactl", f"set-{kind}-volume", target, pct))
        if result.returncode != 0:
            raise PipeWireError(
                f"no se pudo ajustar volumen de {target}: {result.stderr.strip() or 'error'}"
            )

    def configure_loopback(self, source: str, sink: str) -> int:
        for val in (source, sink):
            if val not in _PIPEWIRE_PLACEHOLDERS and _NODE_NAME_RE.fullmatch(val) is None:
                raise ValueError(f"nodo PipeWire inválido: {val!r}")
        result = self._runner.run(
            ("pactl", "load-module", "module-loopback", f"source={source}", f"sink={sink}")
        )
        if result.returncode != 0:
            raise PipeWireError(
                f"no se pudo configurar loopback: {result.stderr.strip() or 'error'}"
            )
        module_id = int(result.stdout.strip())
        self._loopback_modules.append(module_id)
        return module_id

    def start(self) -> None:
        self._transport.start()

    def stop(self) -> None:
        self._transport.stop()
        for module_id in reversed(self._loopback_modules):
            self._runner.run(("pactl", "unload-module", str(module_id)))
        self._loopback_modules.clear()

    def health_check(self) -> BackendHealth:
        tools = {
            name: shutil.which(name) is not None
            for name in ("pactl", "pw-cli", "pw-dump", "pipewire", "wireplumber")
        }
        missing = [name for name, ok in tools.items() if not ok]
        if missing:
            return BackendHealth(
                healthy=False,
                backend="pipewire",
                detail=f"faltan herramientas de sistema: {', '.join(missing)}",
                tools=tools,
            )
        try:
            pw_res = self._runner.run(("pw-cli", "info", "0"))
            pactl_res = self._runner.run(("pactl", "info"))
            if pw_res.returncode != 0 or pactl_res.returncode != 0:
                return BackendHealth(
                    healthy=False,
                    backend="pipewire",
                    detail="el daemon de PipeWire de usuario no responde",
                    tools=tools,
                )
            devices = self.enumerate_devices()
            virtual = tuple(d.name for d in devices if d.is_virtual)
            return BackendHealth(
                healthy=True,
                backend="pipewire",
                detail="PipeWire operativo",
                tools=tools,
                active_virtual_nodes=virtual,
            )
        except Exception as exc:
            return BackendHealth(
                healthy=False,
                backend="pipewire",
                detail=f"error comprobando PipeWire: {type(exc).__name__}",
                tools=tools,
            )


class _UnsupportedAudioBackend(AudioBackend):
    """Base explícita para plataformas aún no implementadas/validadas (ADR-006)."""

    PLATFORM_NAME = "unsupported"

    def _unsupported(self) -> None:
        raise NotImplementedError(
            f"{self.PLATFORM_NAME} AudioBackend no está implementado ni validado todavía; "
            "consulta COMPATIBILITY_MATRIX.md."
        )

    def enumerate_devices(self) -> list[AudioDevice]:
        self._unsupported()
        return []

    def get_default_input(self) -> AudioDevice | None:
        self._unsupported()
        return None

    def get_default_output(self) -> AudioDevice | None:
        self._unsupported()
        return None

    def create_virtual_input(self, name: str = TX_SOURCE_NAME) -> list[int]:
        self._unsupported()
        return []

    def create_virtual_output(self, name: str = RX_SINK_NAME) -> list[int]:
        self._unsupported()
        return []

    def capture(self, source: str, num_samples: int) -> NDArray[np.int16]:
        self._unsupported()
        return np.empty(0, dtype=np.int16)

    def playback(self, sink: str, samples: SampleInput) -> int:
        self._unsupported()
        return 0

    def set_volume(self, target: str, volume: float) -> None:
        self._unsupported()

    def configure_loopback(self, source: str, sink: str) -> int:
        self._unsupported()
        return 0

    def start(self) -> None:
        self._unsupported()

    def stop(self) -> None:
        self._unsupported()

    def health_check(self) -> BackendHealth:
        return BackendHealth(
            healthy=False,
            backend=self.PLATFORM_NAME,
            detail=f"{self.PLATFORM_NAME} aún no implementado",
            tools={},
        )


class WindowsAudioBackend(_UnsupportedAudioBackend):
    """Interfaz reservada para WASAPI (sin soporte declarado todavía)."""

    PLATFORM_NAME = "windows-wasapi"


class MacOSAudioBackend(_UnsupportedAudioBackend):
    """Interfaz reservada para CoreAudio (sin soporte declarado todavía)."""

    PLATFORM_NAME = "macos-coreaudio"

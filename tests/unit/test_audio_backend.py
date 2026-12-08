"""Tests unitarios de AudioBackend, PipeWireBackend y stubs multiplataforma."""

from __future__ import annotations

import json
from collections.abc import Sequence

import numpy as np
import pytest

from client.audio.backend import (
    AudioBackend,
    MacOSAudioBackend,
    PipeWireBackend,
    WindowsAudioBackend,
)
from client.audio.pipewire_graph import CommandResult
from client.audio.transport import MockAudioTransport


class _FakeRunner:
    def __init__(self) -> None:
        self.commands: list[tuple[str, ...]] = []
        self._dump = [
            {
                "id": 10,
                "info": {
                    "name": "alsa_output.default",
                    "properties": {
                        "node.name": "alsa_output.default",
                        "node.description": "Speakers",
                        "media.class": "Audio/Sink",
                    },
                },
            },
            {
                "id": 11,
                "info": {
                    "name": "alsa_input.default",
                    "properties": {
                        "node.name": "alsa_input.default",
                        "node.description": "Mic",
                        "media.class": "Audio/Source",
                    },
                },
            },
            {
                "id": 12,
                "info": {
                    "name": "Translator_Rx_Sink",
                    "properties": {
                        "node.name": "Translator_Rx_Sink",
                        "device.description": "Translator_Rx_Sink",
                        "media.class": "Audio/Sink",
                    },
                },
            },
        ]

    def run(self, args: Sequence[str]) -> CommandResult:
        argv = tuple(args)
        self.commands.append(argv)
        if argv == ("pw-dump",):
            return CommandResult(stdout=json.dumps(self._dump))
        if argv == ("pactl", "info"):
            return CommandResult(
                stdout="Default Sink: alsa_output.default\nDefault Source: alsa_input.default\n"
            )
        if argv[:2] == ("pactl", "load-module"):
            return CommandResult(stdout="77\n")
        if argv[:2] == ("pactl", "unload-module"):
            return CommandResult()
        if argv[:2] == ("pactl", "set-sink-volume"):
            return CommandResult()
        if argv[:2] == ("pw-cli", "info"):
            return CommandResult(stdout="id 0\n")
        return CommandResult(returncode=1, stderr="unexpected")


def test_pipewire_backend_implements_full_audio_backend_contract() -> None:
    runner = _FakeRunner()
    transport = MockAudioTransport()
    backend = PipeWireBackend(runner=runner, transport=transport)
    assert isinstance(backend, AudioBackend)

    devices = backend.enumerate_devices()
    assert len(devices) == 3
    default_in = backend.get_default_input()
    default_out = backend.get_default_output()
    assert default_in is not None and default_in.name == "alsa_input.default"
    assert default_out is not None and default_out.name == "alsa_output.default"

    backend.start()
    captured = backend.capture("@DEFAULT_SOURCE@", 960)
    assert captured.size == 960
    written = backend.playback("Translator_Tx_Master", np.zeros(960, dtype=np.int16))
    assert written == 960

    backend.set_volume("alsa_output.default", 0.5)
    assert ("pactl", "set-sink-volume", "alsa_output.default", "50%") in runner.commands

    loop_id = backend.configure_loopback("alsa_input.default", "alsa_output.default")
    assert loop_id == 77
    backend.stop()
    assert ("pactl", "unload-module", "77") in runner.commands


@pytest.mark.parametrize("backend_cls", [WindowsAudioBackend, MacOSAudioBackend])
def test_unimplemented_platform_backends_raise_not_implemented(
    backend_cls: type[AudioBackend],
) -> None:
    backend = backend_cls()
    assert backend.health_check().healthy is False
    with pytest.raises(NotImplementedError):
        backend.enumerate_devices()
    with pytest.raises(NotImplementedError):
        backend.start()
    with pytest.raises(NotImplementedError):
        backend.create_virtual_input()

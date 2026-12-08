"""Tests unitarios de modos CLI, precedencia de config y wiring en client/main.py."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from client import main as client_main
from client.audio.pipewire_graph import CommandResult
from client.config import load_settings
from server.config import ServerSettings


class _FakeGraphRunner:
    def __init__(self) -> None:
        self.commands: list[tuple[str, ...]] = []

    def run(self, args: Sequence[str]) -> CommandResult:
        argv = tuple(args)
        self.commands.append(argv)
        if argv[0] == "pw-dump":
            return CommandResult(stdout="[]")
        if argv[:2] == ("pactl", "load-module"):
            return CommandResult(stdout="101\n")
        if argv[:2] == ("pactl", "unload-module"):
            return CommandResult()
        return CommandResult()


def test_cli_precedence_over_env_and_toml(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    toml_file = tmp_path / "config.toml"
    toml_file.write_text(
        '[server]\nport = 8888\n[pipeline]\nsource_lang = "fr"\ntarget_lang = "de"\n',
        encoding="utf-8",
    )
    env = {
        "BABELPIPE_SERVER_PORT": "9999",
        "BABELPIPE_PIPELINE_SOURCE_LANG": "it",
    }
    parser = client_main._build_parser()
    args = parser.parse_args(["video", "--port", "7777", "--source-lang", "es"])
    overrides = client_main._cli_overrides(args)
    settings = load_settings(config_path=toml_file, env=env, overrides=overrides)
    assert settings.server.port == 7777
    assert settings.pipeline.source_lang == "es"
    assert settings.pipeline.target_lang == "de"


def test_legacy_env_aliases_precedence_and_warning() -> None:
    with pytest.warns(DeprecationWarning, match="BABELPIPE_SERVER_HOST"):
        cfg = ServerSettings.from_env(
            {
                "BABELPIPE_HOST": "localhost",
                "BABELPIPE_PORT": "9100",
                "BABELPIPE_TOKEN": "tok-legacy",
            }
        )
    assert cfg.host == "localhost"
    assert cfg.port == 9100
    assert cfg.token is not None and cfg.token.get_secret_value() == "tok-legacy"

    # Variable canónica gana sobre el alias heredado sin emitir warning si se usa canónica
    cfg_canon = ServerSettings.from_env(
        {
            "BABELPIPE_HOST": "localhost",
            "BABELPIPE_SERVER_HOST": "127.0.0.1",
            "BABELPIPE_SERVER_PORT": "9200",
        }
    )
    assert cfg_canon.host == "127.0.0.1"
    assert cfg_canon.port == 9200


def test_cli_diagnostics_json(capsys: pytest.CaptureFixture[str]) -> None:
    rc = client_main.main(["diagnostics", "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert "pipewire" in out
    assert "server" in out
    assert "inference_packages" in out
    assert "token" not in json.dumps(out).lower() or "token_configured" in json.dumps(out).lower()


def test_cli_benchmark_json(capsys: pytest.CaptureFixture[str]) -> None:
    rc = client_main.main(["benchmark", "--clauses", "3", "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["clauses"] == 3
    assert out["overruns"] == 0
    assert out["first_tts_ms"]["p95"] < 1500.0
    assert out["stages_ms"]["total_ms"]["p99"] < 1500.0


def test_cli_setup_and_teardown_wire_pipewire_graph(monkeypatch: pytest.MonkeyPatch) -> None:
    created_graphs: list[Any] = []

    class _MockGraph:
        def __init__(self, **_kwargs: Any) -> None:
            self.loaded_module_ids = (11, 12)
            self.setup_called = False
            self.teardown_called = False
            created_graphs.append(self)

        def create_rx_sink(self) -> list[int]:
            self.setup_called = True
            return [11]

        def create_tx_source(self) -> list[int]:
            return [12]

        def destroy_all(self) -> None:
            self.teardown_called = True

    monkeypatch.setattr(client_main, "PipeWireGraph", _MockGraph)
    assert client_main.main(["setup"]) == 0
    assert created_graphs[-1].setup_called is True
    assert client_main.main(["teardown"]) == 0
    assert created_graphs[-1].teardown_called is True


def test_cli_call_mode_invokes_run_call_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    called: dict[str, Any] = {}

    async def _fake_run_call_mode(
        settings: Any,
        transport: Any,
        ws_rx: Any,
        ws_tx: Any,
        **kwargs: Any,
    ) -> None:
        called["settings"] = settings
        called["rx_mode"] = ws_rx.settings.mode
        called["tx_mode"] = ws_tx.settings.mode
        called["rx_langs"] = (ws_rx.settings.source_lang, ws_rx.settings.target_lang)
        called["tx_langs"] = (ws_tx.settings.source_lang, ws_tx.settings.target_lang)
        called["ptt"] = kwargs.get("ptt")

    monkeypatch.setattr(client_main, "run_call_mode", _fake_run_call_mode)
    rc = client_main.main(
        [
            "call",
            "--no-ui",
            "--source-lang",
            "en",
            "--target-lang",
            "es",
            "--tx-source-lang",
            "es",
            "--tx-target-lang",
            "fr",
            "--ptt",
        ]
    )
    assert rc == 0
    assert called["rx_mode"] == "rx"
    assert called["tx_mode"] == "tx"
    assert called["rx_langs"] == ("en", "es")
    assert called["tx_langs"] == ("es", "fr")
    assert called["ptt"].enabled is True

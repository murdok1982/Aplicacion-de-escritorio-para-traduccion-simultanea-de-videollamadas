"""Configuración persistente unificada del cliente BabelPipe (REQ-07, AC-12).

Contrato (ARCHITECTURE.md §2, §3, §6):
* Esquema Pydantic v2 estricto (``extra="forbid"`` + ``strict=True``) con el token
  como :class:`~pydantic.SecretStr`; nunca aparece en ``repr`` ni se serializa.
* Carga por capas, de menor a mayor prioridad:
  **valores por defecto < config.toml < variables BABELPIPE_* < overrides CLI**.
* Precedencia de variables de entorno: las variables canónicas
  (``BABELPIPE_SERVER_HOST``, ``BABELPIPE_SERVER_PORT``, ``BABELPIPE_SERVER_TOKEN``,
  ``BABELPIPE_PIPELINE_*``, ``BABELPIPE_AUDIO_*``, ``BABELPIPE_MODEL_*``) tienen
  prioridad sobre los alias heredados (``BABELPIPE_HOST``, ``BABELPIPE_PORT``,
  ``BABELPIPE_TOKEN``, etc.), que emiten una advertencia de migración sin revelar
  nunca valores secretos.
* En hosts remotos (fuera de localhost), se exige ``token`` y ``secure=True``
  (TLS ``wss://`` obligatorio por seguridad en tránsito).
"""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import tomllib
import warnings
from collections.abc import Mapping
from copy import deepcopy
from pathlib import Path
from typing import Any

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidationError,
    field_validator,
    model_validator,
)

logger = logging.getLogger("babelpipe.config")

ENV_PREFIX = "BABELPIPE_"
"""Prefijo de las variables de entorno (evita colisiones del sistema)."""

LOCAL_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1", "[::1]"})
"""Hosts de localhost donde el token y TLS son opcionales (desarrollo local)."""

DEFAULT_HOST: str = "127.0.0.1"
DEFAULT_PORT: int = 8765
DEFAULT_SECURE: bool = False
DEFAULT_RX_SINK: str = "Translator_Rx_Sink"
DEFAULT_TX_SOURCE: str = "Translator_Tx_Mic"
DEFAULT_PHYSICAL_SINK: str = "@DEFAULT_SINK@"
DEFAULT_MIC_SOURCE: str = "@DEFAULT_SOURCE@"
DUCK_LEVEL_MIN: float = 0.10
DUCK_LEVEL_MAX: float = 0.15
DEFAULT_DUCK_LEVEL: float = 0.12
DEFAULT_ECHO_CANCEL: bool = True
DEFAULT_PTT_ENABLED: bool = False
DEFAULT_SOURCE_LANG: str = "en"
DEFAULT_TARGET_LANG: str = "es"
DEFAULT_VAD: str = "silero-vad"
DEFAULT_STT: str = "faster-whisper"
DEFAULT_TRANSLATOR: str = "opus-mt"
DEFAULT_TTS: str = "kokoro"
EMPTY_MODEL_PATH: str = ""

_NODE_NAME_RE = r"([A-Za-z0-9_.-]{1,128}|@DEFAULT_(SINK|SOURCE|MONITOR_SOURCE)@)"
_ERROR_HINTS: dict[str, str] = {
    "extra_forbidden": "campo no permitido (revisa ARCHITECTURE.md §2)",
    "missing": "campo obligatorio ausente",
    "greater_than_equal": "valor por debajo del mínimo permitido",
    "less_than_equal": "valor por encima del máximo permitido",
    "greater_than": "valor debe ser mayor que el mínimo",
    "less_than": "valor debe ser menor que el máximo",
    "int_type": "se esperaba un número entero",
    "int_parsing": "se esperaba un número entero",
    "float_type": "se esperaba un número decimal",
    "float_parsing": "se esperaba un número decimal",
    "bool_type": "se esperaba true o false",
    "string_type": "se esperaba texto",
    "string_too_short": "texto demasiado corto",
    "string_too_long": "texto demasiado largo",
    "string_pattern_mismatch": "formato de texto inválido",
    "model_type": "se esperaba una sección con sus campos",
    "json_invalid": "contenido no válido",
}
_KIND_HINTS: dict[str, str] = {
    "str": "texto",
    "int": "un número entero",
    "float": "un número decimal",
    "bool": "true o false",
}

# Mapa canónico: sufijo tras BABELPIPE_ -> (ruta TOML, tipo)
_ENV_SPECS: dict[str, tuple[tuple[str, ...], str]] = {
    "SERVER_HOST": (("server", "host"), "str"),
    "SERVER_PORT": (("server", "port"), "int"),
    "SERVER_TOKEN": (("server", "token"), "str"),
    "SERVER_SECURE": (("server", "secure"), "bool"),
    "AUDIO_RX_SINK": (("audio", "rx_sink"), "str"),
    "AUDIO_TX_SOURCE": (("audio", "tx_source"), "str"),
    "AUDIO_PHYSICAL_SINK": (("audio", "physical_sink"), "str"),
    "AUDIO_MIC_SOURCE": (("audio", "mic_source"), "str"),
    "AUDIO_DUCK_LEVEL": (("audio", "duck_level"), "float"),
    "AUDIO_ECHO_CANCEL": (("audio", "echo_cancel"), "bool"),
    "AUDIO_PTT_ENABLED": (("audio", "ptt_enabled"), "bool"),
    "PIPELINE_SOURCE_LANG": (("pipeline", "source_lang"), "str"),
    "PIPELINE_TARGET_LANG": (("pipeline", "target_lang"), "str"),
    "PIPELINE_VAD": (("pipeline", "vad"), "str"),
    "PIPELINE_STT": (("pipeline", "stt"), "str"),
    "PIPELINE_TRANSLATOR": (("pipeline", "translator"), "str"),
    "PIPELINE_TTS": (("pipeline", "tts"), "str"),
    "MODEL_STT_PATH": (("model", "stt_path"), "str"),
    "MODEL_TRANSLATOR_PATH": (("model", "translator_path"), "str"),
    "MODEL_TTS_PATH": (("model", "tts_path"), "str"),
}

# Alias heredados documentados (solo se usan si el nombre canónico está ausente).
LEGACY_ENV_ALIASES: dict[str, str] = {
    "HOST": "SERVER_HOST",
    "PORT": "SERVER_PORT",
    "TOKEN": "SERVER_TOKEN",
    "SECURE": "SERVER_SECURE",
    "RX_SINK": "AUDIO_RX_SINK",
    "PHYSICAL_SINK": "AUDIO_PHYSICAL_SINK",
    "DUCK_LEVEL": "AUDIO_DUCK_LEVEL",
    "SOURCE_LANG": "PIPELINE_SOURCE_LANG",
    "TARGET_LANG": "PIPELINE_TARGET_LANG",
    "VAD": "PIPELINE_VAD",
    "STT": "PIPELINE_STT",
    "TRANSLATOR": "PIPELINE_TRANSLATOR",
    "TTS": "PIPELINE_TTS",
}


class ConfigError(ValueError):
    """Error de configuración con mensaje accionable y sin secretos."""


class _StrictModel(BaseModel):
    """Base común: rechaza campos desconocidos, es inmutable y es estricta."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class ServerConfig(_StrictModel):
    """Frontera del servidor de inferencia (ARCHITECTURE.md §2 / §6)."""

    host: str = Field(default=DEFAULT_HOST, min_length=1, max_length=253)
    port: int = Field(default=DEFAULT_PORT, ge=1024, le=65535)
    token: SecretStr | None = None
    secure: bool | None = None

    @field_validator("host")
    @classmethod
    def _validate_host(cls, value: str) -> str:
        if value in LOCAL_HOSTS:
            return value
        try:
            ipaddress.ip_address(value)
        except ValueError:
            raise ValueError("host debe ser una dirección IP válida o 'localhost'") from None
        return value

    @property
    def use_tls(self) -> bool:
        """Usa TLS por defecto en hosts remotos salvo que se desactive explícitamente."""
        if self.secure is not None:
            return self.secure
        return self.host not in LOCAL_HOSTS


class AudioConfig(_StrictModel):
    """Nodos PipeWire, ducking y opciones de captura."""

    rx_sink: str = Field(default=DEFAULT_RX_SINK, pattern=_NODE_NAME_RE)
    tx_source: str = Field(default=DEFAULT_TX_SOURCE, pattern=_NODE_NAME_RE)
    physical_sink: str = Field(default=DEFAULT_PHYSICAL_SINK, pattern=_NODE_NAME_RE)
    mic_source: str = Field(default=DEFAULT_MIC_SOURCE, pattern=_NODE_NAME_RE)
    duck_level: float = Field(default=DEFAULT_DUCK_LEVEL, ge=DUCK_LEVEL_MIN, le=DUCK_LEVEL_MAX)
    echo_cancel: bool = DEFAULT_ECHO_CANCEL
    ptt_enabled: bool = DEFAULT_PTT_ENABLED


class PipelineConfig(_StrictModel):
    """Idiomas y componentes intercambiables del pipeline."""

    source_lang: str = Field(default=DEFAULT_SOURCE_LANG, min_length=2, max_length=10)
    target_lang: str = Field(default=DEFAULT_TARGET_LANG, min_length=2, max_length=10)
    vad: str = Field(default=DEFAULT_VAD, min_length=1, max_length=64)
    stt: str = Field(default=DEFAULT_STT, min_length=1, max_length=64)
    translator: str = Field(default=DEFAULT_TRANSLATOR, min_length=1, max_length=64)
    tts: str = Field(default=DEFAULT_TTS, min_length=1, max_length=64)


class ModelPathsConfig(_StrictModel):
    """Rutas a modelos locales; vacío significa usar el caché del motor."""

    stt_path: str = Field(default=EMPTY_MODEL_PATH, max_length=4096)
    translator_path: str = Field(default=EMPTY_MODEL_PATH, max_length=4096)
    tts_path: str = Field(default=EMPTY_MODEL_PATH, max_length=4096)


class ClientSettings(_StrictModel):
    """Configuración completa y validada del proceso cliente."""

    server: ServerConfig = Field(default_factory=ServerConfig)
    audio: AudioConfig = Field(default_factory=AudioConfig)
    pipeline: PipelineConfig = Field(default_factory=PipelineConfig)
    model: ModelPathsConfig = Field(default_factory=ModelPathsConfig)

    @model_validator(mode="after")
    def _validate_remote_security(self) -> ClientSettings:
        if self.server.host not in LOCAL_HOSTS:
            token = self.server.token
            has_token = token is not None and bool(token.get_secret_value())
            if not has_token:
                raise ValueError("server.token es obligatorio cuando server.host no es localhost")
            if self.server.secure is False:
                raise ValueError(
                    "server.secure (TLS wss://) es obligatorio cuando server.host no es localhost"
                )
        return self

    def to_toml(self) -> str:
        """Serializa la configuración a TOML **sin el token**."""
        data = self.model_dump(mode="json")
        lines: list[str] = []
        for section, values in data.items():
            if not isinstance(values, dict):
                continue
            lines.append(f"[{section}]")
            for key, value in values.items():
                if section == "server" and key == "token":
                    continue
                if value is None:
                    continue
                lines.append(f"{key} = {_toml_scalar(value)}")
            lines.append("")
        return "\n".join(lines).rstrip() + "\n"


def to_toml(settings: ClientSettings) -> str:
    """Atajo de módulo para :meth:`ClientSettings.to_toml`."""
    return settings.to_toml()


_DEFAULTS: dict[str, Any] = {
    "server": {"host": DEFAULT_HOST, "port": DEFAULT_PORT},
    "audio": {
        "rx_sink": DEFAULT_RX_SINK,
        "tx_source": DEFAULT_TX_SOURCE,
        "physical_sink": DEFAULT_PHYSICAL_SINK,
        "mic_source": DEFAULT_MIC_SOURCE,
        "duck_level": DEFAULT_DUCK_LEVEL,
        "echo_cancel": DEFAULT_ECHO_CANCEL,
        "ptt_enabled": DEFAULT_PTT_ENABLED,
    },
    "pipeline": {
        "source_lang": DEFAULT_SOURCE_LANG,
        "target_lang": DEFAULT_TARGET_LANG,
        "vad": DEFAULT_VAD,
        "stt": DEFAULT_STT,
        "translator": DEFAULT_TRANSLATOR,
        "tts": DEFAULT_TTS,
    },
    "model": {
        "stt_path": EMPTY_MODEL_PATH,
        "translator_path": EMPTY_MODEL_PATH,
        "tts_path": EMPTY_MODEL_PATH,
    },
}


def _deep_merge(base: Mapping[str, Any], layer: Mapping[str, Any]) -> dict[str, Any]:
    """Fusión recursiva ``base <- layer`` devolviendo un dict nuevo."""
    result: dict[str, Any] = deepcopy(dict(base))
    for key, value in layer.items():
        if isinstance(value, Mapping) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = deepcopy(value)
    return result


def _set_nested(target: dict[str, Any], path: tuple[str, ...], value: object) -> None:
    """Escribe ``value`` en ``target[path[0]]...[path[-1]]`` creando tablas."""
    cursor: dict[str, Any] = target
    for part in path[:-1]:
        child = cursor.get(part)
        if not isinstance(child, dict):
            child = {}
            cursor[part] = child
        cursor = child
    cursor[path[-1]] = value


def _coerce_env_value(kind: str, raw: str) -> object:
    """Convierte el texto de una variable de entorno al tipo del campo."""
    text = raw.strip()
    if kind == "str":
        return text
    if kind == "int":
        return int(text)
    if kind == "float":
        return float(text)
    if kind == "bool":
        lowered = text.lower()
        if lowered in {"1", "true", "yes", "on"}:
            return True
        if lowered in {"0", "false", "no", "off"}:
            return False
    raise ValueError(f"no se pudo convertir {kind}")


def resolve_env_with_aliases(
    environ: Mapping[str, str],
    canonical_suffixes: Mapping[str, tuple[tuple[str, ...], str]],
) -> dict[str, Any]:
    """Lee ``BABELPIPE_*`` canónicas y cae a alias heredados con aviso."""
    layer: dict[str, Any] = {}
    used_canonical: set[str] = set()

    for suffix, (path, kind) in canonical_suffixes.items():
        var_name = f"{ENV_PREFIX}{suffix}"
        raw = environ.get(var_name)
        if raw is None or raw.strip() == "":
            continue
        used_canonical.add(suffix)
        try:
            value = _coerce_env_value(kind, raw)
        except ValueError:
            raise ConfigError(
                f"Variable {var_name} inválida: se esperaba {_KIND_HINTS[kind]}."
            ) from None
        _set_nested(layer, path, value)

    for legacy_suffix, canonical_suffix in LEGACY_ENV_ALIASES.items():
        if canonical_suffix not in canonical_suffixes:
            continue
        legacy_name = f"{ENV_PREFIX}{legacy_suffix}"
        raw = environ.get(legacy_name)
        if raw is None or raw.strip() == "":
            continue
        if canonical_suffix in used_canonical:
            continue
        canonical_name = f"{ENV_PREFIX}{canonical_suffix}"
        warnings.warn(
            f"La variable de entorno heredada {legacy_name} está obsoleta; "
            f"migra a {canonical_name}.",
            DeprecationWarning,
            stacklevel=3,
        )
        logger.warning(
            "legacy_env_var_used",
            extra={"legacy": legacy_name, "canonical": canonical_name},
        )
        path, kind = canonical_suffixes[canonical_suffix]
        try:
            value = _coerce_env_value(kind, raw)
        except ValueError:
            raise ConfigError(
                f"Variable {legacy_name} inválida: se esperaba {_KIND_HINTS[kind]}."
            ) from None
        _set_nested(layer, path, value)

    return layer


def _env_layer(environ: Mapping[str, str]) -> dict[str, Any]:
    """Construye la capa de entorno a partir de ``BABELPIPE_*`` conocidas."""
    return resolve_env_with_aliases(environ, _ENV_SPECS)


def _read_toml(path: Path) -> dict[str, Any]:
    """Lee y parsea un ``config.toml`` con mensajes sin stack trace."""
    try:
        with path.open("rb") as handle:
            data = tomllib.load(handle)
    except tomllib.TOMLDecodeError:
        raise ConfigError(
            f"Sintaxis TOML inválida en {path}; revisa el fichero de configuración."
        ) from None
    except OSError as exc:
        raise ConfigError(f"No se pudo leer {path}: {exc.strerror or 'error de E/S'}.") from None
    return dict(data)


def _describe_validation(exc: ValidationError) -> str:
    """Resume errores de Pydantic SIN incluir ``input`` ni ``ctx`` (secretos)."""
    details: list[str] = []
    for error in exc.errors():
        error_type = str(error.get("type", ""))
        if error_type == "value_error":
            details.append(str(error.get("msg", "validación de modelo inválida")))
            continue
        location = ".".join(str(part) for part in error.get("loc", ())) or "configuración"
        hint = _ERROR_HINTS.get(error_type, "valor inválido")
        details.append(f"{location}: {hint}")
    return "; ".join(details)


def _toml_scalar(value: object) -> str:
    """Representa un valor Python como literal TOML válido."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    if value is None:
        return '""'
    return json.dumps(str(value), ensure_ascii=False)


def discover_config_path(explicit: Path | None = None) -> Path | None:
    """Localiza ``config.toml`` si existe en ruta explícita, cwd o XDG."""
    if explicit is not None:
        return explicit
    cwd_cfg = Path("config.toml")
    if cwd_cfg.is_file():
        return cwd_cfg
    xdg = os.environ.get("XDG_CONFIG_HOME")
    xdg_cfg = (Path(xdg) if xdg else Path.home() / ".config") / "babelpipe" / "config.toml"
    if xdg_cfg.is_file():
        return xdg_cfg
    return None


def load_settings(
    config_path: Path | None = None,
    env: Mapping[str, str] | None = None,
    overrides: Mapping[str, Any] | None = None,
) -> ClientSettings:
    """Carga la configuración aplicando las cuatro capas en orden de prioridad.

    Args:
        config_path: ruta a un ``config.toml`` opcional. ``None`` omite la capa
            TOML (útil para tests y para despliegues solo con entorno).
        env: mapeo de variables de entorno. Por defecto, ``os.environ``.
        overrides: valores explícitos de más alta prioridad (mismo formato
            anidado que ``config.toml``), p. ej. los flags de la CLI.

    Raises:
        ConfigError: fichero ilegible, TOML mal formado, variable inválida o
            configuración que no pasa el esquema estricto. El mensaje nunca
            contiene valores secretos ni stack traces.
    """
    environ: Mapping[str, str] = os.environ if env is None else env
    merged = _deep_merge({}, _DEFAULTS)
    if config_path is not None:
        merged = _deep_merge(merged, _read_toml(config_path))
    merged = _deep_merge(merged, _env_layer(environ))
    if overrides is not None:
        merged = _deep_merge(merged, overrides)
    try:
        return ClientSettings.model_validate(merged)
    except ValidationError as exc:
        raise ConfigError(
            f"Configuración de BabelPipe inválida — {_describe_validation(exc)}. "
            "Revisa config.toml y las variables BABELPIPE_*."
        ) from None


def dump_example() -> str:
    """Devuelve el texto de un ``config.toml.example`` sin secretos.

    Es una función pura: **no escribe ni sobreescribe ningún fichero**. El token
    se documenta como variable de entorno, nunca como valor del fichero.
    """
    header = (
        "# BabelPipe — plantilla de configuración (ARCHITECTURE.md §3)\n"
        "# Copiar a config.toml. Sin secretos reales.\n"
        "# El token se configura fuera del repo con BABELPIPE_SERVER_TOKEN.\n\n"
    )
    return header + ClientSettings().to_toml()


__all__ = [
    "AudioConfig",
    "ClientSettings",
    "ConfigError",
    "ENV_PREFIX",
    "ModelPathsConfig",
    "PipelineConfig",
    "ServerConfig",
    "dump_example",
    "load_settings",
    "to_toml",
]

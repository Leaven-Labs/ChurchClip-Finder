"""Settings read from a TOML config file.

Where the config file comes from, first match wins:

1. the path passed on the command line (``--config``);
2. the ``CHURCHCLIPS_CONFIG`` environment variable;
3. ``churchclips.toml`` in the current directory, if it exists;
4. ``churchclips.toml`` in the default data folder (``~/Movies/ChurchClips`` on a Mac),
   where the review app's Settings page saves;
5. otherwise the built-in defaults.

Relative paths in the file are resolved against the file's own folder.
Secrets never come from the config file: the Anthropic SDK reads the
``ANTHROPIC_API_KEY`` environment variable, or else the Console sign-in made with
``ant auth login``.
"""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

CONFIG_ENV_VAR = "CHURCHCLIPS_CONFIG"
DEFAULT_CONFIG_NAME = "churchclips.toml"
ANTHROPIC_KEY_ENV_VAR = "ANTHROPIC_API_KEY"

# Key names that look like secrets are refused anywhere in the config file.
_SECRET_NAMES = ("key", "apikey", "secret", "token", "password")


def _looks_secret(key: str) -> bool:
    key = key.lower().replace("-", "_")
    return any(key == word or key.endswith(f"_{word}") for word in _SECRET_NAMES)


class SettingsError(ValueError):
    """The config file is missing, unreadable or invalid."""


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def data_dir_for(platform: str, home: Path) -> Path:
    """Mac: ~/Movies/ChurchClips; Windows and Linux: ~/Videos/ChurchClips."""
    return home / ("Movies" if platform == "darwin" else "Videos") / "ChurchClips"


def default_data_dir() -> Path:
    import sys

    return data_dir_for(sys.platform, Path.home())


def default_models_dir() -> Path:
    """Mac: ~/Library/Application Support/ChurchClips/models; Windows:
    %LOCALAPPDATA%\\ChurchClips\\models; elsewhere: ~/.local/share/churchclips/models."""
    import sys

    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "ChurchClips" / "models"
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA")
        root = Path(base) if base else Path.home() / "AppData" / "Local"
        return root / "ChurchClips" / "models"
    base = os.environ.get("XDG_DATA_HOME")
    root = Path(base) if base else Path.home() / ".local" / "share"
    return root / "churchclips" / "models"


class PathSettings(_Section):
    data_dir: Path = Field(default_factory=lambda: default_data_dir())
    """Database, audio, runs, reports and exports. Defaults to a ChurchClips folder in
    Movies (Mac) or Videos (Windows, Linux), next to the sermon videos."""
    database: Path | None = None
    """SQLite file. Defaults to ``<data_dir>/churchclips.db``."""

    @property
    def database_path(self) -> Path:
        return self.database if self.database is not None else self.data_dir / "churchclips.db"

    golden_dir: Path | None = None
    """The golden set: hand-picked clips per sermon. Defaults to <data_dir>/golden; it
    stays on this computer (notes about sermons never go in the repository)."""

    @property
    def golden_path(self) -> Path:
        return self.golden_dir if self.golden_dir is not None else self.data_dir / "golden"

    models_dir: Path | None = None
    """Built-in local models and the llama.cpp server (5-36 GB each). Defaults to the
    platform's app-data folder, outside the project."""

    @property
    def models_path(self) -> Path:
        return self.models_dir if self.models_dir is not None else default_models_dir()


class TranscribeSettings(_Section):
    provider: Literal["auto", "parakeet", "faster_whisper", "mlx_whisper"] = "auto"
    """auto: parakeet where it is installed, for English, else faster_whisper. Away from Apple
    Silicon parakeet runs on the CPU and can't use ``vocabulary``, so there auto picks
    faster_whisper when names are listed. parakeet and mlx_whisper are optional extras;
    mlx_whisper needs Apple Silicon."""
    model: str = "large-v3-turbo"
    """The Whisper model. Parakeet has one model and ignores this."""
    device: Literal["auto", "cpu", "cuda", "mps"] = "auto"
    """auto picks cuda when an NVIDIA GPU is present, mps (the Apple GPU, through CTranslate2)
    on Apple Silicon, else cpu. If mps fails, auto falls back to cpu."""
    compute_type: str = "auto"
    """auto: int8 on cpu, float16 on cuda and mps."""
    beam_size: int = Field(default=5, ge=1)
    language: str = "en"
    cpu_threads: int = Field(default=0, ge=0)
    """0: the Mac's performance cores, or every core elsewhere."""
    vocabulary: list[str] = Field(default_factory=list)
    """Names and places to expect: pastor, church, local places, biblical names. Names only
    for Parakeet: it starts hearing everyday words that are listed where they weren't said.
    Only Whisper and Parakeet on Apple Silicon use this list."""
    nonspeech: Literal["trim_ends", "vad", "off"] = "trim_ends"
    """How music and silence are kept from Whisper, found with Silero voice-activity
    detection: trim_ends transcribes from the first speech to the last; vad also cuts the
    non-speech in between; off transcribes everything."""
    vad_min_silence_ms: int = Field(default=2000, ge=0)
    """Silence shorter than this counts as part of the speech around it."""
    ffmpeg: Path | None = None
    """Path to ffmpeg. When empty, ffmpeg is found on PATH."""


class ClipSettings(_Section):
    min_seconds: float = Field(default=20.0, gt=0)
    target_seconds: float = Field(default=30.0, gt=0)
    max_seconds: float = Field(default=45.0, gt=0)

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if not self.min_seconds <= self.target_seconds <= self.max_seconds:
            raise ValueError("clips: need min_seconds <= target_seconds <= max_seconds")
        return self


PROMPT_NAMES = ("system", "map", "candidates", "coldread", "consistency")


class FinderSettings(_Section):
    candidates_proposed: int = Field(default=15, ge=1)
    candidates_shown: int = Field(default=8, ge=1)
    prompt_versions: dict[str, str] = Field(
        default_factory=lambda: {
            "system": "v1",
            "map": "v1",
            "candidates": "v1",
            "coldread": "v1",
            "consistency": "v1",
        }
    )
    """Which version of each prompt in finder/prompts/ to use; every run records them."""
    learn_from_decisions: bool = False
    """Show the model this church's past approvals and rejections (from other sermons)
    as examples of its taste. Off by default: each church decides. When on, the
    candidates prompt switches to the version that uses examples."""
    examples_approved: int = Field(default=5, ge=0)
    """Approved past clips shown to a candidates prompt that uses examples (v2)."""
    examples_rejected: int = Field(default=5, ge=0)
    weight_standalone: float = Field(default=1.0, ge=0)
    weight_hook: float = Field(default=1.0, ge=0)
    weight_payoff: float = Field(default=1.0, ge=0)

    @model_validator(mode="after")
    def _shown_le_proposed(self) -> Self:
        if self.candidates_shown > self.candidates_proposed:
            raise ValueError("finder: candidates_shown cannot exceed candidates_proposed")
        missing = set(PROMPT_NAMES) - set(self.prompt_versions)
        if missing:
            raise ValueError(f"finder.prompt_versions is missing {sorted(missing)}")
        return self


Effort = Literal["low", "medium", "high", "xhigh", "max"]


class AnthropicSettings(_Section):
    model: str = "claude-sonnet-5-5"
    effort: Effort = "high"
    """Effort for the sermon map and candidates passes."""
    coldread_effort: Effort = "low"
    """Effort for the cold read and consistency check (short, one clip at a time)."""
    max_tokens: int = Field(default=32_000, ge=1024)
    refusal_fallback: bool = True
    """Let the API retry a policy decline on its default fallback model."""


class OpenAICompatibleSettings(_Section):
    base_url: str = "http://localhost:1234/v1"
    model: str = ""
    max_tokens: int = Field(default=64_000, ge=256)
    """A ceiling, not a target. Reasoning models spend most of it thinking: in M3 testing
    one candidates call reasoned for 38k tokens. The model must be loaded with a context
    at least this much larger than the transcript (about 80k for a 20-minute sermon)."""
    timeout_seconds: float = Field(default=1800, gt=0)


class BuiltinSettings(_Section):
    model: str = ""
    """A model id from `churchclips llm install`, such as gemma-4-12b-qat."""
    context: int = Field(default=81_920, ge=4096)
    """Context the server allocates: the transcript plus max_tokens must fit."""
    max_tokens: int = Field(default=64_000, ge=256)
    reasoning_budget: int = Field(default=-1, ge=-1)
    """Cap on thinking tokens for reasoning models; -1 is no cap."""
    parallel: int | None = Field(default=None, ge=1, le=32)
    """Clips to check at the same time. Default: what was fastest for the model."""
    gpu_layers: int = Field(default=999, ge=0)
    """Layers offloaded to the GPU; 0 runs on the CPU only."""
    server_build: str | None = None
    """Override the llama-server build, such as windows-x64-vulkan. Default: chosen
    from this machine."""
    startup_timeout_seconds: float = Field(default=600, gt=0)
    timeout_seconds: float = Field(default=3600, gt=0)


class ModelPrice(_Section):
    """US dollars per million tokens."""

    input_per_mtok: float = Field(ge=0)
    output_per_mtok: float = Field(ge=0)
    cache_read_per_mtok: float | None = Field(default=None, ge=0)
    """Defaults to the input price."""
    cache_write_per_mtok: float | None = Field(default=None, ge=0)
    """Defaults to the input price."""


class LLMSettings(_Section):
    provider: Literal["anthropic", "openai_compatible", "builtin"] = "anthropic"
    anthropic: AnthropicSettings = AnthropicSettings()
    openai_compatible: OpenAICompatibleSettings = OpenAICompatibleSettings()
    builtin: BuiltinSettings = BuiltinSettings()
    prices: dict[str, ModelPrice] = Field(
        default_factory=lambda: {
            "claude-sonnet-5-5": ModelPrice(
                input_per_mtok=2.0,
                output_per_mtok=10.0,
                cache_read_per_mtok=0.10,
                cache_write_per_mtok=2.50,
            ),
        }
    )


class VerticalSettings(_Section):
    """9:16 clips for Shorts and Reels (phase 2). Each part can be turned off."""

    captions: bool = True
    """Burned-in captions, a few words at a time, the spoken word highlighted."""
    title: bool = True
    """The clip's title at the top for the first seconds."""
    title_seconds: float = Field(default=3.0, gt=0)
    end_card: bool = True
    """A closing card pointing to the full sermon."""
    end_card_line1: str = "Watch the full message"
    end_card_line2: str = ""
    """Your church or channel, e.g. a YouTube channel name."""
    end_card_seconds: float = Field(default=3.0, gt=0)
    normalize_loudness: bool = True
    """Even out the volume for social platforms (-14 LUFS)."""
    follow_preacher: bool = True
    """Move the 9:16 window with the speaker (face tracking) instead of holding it
    still. Each clip can switch it off."""
    look: str = Field(default="classic", pattern=r"^(classic|bold|clean|boxed|warm|saved:[0-9]+)$")
    """The church's default caption look: a built-in look's key, or ``saved:<id>`` for one of
    its saved looks. Each clip can use another."""


class UpdateSettings(_Section):
    check: bool = True
    """Look for a newer version on GitHub when the app starts (at most once a day). Only
    the repository's public list of releases is fetched; nothing is sent about you."""
    repository: str = "Leaven-Labs/ChurchClip-Finder"


class WebSettings(_Section):
    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)


class YouTubeSettings(_Section):
    """The connected YouTube channel. The client secret and the sign-in are in the system
    keychain, never here."""

    client_id: str = ""
    channel_id: str = ""
    channel_title: str = ""
    agreed: str = ""
    """The date of the privacy policy and terms the person agreed to."""
    checked: str = ""
    """The day the sign-in last worked, as 2027-01-31."""
    description: str = Field(default="", max_length=5000)
    """What every video's description starts as."""
    made_for_kids: bool | None = None
    """The last answer given, which the next form starts from. None before the first."""


class Settings(_Section):
    # Built per Settings object, so the default data folder is read when settings load.
    paths: PathSettings = Field(default_factory=PathSettings)
    transcribe: TranscribeSettings = TranscribeSettings()
    clips: ClipSettings = ClipSettings()
    finder: FinderSettings = FinderSettings()
    llm: LLMSettings = LLMSettings()
    vertical: VerticalSettings = VerticalSettings()
    web: WebSettings = WebSettings()
    updates: UpdateSettings = UpdateSettings()
    youtube: YouTubeSettings = YouTubeSettings()

    config_file: Path | None = None
    """The file these settings were read from, if any. Set by the loader."""


def anthropic_api_key() -> str | None:
    """The Anthropic API key from the environment, or None. Never read from config.

    Without a key, the Anthropic SDK falls back to the Console sign-in made with
    ``ant auth login``; the app never stores either.
    """
    return os.environ.get(ANTHROPIC_KEY_ENV_VAR) or None


def find_config_file(explicit: Path | None = None) -> Path | None:
    if explicit is not None:
        return explicit
    from_env = os.environ.get(CONFIG_ENV_VAR)
    if from_env:
        return Path(from_env)
    local = Path.cwd() / DEFAULT_CONFIG_NAME
    if local.is_file():
        return local
    beside_data = default_data_dir() / DEFAULT_CONFIG_NAME
    return beside_data if beside_data.is_file() else None


def load_settings(config_file: Path | None = None) -> Settings:
    """Load settings, following the lookup order in this module's docstring."""
    path = find_config_file(config_file)
    if path is None:
        return Settings()
    if not path.is_file():
        raise SettingsError(f"Config file not found: {path}")
    try:
        with path.open("rb") as f:
            data = tomllib.load(f)
    except tomllib.TOMLDecodeError as exc:
        raise SettingsError(f"{path} is not valid TOML: {exc}") from exc
    return settings_from_dict(data, base_dir=path.parent.resolve(), config_file=path.resolve())


def settings_from_dict(
    data: dict[str, Any], *, base_dir: Path, config_file: Path | None = None
) -> Settings:
    _refuse_secrets(data)
    try:
        settings = Settings.model_validate(data)
    except ValidationError as exc:
        where = config_file or "config"
        raise SettingsError(f"Invalid settings in {where}:\n{exc}") from exc
    return _resolve_paths(settings, base_dir).model_copy(update={"config_file": config_file})


def _refuse_secrets(data: dict[str, Any], prefix: str = "") -> None:
    for key, value in data.items():
        name = f"{prefix}{key}"
        if _looks_secret(key):
            raise SettingsError(
                f"'{name}' looks like a secret. Secrets never go in the config file: "
                f"set the {ANTHROPIC_KEY_ENV_VAR} environment variable instead."
            )
        if isinstance(value, dict):
            _refuse_secrets(value, prefix=f"{name}.")


def _resolve(path: Path | None, base_dir: Path) -> Path | None:
    if path is None:
        return None
    path = path.expanduser()
    return path if path.is_absolute() else base_dir / path


def _resolve_paths(settings: Settings, base_dir: Path) -> Settings:
    paths = settings.paths.model_copy(
        update={
            "data_dir": _resolve(settings.paths.data_dir, base_dir),
            "database": _resolve(settings.paths.database, base_dir),
            "models_dir": _resolve(settings.paths.models_dir, base_dir),
            "golden_dir": _resolve(settings.paths.golden_dir, base_dir),
        }
    )
    transcribe = settings.transcribe.model_copy(
        update={"ffmpeg": _resolve(settings.transcribe.ffmpeg, base_dir)}
    )
    return settings.model_copy(update={"paths": paths, "transcribe": transcribe})

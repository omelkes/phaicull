"""Tests for config loading."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from core.config import (
    DEFAULT_MODELS_DIR,
    Config,
    ModelsConfig,
    ScannerConfig,
    ThresholdsConfig,
    load_config,
)

# --- Default config ---


def test_load_config_none_returns_defaults() -> None:
    """load_config(None) returns default Config."""
    cfg = load_config(None)
    assert isinstance(cfg, Config)
    assert cfg.thresholds.blur_min == 0.1
    assert cfg.thresholds.brightness_min == 0.2
    assert cfg.thresholds.brightness_max == 0.9
    assert cfg.burst_window_seconds == 5.0
    assert cfg.heavy_features_enabled is True
    assert cfg.models.models_dir == DEFAULT_MODELS_DIR
    assert cfg.models.clip_visual == "clip_visual.onnx"


def test_example_toml_matches_defaults() -> None:
    """phaicull.toml.example loads cleanly and keeps heavy_features_enabled = true."""
    example_path = Path(__file__).resolve().parent.parent.parent / "phaicull.toml.example"
    cfg = load_config(example_path)
    assert cfg.heavy_features_enabled is True
    assert cfg.phash_hamming_max == 6


def test_load_config_missing_file_returns_defaults(tmp_path: Path) -> None:
    """load_config(non-existent path) returns default Config."""
    missing = tmp_path / "no_such_file.toml"
    assert not missing.exists()
    cfg = load_config(missing)
    assert cfg.burst_window_seconds == 5.0


# --- Valid TOML ---


def test_load_config_full_toml(tmp_path: Path) -> None:
    """Load full config from TOML, including explicit heavy_features_enabled opt-out."""
    toml = tmp_path / "phaicull.toml"
    toml.write_text(
        """burst_window_seconds = 10.0
heavy_features_enabled = false

[thresholds]
blur_min = 0.2
brightness_min = 0.15
brightness_max = 0.95
""",
        encoding="utf-8",
    )
    cfg = load_config(toml)
    assert cfg.thresholds.blur_min == 0.2
    assert cfg.thresholds.brightness_min == 0.15
    assert cfg.thresholds.brightness_max == 0.95
    assert cfg.burst_window_seconds == 10.0
    assert cfg.heavy_features_enabled is False


def test_load_config_partial_toml(tmp_path: Path) -> None:
    """Partial TOML merges with defaults."""
    toml = tmp_path / "phaicull.toml"
    toml.write_text(
        """
burst_window_seconds = 3.5
""",
        encoding="utf-8",
    )
    cfg = load_config(toml)
    assert cfg.burst_window_seconds == 3.5
    assert cfg.thresholds.blur_min == 0.1  # default
    assert cfg.heavy_features_enabled is True  # default


def test_load_config_thresholds_only(tmp_path: Path) -> None:
    """Only [thresholds] section overrides those values."""
    toml = tmp_path / "phaicull.toml"
    toml.write_text(
        """
[thresholds]
blur_min = 0.05
""",
        encoding="utf-8",
    )
    cfg = load_config(toml)
    assert cfg.thresholds.blur_min == 0.05
    assert cfg.thresholds.brightness_min == 0.2
    assert cfg.burst_window_seconds == 5.0


# --- Scanner section ---


def test_scanner_defaults_to_auto_workers() -> None:
    """scanner.max_workers defaults to None (auto = CPU count)."""
    cfg = Config()
    assert cfg.scanner.max_workers is None


def test_load_config_scanner_section(tmp_path: Path) -> None:
    """[scanner] max_workers is loaded from TOML."""
    toml = tmp_path / "phaicull.toml"
    toml.write_text(
        """
[scanner]
max_workers = 2
""",
        encoding="utf-8",
    )
    cfg = load_config(toml)
    assert cfg.scanner.max_workers == 2


def test_scanner_max_workers_must_be_positive() -> None:
    """max_workers must be >= 1 when set."""
    with pytest.raises(ValidationError):
        ScannerConfig(max_workers=0)


# --- Models section ---


def test_load_config_models_section(tmp_path: Path) -> None:
    """[models] section overrides models_dir and clip_visual."""
    custom_dir = tmp_path / "custom_models"
    toml = tmp_path / "phaicull.toml"
    toml.write_text(
        f"""
[models]
models_dir = "{custom_dir.as_posix()}"
clip_visual = "custom_clip.onnx"
""",
        encoding="utf-8",
    )
    cfg = load_config(toml)
    assert cfg.models.models_dir == custom_dir
    assert cfg.models.clip_visual == "custom_clip.onnx"
    assert cfg.models.clip_visual_path == (custom_dir / "custom_clip.onnx").resolve()


def test_load_config_relative_models_dir_resolves_against_config_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A relative models_dir is relative to the TOML file, not the current directory."""
    config_dir = tmp_path / "cfg"
    config_dir.mkdir()
    toml = config_dir / "phaicull.toml"
    toml.write_text('[models]\nmodels_dir = "weights"\n', encoding="utf-8")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)

    cfg = load_config(toml)
    assert cfg.models.models_dir == (config_dir / "weights").resolve()
    assert cfg.models.clip_visual_path == (config_dir / "weights" / "clip_visual.onnx").resolve()


def test_models_config_resolve_path(tmp_path: Path) -> None:
    """ModelsConfig.resolve_path handles relative names and absolute paths."""
    models_cfg = ModelsConfig(models_dir=tmp_path)
    assert models_cfg.resolve_path("foo.onnx") == (tmp_path / "foo.onnx").resolve()
    abs_target = (tmp_path / "other" / "bar.onnx").resolve()
    assert models_cfg.resolve_path(abs_target) == abs_target


def test_models_config_rejects_empty_clip_visual() -> None:
    """clip_visual filename cannot be empty."""
    with pytest.raises(ValidationError):
        ModelsConfig(clip_visual="")


# --- Validation ---


def test_thresholds_blur_min_out_of_range() -> None:
    """blur_min must be 0–1."""
    with pytest.raises(ValidationError):
        ThresholdsConfig(blur_min=1.5)
    with pytest.raises(ValidationError):
        ThresholdsConfig(blur_min=-0.1)


def test_thresholds_brightness_min_lt_max() -> None:
    """brightness_min must be less than brightness_max."""
    with pytest.raises(ValidationError, match="brightness_min must be less than brightness_max"):
        ThresholdsConfig(brightness_min=0.9, brightness_max=0.2)
    with pytest.raises(ValidationError, match="brightness_min must be less than brightness_max"):
        ThresholdsConfig(brightness_min=0.5, brightness_max=0.5)
    # Valid: min < max
    cfg = ThresholdsConfig(brightness_min=0.2, brightness_max=0.9)
    assert cfg.brightness_min == 0.2
    assert cfg.brightness_max == 0.9


def test_burst_window_out_of_range() -> None:
    """burst_window_seconds must be 0.1–300."""
    with pytest.raises(ValidationError):
        Config(burst_window_seconds=0.05)
    with pytest.raises(ValidationError):
        Config(burst_window_seconds=400.0)


def test_phash_hamming_max_default_and_range() -> None:
    """phash_hamming_max defaults to 6 and must be 0–64."""
    assert Config().phash_hamming_max == 6
    assert Config(phash_hamming_max=0).phash_hamming_max == 0
    assert Config(phash_hamming_max=64).phash_hamming_max == 64
    with pytest.raises(ValidationError):
        Config(phash_hamming_max=-1)
    with pytest.raises(ValidationError):
        Config(phash_hamming_max=65)


def test_phash_hamming_max_from_toml(tmp_path: Path) -> None:
    """phash_hamming_max loads from a top-level TOML key."""
    toml = tmp_path / "phaicull.toml"
    toml.write_text("phash_hamming_max = 4\n", encoding="utf-8")
    assert load_config(toml).phash_hamming_max == 4


def test_invalid_toml_raises(tmp_path: Path) -> None:
    """Invalid TOML syntax raises."""
    import tomllib

    toml = tmp_path / "bad.toml"
    toml.write_text("not valid toml [ section = broken", encoding="utf-8")
    with pytest.raises(tomllib.TOMLDecodeError):
        load_config(toml)


def test_invalid_types_in_toml_raises_validation(tmp_path: Path) -> None:
    """Wrong types in TOML raise ValidationError."""
    toml = tmp_path / "phaicull.toml"
    toml.write_text(
        """
burst_window_seconds = "five"
""",
        encoding="utf-8",
    )
    with pytest.raises(ValidationError):
        load_config(toml)


def test_load_config_inverted_brightness_raises(tmp_path: Path) -> None:
    """TOML with brightness_min >= brightness_max raises ValidationError."""
    toml = tmp_path / "phaicull.toml"
    toml.write_text(
        """
[thresholds]
brightness_min = 0.9
brightness_max = 0.2
""",
        encoding="utf-8",
    )
    with pytest.raises(ValidationError, match="brightness_min must be less than brightness_max"):
        load_config(toml)

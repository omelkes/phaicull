"""Configuration for Phaicull.

Loads from TOML (via stdlib tomllib). Handles: thresholds (blur, brightness),
near-duplicate grouping threshold, and enable/disable heavy features.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator

DEFAULT_MODELS_DIR = Path(__file__).resolve().parent.parent / ".models"


def resolve_model_path(model_file: str | Path, models_dir: Path = DEFAULT_MODELS_DIR) -> Path:
    """Resolve a model filename or path against ``models_dir`` (absolute paths kept as-is)."""
    candidate = Path(model_file)
    if candidate.is_absolute():
        return candidate.resolve()
    return (Path(models_dir) / candidate).resolve()


class ModelsConfig(BaseModel):
    """Paths and settings for local ONNX models (100% offline in .models/)."""

    models_dir: Path = Field(
        default=DEFAULT_MODELS_DIR,
        description="Directory containing local ONNX model weights. A relative path in "
        "phaicull.toml is resolved against the config file's folder.",
    )
    clip_visual: str = Field(
        default="clip_visual.onnx",
        min_length=1,
        description="CLIP visual encoder ONNX filename (under models_dir) or path.",
    )

    def resolve_path(self, model_file: str | Path) -> Path:
        """Resolve a model filename or path against models_dir."""
        return resolve_model_path(model_file, self.models_dir)

    @property
    def clip_visual_path(self) -> Path:
        """Resolved path to the CLIP visual encoder ONNX model."""
        return self.resolve_path(self.clip_visual)


class ThresholdsConfig(BaseModel):
    """Thresholds for blur and brightness metrics (0–1 normalized)."""

    blur_min: float = Field(
        default=0.1,
        ge=0.0,
        le=1.0,
        description="Below this = blurry; images with blur score < blur_min are flagged.",
    )
    brightness_min: float = Field(
        default=0.2,
        ge=0.0,
        le=1.0,
        description="Below this = too dark.",
    )
    brightness_max: float = Field(
        default=0.9,
        ge=0.0,
        le=1.0,
        description="Above this = too bright / blown out.",
    )

    @model_validator(mode="after")
    def brightness_min_lt_max(self) -> ThresholdsConfig:
        if self.brightness_min >= self.brightness_max:
            raise ValueError(
                "brightness_min must be less than brightness_max "
                f"(got brightness_min={self.brightness_min}, brightness_max={self.brightness_max})"
            )
        return self


class LoaderConfig(BaseModel):
    """Safety limits for the image loader (decompression-bomb prevention)."""

    max_file_size_mb: float = Field(
        default=200.0,
        gt=0.0,
        description="Reject files larger than this (MB) before decoding.",
    )
    max_image_dimension: int = Field(
        default=30000,
        gt=0,
        description="Reject images with width or height exceeding this (pixels).",
    )

    @property
    def max_file_size_bytes(self) -> int:
        return int(self.max_file_size_mb * 1_048_576)


class ScannerConfig(BaseModel):
    """Settings for the scan pipeline (Brain/Brawn)."""

    max_workers: int | None = Field(
        default=None,
        ge=1,
        description="Worker process count for image analysis. None = use CPU count.",
    )


class Config(BaseModel):
    """Phaicull configuration."""

    model_config = ConfigDict(extra="ignore")

    thresholds: ThresholdsConfig = Field(
        default_factory=ThresholdsConfig,
        description="Blur and brightness thresholds (0–1 normalized).",
    )
    loader: LoaderConfig = Field(
        default_factory=LoaderConfig,
        description="Image loader safety limits.",
    )
    scanner: ScannerConfig = Field(
        default_factory=ScannerConfig,
        description="Scan pipeline settings (worker pool size).",
    )
    models: ModelsConfig = Field(
        default_factory=ModelsConfig,
        description="Local ONNX model paths and settings.",
    )
    burst_window_seconds: float = Field(
        default=5.0,
        ge=0.1,
        le=300.0,
        description="Unused by grouping (grouping is visual, not time-based); kept for "
        "config compatibility.",
    )
    phash_hamming_max: int = Field(
        default=6,
        ge=0,
        le=64,
        description="Max pHash Hamming distance for two photos to count as near-duplicates.",
    )
    heavy_features_enabled: bool = Field(
        default=True,
        description="Enable heavy analyzers (e.g. CLIP, face mesh); false opts out.",
    )


def load_config(path: Path | None = None) -> Config:
    """Load config from a TOML file, or return defaults if not found.

    Args:
        path: Path to phaicull.toml. If None, returns default Config.

    Returns:
        Config instance. Merges file values over defaults; validates via Pydantic.
    """
    if path is None:
        return Config()
    path = Path(path).resolve()
    if not path.exists():
        return Config()
    with path.open("rb") as f:
        raw = tomllib.load(f)
    cfg = Config.model_validate(raw)
    if not cfg.models.models_dir.is_absolute():
        cfg.models.models_dir = (path.parent / cfg.models.models_dir).resolve()
    return cfg

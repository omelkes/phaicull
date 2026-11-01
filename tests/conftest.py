"""Shared pytest fixtures for Phaicull tests.

Per AGENTS.md Testing Standards: synthetic images, edge-case files, temp DBs.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Generator
from pathlib import Path

import pytest

# Optional Pillow for image fixtures; skip image tests if not installed.
try:
    from PIL import Image

    HAS_PILLOW = True
except ImportError:
    HAS_PILLOW = False

from core.database import migrate as db_migrate
from core.database.connection import enable_wal
from core.database.dao import ensure_project_db, ensure_registry_db

# --- File / image fixtures ---


@pytest.fixture
def zero_byte_file(tmp_path: Path) -> Path:
    """Path to an existing zero-byte file (no content)."""
    path = tmp_path / "empty.bin"
    path.touch()
    return path


@pytest.fixture
def non_image_file(tmp_path: Path) -> Path:
    """Path to a non-image file (plain text)."""
    path = tmp_path / "readme.txt"
    path.write_text("Not an image. Just text.\n", encoding="utf-8")
    return path


@pytest.fixture
def synthetic_valid_image(tmp_path: Path) -> Path:
    """Path to a small valid JPEG (e.g. for analyzer happy-path tests)."""
    if not HAS_PILLOW:
        pytest.skip("Pillow required for synthetic_valid_image fixture")
    path = tmp_path / "valid.jpg"
    img = Image.new("RGB", (32, 32), color=(128, 64, 200))
    img.save(path, "JPEG", quality=85)
    return path


@pytest.fixture
def synthetic_valid_png(tmp_path: Path) -> Path:
    """Path to a small valid PNG."""
    if not HAS_PILLOW:
        pytest.skip("Pillow required for synthetic_valid_png fixture")
    path = tmp_path / "valid.png"
    img = Image.new("RGB", (24, 24), color=(0, 128, 255))
    img.save(path, "PNG")
    return path


@pytest.fixture
def extreme_aspect_ratio_image(tmp_path: Path) -> Path:
    """Path to a valid image with extreme aspect ratio (e.g. very wide or very tall)."""
    if not HAS_PILLOW:
        pytest.skip("Pillow required for extreme_aspect_ratio_image fixture")
    path = tmp_path / "extreme_ratio.jpg"
    # 1 pixel wide, 200 tall
    img = Image.new("RGB", (1, 200), color=(0, 0, 0))
    img.save(path, "JPEG", quality=85)
    return path


# --- Synthetic ONNX model fixture ---


def build_identity_onnx_bytes(dim: int = 4) -> bytes:
    """Build a minimal valid ONNX ModelProto (Identity: x[N, dim] -> y[N, dim], float32).

    Constructed directly in protobuf wire format (~88 bytes) so unit tests
    never need the heavy ``onnx`` or ``torch`` packages.
    """

    def _varint(val: int) -> bytes:
        out = bytearray()
        while val > 0x7F:
            out.append((val & 0x7F) | 0x80)
            val >>= 7
        out.append(val & 0x7F)
        return bytes(out)

    def _f_varint(field_num: int, val: int) -> bytes:
        return _varint((field_num << 3) | 0) + _varint(val)

    def _f_bytes(field_num: int, data: bytes) -> bytes:
        return _varint((field_num << 3) | 2) + _varint(len(data)) + data

    def _f_str(field_num: int, text: str) -> bytes:
        return _f_bytes(field_num, text.encode("utf-8"))

    dim_n = _f_str(2, "N")
    dim_d = _f_varint(1, dim)
    shape = _f_bytes(1, dim_n) + _f_bytes(1, dim_d)
    tensor_type = _f_varint(1, 1) + _f_bytes(2, shape)  # elem_type=1 (FLOAT)
    type_proto = _f_bytes(1, tensor_type)
    vi_x = _f_str(1, "x") + _f_bytes(2, type_proto)
    vi_y = _f_str(1, "y") + _f_bytes(2, type_proto)
    node = (
        _f_str(1, "x")
        + _f_str(2, "y")
        + _f_str(3, "identity_node")
        + _f_str(4, "Identity")
    )
    graph = (
        _f_bytes(1, node)
        + _f_str(2, "tiny_identity_graph")
        + _f_bytes(11, vi_x)
        + _f_bytes(12, vi_y)
    )
    opset = _f_str(1, "") + _f_varint(2, 13)
    return _f_varint(1, 8) + _f_bytes(7, graph) + _f_bytes(8, opset)


@pytest.fixture
def tiny_onnx_model(tmp_path: Path) -> Path:
    """Path to a tiny synthetic valid .onnx model (Identity float32 [N, 4] -> [N, 4])."""
    model_path = tmp_path / "tiny_identity.onnx"
    model_path.write_bytes(build_identity_onnx_bytes(dim=4))
    return model_path


# --- Temp SQLite DB factory fixtures ---


@pytest.fixture
def temp_project_db_factory(tmp_path: Path) -> Callable[[], Path]:
    """Return a callable that creates a fresh migrated project DB and returns its path."""
    counter = 0

    def factory() -> Path:
        nonlocal counter
        counter += 1
        project_root = tmp_path / f"project_{counter}"
        return ensure_project_db(project_root)

    return factory


@pytest.fixture
def temp_registry_db_factory(tmp_path: Path) -> Callable[[], Path]:
    """Return a callable that creates a fresh migrated registry DB and returns its path."""
    counter = 0

    def factory() -> Path:
        nonlocal counter
        counter += 1
        base = tmp_path / f"base_{counter}"
        return ensure_registry_db(base)

    return factory


@pytest.fixture
def in_memory_project_db() -> Generator[sqlite3.Connection, None, None]:
    """Project DB connection backed by an in-memory SQLite database.

    Applies all project migrations so schema matches on-disk project DBs.
    Intended for fast unit-style tests that still need real tables.
    """
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    enable_wal(conn)

    migrations = db_migrate._list_migrations(db_migrate.MIGRATIONS_DIR)  # type: ignore[attr-defined]
    for _, path in migrations:
        sql = path.read_text()
        db_migrate._execute_migration_sql(conn, sql)  # type: ignore[attr-defined]

    try:
        yield conn
    finally:
        conn.close()


@pytest.fixture
def project_db_connection_factory(
    tmp_path: Path,
) -> Callable[[str], sqlite3.Connection]:
    """Factory for project DB connections with different backing modes.

    Modes:
    - \"memory\": in-memory SQLite with migrated project schema.
    - \"temp\": on-disk project DB under pytest tmp_path (fresh per call).
    """

    counter = 0

    def factory(kind: str = "temp") -> sqlite3.Connection:
        nonlocal counter
        if kind == "memory":
            conn = sqlite3.connect(":memory:")
            conn.row_factory = sqlite3.Row
            enable_wal(conn)
            migrations = db_migrate._list_migrations(db_migrate.MIGRATIONS_DIR)  # type: ignore[attr-defined]
            for _, path in migrations:
                sql = path.read_text()
                db_migrate._execute_migration_sql(conn, sql)  # type: ignore[attr-defined]
            return conn

        if kind == "temp":
            counter += 1
            project_root = tmp_path / f"project_conn_{counter}"
            db_path = ensure_project_db(project_root)
            conn = sqlite3.connect(str(db_path))
            conn.row_factory = sqlite3.Row
            enable_wal(conn)
            return conn

        raise ValueError(f"Unknown project DB kind: {kind!r}")

    return factory

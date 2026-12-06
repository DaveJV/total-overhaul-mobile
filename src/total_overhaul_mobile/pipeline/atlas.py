"""Pinned-encoder handling for textures that exceed the target texture limit.

Only a texture whose largest dimension exceeds the target limit and which
cannot be brought under the limit by dropping top mips is a candidate.  The
reference profile yields exactly one: ``tx_imperial_atlas1_n.dds``.

The encoder is user-supplied and never downloaded.  Its identity is pinned; a
missing file or a different hash fails closed before execution.  Validation is
independent of the encoder: the source and output are decoded with a small
pure-Python BC1 decoder and compared on a deterministic normal map sample grid.

``--atlas-policy keep-original`` is an explicit opt-out.  It leaves the atlas
byte-identical and records that the result exceeds the assumed limit and is not
reference-equivalent.
"""

from __future__ import annotations

import math
import os
import shutil
import struct
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

from total_overhaul_mobile.textures.headers import DdsError, TextureMeta, read_texture_meta
from total_overhaul_mobile.textures.strip import analyze_top_mip_strip

from .util import atomic_write_json, now_iso, sha256_file

MAX_TEXTURE_SIZE = 16384
REFERENCE_ENCODER_NAME = "texconv"
REFERENCE_ENCODER_VERSION = "DirectXTex may2026"
REFERENCE_ENCODER_SHA256 = (
    "dcfdec10244e02cf5037fba089c55fb7e1326b1c8181742d77d15fa5cb5eef06"
)
REFERENCE_OUTPUT_SHA256 = (
    "33e7d424d1ac19675cebe3ef84494a79110bdb60f551d78b0b24d6275d27a1d5"
)  # full digest of the reference output; a different hash is reported, not fatal

# The assembly gate consumes this exact evidence schema.  Keep the producer and
# the gate in sync: a value that is not one of these strings is rejected.
OVERRIDE_METHOD = "external_aspect_preserving_resize"
DECODED_PIXEL_METHOD = "independent_bc1_normal_map_compare"

DEFAULT_P95_LIMIT_DEG = 12.0
DEFAULT_LENGTH_BAND = (0.8, 1.2)
DEFAULT_LENGTH_TOLERANCE = 0.01


class AtlasDependencyError(RuntimeError):
    """A required external dependency or validation input is unavailable."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


class AtlasValidationError(RuntimeError):
    def __init__(self, code: str, detail: str, metrics: dict[str, Any] | None = None) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail
        self.metrics = metrics or {}


@dataclass(frozen=True)
class EncoderPin:
    name: str
    version: str
    sha256: str

    def to_json(self) -> dict[str, str]:
        return {"name": self.name, "version": self.version, "sha256": self.sha256}


REFERENCE_ENCODER = EncoderPin(
    name=REFERENCE_ENCODER_NAME,
    version=REFERENCE_ENCODER_VERSION,
    sha256=REFERENCE_ENCODER_SHA256,
)


@dataclass(frozen=True)
class AtlasCandidate:
    asset_id: str
    relative_path: str
    source_path: str
    width: int
    height: int
    mipmaps: int
    format_label: str
    source_bytes: int
    protected: bool
    semantic_class: str
    reason: str

    def dimensions(self, limit: int = MAX_TEXTURE_SIZE) -> tuple[int, int]:
        return atlas_dimensions(self.width, self.height, limit)

    def to_json(self) -> dict[str, Any]:
        width, height = self.dimensions()
        return {
            "asset_id": self.asset_id,
            "relative_path": self.relative_path,
            "source_path": self.source_path,
            "source_width": self.width,
            "source_height": self.height,
            "source_mipmaps": self.mipmaps,
            "source_format": self.format_label,
            "source_bytes": self.source_bytes,
            "protected": self.protected,
            "semantic_class": self.semantic_class,
            "target_width": width,
            "target_height": height,
            "reason": self.reason,
        }


@dataclass
class AtlasResult:
    status: str
    applied: bool
    candidates: list[AtlasCandidate] = field(default_factory=list)
    override_path: Path | None = None
    document: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        return {
            "schema": "tom-atlas-1",
            "status": self.status,
            "applied": self.applied,
            "candidate_count": len(self.candidates),
            "candidates": [item.to_json() for item in self.candidates],
            "override": str(self.override_path) if self.override_path else None,
            "warnings": list(self.warnings),
            "limitations": list(self.limitations),
        }


def atlas_dimensions(width: int, height: int, limit: int = MAX_TEXTURE_SIZE) -> tuple[int, int]:
    """Long side at the limit, aspect preserved, short side on a 4-pixel grid."""

    if width <= 0 or height <= 0:
        raise ValueError("source dimensions must be positive")
    if max(width, height) <= limit:
        return width, height
    def aligned(value: float) -> int:
        return max(4, int(round(value / 4.0)) * 4)

    if height >= width:
        target_h = limit
        target_w = aligned(limit * width / height)
    else:
        target_w = limit
        target_h = aligned(limit * height / width)
    return target_w, target_h


def _mip_count(meta: TextureMeta) -> int:
    return max(1, int(meta.mipmaps or 1))


def find_candidates(
    rows: Iterable[dict[str, Any]],
    *,
    limit: int = MAX_TEXTURE_SIZE,
) -> list[AtlasCandidate]:
    """Return every DDS that cannot reach ``limit`` by top-mip stripping."""

    candidates: list[AtlasCandidate] = []
    for row in rows:
        if not row.get("is_dds") or row.get("in_archive"):
            continue
        width = int(row.get("width") or 0)
        height = int(row.get("height") or 0)
        if max(width, height) <= limit:
            continue
        source = Path(str(row.get("source_path", "")))
        if not source.is_file():
            raise AtlasDependencyError(
                "atlas_source_missing", f"candidate source is missing: {source}"
            )
        strip = analyze_top_mip_strip(source, limit)
        if strip.eligible and max(strip.output_width or 0, strip.output_height or 0) <= limit:
            continue
        reason = strip.reason or (
            f"{width}x{height} cannot reach {limit}px by dropping top mips"
        )
        candidates.append(
            AtlasCandidate(
                asset_id=str(row.get("asset_id", "")),
                relative_path=str(row.get("relative_path", "")),
                source_path=str(source),
                width=width,
                height=height,
                mipmaps=int(row.get("mipmaps") or 1),
                format_label=str(row.get("format") or ""),
                source_bytes=int(row.get("actual_bytes") or source.stat().st_size),
                protected=bool(row.get("protected")),
                semantic_class=str(row.get("semantic_class") or ""),
                reason=reason,
            )
        )
    return sorted(candidates, key=lambda item: item.relative_path)


def verify_encoder(path: str | Path, pin: EncoderPin = REFERENCE_ENCODER) -> dict[str, Any]:
    encoder = Path(path)
    if not encoder.is_file():
        raise AtlasDependencyError(
            "atlas_encoder_missing",
            (
                f"pinned {pin.name} {pin.version} was not found at {encoder}. "
                "Supply the exact user-owned binary; the tool never downloads it."
            ),
        )
    actual = sha256_file(encoder)
    if actual.lower() != pin.sha256.lower():
        raise AtlasDependencyError(
            "atlas_encoder_mismatch",
            (
                f"{encoder} has sha256 {actual}, expected {pin.sha256} "
                f"for {pin.name} {pin.version}"
            ),
        )
    return {
        "name": pin.name,
        "version": pin.version,
        "sha256": actual,
        "path": str(encoder),
    }


def _texconv_format(label: str) -> str:
    mapping = {
        "BC1": "BC1_UNORM",
        "BC2": "BC2_UNORM",
        "BC3": "BC3_UNORM",
        "BC1_UNORM": "BC1_UNORM",
        "BC1_UNORM_SRGB": "BC1_UNORM_SRGB",
        "BC2_UNORM": "BC2_UNORM",
        "BC2_UNORM_SRGB": "BC2_UNORM_SRGB",
        "BC3_UNORM": "BC3_UNORM",
        "BC3_UNORM_SRGB": "BC3_UNORM_SRGB",
    }
    if label not in mapping:
        raise AtlasDependencyError(
            "atlas_unsupported_format",
            f"the pinned recipe does not handle DDS format {label!r}",
        )
    return mapping[label]


def run_encoder(
    encoder: str | Path,
    source: str | Path,
    stage_dir: str | Path,
    *,
    width: int,
    height: int,
    mipmaps: int,
    format_label: str,
    timeout: float = 1800.0,
    runner: Callable[..., Any] | None = None,
) -> Path:
    """Run the pinned recipe with the source copied into a work directory."""

    stage = Path(stage_dir)
    work = stage / "work"
    output = stage / "out"
    work.mkdir(parents=True, exist_ok=True)
    output.mkdir(parents=True, exist_ok=True)
    copied = work / Path(source).name
    shutil.copyfile(source, copied)
    command = [
        str(encoder),
        "-nologo",
        "-nogpu",
        "-f",
        _texconv_format(format_label),
        "-w",
        str(width),
        "-h",
        str(height),
        "-m",
        str(max(1, mipmaps)),
        "-y",
        "-o",
        str(output),
        str(copied),
    ]
    if runner is None:
        run_kwargs: dict[str, Any] = {
            "cwd": stage,
            "capture_output": True,
            "text": True,
            "timeout": timeout,
            "check": False,
            # Never let a windowed executable inherit an invalid null stdin.
            "stdin": subprocess.DEVNULL,
        }
        if os.name == "nt":
            run_kwargs["creationflags"] = (
                subprocess.CREATE_NEW_PROCESS_GROUP
                | getattr(subprocess, "CREATE_NO_WINDOW", 0)
            )
        try:
            completed = subprocess.run(command, **run_kwargs)
        except OSError as exc:
            raise AtlasDependencyError(
                "atlas_encoder_failed", f"could not start the encoder: {exc}"
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise AtlasDependencyError(
                "atlas_encoder_timeout", f"encoder exceeded {timeout} seconds"
            ) from exc
        if completed.returncode != 0:
            tail = (completed.stderr or completed.stdout or "").strip()[-2000:]
            raise AtlasDependencyError(
                "atlas_encoder_failed",
                f"encoder exited {completed.returncode}: {tail}",
            )
    else:
        runner(command, cwd=stage)

    produced = sorted(output.glob("*.dds"))
    if len(produced) != 1:
        raise AtlasDependencyError(
            "atlas_output_missing",
            f"encoder produced {len(produced)} DDS files in {output}",
        )
    return produced[0]


# ---------------------------------------------------------------------------
# Independent BC1 decoding and normal-map validation


def _rgb565(value: int) -> tuple[int, int, int]:
    red = (value >> 11) & 0x1F
    green = (value >> 5) & 0x3F
    blue = value & 0x1F
    return (
        (red << 3) | (red >> 2),
        (green << 2) | (green >> 4),
        (blue << 3) | (blue >> 2),
    )


class Bc1Image:
    """Minimal BC1 reader.  Only mip 0 is sampled."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.meta = read_texture_meta(self.path)
        if not self.meta.format_label.startswith("BC1"):
            raise AtlasDependencyError(
                "atlas_unsupported_format",
                f"{self.path}: independent validator handles BC1 only, found "
                f"{self.meta.format_label}",
            )
        self.width = self.meta.width
        self.height = self.meta.height
        self.header_bytes = self.meta.header_bytes
        self.row_blocks = max(1, (self.width + 3) // 4)
        self._stream = self.path.open("rb")

    def close(self) -> None:
        self._stream.close()

    def __enter__(self) -> "Bc1Image":
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    def _block(self, block_x: int, block_y: int) -> bytes:
        offset = self.header_bytes + (block_y * self.row_blocks + block_x) * 8
        self._stream.seek(offset)
        data = self._stream.read(8)
        if len(data) != 8:
            raise DdsError(f"{self.path}: truncated BC1 block at {offset}")
        return data

    def pixel(self, x: int, y: int) -> tuple[int, int, int]:
        x = min(max(x, 0), self.width - 1)
        y = min(max(y, 0), self.height - 1)
        block_x, block_y = x // 4, y // 4
        local_x, local_y = x % 4, y % 4
        data = self._block(block_x, block_y)
        color0, color1, indices = struct.unpack("<HHI", data)
        c0 = _rgb565(color0)
        c1 = _rgb565(color1)
        if color0 > color1:
            palette = (
                c0,
                c1,
                tuple((2 * c0[i] + c1[i]) // 3 for i in range(3)),
                tuple((c0[i] + 2 * c1[i]) // 3 for i in range(3)),
            )
        else:
            palette = (
                c0,
                c1,
                tuple((c0[i] + c1[i]) // 2 for i in range(3)),
                (0, 0, 0),
            )
        shift = 2 * (local_y * 4 + local_x)
        index = (indices >> shift) & 0b11
        return palette[index]

    def sample(self, u: float, v: float) -> tuple[int, int, int]:
        x = int(round(u * (self.width - 1)))
        y = int(round(v * (self.height - 1)))
        return self.pixel(x, y)


def _normal(pixel: tuple[int, int, int]) -> tuple[float, float, float]:
    return (
        pixel[0] / 255.0 * 2.0 - 1.0,
        pixel[1] / 255.0 * 2.0 - 1.0,
        pixel[2] / 255.0 * 2.0 - 1.0,
    )


def _length(vector: tuple[float, float, float]) -> float:
    return math.sqrt(sum(component * component for component in vector))


def _angle_degrees(first: tuple[float, float, float], second: tuple[float, float, float]) -> float:
    first_len = _length(first)
    second_len = _length(second)
    if first_len < 1e-9 or second_len < 1e-9:
        return 90.0
    dot = sum(a * b for a, b in zip(first, second)) / (first_len * second_len)
    dot = min(1.0, max(-1.0, dot))
    return math.degrees(math.acos(dot))


def _percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(math.ceil(fraction * len(ordered))) - 1))
    return ordered[index]


def normal_metrics(
    source: str | Path,
    output: str | Path,
    *,
    grid: int = 64,
) -> dict[str, Any]:
    angles: list[float] = []
    source_band = 0
    output_band = 0
    total = 0
    with Bc1Image(source) as src, Bc1Image(output) as out:
        for gy in range(grid):
            v = (gy + 0.5) / grid
            for gx in range(grid):
                u = (gx + 0.5) / grid
                source_normal = _normal(src.sample(u, v))
                output_normal = _normal(out.sample(u, v))
                source_length = _length(source_normal)
                output_length = _length(output_normal)
                total += 1
                if DEFAULT_LENGTH_BAND[0] <= source_length <= DEFAULT_LENGTH_BAND[1]:
                    source_band += 1
                if DEFAULT_LENGTH_BAND[0] <= output_length <= DEFAULT_LENGTH_BAND[1]:
                    output_band += 1
                angles.append(_angle_degrees(source_normal, output_normal))
    return {
        "samples": total,
        "grid": grid,
        "mean_angle_deg": round(sum(angles) / max(1, len(angles)), 4),
        "p95_angle_deg": round(_percentile(angles, 0.95), 4),
        "p99_angle_deg": round(_percentile(angles, 0.99), 4),
        "max_angle_deg": round(max(angles) if angles else 0.0, 4),
        "normal_length_fraction": round(output_band / max(1, total), 6),
        "source_normal_length_fraction": round(source_band / max(1, total), 6),
    }


def validate_output(
    source: str | Path,
    output: str | Path,
    *,
    expected_width: int,
    expected_height: int,
    expected_mipmaps: int,
    expected_format: str,
    semantic_class: str = "normal",
    p95_limit_deg: float = DEFAULT_P95_LIMIT_DEG,
    length_tolerance: float = DEFAULT_LENGTH_TOLERANCE,
    grid: int = 64,
) -> dict[str, Any]:
    if semantic_class != "normal":
        raise AtlasDependencyError(
            "atlas_unsupported_semantics",
            (
                f"{source}: the independent validator implements normal-map "
                f"angular comparison only, found semantic class {semantic_class!r}; "
                "refusing to judge it with normal-map metrics"
            ),
        )
    meta = read_texture_meta(Path(output))
    problems: list[str] = []
    if (meta.width, meta.height) != (expected_width, expected_height):
        problems.append(
            f"dimensions {meta.width}x{meta.height} != "
            f"{expected_width}x{expected_height}"
        )
    if max(1, meta.mipmaps) != max(1, expected_mipmaps):
        problems.append(f"mip count {meta.mipmaps} != {expected_mipmaps}")
    if expected_format and meta.format_label != expected_format:
        problems.append(
            f"format {meta.format_label} != {expected_format}"
        )
    if problems:
        raise AtlasValidationError(
            "atlas_header_mismatch", "; ".join(problems), {"header_problems": problems}
        )
    metrics = normal_metrics(source, output, grid=grid)
    errors: list[str] = []
    if metrics["p95_angle_deg"] > p95_limit_deg:
        errors.append(
            f"p95 angle {metrics['p95_angle_deg']} exceeds {p95_limit_deg}"
        )
    if (
        metrics["normal_length_fraction"]
        < metrics["source_normal_length_fraction"] - length_tolerance
    ):
        errors.append(
            "normal length fraction "
            f"{metrics['normal_length_fraction']} is below source "
            f"{metrics['source_normal_length_fraction']} by more than "
            f"{length_tolerance}"
        )
    validation = {
        **metrics,
        "p95_limit_deg": p95_limit_deg,
        "length_tolerance": length_tolerance,
        "header_ok": True,
        "ok": not errors,
        "errors": errors,
        "byte_identical": False,
    }
    if errors:
        raise AtlasValidationError(
            "atlas_validation_failed", "; ".join(errors), validation
        )
    return validation


def decoded_pixel_evidence(validation: dict[str, Any]) -> dict[str, Any]:
    """Map the independent BC1 metrics into the consumer evidence schema.

    This is the same decode that :func:`normal_metrics` performed; it is
    restated as an explicit, self-describing record so the assembly gate can
    check *what* was validated rather than only that a field is present.  It is
    decoded-pixel evidence, not a human visual review.
    """

    return {
        "method": DECODED_PIXEL_METHOD,
        "decoder": "builtin_pure_python_bc1",
        "independent_of_encoder": True,
        "source_decoded": True,
        "output_decoded": True,
        "semantic_class": "normal",
        "samples": validation["samples"],
        "grid": validation["grid"],
        "mean_angle_deg": validation["mean_angle_deg"],
        "p95_angle_deg": validation["p95_angle_deg"],
        "p99_angle_deg": validation["p99_angle_deg"],
        "max_angle_deg": validation["max_angle_deg"],
        "normal_length_fraction": validation["normal_length_fraction"],
        "source_normal_length_fraction": validation[
            "source_normal_length_fraction"
        ],
        "p95_limit_deg": validation["p95_limit_deg"],
        "length_tolerance": validation["length_tolerance"],
        "ok": validation["ok"],
        "byte_identical": False,
    }


def resolve_atlas(
    rows: Iterable[dict[str, Any]],
    *,
    policy: str,
    encoder_path: str | Path | None,
    out_dir: str | Path,
    limit: int = MAX_TEXTURE_SIZE,
    pin: EncoderPin = REFERENCE_ENCODER,
    runner: Callable[..., Any] | None = None,
    grid: int = 64,
) -> AtlasResult:
    candidates = find_candidates(rows, limit=limit)
    if not candidates:
        return AtlasResult(status="not_applicable", applied=False)
    if len(candidates) > 1:
        names = ", ".join(item.relative_path for item in candidates)
        raise AtlasDependencyError(
            "atlas_candidate_ambiguous",
            (
                f"{len(candidates)} textures need an encoder ({names}); the alpha "
                "pipeline requires exactly one selected candidate"
            ),
        )
    candidate = candidates[0]
    if policy == "keep-original":
        return AtlasResult(
            status="kept_original",
            applied=False,
            candidates=candidates,
            limitations=[
                (
                    f"{candidate.relative_path} is {candidate.width}x{candidate.height} "
                    f"and exceeds the assumed {limit}px target limit; it is kept "
                    "byte-identical and the result is not reference-equivalent"
                )
            ],
            warnings=[
                "atlas_policy=keep-original was selected explicitly; supply the "
                "pinned encoder to reproduce the reference atlas"
            ],
        )
    if policy != "pinned-required":
        raise AtlasDependencyError("atlas_policy_invalid", f"unknown policy {policy!r}")
    if candidate.semantic_class != "normal":
        raise AtlasDependencyError(
            "atlas_unsupported_semantics",
            (
                f"{candidate.relative_path} is semantic class "
                f"{candidate.semantic_class!r}; the independent validator "
                "implements normal-map angular comparison only, so the candidate "
                "is refused instead of being judged with normal-map metrics"
            ),
        )
    if candidate.protected:
        raise AtlasDependencyError(
            "atlas_candidate_protected",
            (
                f"{candidate.relative_path} is protected by the semantic policy "
                f"({candidate.semantic_class}); refusing an unvalidated override"
            ),
        )
    if encoder_path in (None, ""):
        raise AtlasDependencyError(
            "atlas_encoder_missing",
            (
                "a texture exceeds the target limit and no pinned encoder was "
                "configured. Set build.encoder to the user-owned texconv binary "
                f"({pin.name} {pin.version}, sha256 {pin.sha256})."
            ),
        )
    identity = verify_encoder(encoder_path, pin)
    width, height = candidate.dimensions(limit)
    stage = Path(out_dir)
    output = run_encoder(
        encoder_path,
        candidate.source_path,
        stage,
        width=width,
        height=height,
        mipmaps=candidate.mipmaps,
        format_label=candidate.format_label,
        runner=runner,
    )
    validation = validate_output(
        candidate.source_path,
        output,
        expected_width=width,
        expected_height=height,
        expected_mipmaps=candidate.mipmaps,
        expected_format=candidate.format_label,
        semantic_class=candidate.semantic_class,
        grid=grid,
    )
    source_sha = sha256_file(candidate.source_path)
    output_sha = sha256_file(output)
    reference_identical = output_sha.lower() == REFERENCE_OUTPUT_SHA256
    document = {
        "schema": "tom-atlas-override-1",
        "asset_id": candidate.asset_id,
        "relative_path": candidate.relative_path,
        "source_sha256": source_sha,
        "output_path": str(output),
        "output_sha256": output_sha,
        "transform": {
            "method": OVERRIDE_METHOD,
            "resampling": True,
            "encoder": identity,
            "source_width": candidate.width,
            "source_height": candidate.height,
            "source_mipmaps": candidate.mipmaps,
            "output_width": width,
            "output_height": height,
            "output_mipmaps": candidate.mipmaps,
            "format": candidate.format_label,
            "output_bytes": output.stat().st_size,
            "target_max_texture_size": limit,
            "reason": candidate.reason,
        },
        "validation": {
            **validation,
            "decoded_pixel_validation": decoded_pixel_evidence(validation),
            "visual_review": {
                "performed": False,
                "reason": (
                    "the automated alpha pipeline does not perform human visual "
                    "review; the independent decoded BC1 comparison is the only "
                    "visual evidence recorded"
                ),
            },
            "reference_identical": reference_identical,
            "reference_output_sha256": REFERENCE_OUTPUT_SHA256,
            "validated_at": now_iso(),
        },
    }
    override_path = stage / "override.json"
    atomic_write_json(override_path, document)
    warnings: list[str] = []
    if not reference_identical:
        warnings.append(
            "encoder output hash differs from the recorded full reference "
            "sha256; validation passed, so this is reported, not failed"
        )
    return AtlasResult(
        status="applied",
        applied=True,
        candidates=candidates,
        override_path=override_path,
        document=document,
        warnings=warnings,
        limitations=[
            (
                "the atlas override has no human visual review; acceptance rests "
                "on an independent decoded BC1 normal comparison, which is not a "
                "visual-quality proof"
            )
        ],
    )

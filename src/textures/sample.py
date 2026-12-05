"""Bounded, read-only sample validation in an explicit staging directory.

The planner's size model is validated against every parsed source header.  This
helper additionally copies a small deterministic sample of real files into a
caller-supplied staging directory, re-parses the copies, confirms byte identity
and, unless disabled, removes the copies again.  It performs no transformation
and never writes to the source.
"""

from __future__ import annotations

import hashlib
import shutil
from dataclasses import dataclass
from pathlib import Path

from .headers import TextureMeta, read_texture_meta

DEFAULT_MAX_FILES = 8
DEFAULT_MAX_BYTES = 32 * 1024 * 1024
DEFAULT_MAX_FILE_BYTES = 8 * 1024 * 1024


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass(frozen=True)
class SampleCandidate:
    asset_id: str
    relative_path: str
    source_path: Path
    bytes: int
    format_label: str
    semantic_class: str


def _meta_dict(meta: TextureMeta) -> dict:
    return {
        "width": meta.width,
        "height": meta.height,
        "depth": meta.depth,
        "mipmaps": meta.mipmaps,
        "format_label": meta.format_label,
        "bit_count": meta.bit_count,
        "alpha_capable": meta.alpha_capable,
        "cubemap": meta.cubemap,
        "volume": meta.volume,
        "array_size": meta.array_size,
        "header_bytes": meta.header_bytes,
    }


def validate_sample(
    candidates: list[SampleCandidate],
    staging_dir: Path,
    *,
    max_files: int = DEFAULT_MAX_FILES,
    max_bytes: int = DEFAULT_MAX_BYTES,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
    cleanup: bool = True,
) -> dict:
    """Copy a bounded stratified sample to staging, verify it, then clean up."""

    chosen: list[SampleCandidate] = []
    seen_groups: set[tuple[str, str]] = set()
    total = 0
    for candidate in candidates:
        if len(chosen) >= max_files:
            break
        if candidate.bytes > max_file_bytes or total + candidate.bytes > max_bytes:
            continue
        group = (candidate.format_label, candidate.semantic_class)
        if group in seen_groups:
            continue
        seen_groups.add(group)
        chosen.append(candidate)
        total += candidate.bytes

    staging_dir.mkdir(parents=True, exist_ok=True)
    results: list[dict] = []
    for index, candidate in enumerate(chosen):
        source = Path(candidate.source_path)
        destination = staging_dir / f"{index:02d}_{source.name}"
        source_hash = sha256_file(source)
        shutil.copy2(source, destination)
        copy_hash = sha256_file(destination)
        source_meta = read_texture_meta(source)
        copy_meta = read_texture_meta(destination)
        metadata_match = _meta_dict(source_meta) == _meta_dict(copy_meta)
        results.append(
            {
                "asset_id": candidate.asset_id,
                "relative_path": candidate.relative_path,
                "bytes": candidate.bytes,
                "format": candidate.format_label,
                "semantic_class": candidate.semantic_class,
                "source_sha256": source_hash,
                "copy_sha256": copy_hash,
                "hash_match": source_hash == copy_hash,
                "metadata_match": metadata_match,
                "source_unchanged": sha256_file(source) == source_hash,
            }
        )
        if cleanup:
            destination.unlink()

    return {
        "staging_dir": str(staging_dir),
        "requested": len(candidates),
        "selected": len(chosen),
        "bytes": total,
        "cleanup": cleanup,
        "all_hash_match": all(item["hash_match"] for item in results),
        "all_metadata_match": all(item["metadata_match"] for item in results),
        "all_sources_unchanged": all(item["source_unchanged"] for item in results),
        "samples": results,
    }

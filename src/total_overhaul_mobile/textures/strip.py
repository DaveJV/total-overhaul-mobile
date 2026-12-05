"""Byte-preserving DDS top-mip stripping for the 1024 texture tier.

The transform never resamples pixels.  It removes whole top mip levels until
the longest side fits the tier, rewrites only the dimension/mip/pitch fields of
the DDS header, and copies the remaining encoded payload bytes unchanged.  That
keeps BC1/2/3 block payloads, raw pixels, alpha channels, normal-map encodings
and every surviving mip level byte-for-byte identical to the source.

Strict validation comes first.  A file is eligible only when it is a legacy or
DX10 2D single-surface BC1/BC2/BC3 texture, or an appropriate legacy
uncompressed 8/16/24/32-bit RGB(A)/luminance texture, with consistent header
flags and a file size that exactly matches the declared header plus mip chain.
Anything ambiguous is refused and kept unchanged.
"""

from __future__ import annotations

import hashlib
import struct
from dataclasses import dataclass
from pathlib import Path

from total_overhaul_mobile.inventory.dds import DXGI_FORMATS, DXT_FOURCC, DdsError

from .headers import DDS_DX10_HEADER_BYTES, DDS_HEADER_BYTES, HEADER_SIZE, read_texture_meta
from .sizing import chain_bytes, mip_dimensions, surface_bytes

DDS_MAGIC = b"DDS "

DDSD_CAPS = 0x1
DDSD_HEIGHT = 0x2
DDSD_WIDTH = 0x4
DDSD_PITCH = 0x8
DDSD_PIXELFORMAT = 0x1000
DDSD_MIPMAPCOUNT = 0x20000
DDSD_LINEARSIZE = 0x80000

DDPF_ALPHAPIXELS = 0x1
DDPF_FOURCC = 0x4
DDPF_RGB = 0x40
DDPF_LUMINANCE = 0x20000

DDSCAPS_COMPLEX = 0x8
DDSCAPS_TEXTURE = 0x1000
DDSCAPS_MIPMAP = 0x400000
DDSCAPS2_CUBEMAP = 0x200
DDSCAPS2_VOLUME = 0x200000

D3D10_RESOURCE_DIMENSION_TEXTURE2D = 3
D3D10_RESOURCE_MISC_TEXTURECUBE = 0x4

DEFAULT_ASPECT_LIMIT = 8.0

# Reasons that are benign keeps rather than validation failures.
KEEP_REASONS = frozenset(
    {
        "already_within_tier",
        "no_mipmaps",
        "insufficient_mipmaps",
        "anomalous_aspect",
        "unsupported_format",
        "unsupported_container",
        "invalid_flags",
        "payload_geometry_mismatch",
        "too_small",
        "bad_magic",
        "bad_header_size",
        "bad_pixel_format",
        "zero_dimension",
        "unsupported_bit_count",
    }
)

_RAW_BIT_COUNTS = frozenset({8, 16, 24, 32})


class StripError(ValueError):
    """Raised when a strip plan cannot be applied safely."""


@dataclass(frozen=True)
class StripPlan:
    """Validation and geometry for dropping zero or more top mip levels."""

    tier: int
    eligible: bool
    reason: str | None
    detail: str | None
    source_bytes: int
    header_bytes: int
    width: int | None
    height: int | None
    depth: int | None
    mipmaps: int | None
    format_label: str | None
    family: str | None
    alpha_capable: bool
    output_width: int | None = None
    output_height: int | None = None
    output_mipmaps: int | None = None
    dropped_levels: int = 0
    payload_offset: int | None = None
    payload_bytes: int | None = None
    output_bytes: int | None = None
    saved_bytes: int = 0
    aspect_ratio: float | None = None

    def as_dict(self) -> dict:
        return {
            "tier": self.tier,
            "eligible": self.eligible,
            "reason": self.reason,
            "detail": self.detail,
            "source_bytes": self.source_bytes,
            "header_bytes": self.header_bytes,
            "width": self.width,
            "height": self.height,
            "depth": self.depth,
            "mipmaps": self.mipmaps,
            "format": self.format_label,
            "family": self.family,
            "alpha_capable": self.alpha_capable,
            "output_width": self.output_width,
            "output_height": self.output_height,
            "output_mipmaps": self.output_mipmaps,
            "dropped_levels": self.dropped_levels,
            "payload_offset": self.payload_offset,
            "payload_bytes": self.payload_bytes,
            "output_bytes": self.output_bytes,
            "saved_bytes": self.saved_bytes,
            "aspect_ratio": round(self.aspect_ratio, 4) if self.aspect_ratio else None,
            "operation": "drop_top_mips" if self.eligible else "keep",
        }


def _refuse(
    *,
    tier: int,
    reason: str,
    detail: str,
    source_bytes: int,
    header_bytes: int = DDS_HEADER_BYTES,
    width: int | None = None,
    height: int | None = None,
    depth: int | None = None,
    mipmaps: int | None = None,
    format_label: str | None = None,
    family: str | None = None,
    alpha_capable: bool = False,
) -> StripPlan:
    return StripPlan(
        tier=tier,
        eligible=False,
        reason=reason,
        detail=detail,
        source_bytes=source_bytes,
        header_bytes=header_bytes,
        width=width,
        height=height,
        depth=depth,
        mipmaps=mipmaps,
        format_label=format_label,
        family=family,
        alpha_capable=alpha_capable,
    )


def _classify_format(header: bytes, pf_flags: int, fourcc: str, bit_count: int) -> tuple[str | None, str | None, str | None]:
    """Return (family, format_label, refusal_reason)."""

    if fourcc == "DX10":
        if len(header) < DDS_DX10_HEADER_BYTES:
            return None, None, "bad_header_size"
        dxgi, dimension, misc_flag, array_size, _misc2 = struct.unpack_from(
            "<IIIII", header, DDS_HEADER_BYTES
        )
        if dimension != D3D10_RESOURCE_DIMENSION_TEXTURE2D:
            return None, None, "unsupported_container"
        if array_size != 1:
            return None, None, "unsupported_container"
        if misc_flag & D3D10_RESOURCE_MISC_TEXTURECUBE:
            return None, None, "unsupported_container"
        label = DXGI_FORMATS.get(dxgi, f"DXGI_{dxgi}")
        if label.startswith("BC1"):
            return "bc1", label, None
        if label.startswith("BC2"):
            return "bc2", label, None
        if label.startswith("BC3"):
            return "bc3", label, None
        return None, label, "unsupported_format"

    if fourcc:
        label = DXT_FOURCC.get(fourcc)
        if label == "BC1":
            return "bc1", label, None
        if label == "BC2":
            return "bc2", label, None
        if label == "BC3":
            return "bc3", label, None
        return None, label or fourcc, "unsupported_format"

    if pf_flags & DDPF_FOURCC:
        return None, None, "unsupported_format"
    if not (pf_flags & (DDPF_RGB | DDPF_LUMINANCE | DDPF_ALPHAPIXELS)):
        return None, None, "unsupported_format"
    if bit_count not in _RAW_BIT_COUNTS:
        return None, None, "unsupported_bit_count"
    return "raw", f"UNCOMPRESSED_{bit_count}BIT", None


def analyze_top_mip_strip(
    path: Path,
    tier: int,
    *,
    aspect_limit: float = DEFAULT_ASPECT_LIMIT,
) -> StripPlan:
    """Validate a DDS file and plan how many top mips must be dropped.

    The check is read-only.  It never trusts the filename or the inventory
    row: the header flags, dimensions, mip count, format and whole payload size
    must all agree before a plan is eligible.
    """

    if tier <= 0:
        raise ValueError("tier must be positive")

    try:
        source_bytes = path.stat().st_size
    except OSError as exc:
        return _refuse(tier=tier, reason="too_small", detail=str(exc), source_bytes=0)

    try:
        with path.open("rb") as stream:
            blob = stream.read(DDS_DX10_HEADER_BYTES)
    except OSError as exc:
        return _refuse(tier=tier, reason="too_small", detail=str(exc), source_bytes=source_bytes)

    if len(blob) < DDS_HEADER_BYTES:
        return _refuse(
            tier=tier,
            reason="too_small",
            detail=f"{len(blob)} header bytes, need {DDS_HEADER_BYTES}",
            source_bytes=source_bytes,
        )
    if blob[:4] != DDS_MAGIC:
        return _refuse(tier=tier, reason="bad_magic", detail="missing DDS magic", source_bytes=source_bytes)

    header = blob[4:4 + HEADER_SIZE]
    size, flags, height, width, _pitch_or_linear_size, depth, mipmaps = struct.unpack_from(
        "<IIIIIII", header, 0
    )
    if size != HEADER_SIZE:
        return _refuse(
            tier=tier,
            reason="bad_header_size",
            detail=f"declared header size {size}",
            source_bytes=source_bytes,
        )
    if width == 0 or height == 0:
        return _refuse(
            tier=tier,
            reason="zero_dimension",
            detail=f"{width}x{height}",
            source_bytes=source_bytes,
        )

    pf_size, pf_flags, fourcc_raw, bit_count = struct.unpack_from("<IIII", header, 72)
    if pf_size != 32:
        return _refuse(
            tier=tier,
            reason="bad_pixel_format",
            detail=f"declared pixel format size {pf_size}",
            source_bytes=source_bytes,
            width=width,
            height=height,
        )
    caps = struct.unpack_from("<I", header, 104)[0]
    caps2 = struct.unpack_from("<I", header, 108)[0]
    alpha_mask = struct.unpack_from("<I", header, 100)[0]
    fourcc = ""
    if pf_flags & DDPF_FOURCC:
        fourcc = fourcc_raw.to_bytes(4, "little").decode("latin-1").rstrip("\0")

    mipmaps = max(mipmaps, 1)
    depth = max(depth, 1)
    header_bytes = DDS_DX10_HEADER_BYTES if fourcc == "DX10" else DDS_HEADER_BYTES

    def refuse(reason: str, detail: str, *, label: str | None = None, family: str | None = None,
               alpha: bool = False, header_size: int = header_bytes) -> StripPlan:
        return _refuse(
            tier=tier,
            reason=reason,
            detail=detail,
            source_bytes=source_bytes,
            header_bytes=header_size,
            width=width,
            height=height,
            depth=depth,
            mipmaps=mipmaps,
            format_label=label,
            family=family,
            alpha_capable=alpha,
        )

    if depth > 1 or caps2 & DDSCAPS2_VOLUME:
        return refuse(
            "unsupported_container",
            f"volume depth={depth} caps2=0x{caps2:08x}",
            header_size=header_bytes,
        )
    if caps2 & DDSCAPS2_CUBEMAP:
        return refuse(
            "unsupported_container",
            f"cubemap caps2=0x{caps2:08x}",
            header_size=header_bytes,
        )

    family, label, refusal = _classify_format(blob, pf_flags, fourcc, bit_count)
    alpha_capable = bool(alpha_mask) or bool(pf_flags & DDPF_ALPHAPIXELS)
    if label is not None:
        alpha_capable = alpha_capable or label.startswith(("BC2", "BC3"))
    if refusal is not None:
        return refuse(refusal, f"format={label or fourcc or bit_count}", label=label, family=family, alpha=alpha_capable)

    required = DDSD_CAPS | DDSD_HEIGHT | DDSD_WIDTH | DDSD_PIXELFORMAT
    missing = [name for bit, name in (
        (DDSD_CAPS, "CAPS"),
        (DDSD_HEIGHT, "HEIGHT"),
        (DDSD_WIDTH, "WIDTH"),
        (DDSD_PIXELFORMAT, "PIXELFORMAT"),
    ) if not flags & bit]
    if missing:
        return refuse("invalid_flags", f"missing flags {missing}", label=label, family=family, alpha=alpha_capable)
    if mipmaps > 1:
        if not flags & DDSD_MIPMAPCOUNT:
            return refuse("invalid_flags", "mipmaps declared without DDSD_MIPMAPCOUNT", label=label, family=family, alpha=alpha_capable)
        if not caps & DDSCAPS_MIPMAP:
            return refuse("invalid_flags", "mipmaps declared without DDSCAPS_MIPMAP", label=label, family=family, alpha=alpha_capable)
        if not caps & DDSCAPS_COMPLEX:
            return refuse("invalid_flags", "mipmaps declared without DDSCAPS_COMPLEX", label=label, family=family, alpha=alpha_capable)

    expected_payload = chain_bytes(width, height, mipmaps, label, depth=depth)
    if expected_payload is None:
        return refuse("unsupported_format", f"cannot size {label}", label=label, family=family, alpha=alpha_capable)
    expected_bytes = header_bytes + expected_payload
    if source_bytes != expected_bytes:
        return refuse(
            "payload_geometry_mismatch",
            f"file {source_bytes} bytes, declared chain implies {expected_bytes}",
            label=label,
            family=family,
            alpha=alpha_capable,
        )

    max_dim = max(width, height)
    aspect = max_dim / max(1, min(width, height))
    if max_dim <= tier:
        plan = refuse("already_within_tier", f"{width}x{height} <= {tier}", label=label, family=family, alpha=alpha_capable)
        return StripPlan(**{**plan.__dict__, "aspect_ratio": aspect})
    if aspect > aspect_limit:
        plan = refuse(
            "anomalous_aspect",
            f"{width}x{height} aspect {aspect:.2f} > {aspect_limit}",
            label=label,
            family=family,
            alpha=alpha_capable,
        )
        return StripPlan(**{**plan.__dict__, "aspect_ratio": aspect})
    if mipmaps <= 1:
        plan = refuse("no_mipmaps", f"{width}x{height} has a single mip", label=label, family=family, alpha=alpha_capable)
        return StripPlan(**{**plan.__dict__, "aspect_ratio": aspect})

    dimensions = mip_dimensions(width, height)
    dropped = 0
    while dropped < mipmaps - 1 and max(dimensions[dropped]) > tier:
        dropped += 1
    output_width, output_height = dimensions[dropped]
    output_mipmaps = mipmaps - dropped
    if max(output_width, output_height) > tier:
        plan = refuse(
            "insufficient_mipmaps",
            f"{width}x{height} with {mipmaps} mips can only reach {output_width}x{output_height}",
            label=label,
            family=family,
            alpha=alpha_capable,
        )
        return StripPlan(**{**plan.__dict__, "aspect_ratio": aspect})

    dropped_payload = chain_bytes(width, height, dropped, label) if dropped else 0
    if dropped_payload is None:
        return refuse("unsupported_format", f"cannot size dropped mips for {label}", label=label, family=family, alpha=alpha_capable)
    retained_payload = chain_bytes(output_width, output_height, output_mipmaps, label)
    if retained_payload is None:
        return refuse("unsupported_format", f"cannot size output mips for {label}", label=label, family=family, alpha=alpha_capable)
    payload_offset = header_bytes + dropped_payload
    output_bytes = header_bytes + retained_payload
    if payload_offset + retained_payload != source_bytes:
        return refuse(
            "payload_geometry_mismatch",
            f"retained slice {payload_offset}+{retained_payload} != {source_bytes}",
            label=label,
            family=family,
            alpha=alpha_capable,
        )

    return StripPlan(
        tier=tier,
        eligible=True,
        reason=None,
        detail=None,
        source_bytes=source_bytes,
        header_bytes=header_bytes,
        width=width,
        height=height,
        depth=depth,
        mipmaps=mipmaps,
        format_label=label,
        family=family,
        alpha_capable=alpha_capable,
        output_width=output_width,
        output_height=output_height,
        output_mipmaps=output_mipmaps,
        dropped_levels=dropped,
        payload_offset=payload_offset,
        payload_bytes=retained_payload,
        output_bytes=output_bytes,
        saved_bytes=source_bytes - output_bytes,
        aspect_ratio=aspect,
    )


def _build_header(source_header: bytes, plan: StripPlan) -> bytes:
    """Rewrite only the fields that depend on width, height, mips and pitch."""

    if plan.output_width is None or plan.output_height is None or plan.output_mipmaps is None:
        raise StripError("plan has no output geometry")
    if source_header[:4] != DDS_MAGIC or len(source_header) < plan.header_bytes:
        raise StripError("source header is not a complete DDS header")
    header = bytearray(source_header[4 : 4 + HEADER_SIZE])
    dx10_header = source_header[4 + HEADER_SIZE : plan.header_bytes]
    flags = struct.unpack_from("<I", header, 4)[0]
    caps = struct.unpack_from("<I", header, 104)[0]
    bit_count = struct.unpack_from("<I", header, 84)[0]

    if plan.output_mipmaps > 1:
        flags |= DDSD_MIPMAPCOUNT
        caps |= DDSCAPS_COMPLEX | DDSCAPS_MIPMAP
    else:
        flags &= ~DDSD_MIPMAPCOUNT
        caps &= ~(DDSCAPS_MIPMAP | DDSCAPS_COMPLEX)

    if plan.family == "raw":
        bytes_per_pixel = (bit_count + 7) // 8
        if flags & DDSD_LINEARSIZE:
            pitch = plan.output_width * plan.output_height * bytes_per_pixel
        else:
            flags |= DDSD_PITCH
            flags &= ~DDSD_LINEARSIZE
            pitch = plan.output_width * bytes_per_pixel
    else:
        surface = surface_bytes(plan.output_width, plan.output_height, plan.format_label or "")
        if surface is None:
            raise StripError(f"cannot size output surface for {plan.format_label}")
        flags |= DDSD_LINEARSIZE
        flags &= ~DDSD_PITCH
        pitch = surface

    struct.pack_into("<I", header, 4, flags)
    struct.pack_into("<I", header, 8, plan.output_height)
    struct.pack_into("<I", header, 12, plan.output_width)
    struct.pack_into("<I", header, 16, pitch)
    struct.pack_into("<I", header, 24, plan.output_mipmaps)
    struct.pack_into("<I", header, 104, caps)
    return DDS_MAGIC + bytes(header) + bytes(dx10_header)


def _sha256_range(path: Path, offset: int, length: int, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    remaining = length
    with path.open("rb") as stream:
        stream.seek(offset)
        while remaining:
            chunk = stream.read(min(chunk_size, remaining))
            if not chunk:
                raise StripError(f"{path}: unexpected end of payload")
            digest.update(chunk)
            remaining -= len(chunk)
    return digest.hexdigest()


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def strip_top_mips(
    source: Path,
    destination: Path,
    plan: StripPlan,
    *,
    chunk_size: int = 1024 * 1024,
) -> dict:
    """Write the stripped DDS to staging and verify every invariant.

    The source file is opened read-only and its whole-file hash is checked
    before and after the copy.  The destination payload is compared by hash to
    the exact source mip slice that should survive.
    """

    if not plan.eligible:
        raise StripError(f"refusing to strip: {plan.reason}: {plan.detail}")
    if plan.payload_offset is None or plan.payload_bytes is None or plan.output_bytes is None:
        raise StripError("incomplete strip plan")
    if source.resolve() == destination.resolve():
        raise StripError("destination must differ from source")
    try:
        inside_source = destination.resolve().is_relative_to(source.resolve().parent)
    except (ValueError, OSError):
        inside_source = False
    if inside_source:
        raise StripError("destination must be outside the source directory")

    source_stat = source.stat()
    if source_stat.st_size != plan.source_bytes:
        raise StripError(f"{source}: size changed since planning")
    source_hash_before = sha256_file(source)

    with source.open("rb") as stream:
        source_header = stream.read(plan.header_bytes)
    if len(source_header) != plan.header_bytes:
        raise StripError(f"{source}: truncated header")
    output_header = _build_header(source_header, plan)

    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".tmp")
    try:
        with source.open("rb") as reader, temporary.open("wb") as writer:
            writer.write(output_header)
            reader.seek(plan.payload_offset)
            remaining = plan.payload_bytes
            while remaining:
                chunk = reader.read(min(chunk_size, remaining))
                if not chunk:
                    raise StripError(f"{source}: payload ended early")
                writer.write(chunk)
                remaining -= len(chunk)
        temporary.replace(destination)
    finally:
        if temporary.exists():
            temporary.unlink()

    output_hash = sha256_file(destination)
    source_payload_hash = _sha256_range(source, plan.payload_offset, plan.payload_bytes)
    output_payload_hash = _sha256_range(destination, plan.header_bytes, plan.payload_bytes)
    source_hash_after = sha256_file(source)

    try:
        output_meta = read_texture_meta(destination)
        header_ok = (
            output_meta.width == plan.output_width
            and output_meta.height == plan.output_height
            and output_meta.mipmaps == plan.output_mipmaps
            and output_meta.format_label == plan.format_label
        )
        output_meta_dict = {
            "width": output_meta.width,
            "height": output_meta.height,
            "mipmaps": output_meta.mipmaps,
            "format": output_meta.format_label,
            "alpha_capable": output_meta.alpha_capable,
            "cubemap": output_meta.cubemap,
            "volume": output_meta.volume,
            "array_size": output_meta.array_size,
        }
    except (DdsError, OSError) as exc:
        header_ok = False
        output_meta_dict = {"error": str(exc)}

    return {
        "source_path": str(source),
        "output_path": str(destination),
        "source_bytes": plan.source_bytes,
        "output_bytes": destination.stat().st_size,
        "expected_output_bytes": plan.output_bytes,
        "source_sha256_before": source_hash_before,
        "source_sha256_after": source_hash_after,
        "source_unchanged": source_hash_before == source_hash_after,
        "output_sha256": output_hash,
        "source_payload_sha256": source_payload_hash,
        "output_payload_sha256": output_payload_hash,
        "payload_preserved": source_payload_hash == output_payload_hash,
        "output_size_matches_plan": destination.stat().st_size == plan.output_bytes,
        "header_matches_plan": header_ok,
        "output_header": output_meta_dict,
    }

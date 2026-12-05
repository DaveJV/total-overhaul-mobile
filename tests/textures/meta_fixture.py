from __future__ import annotations

from total_overhaul_mobile.textures.headers import DDS_HEADER_BYTES, TextureMeta


def make_meta(**overrides) -> TextureMeta:
    base = dict(
        width=1024,
        height=1024,
        depth=1,
        mipmaps=11,
        format_label="BC1",
        fourcc="DXT1",
        bit_count=0,
        pitch_or_linear_size=0,
        alpha_pixels=False,
        alpha_capable=False,
        cubemap=False,
        volume=False,
        volume_cap=False,
        array_size=1,
        dxgi_format=None,
        header_bytes=DDS_HEADER_BYTES,
    )
    base.update(overrides)
    return TextureMeta(**base)

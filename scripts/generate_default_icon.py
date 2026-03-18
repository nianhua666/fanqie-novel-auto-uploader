from __future__ import annotations

import struct
import zlib
from pathlib import Path


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + chunk_type
        + data
        + struct.pack(">I", zlib.crc32(chunk_type + data) & 0xFFFFFFFF)
    )


def build_png_icon(size: int = 64) -> bytes:
    # Draw a simple circular orange icon with transparent background.
    center = size / 2 - 0.5
    radius = size * 0.43

    rows = bytearray()
    for y in range(size):
        rows.append(0)
        for x in range(size):
            dx = x - center
            dy = y - center
            dist = (dx * dx + dy * dy) ** 0.5
            if dist <= radius:
                # Soft inner gradient by distance.
                shade = max(0.0, min(1.0, dist / radius))
                r = int(245 - shade * 30)
                g = int(115 - shade * 30)
                b = int(56 - shade * 20)
                a = 255
            else:
                r = g = b = a = 0
            rows.extend([r, g, b, a])

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(rows), level=9)

    return b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", idat) + _png_chunk(b"IEND", b"")


def build_ico_from_png(png_data: bytes, size: int = 64) -> bytes:
    header = struct.pack("<HHH", 0, 1, 1)
    entry = struct.pack(
        "<BBBBHHII",
        0 if size >= 256 else size,
        0 if size >= 256 else size,
        0,
        0,
        1,
        32,
        len(png_data),
        6 + 16,
    )
    return header + entry + png_data


def main() -> int:
    project_root = Path(__file__).resolve().parents[1]
    assets_dir = project_root / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)

    ico_path = assets_dir / "fanqie_uploader.ico"
    png_data = build_png_icon(size=64)
    ico_data = build_ico_from_png(png_data=png_data, size=64)
    ico_path.write_bytes(ico_data)

    print(str(ico_path))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

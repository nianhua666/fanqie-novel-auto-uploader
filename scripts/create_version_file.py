from __future__ import annotations

import argparse
from pathlib import Path


def parse_version(raw: str) -> tuple[int, int, int, int]:
    parts = [int(item) for item in raw.strip().split(".") if item.strip()]
    while len(parts) < 4:
        parts.append(0)
    return tuple(parts[:4])


def build_version_file_content(version: str) -> str:
    major, minor, patch, build = parse_version(version)
    tuple_text = f"({major}, {minor}, {patch}, {build})"

    return f"""# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={tuple_text},
    prodvers={tuple_text},
    mask=0x3F,
    flags=0x0,
    OS=0x4,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable(
        '080404B0',
        [
          StringStruct('CompanyName', 'FanqieUploader Team'),
          StringStruct('FileDescription', 'Fanqie novel chapter uploader'),
          StringStruct('FileVersion', '{version}'),
          StringStruct('InternalName', 'FanqieUploader'),
          StringStruct('LegalCopyright', 'Copyright (c) 2026'),
          StringStruct('OriginalFilename', 'FanqieUploader.exe'),
          StringStruct('ProductName', 'FanqieUploader'),
          StringStruct('ProductVersion', '{version}')
        ]
      )
    ]),
    VarFileInfo([VarStruct('Translation', [2052, 1200])])
  ]
)
"""


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate PyInstaller version file")
    parser.add_argument("--version", required=True, help="App version string, e.g. 0.2.0")
    parser.add_argument("--output", required=True, help="Output file path")
    args = parser.parse_args()

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(build_version_file_content(args.version), encoding="utf-8")
    print(str(output))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

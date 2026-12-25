"""Package the clean-room MV3 extension into Chromium ZIP and Firefox XPI archives."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXT_DIR = ROOT / "extension"
DIST_DIR = ROOT / "dist"


def build_archives() -> tuple[Path, Path]:
    manifest = json.loads((EXT_DIR / "manifest.json").read_text(encoding="utf-8"))
    version = manifest["version"]
    DIST_DIR.mkdir(parents=True, exist_ok=True)
    files = sorted(p for p in EXT_DIR.rglob("*") if p.is_file() and p.name != ".DS_Store")

    chromium_zip = DIST_DIR / f"private-search-companion-{version}-chromium.zip"
    firefox_xpi = DIST_DIR / f"private-search-companion-{version}-firefox.xpi"

    for out_path in (chromium_zip, firefox_xpi):
        with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for item in files:
                arcname = item.relative_to(EXT_DIR).as_posix()
                info = zipfile.ZipInfo(arcname, date_time=(2026, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o644 << 16
                zf.writestr(info, item.read_bytes())

    return chromium_zip, firefox_xpi


if __name__ == "__main__":
    zip_path, xpi_path = build_archives()
    print(f"PACKAGED: {zip_path.name} ({zip_path.stat().st_size} bytes)")
    print(f"PACKAGED: {xpi_path.name} ({xpi_path.stat().st_size} bytes)")

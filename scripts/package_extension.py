"""Package the clean-room MV3 extension into reproducible Chromium ZIP & Firefox XPI + SHA-256."""

from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXT_DIR = ROOT / "extension"
DIST_DIR = ROOT / "dist"


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    digest.update(path.read_bytes())
    return digest.hexdigest()


def build_archives() -> tuple[Path, Path, Path]:
    manifest = json.loads((EXT_DIR / "manifest.json").read_text(encoding="utf-8"))
    version = manifest["version"]
    DIST_DIR.mkdir(parents=True, exist_ok=True)
    files = sorted(
        p
        for p in EXT_DIR.rglob("*")
        if p.is_file() and p.name not in {".DS_Store", "README.md"}
    )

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

    checksum_file = DIST_DIR / f"private-search-companion-{version}-SHA256SUMS.txt"
    lines = [
        f"{_sha256_file(chromium_zip)}  {chromium_zip.name}",
        f"{_sha256_file(firefox_xpi)}  {firefox_xpi.name}",
    ]
    checksum_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return chromium_zip, firefox_xpi, checksum_file


if __name__ == "__main__":
    zip_path, xpi_path, sum_path = build_archives()
    print(f"PACKAGED: {zip_path.name} ({zip_path.stat().st_size} bytes)")
    print(f"PACKAGED: {xpi_path.name} ({xpi_path.stat().st_size} bytes)")
    print(f"CHECKSUMS: {sum_path.name}")

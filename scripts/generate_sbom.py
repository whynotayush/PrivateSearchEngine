"""Generate a CycloneDX 1.5 JSON SBOM from backend and frontend lockfiles (zero deps)."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY_LOCK = ROOT / "backend" / "requirements.lock"
PNPM_LOCK = ROOT / "frontend" / "pnpm-lock.yaml"

_PY_PIN_RE = re.compile(r"^([A-Za-z0-9_.-]+)(?:\[[^\]]+\])?==([^\s;#]+)")
_PNPM_PKG_RE = re.compile(r"^\s{2}'?(@?[^@':\s][^':\s]*?)@(\d[^':\s(]*)")


def parse_python_lock(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    components: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        match = _PY_PIN_RE.match(line.strip())
        if not match:
            continue
        name, version = match.group(1), match.group(2)
        key = (name.lower(), version)
        if key in seen:
            continue
        seen.add(key)
        components.append(
            {
                "type": "library",
                "name": name,
                "version": version,
                "purl": f"pkg:pypi/{name.lower()}@{version}",
                "scope": "required",
            }
        )
    return components


def parse_pnpm_lock(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    components: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    in_packages = False
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("packages:"):
            in_packages = True
            continue
        if in_packages and line and not line.startswith(" "):
            break
        if not in_packages:
            continue
        match = _PNPM_PKG_RE.match(line)
        if not match:
            continue
        name, version = match.group(1), match.group(2)
        key = (name, version)
        if key in seen:
            continue
        seen.add(key)
        components.append(
            {
                "type": "library",
                "name": name,
                "version": version,
                "purl": f"pkg:npm/{name}@{version}",
            }
        )
    return components


def _read_app_version() -> str:
    pyproject = ROOT / "backend" / "pyproject.toml"
    if pyproject.exists():
        m = re.search(r'^version\s*=\s*"([^"]+)"', pyproject.read_text(encoding="utf-8"), re.M)
        if m:
            return m.group(1)
    return "0.0.0"


def build_sbom() -> dict[str, object]:
    components = sorted(
        [*parse_python_lock(PY_LOCK), *parse_pnpm_lock(PNPM_LOCK)],
        key=lambda c: c["purl"],
    )
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "version": 1,
        "metadata": {
            "timestamp": datetime.now(UTC).isoformat(),
            "component": {
                "type": "application",
                "name": "private-search-engine",
                "version": _read_app_version(),
            },
        },
        "components": components,
    }


if __name__ == "__main__":
    sbom = build_sbom()
    out_dir = ROOT / "dist"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "sbom-cyclonedx-1.5.json"
    out_path.write_text(json.dumps(sbom, indent=2) + "\n", encoding="utf-8")
    comps = sbom["components"]
    assert isinstance(comps, list)
    print(f"SBOM_GENERATED: {out_path.name} ({len(comps)} components)")

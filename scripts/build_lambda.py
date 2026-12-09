"""Build the Lambda deployment package: build/lambda.zip.

The runtime dependencies from pyproject.toml are installed as Linux x86_64 wheels for
Python 3.12 (the Lambda runtime), so the zip is the same whether it is built on Windows,
macOS or the Linux CI runner. The zip is deterministic: files are sorted and every entry
gets the same timestamp and permissions, so an unchanged build has an unchanged hash and
Terraform does not redeploy the functions.

Usage: python scripts/build_lambda.py [--output build/lambda.zip]
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGE_DIR = ROOT / "src" / "meter_api"
PLATFORM = "manylinux2014_x86_64"
PYTHON_VERSION = "3.12"
FIXED_TIMESTAMP = (1980, 1, 1, 0, 0, 0)
SKIPPED_PARTS = {"__pycache__"}
SKIPPED_SUFFIXES = {".pyc", ".pyo"}


def runtime_dependencies(pyproject: Path) -> list[str]:
    with pyproject.open("rb") as handle:
        data = tomllib.load(handle)
    dependencies: list[str] = data["project"]["dependencies"]
    return dependencies


def install_dependencies(dependencies: list[str], target: Path) -> None:
    command = [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--quiet",
        "--disable-pip-version-check",
        "--no-compile",
        "--platform",
        PLATFORM,
        "--implementation",
        "cp",
        "--python-version",
        PYTHON_VERSION,
        "--only-binary=:all:",
        "--target",
        str(target),
        *dependencies,
    ]
    subprocess.run(command, check=True)


def copy_package(target: Path) -> None:
    shutil.copytree(
        PACKAGE_DIR,
        target / PACKAGE_DIR.name,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )


def included(path: Path, root: Path) -> bool:
    relative = path.relative_to(root)
    return (
        path.is_file()
        and not SKIPPED_PARTS.intersection(relative.parts)
        and path.suffix not in SKIPPED_SUFFIXES
    )


def write_zip(source: Path, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    files = sorted(
        (path for path in source.rglob("*") if included(path, source)),
        key=lambda path: path.relative_to(source).as_posix(),
    )
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in files:
            info = zipfile.ZipInfo(path.relative_to(source).as_posix(), FIXED_TIMESTAMP)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, path.read_bytes())


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--output", type=Path, default=ROOT / "build" / "lambda.zip")
    args = parser.parse_args(argv)
    output: Path = args.output.resolve()

    staging = output.parent / "lambda-src"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)

    install_dependencies(runtime_dependencies(ROOT / "pyproject.toml"), staging)
    copy_package(staging)
    write_zip(staging, output)

    size_mib = output.stat().st_size / (1024 * 1024)
    print(f"Wrote {output} ({size_mib:.1f} MiB, sha256 {sha256(output)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

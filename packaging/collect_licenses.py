"""Collect upstream license material from the locked, installed build environment.

Run after installing ``requirements-lock.txt``::

    .venv\\Scripts\\python packaging\\collect_licenses.py [output-directory]

The default output is ``build/legal-notices``. The generated manifest uses
package-relative paths only; build-machine absolute paths are never recorded.
"""
from __future__ import annotations

import argparse
from importlib import metadata
import json
from pathlib import Path, PurePosixPath
import platform
import shutil
import sys

from packaging.utils import canonicalize_name

ROOT = Path(__file__).resolve().parent.parent
LOCK = ROOT / "requirements-lock.txt"
LEGAL = ROOT / "packaging" / "legal"
DEFAULT_OUTPUT = ROOT / "build" / "legal-notices"
LICENSE_WORDS = ("license", "licence", "copying", "notice")


def read_lock(path: Path = LOCK) -> list[tuple[str, str]]:
    """Return exact name/version pairs, rejecting anything except pinned requirements."""
    requirements: list[tuple[str, str]] = []
    seen: set[str] = set()
    for number, raw in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        line = raw.partition("#")[0].strip()
        if not line:
            continue
        name, separator, version = line.partition("==")
        name, version = name.strip(), version.strip()
        if not separator or not name or not version or any(c in version for c in " ;@<>~!"):
            raise ValueError(f"{path.name}:{number}: 仅支持 name==version 锁定项: {raw}")
        key = canonicalize_name(name)
        if key in seen:
            raise ValueError(f"{path.name}:{number}: 重复的依赖 {name}")
        seen.add(key)
        requirements.append((name, version))
    if not requirements:
        raise ValueError(f"依赖清单为空: {path}")
    return requirements


def safe_relative(item: str) -> Path:
    """Convert a wheel RECORD path into a safe relative destination path."""
    pure = PurePosixPath(item)
    if pure.is_absolute() or not pure.parts or any(part in ("", ".", "..") for part in pure.parts):
        raise ValueError(f"不安全的包内路径: {item!r}")
    return Path(*pure.parts)


def is_license_file(item: PurePosixPath) -> bool:
    """Match both American and British spellings anywhere in the filename."""
    name = item.name.lower()
    return any(word in name for word in LICENSE_WORDS)


def installed_distributions() -> dict[str, metadata.Distribution]:
    result: dict[str, metadata.Distribution] = {}
    for dist in metadata.distributions():
        name = dist.metadata.get("Name")
        if name:
            result[canonicalize_name(name)] = dist
    return result


def copy_file(source: Path, destination: Path) -> None:
    if not source.is_file():
        raise FileNotFoundError(f"许可证文件不存在: {source}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, destination)


def python_license() -> tuple[str, bytes]:
    candidates = [Path(sys.base_prefix) / "LICENSE.txt", Path(sys.base_prefix) / "LICENSE"]
    for source in candidates:
        if source.is_file():
            return source.name, source.read_bytes()
    raise FileNotFoundError("找不到构建 Python 基座的 LICENSE.txt；不能静默省略 Python 许可证")


def collect(lock: Path = LOCK, legal: Path = LEGAL, output: Path = DEFAULT_OUTPUT) -> dict:
    requirements = read_lock(lock)
    installed = installed_distributions()
    if not legal.is_dir():
        raise FileNotFoundError(f"缺少固定许可材料目录: {legal}")
    output = output.resolve()
    if output in (ROOT.resolve(), legal.resolve()):
        raise ValueError("许可输出目录不能覆盖项目根目录或固定许可材料")
    if output.exists():
        shutil.rmtree(output)
    (output / "packages").mkdir(parents=True)

    legal_files: list[str] = []
    for source in sorted(legal.rglob("*")):
        if source.is_file():
            relative = source.relative_to(legal)
            copy_file(source, output / relative)
            legal_files.append(relative.as_posix())

    python_name, python_bytes = python_license()
    python_relative = Path("Python-PSF-LICENSE.txt")
    (output / python_relative).write_bytes(python_bytes)
    if python_relative.as_posix() not in legal_files:
        legal_files.append(python_relative.as_posix())
        legal_files.sort()

    packages: list[dict] = []
    for locked_name, locked_version in requirements:
        key = canonicalize_name(locked_name)
        dist = installed.get(key)
        if dist is None:
            raise RuntimeError(f"锁定依赖未安装: {locked_name}=={locked_version}")
        upstream_name = dist.metadata.get("Name") or locked_name
        installed_version = dist.version
        if installed_version != locked_version:
            raise RuntimeError(
                f"依赖版本不一致: {upstream_name} 已装 {installed_version}，锁定 {locked_version}"
            )
        folder = Path("packages") / f"{key}-{installed_version}"
        package_output = output / folder
        package_output.mkdir(parents=True)
        record_files = [PurePosixPath(str(item)) for item in (dist.files or [])]
        copied: list[str] = []

        # setuptools 的 RECORD 还含 vendored 依赖的 METADATA，不能按文件名取第一项。
        # Distribution.read_text 始终读取该发行包自己的主元数据。
        metadata_text = dist.read_text("METADATA") or dist.metadata.as_string()
        if not metadata_text.strip():
            raise RuntimeError(f"{upstream_name} 的主 METADATA 为空")
        metadata_destination = package_output / "METADATA.txt"
        metadata_destination.write_text(metadata_text, encoding="utf-8", newline="")
        copied.append((folder / "METADATA.txt").as_posix())

        for item in sorted(record_files, key=str):
            if not is_license_file(item):
                continue
            relative = safe_relative(str(item))
            destination = package_output / "files" / relative
            copy_file(Path(dist.locate_file(relative)), destination)
            copied.append((folder / "files" / relative).as_posix())

        packages.append({
            "name": upstream_name,
            "locked_version": locked_version,
            "installed_version": installed_version,
            "license_expression": dist.metadata.get("License-Expression") or "",
            "license_metadata": dist.metadata.get("License") or "",
            "project_urls": dist.metadata.get_all("Project-URL") or [],
            "files": copied,
        })
        print(f"  {upstream_name}=={installed_version}: 1 份元数据，{len(copied) - 1} 份许可/声明文件")

    manifest = {
        "format": 1,
        "description": "从实际锁定安装环境收集的上游元数据与许可材料；路径均相对于本目录。",
        "python": {
            "version": platform.python_version(),
            "license_source_name": python_name,
            "license_file": python_relative.as_posix(),
        },
        "legal_files": sorted(set(legal_files)),
        "packages": packages,
    }
    (output / "MANIFEST.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    # Guard against accidentally leaking the builder's paths into our own manifest.
    manifest_text = (output / "MANIFEST.json").read_text(encoding="utf-8")
    if str(ROOT) in manifest_text or sys.base_prefix in manifest_text:
        raise RuntimeError("MANIFEST.json 含有构建机器绝对路径")
    print(f"已收集 {len(packages)} 个锁定依赖及 Python {platform.python_version()} 的许可材料。")
    print(f"输出目录: {output}")
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", nargs="?", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--lock", type=Path, default=LOCK)
    parser.add_argument("--legal", type=Path, default=LEGAL)
    args = parser.parse_args()
    collect(args.lock, args.legal, args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

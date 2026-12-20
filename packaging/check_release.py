"""发布包自检:版本信息 / 目录结构 / 是否混入临时文件。

由 `打包发布.ps1` 最后一步调用,也可以单独运行:
    .venv\\Scripts\\python packaging\\check_release.py [版本号]
版本号默认取 `tracktool\\__version__`;显式参数可用于核对,但必须与源码版本一致。
有任一项不通过时以退出码 1 结束,便于 CI/脚本感知。
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent          # 项目根目录
sys.path.insert(0, str(ROOT))

# 控制台可能是 GBK(Windows PowerShell 默认 936):把无法编码的字符降级成 ?,
# 而不是让自检脚本本身抛 UnicodeEncodeError(打包时踩过)。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(errors="replace")
    except Exception:                                  # noqa: BLE001
        pass

from tracktool import __version__ as CODE_VERSION      # noqa: E402

VER = sys.argv[1].lstrip("v") if len(sys.argv) > 1 else CODE_VERSION
ZIP = ROOT / "dist" / f"船期跟踪台_v{VER}_Windows_x64.zip"
REL = ROOT / "dist" / "船期跟踪台_Windows_x64"
EXE = REL / "ShipmentTracker" / "ShipmentTracker.exe"

problems: list[str] = []


def head(text: str) -> None:
    print("=" * 62)
    print(text)


def check_source_versions() -> None:
    head("0) 源码版本与版本资源")
    if VER != CODE_VERSION:
        problems.append(f"指定版本 v{VER} 与代码版本 v{CODE_VERSION} 不一致")
    try:
        expected = tuple(int(part) for part in VER.split(".")) + (0,)
    except ValueError:
        problems.append(f"版本号不是数字语义化版本: {VER}")
        return

    resource = (ROOT / "packaging" / "version_info.txt").read_text(encoding="utf-8-sig")
    for field in ("filevers", "prodvers"):
        match = re.search(rf"{field}\s*=\s*\(([^)]*)\)", resource)
        try:
            actual = tuple(int(part.strip()) for part in match.group(1).split(",")) if match else ()
        except ValueError:
            actual = ()
        if actual != expected:
            problems.append(f"version_info.txt 的 {field}={actual or '无效'},应为 {expected}")
    if f"StringStruct('FileVersion', '{VER}.0')" not in resource:
        problems.append("version_info.txt 的 FileVersion 与源码版本不一致")
    if f"StringStruct('ProductVersion', 'v{VER}')" not in resource:
        problems.append("version_info.txt 的 ProductVersion 与源码版本不一致")

    note = (ROOT / "packaging" / "使用说明.txt").read_text(encoding="utf-8-sig")
    first = note.splitlines()[1].strip()
    if f"v{VER}" not in first:
        problems.append(f"packaging/使用说明.txt 的版本不是 v{VER}: {first}")
    print(f"   源码 / 版本资源 / 使用说明:v{VER}")


check_source_versions()

head("1) 产物")
if ZIP.exists():
    print(f"   zip : {ZIP.name}  ({ZIP.stat().st_size / 1024 / 1024:.1f} MB)")
else:
    problems.append(f"缺少压缩包 {ZIP}")
    print(f"   !! 缺少 {ZIP}")
print(f"   dir : {REL}")

head("2) exe 文件版本信息")
if EXE.exists():
    ps = (f"(Get-Item '{EXE}').VersionInfo | Select-Object FileVersion,ProductVersion,"
          "FileDescription,ProductName | Format-List")
    r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    info = (r.stdout or r.stderr).strip()
    print("\n".join("   " + ln for ln in info.splitlines() if ln.strip()))
    if f"{VER}.0" not in info or f"v{VER}" not in info:
        problems.append(f"exe 的 FileVersion/ProductVersion 与 v{VER} 不一致")
else:
    problems.append("缺少 ShipmentTracker.exe")
    print("   !! 缺少 exe")

head("3) 发布包结构与第三方许可")
names: list[str] = []
if ZIP.exists():
    bundle = "船期跟踪台_Windows_x64/"
    with zipfile.ZipFile(ZIP) as z:
        names = z.namelist()
        top = sorted({n.split("/")[1] for n in names if n.count("/") >= 1 and n.split("/")[1]})
        print(f"   条目总数: {len(names)}")
        print(f"   根目录  : {top}")
        src = sorted(n[len(bundle + "源码/"):] for n in names if n.startswith(bundle + "源码/"))
        print(f"   源码\\   : {src}")
        expect = {"README.md", "CHANGELOG.md", "LICENSE", "THIRD_PARTY_NOTICES.md",
                  "docs", "使用说明.txt", "启动船期跟踪台.bat", "提单号匹配规则.md",
                  "源码", "ShipmentTracker", "第三方许可"}
        missing = expect - set(top)
        if missing:
            problems.append(f"根目录缺: {missing}")
        required_src = {"requirements-dev.txt", "requirements-lock.txt", "pytest.ini",
                        "conftest.py", "CHANGELOG.md", "LICENSE", "THIRD_PARTY_NOTICES.md",
                        "提单号匹配规则.md", "docs/carriers.md", "docs/development.md",
                        "docs/release.md"}
        missing_src = required_src - set(src)
        if missing_src:
            problems.append(f"源码目录缺: {sorted(missing_src)}")
        for prefix, label in (("tracktool/", "tracktool/"),
                              ("tests/test_", "tests/test_*.py"),
                              ("tests/fixtures/", "tests/fixtures/")):
            if not any(s.startswith(prefix) for s in src):
                problems.append(f"源码目录里没有 {label}")
        note = z.read(bundle + "使用说明.txt").decode("utf-8-sig", "replace")
        first = note.splitlines()[1].strip()
        print(f"   使用说明: {first}")
        if f"v{VER}" not in first:
            problems.append(f"使用说明里的版本号不是 v{VER}: {first}")
        for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
            if z.read(bundle + name) != (ROOT / name).read_bytes():
                problems.append(f"发布包根目录的 {name} 与源码不一致")

        legal_prefix = bundle + "第三方许可/"
        required_legal = {"GPL-2.0.txt", "GPL-3.0.txt", "LGPL-3.0.txt",
                          "Python-PSF-LICENSE.txt", "README.txt", "MANIFEST.json"}
        for name in sorted(required_legal):
            entry = legal_prefix + name
            if entry not in names or not z.getinfo(entry).file_size:
                problems.append(f"第三方许可缺: {name}")
        pyside_metadata = [n for n in names if re.fullmatch(
            re.escape(legal_prefix) + r"packages/pyside6-[0-9.]+/METADATA\.txt", n)]
        if len(pyside_metadata) != 1:
            problems.append("第三方许可必须恰有一份 PySide6 的 METADATA.txt")
        else:
            print(f"   PySide6  : {pyside_metadata[0][len(legal_prefix):]}")
        try:
            manifest = json.loads(z.read(legal_prefix + "MANIFEST.json"))
            lock_count = sum(1 for line in (ROOT / "requirements-lock.txt").read_text(
                encoding="utf-8-sig").splitlines() if line.strip() and not line.lstrip().startswith("#"))
            packages = manifest["packages"]
            if len(packages) != lock_count:
                problems.append(f"许可清单有 {len(packages)} 个依赖,锁定清单有 {lock_count} 个")
            expected_entries = set(manifest["legal_files"])
            for package in packages:
                if package["locked_version"] != package["installed_version"]:
                    problems.append(f"{package['name']} 的许可清单版本与锁定版本不一致")
                expected_entries.update(package["files"])
            missing_entries = sorted(entry for entry in expected_entries if legal_prefix + entry not in names)
            if missing_entries:
                problems.append(f"许可清单中有 {len(missing_entries)} 个文件未进入 ZIP")
            if re.search(r"(?<![A-Za-z0-9])[A-Za-z]:[\\\\/]", z.read(legal_prefix + "MANIFEST.json").decode("utf-8")):
                problems.append("许可清单含有本机绝对路径")
            print(f"   许可清单: {len(packages)} 个锁定依赖,Python {manifest['python']['version']}")
        except (KeyError, TypeError, ValueError) as exc:
            problems.append(f"许可清单无法核对: {exc}")

    head("4) 不该进包的内容(应全为 0)")
    bad = {"__pycache__": 0, ".pyc": 0, ".pytest_cache": 0, "browser_profile": 0,
           "output/": 0, "build/": 0, ".venv": 0, "research_": 0}
    for n in names:
        low = n.lower()
        for k in bad:
            if k.lower() in low:
                bad[k] += 1
    for k, v in bad.items():
        print(f"   {k:18s} {v}")
        if v:
            problems.append(f"发布包里混入了 {k}({v} 个)")

head("结论")
if problems:
    for p in problems:
        print("   [!!]", p)
    sys.exit(1)
print(f"   [OK] 发布包自检通过(v{VER})")
sys.exit(0)

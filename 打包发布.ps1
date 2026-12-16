# ============================================================
#  船期跟踪台 —— 一键打包发布脚本(Windows / PowerShell)
#  作用:离线回归 → PyInstaller 打包 → 组装发布目录 → 生成压缩包 → 自检
#  用法:在本项目根目录执行
#         powershell -ExecutionPolicy Bypass -File .\打包发布.ps1
#  产物:dist\船期跟踪台_v<版本>_Windows_x64.zip
#  版本号唯一来源:tracktool\__init__.py;版本资源与使用说明由发布自检核对
#  注意:本文件必须保存为「UTF-8 带 BOM」,否则 Windows PowerShell 5.1 会把中文路径读成乱码
# ============================================================
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $MyInvocation.MyCommand.Path)

$AppName  = "ShipmentTracker"
$VersionSource = Get-Content "tracktool\__init__.py" -Raw -Encoding UTF8
$VersionMatch = [regex]::Match($VersionSource, '__version__\s*=\s*"(\d+\.\d+\.\d+)"')
if (-not $VersionMatch.Success) { throw "无法从 tracktool\__init__.py 读取语义化版本号" }
$Ver      = "v$($VersionMatch.Groups[1].Value)"
$RelDir   = "船期跟踪台_Windows_x64"
$Py       = ".venv\Scripts\python.exe"

if (-not (Test-Path $Py)) {
    Write-Host "[1/6] 未找到虚拟环境,正在创建并安装依赖 ..." -ForegroundColor Cyan
    python -m venv .venv
    & $Py -m pip install -r requirements-lock.txt
    if ($LASTEXITCODE -ne 0) { throw "依赖安装失败" }
} else {
    Write-Host "[1/6] 使用已有虚拟环境 .venv" -ForegroundColor Cyan
}

Write-Host "[2/6] 确认锁定发布依赖并运行离线回归 ..." -ForegroundColor Cyan
& $Py -m pip install --quiet --disable-pip-version-check -r requirements-lock.txt
if ($LASTEXITCODE -ne 0) { throw "发布依赖安装失败" }
& $Py -m pip check
if ($LASTEXITCODE -ne 0) { throw "依赖一致性检查失败,停止发布" }
& $Py -m pytest -q
if ($LASTEXITCODE -ne 0) { throw "离线回归未通过,停止发布" }

Write-Host "[3/6] PyInstaller 打包(窗口模式,onedir) ..." -ForegroundColor Cyan
& $Py -m PyInstaller --noconfirm --clean --windowed --name $AppName `
    --add-data "tracktool/ui/assets;tracktool/ui/assets" `
    --version-file "packaging\version_info.txt" `
    --hidden-import tracktool.ui.theme_marine `
    --hidden-import tracktool.ui.theme_anime `
    --hidden-import tracktool.ui.theme_dark_tech `
    --hidden-import tracktool.vessels `
    --hidden-import tracktool.ui.schedule_dialog `
    --exclude-module tkinter --exclude-module matplotlib `
    --exclude-module PySide6.QtWebEngineCore --exclude-module PySide6.QtWebEngineWidgets `
    --exclude-module PySide6.QtQuick --exclude-module PySide6.Qt3DCore `
    main.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller 构建失败,停止发布" }

Write-Host "[4/6] 收集第三方许可并组装发布目录 dist\$RelDir ..." -ForegroundColor Cyan
& $Py "packaging\collect_licenses.py" "build\legal-notices"
if ($LASTEXITCODE -ne 0) { throw "第三方许可收集失败,停止发布" }
$rel = "dist\$RelDir"
if (Test-Path $rel) { Remove-Item $rel -Recurse -Force }
New-Item -ItemType Directory -Path "$rel\源码" | Out-Null
Copy-Item "dist\$AppName" -Destination $rel -Recurse
# 源码目录:主程序 + 依赖清单 + 文档 + 全部适配器代码 + 回归测试脚本与离线 fixtures(便于用户核对与二次开发)
Copy-Item main.py, requirements.txt, requirements-dev.txt, requirements-lock.txt, pytest.ini, conftest.py, README.md, CHANGELOG.md, LICENSE, THIRD_PARTY_NOTICES.md, 提单号匹配规则.md -Destination "$rel\源码"
Copy-Item docs -Destination "$rel\源码\docs" -Recurse
Copy-Item tracktool -Destination "$rel\源码\tracktool" -Recurse
# 测试脚本与离线 fixtures 保持 tests/ 结构,随包可运行同一套 pytest 回归
New-Item -ItemType Directory -Path "$rel\源码\tests" -Force | Out-Null
Copy-Item "tests\*" -Destination "$rel\源码\tests" -Recurse
Get-ChildItem "$rel\源码" -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force
Copy-Item README.md, CHANGELOG.md, LICENSE, THIRD_PARTY_NOTICES.md, 提单号匹配规则.md -Destination $rel
Copy-Item docs -Destination "$rel\docs" -Recurse
Copy-Item "build\legal-notices" -Destination "$rel\第三方许可" -Recurse
Copy-Item "packaging\启动船期跟踪台.bat" -Destination $rel
Copy-Item "packaging\使用说明.txt"       -Destination $rel
# 说明文档加 BOM,确保记事本中文不乱码
$f = "$rel\使用说明.txt"
[System.IO.File]::WriteAllText((Resolve-Path $f), (Get-Content $f -Raw -Encoding UTF8),
                               (New-Object System.Text.UTF8Encoding($true)))

Write-Host "[5/6] 生成压缩包 ..." -ForegroundColor Cyan
Add-Type -AssemblyName System.IO.Compression.FileSystem
$zip = Join-Path (Resolve-Path "dist").Path "船期跟踪台_${Ver}_Windows_x64.zip"
if (Test-Path $zip) { Remove-Item $zip -Force }
[System.IO.Compression.ZipFile]::CreateFromDirectory((Resolve-Path $rel).Path, $zip,
    [System.IO.Compression.CompressionLevel]::Optimal, $true)

Write-Host "[6/6] 发布包自检(版本信息/结构/是否混入临时文件) ..." -ForegroundColor Cyan
& $Py "packaging\check_release.py" $Ver
if ($LASTEXITCODE -ne 0) { throw "发布包自检未通过,请查看上面的 ❌ 项" }

"`n完成: $zip"
"大小: {0:N1} MB" -f ((Get-Item $zip).Length / 1MB)

# 发布打包（Windows）

## 一键发布

在项目根目录执行：

```bat
powershell -ExecutionPolicy Bypass -File .\打包发布.ps1
```

脚本依次完成：

1. 按 `requirements-lock.txt` 确认精确依赖并执行 `pip check`。
2. 运行离线 pytest；任一检查失败都会停止，不继续生成发布包。
3. 使用 PyInstaller 窗口模式、onedir 构建。
4. 从实际安装环境收集许可证与包元数据，合并 GNU／Python 固定许可材料，生成不含本机绝对路径的清单。
5. 组装发布目录，包含程序、源码、测试、fixtures、文档和 `第三方许可/`。
6. 生成 ZIP 并调用 `packaging/check_release.py` 自检。

## 版本管理

**版本号唯一来源是 `tracktool/__init__.py` 的 `__version__`**。发布脚本自动读取它并决定 ZIP 文件名，不再单独写死版本。

发版时还需同步：

- `packaging/version_info.txt` 的 `filevers`、`prodvers`、`FileVersion` 和 `ProductVersion`；
- `packaging/使用说明.txt` 顶部版本字样；
- `CHANGELOG.md` 的版本变更内容。

发布自检会核对这些位置与源码版本是否一致。

## 产物

打包后，ZIP 按版本号写入 `dist\`，解压目录为 `dist\船期跟踪台_Windows_x64\`。开源副本不包含预先构建的二进制产物；实际发布前应重新构建并自检，不沿用未随副本提供的旧构建结果。

发布目录包含：

- `ShipmentTracker\ShipmentTracker.exe` 和 `_internal\` 运行库；
- 启动批处理、使用说明、README、变更记录和 `docs/`；
- `源码/`：入口、完整依赖清单、pytest 配置、`tracktool/`、`tests/` 和文档；
- 根目录及源码目录的 `LICENSE`、`THIRD_PARTY_NOTICES.md`，以及 `第三方许可/` 许可材料。

目标机运行货物跟踪的浏览器桥数据源时需安装 Chrome 或 Edge，无需安装 Python。

## 第三方许可

发布脚本会运行 `packaging/collect_licenses.py`：核对 `requirements-lock.txt` 与实际安装版本，复制每个发行包的 `METADATA` 以及文件名含 `license`、`licence`、`copying`、`notice` 的材料，再合并 `packaging/legal/` 中的 GNU 官方原文和 Python 基座许可证。

发布包的 `第三方许可/` 包含：

- `MANIFEST.json`：实际收集版本和相对文件路径；
- `packages/`：锁定依赖的元数据及许可证／版权声明；
- `README.txt`：PySide6 版本、官方源码地址、动态链接与重新链接提示；
- GNU LGPL 3.0、GPL 3.0、GPL 2.0 和 Python PSF 许可证原文。

根目录与 `源码/` 还各保留 `LICENSE` 和 `THIRD_PARTY_NOTICES.md`。自检会检查这些文件、PySide6 元数据及清单完整性。

自动收集不等于完成法律审查。公开发布前仍应核对实际二进制包含的 Qt 组件、所选择的许可路径，以及动态链接、重新链接和源代码提供义务。本项目采用 MIT License，不代表第三方依赖、船公司数据或网站服务也采用 MIT；这些说明不构成法律意见。

## 自检与标签

也可以单独运行：

```bat
.venv\Scripts\python packaging\check_release.py
```

该命令用于检查已经生成的发布包；尚未构建时会因产物不存在而停止，不属于源码测试失败。

自检覆盖 EXE 版本、ZIP 文件名、文档与测试结构、第三方许可文件与清单完整性，以及 `.browser_profile*`、`output/`、`build/`、`.venv/`、缓存和研究目录是否误入包中。

提交通过完整发布后，建立 annotated tag：

```bat
git tag -a v1.4.0 -m "船期跟踪台 v1.4.0"
```

版本号应随实际发布递增；标签只打在通过测试与发布自检的提交上。公开仓库的标签与 Release 应指向同一已验证提交，上传前还需确认业务数据、浏览器 Profile、凭据和本地路径均未进入 Git 历史。

`打包发布.ps1` 必须保持 **UTF-8 带 BOM**，避免 Windows PowerShell 5.1 误读中文路径。

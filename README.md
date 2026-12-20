# 船期跟踪台

一个基于 Python 与 PySide6 的 Windows 桌面工具，用于批量查询船公司货物跟踪与船舶航次船期，并导出 Excel、CSV 或 JSON。

## 功能

- 内置 **16 家船公司**货物跟踪适配器：中远、MSC、达飞、CNC、马士基、长锦、SITC、兴亚、ONE、阳明、长荣、OOCL、HMM、赫伯罗特、ZIM、万海。
- 支持按船名与航次查询长锦、兴亚、ZIM、赫伯罗特船期。
- 自动识别常见提单号、订舱号和箱号，也可手动指定数据源。
- 批量查询、失败分类、智能重试、短期缓存及强制刷新。
- 查询历史、关注列表、KPI 总览与数据源健康度。
- 结果表支持搜索、排序、状态筛选和列布局保存。
- 导出 Excel、CSV 和带版本号的 JSON 对接结构。
- 默认离线测试，不需要真实账号、浏览器或业务数据。

## 运行环境

- Windows 10／11 x64。
- 64 位 Python 3.10 或更高版本；完整锁定环境在 Python 3.13 验证。
- 部分数据源通过本机 Chrome 或 Edge 打开船公司官网；少数数据源需要用户在浏览器窗口中完成网站要求的验证。

## 第三方前端键

仓库不内置任何船公司网站的前端键。需要时请通过环境变量提供（PowerShell 示例）：

| 环境变量 | 数据源 | 是否必需 |
| --- | --- | --- |
| `TRACKTOOL_ZIM_SUBSCRIPTION_KEY` | ZIM 货物跟踪、ZIM 船期 | 必需 |
| `TRACKTOOL_MAERSK_CONSUMER_KEY` | 马士基货物跟踪 | 可选 |

```powershell
$env:TRACKTOOL_ZIM_SUBSCRIPTION_KEY = "<从 ZIM 官网当前页面请求中取得的 subscription-key>"
```

- ZIM 键需由使用者自行从 ZIM 官网当前页面请求中取得；未配置时 ZIM 查询会直接提示缺少订阅键。
- 马士基未配置时，默认通过本机 Chrome 截获官网页面自己发出的追踪请求；配置后可启用页内直接请求。
- 这些键只是访问官网时的请求参数，不代表本项目获得任何额外授权，也不保证持续有效。请勿把键写进仓库、Issue、截图或日志；键的获取与使用须遵守对应网站条款。

## 普通用户：Windows 免安装版

从 [Releases](https://github.com/shiroa/shipment-tracker/releases) 下载 `ShipmentTracker_v1.4.0_Windows_x64.zip`，**完整解压**后双击 `ShipmentTracker\ShipmentTracker.exe`。无需安装 Python，也不需要运行命令或安装依赖。请保留 exe 同级的 `_internal` 目录，不要只单独复制 exe。

目标机需要联网；部分数据源还需要本机安装 Chrome 或 Edge。详细操作见 ZIP 内的 `使用说明.txt`。

## 从源码运行（开发者）

```bat
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python main.py
```

也可以双击 `启动船期跟踪台.bat`。如果窗口未出现，使用 `启动船期跟踪台_调试.bat` 查看控制台错误。

## 基本使用

1. 保持“自动识别”，或手动选择船公司。
2. 粘贴提单号、订舱号或箱号；支持换行、逗号、空格和分号，也可导入 xlsx、csv、txt 第一列。
3. 点击“开始查询”。成功结果会短期缓存，勾选“强制刷新”可跳过缓存。
4. 点击“导出 Excel／CSV／JSON”。文件默认写入 `output/`。
5. 右上角“总览”查看历史与健康度；“船期查询”打开独立船期窗口。

部分船公司要求使用官方 API Key（在界面填写），或通过本机浏览器访问官网；ZIM 与马士基的前端键配置见上节。具体方式、限制与已知边界见[船公司数据源接入说明](docs/carriers.md)。

## 文档导航

| 文档 | 内容 |
| --- | --- |
| [提单号匹配规则](提单号匹配规则.md) | 自动识别规则、单号结构与示例 |
| [船公司数据源接入说明](docs/carriers.md) | 16 家船公司的接口、浏览器桥和限制 |
| [船期查询](docs/schedules.md) | 船名航次查询的数据源与使用方法 |
| [总览与健康度](docs/dashboard.md) | 历史、关注列表、KPI 和健康指标 |
| [JSON 系统对接](docs/json.md) | JSON 结构、字段语义和 Python 调用 |
| [开发与测试](docs/development.md) | 依赖、测试、项目结构和适配器扩展 |
| [发布打包](docs/release.md) | 版本、发布门禁、打包和第三方许可注意事项 |
| [代理与网络设置](docs/network.md) | 直连、系统代理及 MSC 域名降级 |
| [变更记录](CHANGELOG.md) | 版本变更和工程化记录 |
| [贡献指南](CONTRIBUTING.md) | 开发流程、测试和样本要求 |
| [安全说明](SECURITY.md) | 凭据、业务数据和漏洞报告方式 |
| [第三方说明](THIRD_PARTY_NOTICES.md) | 依赖、商标和发布义务 |

## 开发与验证

开发、测试和发布使用完整锁定环境：

```bat
python -m venv .venv
.venv\Scripts\pip install -r requirements-lock.txt
.venv\Scripts\python -m pip check
.venv\Scripts\python -m pytest -q
```

默认只运行离线测试，不访问真实网站、不启动浏览器。在线用例需要显式添加 `--live`，并应由开发者提供自己有权使用的测试单号。

Windows 发布打包：

```bat
powershell -ExecutionPolicy Bypass -File .\打包发布.ps1
```

脚本会依次执行依赖检查、离线测试、PyInstaller 构建、第三方许可材料收集和发布包自检。许可材料的范围与仍需人工复核的事项见[第三方许可说明](docs/release.md#第三方许可)。

## 项目结构

```text
├─ main.py                  # 程序入口
├─ tracktool/
│  ├─ adapters/             # 提单、订舱号和箱号跟踪适配器
│  ├─ vessels/              # 船名航次查询适配器
│  ├─ ui/                   # 窗口、弹窗、主题、原创素材和后台线程
│  ├─ models.py             # 统一数据模型
│  ├─ inputs.py             # 单号解析、清洗去重与文件导入
│  ├─ router.py             # 自动识别与多源分流
│  ├─ keys.py               # 第三方前端键的环境变量读取
│  ├─ browser.py            # Chrome／Edge 浏览器桥
│  └─ export.py             # Excel、CSV 和 JSON 导出
├─ tests/                   # 离线测试、可选在线测试与匿名 fixtures
├─ docs/                    # 专项文档
├─ packaging/               # 版本资源、许可材料收集、发布说明和自检
├─ .github/workflows/       # Windows 离线测试 CI
└─ requirements*.txt        # 直接依赖与完整锁定清单
```

`.venv/`、浏览器 Profile、`output/`、`build/`、`dist/`、研究目录、环境变量文件和密钥材料均不纳入 Git。

## 数据与合规

- 船期与货物状态以船公司正式信息为准；网站改版、网络限制、安全校验或站点策略调整可能导致单个数据源暂时失败甚至失效。
- 部分数据源通过本机 Chrome／Edge 打开官网，网站可能在浏览器中执行自动化检测或人机校验。程序不识别或破解验证码、不伪造登录态，也不绕过付费访问控制；校验能否通过由网站自身决定，少数数据源需要用户在浏览器窗口中手动完成验证。程序仍会自动重放查询请求，这可能受各网站服务条款约束。
- 本工具仅用于查询使用者有权访问的货物跟踪与船期信息。自动化访问可能受各船公司服务条款、访问频率限制和适用法律约束；使用前请自行确认并遵守。作者不对账号限制、IP 封禁、数据准确性或第三方索赔承担责任。
- 测试 fixtures 仅保留解析所需结构，业务标识均为测试专用值。请勿提交真实提单、箱号、收发货人、账号、Cookie 或令牌。
- 船公司名称和商标归各自权利人所有，本项目不代表任何船公司，也未获得其背书。

## 许可证

本项目代码与原创界面素材采用 [MIT License](LICENSE)。第三方依赖仍遵循各自许可证，详见[第三方说明](THIRD_PARTY_NOTICES.md)。

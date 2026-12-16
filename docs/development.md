# 开发与测试

## 环境

- Windows x64;64 位 Python 3.10+。
- 当前完整锁定环境使用 Python 3.13 验证。
- 部分数据源需要本机 Chrome 或 Edge。

## 依赖清单

| 文件 | 用途 |
|---|---|
| `requirements.txt` | 直接运行依赖,保留兼容范围 |
| `requirements-dev.txt` | 在运行依赖上增加 pytest 和 PyInstaller |
| `requirements-lock.txt` | 当前验证通过的 28 个直接及传递依赖精确版本 |

日常运行可安装 `requirements.txt`;开发、发布和干净环境验证使用 `requirements-lock.txt`:

```bat
python -m venv .venv
.venv\Scripts\pip install -r requirements-lock.txt
.venv\Scripts\python -m pip check
```

升级依赖时应同时审查直接依赖范围、更新锁定文件,并重新执行干净环境验证。

## 测试

```bat
:: 全部离线回归
.venv\Scripts\python -m pytest -q

:: 显式启用标记为 live 的真实网站/浏览器用例
.venv\Scripts\python -m pytest --live

:: 单个测试文件
.venv\Scripts\python -m pytest tests/test_router.py -q
```

`tests/test_*.py` 也保留独立脚本入口。部分脚本的在线路径使用 `--offline` 跳过,
另一些使用 `--live` 启用,以各文件顶部说明为准。

测试 fixtures 位于 `tests/fixtures/`。它们是仅保留解析所需结构的匿名化样本,业务标识均使用测试专用值;
新增 fixtures 时不得提交真实提单、箱号、收发货人、账号、Cookie 或令牌。UI 和在线脚本不应在模块导入时执行查询,
以免测试发现阶段产生网络请求、窗口或文件。

## 第三方前端键

仓库不内置 ZIM 的 `subscription-key` 与马士基的 `Consumer-Key`。适配器通过 `tracktool/keys.py` 读取环境变量：
`TRACKTOOL_ZIM_SUBSCRIPTION_KEY`（ZIM 货物跟踪与船期共用）和 `TRACKTOOL_MAERSK_CONSUMER_KEY`（可选，马士基未配置时走浏览器页面响应截获）。
离线测试不访问真实网站；需要运行 ZIM 或马士基在线用例时，由开发者自行设置环境变量，键不得写入仓库、测试默认值或日志。

## 代码结构

- `adapters/`:按单号查询货物跟踪,实现 `BaseAdapter`。
- `vessels/`:按船名航次查询船期,实现 `BaseScheduleAdapter`。
- `router.py`:单号识别、分组并行和浏览器串行车道。
- `adapters/base.py`:共用会话策略、重试、结果补全和单源执行器。
- `inputs.py`:文本解析、清洗去重和文件导入,不依赖 Qt。
- `ui/`:界面展示和线程生命周期。
- `export.py`:统一导出货物跟踪和船期两类结果;货物跟踪导出包含最新动态和分段运输附加字段。
- `history.py`:SQLite 查询历史、关注列表与健康指标;`ui/dashboard_dialog.py` 为独立控制台。

`TrackRecord` 除概要、事件和集装箱外,还可包含 `ShipmentLeg` 分段航程、收货/交付地点、
港口代码、码头和官网更新时间。`latest_event` 只选择实际事件;适配器只填写原响应明确提供的字段,
其他船司保留空值,不推测或补造数据。

## 新增货物跟踪数据源

1. 在 `tracktool/adapters/` 新建适配器并继承 `BaseAdapter`。
2. 实现 `query_one(sid, session) -> TrackRecord`。
3. 页面明确无此单时抛 `NotFoundError`,结构变化抛 `ParseError`,其他站点/网络失败抛 `AdapterError`。
4. 在 `tracktool/adapters/__init__.py` 的 `ADAPTERS` 注册。
5. 如需自动识别,在 `tracktool/router.py` 增加规则,并同步 `提单号匹配规则.md`。
6. 增加离线 fixtures 或模拟会话测试,不把真实网站作为默认测试依赖。

## 本地 Git 约定

- 每次依赖、测试、发布或重构改动独立提交。
- 不提交 `.venv/`、浏览器 Profile、输出、研究目录和构建产物。
- 发布版本使用 `v<版本号>` 标签;标签应对应通过测试和发布自检的提交。
- 提交前运行完整离线测试，并确认新增样本不含真实业务数据或凭据。

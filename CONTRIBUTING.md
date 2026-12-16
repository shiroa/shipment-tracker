# 贡献指南

感谢参与船期跟踪台的开发。

## 开始开发

```bat
python -m venv .venv
.venv\Scripts\pip install -r requirements-lock.txt
.venv\Scripts\python -m pip check
.venv\Scripts\python -m pytest -q
```

完整锁定环境以 Windows x64、Python 3.13 为验证基线。修改依赖时，应同时审查直接依赖范围、更新锁定文件并重新执行干净环境验证。

## 提交改动前

1. 运行完整离线测试，不访问真实网站：
   ```bat
   .venv\Scripts\python -m pytest -q
   ```
2. 检查 Git 暂存内容，不包含 `.venv/`、浏览器 Profile、`output/`、构建产物、环境变量文件或密钥材料。
3. 保持改动聚焦，并在 `CHANGELOG.md` 的“未发布”部分记录用户可感知的变化。
4. 涉及解析逻辑时增加匿名离线样本，不让真实网站成为默认测试依赖。
5. 公开 Issue、讨论和 Pull Request 中不得粘贴真实提单、箱号、收发货人、账号、Cookie、API Key 或令牌。

## 测试样本

- `tests/fixtures/` 仅保存解析所需的最小 HTML／JSON 结构。
- 使用明显虚构的测试标识和 `example.invalid` 示例域名。
- 不提交整站页面、会话字段、脚本、Cookie、CSRF 值或真实业务响应。
- 在线测试必须标记为 `live`，默认跳过；不得把他人业务单号写成仓库中的在线测试默认值。

## 新增货物跟踪数据源

1. 在 `tracktool/adapters/` 新建适配器并继承 `BaseAdapter`。
2. 实现 `query_one(sid, session) -> TrackRecord`。
3. 页面明确无此单时抛 `NotFoundError`，结构变化抛 `ParseError`，其他站点或网络失败抛 `AdapterError`。
4. 在 `tracktool/adapters/__init__.py` 注册。
5. 如需自动识别，在 `tracktool/router.py` 增加规则并同步 `提单号匹配规则.md`。
6. 添加匿名离线 fixtures 或模拟会话测试。
7. 确认数据源允许相应访问方式，并设置合理超时、重试与请求频率。

## 界面改动

- 保持后台线程退出与窗口关闭流程可靠。
- 使用 `QT_QPA_PLATFORM=offscreen` 运行 UI 离线测试。
- 新增图片、字体、图标或其他素材时，必须确认可再发布授权并记录来源；优先使用项目原创素材。

安全问题请不要通过公开 Issue 报告，详见[安全说明](SECURITY.md)。

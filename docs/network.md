# 代理与网络设置

## 查询节流与短期缓存

- 同一船司保持串行限速;成功结果在进程内短期复用,减少同票重复访问官网。
- `预计到港`、`无到港事件` 缓存 10 分钟;`已到港` 缓存 1 小时。
- 查询失败、查无、访问控制和解析错误不缓存。程序重启后缓存清空。
- 缓存结果在备注和 JSON `cache_hit` 中明确标记;勾选「强制刷新」可跳过读取并重新写缓存。
- 网络失败采用指数退避;429 优先使用数字形式的 `Retry-After`。
- 403、验证码、解析错误和用户停止不继续当前票的自动重试。

## 代理策略

**背景**:Windows 上 `requests` 除了环境变量,还会通过 `urllib.getproxies()` 读**注册表里的系统代理**;
本机若跑着代理客户端(Clash / v2ray 之类,常见 `127.0.0.1:7897`),它会一并接管本工具的请求。
实测(2026-09-21):长荣域名走该系统代理 **100% 握手失败**(`SSLError: UNEXPECTED_EOF`,3/3),直连稳定 200(3/3);
同一台机器马士基两条链路都能通,但为规避代理链路抖动也一并改为直连。

**默认策略**(可用环境变量覆盖):

| 数据源 | 默认 | 原因 |
|---|---|---|
| 长荣海运 `evergreen` | **direct**(忽略代理直连) | 走系统代理必失败,直连稳定 |
| 马士基 `maersk` | **direct**(Chrome 加 `--no-proxy-server`) | 按要求:仅这两家忽略代理 |
| 地中海航运 `msc` | 主域名 **msccargo.cn**,失败自动换 .com 与另一种出口 | 实测 `.com` 在直连回 500、`.cn` 四组合全通;故**域名与出口都试**(见下方"域名/出口降级") |
| 其余 11 家 | **system**(沿用系统/环境代理) | 保持原行为,不影响必须走公司代理的环境 |

> **域名 / 出口降级(2026-10-06 新增,`msc.py`)**:MSC 对"打哪个域名 + 走哪条出口"都敏感,
> 且不同网络环境下**需要的组合正好相反**(`msc.com` 会按出口 IP 302 跳转到 `msccargo.cn`)。
> 所以 MSC 适配器采用**四级尝试**:`msccargo.cn/system → msccargo.cn/direct →
> msc.com/system → msc.com/direct`,遇到 403 才在同一组合内轮换 UA;
> 任一组合成功即在结果备注里注明用了哪条(方便判断是不是网络问题),全部失败才报错。
> 默认组合实测**一次即中**(直连/代理都是),不产生额外请求。
> 可用 `TRACKTOOL_MSC_HOST=cn|com` 强制主域名(默认 `cn` = 中文站)。

```bat
:: 全局切换(默认 system)
set TRACKTOOL_PROXY_MODE=direct
:: 只改某一家(键名 = 适配器 key 大写)
set TRACKTOOL_PROXY_EVERGREEN=system     :: 长荣改回走代理
set TRACKTOOL_PROXY_MAERSK=system        :: 马士基改回走代理
```

优先级:`TRACKTOOL_PROXY_<KEY>` > `TRACKTOOL_PROXY_MODE` > 适配器默认值。

**实现位置**:`tracktool/adapters/base.py`(`resolve_proxy_mode` / `apply_proxy_mode`,requests 侧用 `trust_env=False`)、
`tracktool/browser.py`(`BrowserSession(no_proxy=True)` → Chrome `--no-proxy-server`)。

> ⚠️ **踩过的坑**:别用 `session.proxies = {"http": None, "https": None}` 来"关代理" ——
> requests 内部 `merge_setting()` 会把**值为 None 的键直接删掉**,等于没设,系统代理照样生效
> (插桩实测:请求仍选中 `127.0.0.1:7897`)。正确做法是 `trust_env = False`;
> 它同时会让 requests 不再读 `REQUESTS_CA_BUNDLE`,故代码里已显式把该 CA 设置补回 `session.verify`。

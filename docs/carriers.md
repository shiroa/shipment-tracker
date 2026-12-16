# 船司数据源接入说明

> 本文所有提单号、订舱号和箱号均已替换为测试专用值，只用于说明号码结构，不能用于在线查询。文中“实测”记录的是开发期间对原始样本的验证，相关船名、港口和时间只用于解释解析规则，不表示使用文中的脱敏号码可以复现结果。
>
> 本文记录接口、页面结构和解析规则，用于解释实现边界，不是对各船公司服务条款的合规判断。程序通过本机浏览器访问部分官网，由网站页面按自身流程执行校验；不识别或破解验证码、不伪造登录态。实际访问方式是否被允许、频率是否合规，需由使用者自行确认。

## 内置数据源说明

| 数据源 | 接入方式 | 说明 |
|---|---|---|
| 中远海运 COSCO SHIPPING | 官网公开 JSON 接口 | 支持**提单号 / 订舱号 / 箱号**,提单查无自动改查订舱;无需登录 |
| 地中海航运 MSC | 官网公开 JSON 接口 | 支持**提单号 / 箱号 / 订舱号**,含字母数字混合订舱号;无需登录 |
| 达飞轮船 CMA CGM | **混合式**(本机 Chrome 打开官网 + 复用会话 + 纯 HTTP 查询) | 支持**提单号 / 订舱号 / 箱号 / 参考号**;每批首次会打开一次 Chrome 由官网完成校验;见下方「达飞接入说明」 |
| CNC（达飞集团） | 共用达飞集团查询链路 | 支持 **CPL 订舱号**等;独立识别与结果显示,首次同样由本机 Chrome 打开官网完成校验 |
| 马士基 Maersk | **浏览器桥**(读取官网页面自身的追踪请求) | 支持**提单号(9 位)/ 箱号**;官网有 Akamai 机器人防护,首次查询会自动打开 Chrome 并加载官网页面;可选配置 `TRACKTOOL_MAERSK_CONSUMER_KEY`;见下方「马士基接入说明」 |
| 长锦商船 Sinokor | 网页抓取(服务端直出) | 直接粘提单号查询,无需任何配置 |
| 新海丰 SITC | 官网公开 JSON 接口 | 支持**提单号 / 箱号**,无需登录;见下方「新海丰接入说明」 |
| 兴亚海运 Heung-A Line | 网页抓取(服务端直出,与长锦同平台) | 支持 **HASL 开头的提单号**;见下方「兴亚海运接入说明」 |
| 海洋网联 ONE | 官网公开 JSON 接口 | 支持**提单号 / 订舱号 / 箱号**,无需登录;见下方「海洋网联接入说明」 |
| 阳明海运 Yang Ming | 官网公开 JSON 接口 | 支持提单号(见下方「阳明海运接入说明」的官方口径)/ 订舱号 / 箱号,无需任何配置 |
| 长荣海运 Evergreen | ShipmentLink 表单接口 | 支持 EGLV 提单号(自动取后 12 位)/ 12 位数字 / 11 位箱号,无需任何配置 |
| 东方海外 OOCL | **浏览器桥**(官网已由滑块验证码保护) | 支持**提单号 / 箱号**;见下方「东方海外接入说明」 |
| 现代商船 HMM | **浏览器桥**(本机 Chrome 打开官网) | 支持**提单号 / 箱号 / 订舱号 / P/O 号**;见下方「现代商船接入说明」 |
| 赫伯罗特 Hapag-Lloyd | **浏览器桥**(本机 Chrome 打开官网) | 支持**提单号**(自动两步:提单号→箱号→到港信息)与**箱号**;首次查询会自动打开 Chrome 窗口 |
| 以星航运 ZIM | 官网 API 网关(**纯 HTTP,需自备订阅键**) | 支持**提单号 / 箱号**(订舱号官网声明支持但未实测);网站页面有 Cloudflare,但接口网关可直连;需设置 `TRACKTOOL_ZIM_SUBSCRIPTION_KEY`;见下方「以星航运接入说明」 |
| 万海航运 WAN HAI | **浏览器桥**(本机 Chrome 打开官网) | 支持**提单号**(订舱号通道已接但未验证);首次查询会自动打开 Chrome(约 5~10 秒);见下方「万海航运接入说明」 |

> **赫伯罗特为什么用"浏览器桥"?** 官网 `/en/online-business/**` 有 Cloudflare Managed Challenge:
 > 纯 HTTP 请求无法取得可用页面。程序通过本机 Chrome 打开官网，由页面按网站自身流程完成校验，
 > 再经 CDP 读取结果；校验由浏览器与网站完成，程序不识别或破解验证码，通常需要数秒至数十秒。
>
> **查询通路(均为匿名,无需登录)**:
> 1. **提单号 → 箱号**:在 Booking 页重放其 JSF 回发(带页面 ViewState),响应 HTML 内含箱号列表;
> 2. **箱号 → 到港信息**:`GET track-by-container-solution.html?container=<箱号>`,服务端直出移动明细
>    (站点约定:加粗行=实际,非加粗=计划;到港状态词有 `Vessel arrival`/`Vessel arrived` 两种)。
>
> ⚠️ **中转货的到港怎么取(已修 bug)**:一票货会有**多条** `Vessel arrived` —— 先到中转港(换船),
> 再到底目的港。实测提单 `HLCUTST260000001`:`FOS SUR MER` 装船(ANTIBES EXPRESS 632S)→
> **TANGER MED 中转**(2026-08-10 到)→ 换 **GENOVA EXPRESS 632E** → **上海**(2026-10-03 到)。
> 旧逻辑取"第一条到港",于是把**中转港 TANGER MED** 当成了卸货港(ETA 少了近两个月);
> 现在取**最后一次**到港作为卸货港,并在备注里写明中转,例如:
> `经 TANGER MED 中转 / 首程 ANTIBES EXPRESS 632S; 最新动态: 卸船 @ SHANGHAI 2026-10-04 04:24`
> (结果里的"船名航次"是**到目的港那一程**的船,因为 ETA 由它决定。)
>
> ⚠️ **运输终态**:货已交付/空箱已还后,官网会**撤下**到港与卸船明细(只剩 `空箱进场`/`还空箱` 这类终态行)。
> 此时状态为"无到港事件",备注会明确写成
> `运输已完成(最后动态 空箱进场 @ SHANGHAI 2026-09-28 15:44),官网已不显示到港明细` —— 而不是含糊的"未取到到港信息"。
>
> 实测:`HLCUTST260000003 → GESU0000001`(该箱现已还空箱,进终态)。
> 若以后以公司名义拿到官方 API Key,可在 `adapters/__init__.py` 启用 `HapagLloydApiAdapter`(已备好)。

### 中远海运接入说明(`tracktool/adapters/cosco.py`)

官网 `elines.coscoshipping.com` 是 Vue SPA,接口地址写在 `/ebusiness/dist/main.<hash>.js` 里,
直接调用即可,**免登录、免 API Key、无需浏览器**:

| 用途 | 接口 |
|---|---|
| 提单号 → 航段(船名航次/装港/卸港/ETD/ETA/箱号) | `GET /ebtracking/public/bill/{bl}` |
| 提单号 → 集装箱事件时间线 | `GET /ebtracking/public/bill/containers/{bl}` |
| 箱号 → 该箱动态 | `GET /ebtracking/public/containers/{cntr}` |

两个实测要点(踩过坑,写在这里免得重踩):

1. **格式**:官网内部使用**去掉字母前缀的纯数字**。对 COSU／COAU 提单号,适配器会先去掉前缀再提交;
   用户直接粘贴带前缀的提单号即可。`COSU0000000001` 仅用于说明输入结构,不是可查询的真实号码。
2. **风控**:站点挂在**网宿(WangSu)Bot Guard** 后面(`Ws-Action: bot`)。
   实测它**按 UA 版本判定**:同样请求,`Chrome/125` 的 UA → 403,`Chrome/152` 的 UA → 200。
   因此适配器固定使用较新的 Chrome UA,并在被拦时自动换备用 UA 重试;
   若哪天 UA 过期,把 `cosco.py` 顶部的 `_UA` 换成当时最新的稳定版即可。
   另:短时间高频请求(几十次/分钟)也会触发拦截,批量查询请保持默认限速。

> 实测样例:`COSU0000000001 → COSCO SHIPPING CHILE / 008W,上海 → 里约热内卢,预计到港 2026-09-22 08:00`。

### 地中海航运接入说明(`tracktool/adapters/msc.py`)

官网 `msc.com` 的追踪页是 Sitecore + Alpine.js,请求写法直接写在页面与 `main.js` 里:

```
POST https://www.msc.com/api/feature/tools/TrackingInfo
body: {"trackingNumber": "<单号>", "trackingMode": "0" | "1"}
      trackingMode=0 → 箱号 或 提单号(官网占位符:"Enter a Container/Bill of Lading Number")
      trackingMode=1 → 订舱号
返回 IsSuccess / Data.BillOfLadings[]（含 GeneralTrackingInfo、ContainersInfo[].Events[]）
```

- **免登录、免 Key、无需浏览器**;先预热一次追踪页建立会话 cookie(基类已做)
- **坑(与方法无关的纯 UA 判定)**:站点在 Akamai 后面,实测**按 UA 版本拦人** ——
  `Chrome/125` 的 UA 预热页与接口**双双 403**,`Chrome/152` 的 UA 正常返回 200
  (单变量对照:只换 UA 即复现/消失,`Accept-Language` 无影响)。
  故 MSC 适配器**自己覆写 `create_session()`** 用新版 Chrome UA,并在 403 时自动换备用 UA 重试;
  UA 过期时改 `msc.py` 顶部 `_UA` 即可
- **字段说明**:`Detail=[船名, 航次]`,中转票会按程串成 `A / xxx → B / yyy`;
  同一船在不同航段的 SVVD 会变(实测 MSC SONIA 中转段 QX630E、到港段 QB636W),取**最后一程**;
  `IntermediaryPortCalls` 会作为「途经港·预计到港/离港」事件进时间线;
  MSC 不提供**航线服务代码**该列留空;官网无"离港"事件时,开船时间退化为**装船日期**
- **⚠️ 域名选择 —— `HTTP 500` 的真正根因**(2026-10-06 定位,用户报"浏览器能查、程序 500"):

  关键差异是**打哪个域名**:`www.msc.com` 在**直连(中国 IP 出口)时会 302 跳转**到 `www.msccargo.cn` ——
  浏览器被带过去、后续 XHR 全打 `.cn`;而本适配器原来把 POST 固定打在 `.com` 上(POST 不跟随 302)。

  全矩阵实测(同一单号 `MEDUXX000001`、同一 payload,只换变量):

  | 域名 | 出口 | 预热 | UA | 结果 |
  |---|---|---|---|---|
  | www.msc.com | direct | 否 | 152 | ❌ 连接被重置(`10054`) |
  | www.msc.com | direct | 是 | 152 | ❌ **HTTP 500**(官网 `server-error` 页,57,687 B) |
  | www.msc.com | system | 否/是 | 152 | ✅ 200 JSON |
  | **www.msccargo.cn** | **direct** | 否/是 | 152 | ✅ **200 JSON** |
  | **www.msccargo.cn** | **system** | 否/是 | 152 | ✅ **200 JSON** |
  | www.msc.com | direct | 否 | 132 | ❌ 403(旧 UA 被拦) |
  | **www.msccargo.cn** | direct | 否 | 132 | ✅ **200 JSON** |

  ⇒ **`.cn`(中文站,浏览器实际用的那个)四组组合全通,连旧 UA 也通;`.com` 才是脆的那条**。
  cookie 不是关键(`.cn` 冷请求不带任何 cookie 也 200),但"在 `.com` 预热被 302 到 `.cn`、拿 `.cn` 的会话去
  POST `.com`"这种**跨域错配**会让 `.com` 更不稳 —— 所以现在**预热与 POST 强制同域**。

- **两级降级(域名 + 出口)**:主域名 = **`https://www.msccargo.cn`**(与浏览器同站),
  备用域名 = `www.msc.com`(海外网络若 `.cn` 不通会自动退回);每条域名上再按
  "系统代理 ↔ 直连"两种出口尝试,遇到 **403** 才轮换 UA。任一组合成功即在备注里写明,例如
  `首次走 msc.com/直连 失败,已改用 msc.com/系统代理 重试成功`;全部失败才报错(错误信息里列出试过哪些组合)。
  默认组合(`msccargo.cn` + 系统代理 / 直连)实测**一次即中**,不产生额外请求 —— 与修复前"先撞一次 500 再降级"相比更快更稳。
  可用 `TRACKTOOL_MSC_HOST=cn|com` 强制主域名(默认 `cn`)。
  (与长荣/马士基相反 —— 那两家是"必须直连",MSC 是"哪条通用哪条",故不写死 `proxy_mode`。)

> 实测样例:`MEDUXX000000 → 勒阿弗尔(FR)→ 上海,中转新加坡,预计到港 2026-09-22`。

### 达飞轮船接入说明(`tracktool/adapters/cma_cgm.py`)

官网被 **Cloudflare + DataDome** 保护:纯 HTTP 连首页都 **403**(DataDome 是设备指纹 + 行为风控,
UA 伪装无效)。但实测发现两条关键事实,于是采用**混合式**方案:

| 步骤 | 做法 | 实测结果 |
|---|---|---|
| ① 打开官网 | 用本机 Chrome 访问追踪页,由网站完成校验 | 页面加载后浏览器会话持有 `datadome` cookie |
| ② 复用会话 | 把浏览器中的 cookie 交给 requests | 带 cookie → 200 且返回结果;**不带 cookie → 403**(对照实验,其余完全相同) |
| ③ 批量查 | 之后每票走纯 HTTP | 约 1 秒/票;中途若 403 重新用浏览器打开官网 |

- 因此:**每批首次查询会打开一次 Chrome 窗口(约 10~15 秒)**,同批次后续单号不再开窗
- 查询接口(从页面表单读得):
  ```
  POST https://www.cma-cgm.com/ebusiness/tracking/search
  Content-Type: application/x-www-form-urlencoded
  SearchViewModel.SearchBy=Container        # 官网占位符:"Container Number, Shipment Ref or My Ref"
  SearchViewModel.Reference=<单号>
  SearchViewModel.FromHome=true
  ```
- **解析不依赖 DOM**:结果页里内嵌了 `var model = [...]`(含 `ContainerMoveDetails.pastMoves/
  currentMoves/futureMoves` 完整时间线、装卸港、船名航次、ETA),直接取这段 JSON,站点改样式也不影响
- 已知取舍:`futureMoves` 的"计划到港"标注为 `·计划`,且**计划事件不参与"已到港"判定**;
  多箱提单的每条动态会标出所属箱号;该接口不提供航线服务代码,该列留空

> 实测样例:`ISB0000000` → 伊兹米特(TR)→ 上海,中转马耳他,2 箱,预计到港 2026-09-22 09:00。

### 兴亚海运接入说明(`tracktool/adapters/heung_a.py`)

**号码归属判定(HASL = 兴亚海运 Heung-A Line)**,三条依据:

1. 提单号前缀资料:「**兴亚,前缀一般是 HASLNR**」;
2. [FreightMango 船司库](https://www.freightmango.com/pulse/container-tracking/carrier/heung/):"**Heung-A Shipping line (HASL)**";
3. **决定性依据**:把号码投入兴亚官方 e-Service,**9/9 命中并返回真实轨迹**。

**站点沿革(所以老资料的入口已失效)**:

| 阶段 | 入口 | 状态 |
|---|---|---|
| 旧 | `http://ebiz.heung-a.com/Tracking` | ❌ 已停用(主机只剩 IIS 404,HTTPS 亦不通) |
| 现 | 官网 `http://www.heungaline.com/` → E-Service → **`https://ebiz.heungaline.com/`** | ✅ 可用 |

兴亚的集装箱业务已与**长锦商船(Sinokor,同集团)**整合,共用同一套 e-Service 平台 ——
`ebiz.heungaline.com` 与 `ebiz.sinokor.co.kr` 的页面结构**完全同构**(Schedule / Booking /
Tracking + `#tblResult` 事件表 + `#divCntrInfo` 箱型 + `viewSvcRoute('PCI2')` 航线),
因此本适配器**沿用 `sinokor.py` 的查询与解析方式**,仅替换域名并细化事件语义:

```
GET https://ebiz.heungaline.com/Tracking?blno={提单号}&cntrno=
```
- 免登录、纯 HTTP;需先预热首页并带浏览器 `Accept-Language` 头(否则可能 500)
- **语义修正**:同一套英文标签在出口段/进口段含义不同,本适配器按事件相对
  `Departure`/`Arrival` 的位置区分 —— 出口段 `Pickup`=提空箱、`Return`=重箱进场;
  进口段 `Pickup`=**提重箱(提货)**、`Return`=**还空箱**(避免把提货写成"提空箱")
- 事件按时间重排(站点行序把到货通知/提货单排在到港之后,日期却在之前)
- 装港/卸港取的是站点给的**码头/堆场名**(如 `NBCT`、`WAIGAOQIAO PIER #5`),非城市名

### 现代商船接入说明(`tracktool/adapters/hmm.py`)

**号码归属(HDMU = 现代商船 HMM)**:Traqo 船司库标注 `HDMU` 为 HMM 的 SCAC;两份提单前缀资料均记
「现代 HMM:HDMU + 4 位字母 + 数字」;并把号码投入官网实测——返回真实轨迹。
官网把该单据显示为 `TEST00000003`,即 **HDMU 是承运人前缀,后面才是单据号本体**。

**为什么用浏览器桥**:`www.hmm21.com` 由**腾讯 EdgeOne** 边缘防护,纯 HTTP(含浏览器头)首页即
返回 `Access Denied`(响应头 `Server: TencentEdgeOne`)。程序通过本机 Chrome 打开官网,由页面完成
校验后再读取结果,通常无需手动操作;若页面要求验证,请在 Chrome 窗口中完成。

**查询通路(免登录、免账号)**:

```
1) GET /company.do?lang=zh                    # 预热:打开官网完成校验、建会话
2) GET /e-service/search/index.do?query=<单号>  # 结果页(支持 提单号/箱号/订舱号/P-O 号)
```
- ⚠️ 页面上遗留的 `TrackNTrace.do?blNo=` 是**废弃入口**,直接 GET 只会返回空表单(实测)
- ⚠️ 路径大小写敏感:`trackNTrace` ≠ `trackNtrace`,写错会被跳转到登录页
- 结果页为服务端渲染,关键四表:事件历史 / 航程概览 / 箱信息 / **分段船名航次**(含 `[NW3]` 这类航线代码)
- ⚠️ **渲染时序**:事件历史先出现,"航程概览表"约 2~6 秒后才渲染 —— 只等前者会拿到
  **缺装卸港/ETA 的半成品页面**,故适配器等待两张表都就绪
- ⚠️ **行标签在 `<th>` 里**(`Location`/`Terminal`/`Vessel`/`Arrival(ETB)`/`Departure`),
  解析时若只取 `<td>` 会导致按标签取值全部落空(踩过这个坑)

> 实测样例:`HDMUTEST00000003` → 蒙特雷(墨)→ 曼萨尼约装船 → 釜山中转 → 上海,预计到港 2026-10-16。

**第三种结果布局:还没开船 → 官网只给「订舱摘要 + Estimated Movement」**(2026-10-31 修)

实测 `HDMUTEST00000001` / `HDMUTEST00000002`(ETD **2026-11-18**,货还没走):结果页**没有**
`Status Description` 移动明细,只有三张表 ——
`Booking No. / Pre-B/L No. / CNTR Type·Size·Qty / Booking Shipper Name`、
`Place of Receipt / Port of Loading / Place of Discharing / Place of Delivery`、
`Vessel / Voyage / From Location / Departure Date / To Location / Arrival Date`(小标题 **Estimated Movement**)。

| 旧行为 | 现在 |
|---|---|
| 只认移动明细表 → 白等 45 秒 → 报「结果页未出现跟踪数据」或「官网无此单号记录」 | 认出 `Estimated Movement` 标志 → 直接按**预计到港**出结果(装港/卸港/开船/到港/船名航次) |
| 用户看到的就是"HMM 查不到" | 备注写明「官网仅订舱信息(尚未开船,无移动明细)」;箱型只有 `DC40:1` 这种汇总,没有箱号 |

> 真·查无此单是另一回事:结果页**0 张表**(URL 停在 `search/index.do` 不跳转)—— 仍判「未查到该单」。

**顺带两处提速**(同一票实测,2026-10-31):

| 场景 | 改前 | 改后 |
|---|---|---|
| 批次内第 2 票起 | 每票都重新导航一次预热页 **23.5s** | 已经在 hmm21 站内就跳过预热 **4.9s** |
| 真·查无此单 | 白等满 45 秒超时 **48.4s** | 认出"URL 仍停在 `search/index.do` 且 0 张表" **9.8s** |

> 判据用的是浏览器侧真值(`location.href` + `document.querySelectorAll('table').length`),
> 不靠 HTML 里有没有 `<table` 字样 —— 页面脚本里也带这串字符,会误判。

### 海洋网联接入说明(`tracktool/adapters/one.py`)

官网追踪页是 Next.js SPA,数据来自 `https://ecomm.one-line.com/api/v2/...`,**纯 HTTP 可直接调用**
(前置有 Cloudflare,但这些接口不拦截、无验证码),一次查询调三个接口:

| # | 接口 | 说明 |
|---|---|---|
| 1 | `POST /api/v2/edh/containers/track-and-trace/search` | body `{"page":1,"page_length":10,"filters":{"search_text":"<单号>","search_type":"BKG_NO"},"timestamp":<ms>}` → 箱列表(订舱号/箱号/箱型/重量/por/pod/船名航次) |
| 2 | `GET /api/v2/edh/vessel/track-and-trace/voyage-list?booking_no=<订舱号>` | 分段船名航次 + 装卸港 + 到发时间(当地港口时间) |
| 3 | `GET /api/v2/edh/containers/track-and-trace/cop-events?booking_no=…&container_no=…` | 完整事件时间线(`triggerType` = ACTUAL/ESTIMATED) |

- ⚠ **成功返回的是 HTTP 201**(不是 200),按 200 判定会误判失败
- **单号格式(ONE 官方规则)**:页面原文「enter only the **last 12 characters** of ONE BL number,
  **without the prefix "ONEY"**」,前端 JS 里也就是 `ee = 12, et = "ONEY"`。
  `search_type` 的合法值只有 `CNTR_NO / BKG_NO / PO_NO / ALL`(**没有 `BL_NO`**),提单号走 `BKG_NO`
- **降级策略**:先用原样查 →(像箱号则试 `CNTR_NO`)→ 去掉 `ONEY` 前缀 → 取末 12 位,命中即用,
  全部落空才报"未查到"(实测原样与去前缀两种写法服务端都接受,仍按官方规则保留降级链)
- **字段说明**:到港时间优先取**实际到港/卸船事件**(计划表 `voyage-list` 只是计划);
  时间统一用**当地港口时间**字段(`eventLocalPortDate` / `pol.date` / `pod.arrivalDate`);
  ONE 未提供航线服务代码,该列留空

> 实测样例:`ONEYRICGS0000000` → 萨凡纳(美)→ 釜山中转 → 上海,箱 ONEU0000001(40H.REEFER),已到港 2026-09-08。

### 新海丰接入说明(`tracktool/adapters/sitc.py`)

现行入口是新版 e-Business(Vue SPA)`https://ebusiness.sitcline.com/#/topMenu/cargoTrack`,
其数据来自一个**简单 GET JSON 接口**,实测纯 HTTP 可直接调用(免登录、无验证码):

```
GET https://ebusiness.sitcline.com/api/equery/cargoTrack/searchTrack?blNo=<提单号>
→ {"data":{
     "list1":[{blNo, pol, del, polEn, delEn}],          # 基本信息(中/英港口名)
     "list2":[{vesselName, voyageNo, voyageLeg,         # 航程/船期(逐航段)
               portFrom, portFromName, portTo, portToName,
               etd, eta, atd, ata, …}],
     "list3":[{containerNo, sealNo1, voyageNo, containerType,
               weight, currentPort, movementName}],     # 箱信息 + 当前状态
     "movementcode":[{"movementCode":"3"}]}}
```

**参数与枚举值(均来自站点自身,未臆造)**:

| 项 | 取值 | 来源 |
|---|---|---|
| 查询参数 | `blNo=<提单号>` | 由 SPA 实际请求抓包得到 |
| `list2` 时间字段 | `etd/eta` = 预计离港/到港;**`atd/ata` = 实际离港/到港** | 实测值与官网显示一致(如 ATA 2026-09-17 08:12) |
| 刻意**未**使用 | `agtb / ctd / cctd / agta / cta / ctb / cctb` | 这些缩写官方未公开含义,不臆测 |
| 刻意**未**使用 | `movementcode`(如 `"3"`) | 枚举语义未公开;改用人类可读的 `movementName`(如"进口重箱入场") |

- ⚠ **接口有频控**:连续快速查询会返回 **HTTP 429**,适配器已内置退避重试(3s → 6s)
- 旧版入口(`www.sitcline.com/track/biz/trackCargoTrack.do?method=billNoIndex*New`,jqGrid 体系,
  `queryInfo` 里带 `queryObjectName` 类名 + `blNo` 独立字段)**实测页面可免登录访问、但接口返回 HTTP 500**,已半废弃,故不采用
- 该接口未提供航线服务代码,该列留空;卸货港无码头信息

**前缀归属(实测验证)**:`SITT…`、`SITY…` 两个前缀**均属 SITC** —— 都能在 SITC 自家接口查到数据;
SITC 自身/历史前缀还有 `SITC`、`SITG`(如 `SITGSHTYK…`),故识别规则统一为 `^SIT[A-Z]…`。

> 实测样例:`SITTKSH0000000` → 东京 → 上海,SITC XINGDE / 2620S,箱 TIIU0000001(40HC),已到港 2026-09-17 08:12。

### 东方海外接入说明(`tracktool/adapters/oocl_browser.py`)

**为什么用浏览器桥**:OOCL 官网旧追踪页已下线(页面明写 "The previous tracking page has been
discontinued."),现入口是「控制塔」,其数据接口
`POST /scct/scct_customer/public/moc-cargo-tracking/summary` **服务端强制要求人机验证令牌**
(实测带合法 ticket 仍返回 `403 captchaToken is required`),令牌由 **CargoSmart 滑块验证码**签发。
本工具**不做验证码破解**,改用合规形态:

| 谁 | 做什么 |
|---|---|
| 程序 | 打开真实 Chrome → 直连该单号的追踪深链 → 等待 → 读取页面结果 → 归一成 `TrackRecord` |
| 你 | 若页面要求滑块验证,**在弹出的窗口里手动完成一次**(同一会话内通常无需重复) |

- 深链模板(已实测):`https://www.oocl.com/Pages/ExpressLink.aspx?eltype=ct&businessType=blNumber&businessNumber=<单号>&language=zh`
- 查询是**间歇性**要求验证的:实测同一环境下有时 2 秒直接出结果,有时需要人工滑一次
  (CargoSmart 按风险打分决定);程序默认最多等 **300 秒**,可用环境变量 `TRACKTOOL_OOCL_WAIT` 调整
- 结果读取:用「港口/日期块 + 事件块」的结构解析,支持**中转多程**(船名航次会串成 `A / 011E → B / 003E`)
- 排障:`output/oocl_debug_<单号>.txt` 会记录页面文本(体积小,总是写);解析失败或超时时额外写
  `.html`/`.json`(含拦截到的接口响应);也可用 `TRACKTOOL_OOCL_DUMP=1` 强制全量落盘
- **备选**:若你有 CargoSmart 的 `appKey`,可用 `tracktool/adapters/oocl.py`(按官方
  Cargo Tracking API v1.1 规范实现,更快更稳),启用方式见该文件顶部注释

### 马士基接入说明(`tracktool/adapters/maersk.py`)

#### 马士基的提单号规则(官方口径)

官网追踪页 FAQ 原文(直接摘自 `maersk.com/tracking` 页面文案,非二手资料):

> "A container number is a unique number made up of 4 letters (container prefix) and 7 numbers…"
> "**The Bill of Lading (BL) number consists of 9 characters.** It can be found printed on your booking form."

| 单号类型 | 规则 | 例子 |
|---|---|---|
| **提单号 B/L** | **9 位字符**(业务中绝大多数是 **9 位纯数字**) | `900000003` |
| 箱号 | 4 位字母箱主码 + 7 位数字 | `DRYU0000001` |
| 承运人代码 SCAC | **MAEU**(追踪接口的 `operator` 参数即取此值) | — |

三点旁证,说明这不是"看着像"而是站点自己在用的规则:

1. 马士基 SPA 的前端校验就是这个形状 —— 从 `track-HpHNLX2W.js` 里读出的正则
   `/^(\d{7}|[A-Za-z\d]{9})$/`:**7 位数字**=不带前缀的箱号,**9 位字母数字**=提单号;
2. 追踪接口 URL 里的 `operator=MAEU` 说明承运人代码是 MAEU;箱号查询则返回 `is_container_search: true`;
3. **决定性验证**:把 `900000003` 投入官网接口,返回真实轨迹(安特卫普 → 盐田,5 箱)。

因此 `tracktool/router.py` 的自动识别规则为:`^\d{9}$` → 马士基;箱主码 `MSKU / MRKU / MRSU` 也归马士基。
> 注意官方写的是"9 位**字符**"而不是"9 位数字":夹字母的 9 位单号理论上存在,但无法与其它船司安全区分,
> 故自动识别只吃纯数字(要查夹字母的,在界面手动选马士基即可)。

#### 为什么用"浏览器桥"?

`maersk.com` 由 **Akamai Bot Manager** 保护(响应头 `Server: AkamaiGHost`),追踪数据来自官网 SPA 调用的一个接口,
纯 HTTP 请求会被拒绝(实测 403)。程序通过本机 Chrome 打开官网页面并读取页面内数据:

- 默认:导航到官网追踪页,截获 SPA 自己发出的 tracking 接口响应;
- 可选:使用者自行取得官网前端 Consumer-Key 后设置环境变量 `TRACKTOOL_MAERSK_CONSUMER_KEY`(或显式传入 `adapter.api_key`),
  程序会在页面上下文中直接请求同一接口。仓库不内置该键。

两种方式都需要浏览器页面能正常加载,访问方式是否符合官网条款由使用者自行确认。

```
GET https://api.maersk.com/synergy/tracking/{单号}?operator=MAEU
headers: Accept: application/json
         Consumer-Key: <使用者通过 TRACKTOOL_MAERSK_CONSUMER_KEY 提供>
         API-Version: v2
         Akamai-BM-Telemetry: window.bmak.get_telemetry()
```

- **兜底链**:配置了 Consumer-Key 时,页内直接请求若被拦(如长时间空闲导致会话过期)→ 重新预热再试一次;仍失败,或没有配置该键 → 导航到官网深链
  `https://www.maersk.com/tracking/{单号}`,读取页面自己发出的接口响应并解析
- **性能**:配置 Consumer-Key 时首次开窗 + 预热约 **7 秒**,之后约 **1 秒/票**(同批复用同一个窗口);未配置时走页面响应截获,耗时取决于官网页面加载速度。

#### 解析要点(全部来自实测响应,未臆造字段)

- 结构:`tpdoc_num / origin / destination / containers[].locations[].events[]`,
  事件字段 `activity`(活动码)+ `event_time_type`(ACTUAL 实际 / EXPECTED 预计)+ `vessel_name` / `voyage_num`
- 活动码 → 中文,对应关系取自**站点自己的 i18n 文案表**:
  `containerArrival`=Vessel arrival(**到港**)、`containerDeparture`=Vessel departure(**开船**)、
  `discharg`=Discharge(卸船)、`load`=Load(装船)、`containerReturn`=Empty container return(还空箱)、
  `strippin`=Container unpacking(拆箱);`GATE-IN`/`GATE-OUT` 再按 `stempty` 区分空箱/重箱
  (提空箱 / 重箱进场 / 提重箱出场 / 还空箱进场)
- **多箱票去重口径**:船舶级里程碑(开船/到港,各箱时间完全相同)只留 1 条;箱级动作(进场/装船/卸船/出场/还箱)
  各箱时间不同,按箱保留明细并在"关联对象"里标出箱号(实测 5 箱票:35 条原始事件 → 26 条)
- **"送货到门"的票**:马士基给的 `destination` 是客户处(如 `900000002` → POOLER),而到港事件记在卸货港
  (SAVANNAH)。适配器此时退化为"取最后一程到港":是 **EXPECTED** 就按预计到港;是 **ACTUAL** 且其后确实
  发生了提货/送达/还箱才算已到港;若只有一条"实际到港"却看不到任何后段动作(可能到的是中转港),
  则**不给到港时间**,只在备注里说明"官网最新只到 X" —— 宁可不出结论,也不给错的日期
- 该接口不提供**航线服务代码**,该列留空(与 MSC / ONE / 长锦 同样处理)
- 未分配箱(`unassigned_containers`)、取消票(`is_cancelled_shipment`)会在备注里明确提示

> **实测样例**
> - `900000003`(提单号)→ 安特卫普(BE)→ 盐田(CN),MANILA EXPRESS / 623E,5×40DRY,
>   ETD 2026-06-14 12:32,**已到港 2026-08-14 08:16**;
> - `DRYU0000001`(箱号)→ 同一票,已到港(备注标出"按箱号查询");
> - `123456789` → 官网返回 `404 No tracking data found for: 123456789` → 显示**「未查到该单」**。

> 侦察过程与真实响应留档在 `research_maersk/`(probe_l0.py 纯 HTTP 预检、probe_l1_js.py 扒 SPA bundle
> 找接口、recon_browser.py 浏览器抓包、exp_hybrid.py 两种通路对照实验、fixtures/ 三票真实 JSON),
> 回归测试见 `test_maersk.py`(离线解析 + `--live` 端到端)。

### 阳明海运接入说明(`tracktool/adapters/yangming.py`)

#### 阳明海运的提单号规则(官网口径)

| 项 | 结论 | 出处(均为官网自身,2026-09-20 实测) |
|---|---|---|
| 完整提单号 | **`YMJA` + 1 位字母 + 9 位数字 = 14 位**,如 `YMJAN000000000` | Shipment Management 页 B/L 输入框旁的提示原文:`ex. W123456789 (without prefix "YMJA")` |
| 官网要求填写的"单号本体" | **1 位字母 + 9 位数字 = 10 位**(不带 `YMJA` 前缀) | 同上提示;碳排查询页 B/L 输入框校验正则 `/^[A-Za-z]\d{9}$/`(maxLength 10) |
| 输入清洗 | 前端自动去掉非字母数字并转大写;B/L 输入框最多接受 11 个字符 | 各页 `onChange`:`value.replace(/[^A-Za-z0-9]/g,"").toUpperCase().slice(0,11)` |
| 服务端是否接受带前缀 | **接受**:带前缀与不带前缀命中同一票;带空格的写法查不到(清洗在前端做) | 官网公开接口 `GET /api/CargoTracking/GetTracking` 实测对照 |
| 官方 User Manual | **未给出格式规则**,只说明可按 Container No. / B/L No. / Booking No. 查询,一次最多 12 个号 | [User Manual PDF](https://e-solution.yangming.com/files/E-Service/UserManual/Tracking_Cargo%20Tracking.pdf) |
| 前缀是否只有 `YMJA` | **未确认**(官网文案只出现过 `YMJA`) | — |
| 9 位数字的含义、是否有校验位;本体首字母含义 | **未确认**(官网未公开编号规则) | — |

#### 判断规则(系统里怎么识别)

```
^YMJA[A-Z]\d{9}$   → yang_ming    # 完整提单号(官方前缀 YMJA + 单号本体)
^[A-Z]\d{9}$       → yang_ming    # 不带前缀的单号本体(官网页面明确要求填这种)
YMLU + 7 位数字     → yang_ming    # 阳明自有箱号(官网 VGM 页示例原文 "(e.g.YMLU0000001)")
```

命中后由 `YangMingAdapter` 直接提交官网公开接口;输入清洗与官网前端保持一致
(去分隔符 + 转大写),另外适配器带 `id_pattern_hint = ^(?:YMJA)?[A-Z]\d{9}$` 作为格式提示。

> **修正记录**:旧规则是 `^YM(?:JAN|FEB|…|DEC)\d{6,}$`,把 `YMJAN…` 里的 `JAN` 当成了"月份缩写"。
> 实测官网提示与校验正则后确认这是**误读**:`YMJA` 是固定前缀,`N` 才是单号本体的首字母。
> 旧规则除 `YMJAN…` 外一律漏识别(例如 `YMJAQ000000000` 识别不出来),现已按官网口径改写;
> 旧样例 `YMJAN000000000` 仍识别为阳明(回归见 `test_yangming.py`)。

#### 示例(实测)

| 写法 | 是否官方要求 | 实测结果 |
|---|---|---|
| `YMJAN000000000` | 完整提单号(带 `YMJA` 前缀) | ✅ 汉堡(DEHAM)→ 上海(CNSHA),ONE INNOVATION / FE42618E,已到港 2026-08-14 18:00 |
| `N000000000` | 官网要求的写法(本体,不含前缀) | ✅ **同一票**,结果一致 |
| `YMJA N000000000` | 带空格(非规范) | 官网查不到(服务端不清洗;程序内部会自动清洗) |
| `W123456789` | 官网页面上的**占位示例**,不是真实单号 | 查无此单 → 显示「未查到该单」 |

号码分解:`YMJAN000000000` = `YMJA`(前缀)+ `N`(本体首字母)+ `000000000`(9 位数字流水)。
> 复验时应重新查看官网提示与校验规则，并使用自己有权查询的号码；原始归档网页、在线探测脚本和真实响应均未纳入开源副本。

### 以星航运接入说明(`tracktool/adapters/zim.py`)

**接入方式**:入口 `https://www.zimchina.com/tools/track-a-shipment` 页面在 **Cloudflare** 后面,
纯 HTTP 请求首页/追踪页会被拒绝(实测;`www.zim.com` 还会 301 到 `zimchina.com`),提交查询还会弹 **hCaptcha**。
但页面自己调用的是独立的 API 网关,可由程序直接调用;网关需要一个 `subscription-key`,该键不随仓库分发:

```
GET https://apigw.zimchina.com/digital/TrackShipment/v2/complete-result
    ?reference={单号}&subscription-key=<TRACKTOOL_ZIM_SUBSCRIPTION_KEY>
→ 200 application/json(实测直连、无 cookie、无浏览器)
```
> ⚠️ 不带 `subscription-key` → **401**。请从你自己访问 ZIM 官网时的页面请求中取得键,并设置环境变量
> `TRACKTOOL_ZIM_SUBSCRIPTION_KEY`(货物跟踪与船期共用);若返回 401,请更新该环境变量。
> 本数据源**不需要浏览器桥**,与阳明/长锦同档(约 1 秒级);未设置环境变量时程序会直接提示缺少订阅键。

**单号口径**(官网页面原文:`Insert B/L, Booking or container number`、
`Please enter up to 10 reference numbers separated by a comma, space or enter.`)

| 类型 | 形状 | 例子 | 实测 |
|---|---|---|---|
| 提单号 | `ZIMU` + 3 位字母数字 + 7 位数字(14 位) | `ZIMUTST0000001` | ✅ 返回 `referenceType="BL"` |
| 箱号 | `ZIMU` + 7 位数字(与提单号**同前缀**,靠长度区分) | `ZIMU0000002` | ✅ 返回 `unitListItem` |
| 订舱号 | 官网声明支持 | — | ⚠️ **未实测**(项目里没有订舱号样例) |

- 服务端**不做输入清洗**:带尾随空格、带连字符、小写 → 直接 **400**;适配器会先去掉分隔符并转大写。
- **查无此单的两种真实形状**:提单 → `referenceType="ER"` + `consDetails={}` + `returnMessage="No route legs"`;
  箱号 → `cycleStatusDesc="No cycle data found"`。适配器按这两个特征判「未查到该单」。
- **未确认项**(不推测):`ZIMU` 之后 3 位的含义、是否有 `ZIMU` 之外的提单前缀，以及订舱号的形状。
  脱敏样例中的 `TST` 只用于测试号码结构，不代表官网编码规则。

**解析要点**

- 航段:`blRouteLeg.vpBrl[]`(箱号查询时是 `vpBrl.vpBrl[]`)→ 船名/航次/`routeCode`(航线代码,如 `SAVSNH2`)、
  装卸港 + 码头、`sailingDateDt`(开船)、`arrivalDateDt`(到港)
- ETA 三件套(与官网页面列名一一对应):`agreedEta.etaDate` = **Original ETA**、
  `finalEta.etaPodDate` = **Current ETA**、`berthArrivalDate` = **Berth**;另有 `finalEta.etaDelDate`(预计送达)
- **官网自带的 ETA 变更提示**:`podFlag {flag:"DELAY", prevEta, newEta}` → 直接写进备注,如
  `ETA 延误:2026-09-09 12:00 → 2026-09-13 21:30`(这是别家都没有的信息)
- 事件:`consContainers[].unitActivities.unitActivitiesItem[]`(`activityCode`/`activityDesc`/`activityDateTz`/`placeFromDesc`),
  已见过的码翻译成中文(`OCLE` 提空箱、`IEXF` 出口重箱进场、`LODF` 装船、`CNT_VESSEL_DEPARTURE` 开船…),
  没见过的码**直接用官网英文原文**,不臆造
- 到港判定:`finalEta.podInd == "ATA"`(或事件里出现实际到港/卸船码)→ 已到港,否则按 ETA 判「预计到港」
- 该接口**提供航线代码**(`routeCode`),补上了 MSC/ONE/长锦/马士基 缺的那一列

> **实测样例**(用户提供的提单号)
> `ZIMUTST0000001` → SAVANNAH (GA) → SHANGHAI (SH),ZIM OPAL / 11W,航线 SAVSNH2,
> 箱 TCLU0000001(DV20),ETD 2026-08-14 05:00,**Current ETA 2026-09-13 21:30**(原定 09-09,官网标注 DELAY),
> 预计送达 2026-09-27;官网深链:`…/tools/track-a-shipment?consnumber=ZIMUTST0000001`(实测可直接打开结果页)。
> 箱号 `TCLU0000001` 走同一接口也能查(该箱是租箱公司代码,**自动识别不认识**,需手动选数据源 —— 与马士基 DRYU 同款取舍)。


### 万海航运接入说明(`tracktool/adapters/wanhai.py`)

官网 `www.wanhai.com` 在 **Incapsula(Imperva)** 后面(`_Incapsula_Resource` + `visid_incap_2473297` cookie):
纯 HTTP 连首页都 **403**(响应仅 ~880 字节 + `Request unsuccessful. Incapsula incident ID`),
程序通过本机 Chrome 打开官网,校验通常需要数秒至数十秒。

查询通路是**三步**(2026-10 实测):

```
① GET 首页 /views/Main.xhtml
   → 打开官网并通过站点校验 + 读货物追踪表单 cargoTrackV2Bean 的 javax.faces.ViewState
② 页内 fetch POST /views/quick/cargo_tracking.xhtml
   body: cargoTrackV2Bean=cargoTrackV2Bean & q_ref_no1=<单号>
         & quick_ctnr_query=Query & javax.faces.ViewState=<上一步的>
   → 结果列表(服务端渲染):BL no. / O/B date / Voyage / Vessel Name + "B/L Data" 链接
   ⚠️ 这一步同时把"检索状态"写进服务端会话,第 ③ 步依赖它
③ 导航 /views/cargo_track_v2/tracking_data_page_by_bl_redirect.xhtml?ref_no=<单号>&ref_type=MFT
   → 页面 window.onload 按 ref_no 自动点开匹配的链接 → 明细页(约 2 秒)
```

> **踩过的坑**:第 ③ 步的"明细重定向页"**必须紧跟第 ② 步**。冷会话直接开它会一直停在
> `loading...`(它靠服务端检索状态渲染 `autoLink_*` 再自动点开,没有检索状态就没链接可点)。
> 我第一次就是直接开明细页(当时 profile 里残留着会话,碰巧成功),隔天会话过期就全挂了。

页面结构(解析依据;按标签定位,不依赖固定列序):

| 位置 | 内容 |
|---|---|
| 表2 / 表3 / 表4 | `BL no. / B/L Issue Date / B/L Type`、`Vessel Name / Voyage`、`Gate-in Date Of the last Container` |
| 表5(港口链) | `Place of Receipt / Port of Loading / Port of Discharging / Place of Delivery / Final Destination`,每行形如 `地点 \| 船名/航次 \| Estimated Departure\|Arrival Date \| 日期` |
| 表7(箱信息) | 序号 / 箱号 / 箱型 / 封号 / 限重 / 货重 / 件数 / **当前状态 + 状态时间** |

- **没有逐条事件历史**:时间线只能合成 4 条 ——「最后进场 / 预计开船 / 当前状态 / 预计到港」;
  当前状态发生地按类型判断(装船类记装货港,卸船/交付类记卸货港);
- 状态词按子串中文化:`loaded on board`→已装船、`discharged`→卸船、`arrived`→到港、`empty return`→还空箱;
- **查无判据**:第 ② 步结果页里没有该单号、也没有 `B/L Data` / `Booking Data` 链接 → 判「未查到该单」
  (比等超时快得多);
- **提单号规则未确认**:唯一真实样例 `120GA00001` = 3 位数字 + 2 位字母 + 5 位数字(11 位),
  路由按 `^\d{3}[A-Z]{2}\d{5}$` 保守匹配(与其它船司现有规则不冲突);误判时手动选源即可;
- 订舱号:`..._by_booking_redirect.xhtml?ref_no=…&ref_type=BKG` 通道已接(结果页若有 `Booking Data` 链接会兜底试),
  但**没有真实订舱号可验证**;
- 箱号:官网另有 Container Tare Weight 等页面,本轮**未接入**。

> 实测样例:`120GA00001` → **ZHONG GU DONG HAI / N640**,西哈努克 SIHANOUKVILLE (KH) 2026-10-06 开船,
> **上海 (CN) 预计 2026-10-22 到港**,箱 WHSU0000001(20' DRY 8'6",封号 WHLW000001,109 CTN / 486.08 KG),
> 当前状态「已装船」@ 2026-10-06 18:00。

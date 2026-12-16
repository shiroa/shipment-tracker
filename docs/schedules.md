# 船期查询(按船名 + 航次)

实现位置:`tracktool/vessels/`。

**这是与"按单号查货"并列的第二条查询链路**:输入**船名 + 航次**,得到**挂靠港序列 + 到港/离港/截关时间**。
入口:主界面右上角「🚢 船期查询」按钮 → 独立弹窗(数据源下拉 / 船名(自动补全)/ 航次 / 查询 / 导出 Excel·CSV /
复制表格 / 官网核查)。**航次可以留空**,含义各家不同(界面会按数据源提示):ZIM=当前航次、
长锦/兴亚=该船全部航次、赫伯罗特=船期表第一个航次 —— 所以**留空永远查得到东西**。
结果表支持全列多关键词搜索、点击表头按序号/日期/文本升降序排列,以及拖动表头调整列顺序;
这些操作只改变界面显示,导出与复制仍使用完整原始结果。

> ⚠️ **航次示例值故意留空**:官网航次会随时间前进(实测同一条船的航次从 `630E/2606N/11` 变成
> `637W/2607S/12`),写死的示例/测试断言会过期。各适配器的 `example_voyage` 只作文档,
> 真实航次请以查询结果里的"可查航次"为准(界面会把它们显示在状态栏)。

代码结构(刻意与 `adapters/` 分开,因为输入输出都不一样):

```
tracktool/models.py      VoyageRecord / PortCall / VesselRef / ScheduleStatus
tracktool/vessels/base.py        BaseScheduleAdapter(能力:search_vessels / query_voyage)+ ScheduleRunner(重试与兜底)
tracktool/vessels/kr_schedule.py 长锦 / 兴亚船期(同一套 e-Service 平台,一个基类 + 两个子类)
tracktool/vessels/zim_schedule.py 以星 ZIM 船期(纯 HTTP)
tracktool/vessels/hapag_schedule.py 赫伯罗特船期(浏览器桥 + JSF 回发重放)
tracktool/vessels/__init__.py    SCHEDULE_ADAPTERS 注册表(新增一家船期源在此加一行)
tracktool/ui/schedule_dialog.py  船期查询弹窗
tracktool/export.py              export_voyage_excel / export_voyage_csv(概要两行 + 挂靠港表)
```

**当前已接入的船期源(4 家)**:

| 数据源 | 方式 | 说明 |
|---|---|---|
| 长锦商船 Sinokor 船期 | 官网 e-Service(纯 HTTP) | 船名补全 + 按月船期;航次形如 `2606N` |
| 兴亚海运 Heung-A 船期 | 同上(同一套平台) | 与长锦同构,只是域名不同 |
| 以星航运 ZIM 船期 | 官网 API 网关(纯 HTTP) | 船名补全 + 航次;航次是**整数**(如 `12`) |
| 赫伯罗特 Hapag-Lloyd 船期 | 官网 Vessel Tracker(**浏览器桥**) | 全站 Cloudflare,必须走真实 Chrome;航次形如 `630E`;首查约 5~20 秒 |

#### 长锦 / 兴亚(同一套 e-Service 平台)

```
① 船名 → 船代码   POST /Schedule/GetVslList        data={"Prefix": "<≥3 字符>"}
                  → [{"Text":"[QDVY] QINGDAO VOYAGER","Value":"QDVY"}, …]
                  (页面 JS 的 select 回调就是从 Text 的 "[ ]" 里截代码赋给隐藏域 vsl)
② (船代码, 月份) → 船期   GET /Schedule/VesselSchedule?vsl=<船代码>&yyyymm=<YYYYMM>
                  → 服务端渲染 <table id="tblList"><tbody id="tblListBody"> 数据行
                  列:Vessel / Voyage | Port | Wharf | Arrival | Day | Berth | Day | Departure | Day | Remark
```
- 两家**完全同构**,故一个基类(`_KrEbizScheduleAdapter`)+ 两个子类,只差域名;
- 匿名可用(`AuthStr` 留空即可),无验证码、无 Akamai/Cloudflare;
- `yyyymm` **不是严格"只返回该月"**:实测 `202609` 会带出 7~8 月的航次(2605E/2606N…),
  所以响应里常含多个航次 → **用户给了航次就按行过滤,没给就整月列出**(并在备注里列出全部航次);
- 平台多给两列 ZIM 没有的信息:**靠泊(Berth)** 与 **Remark** —— 已加进 `PortCall` 模型与导出列(ZIM 也补上了靠泊时间)。

> **实测样例(交叉验证)**:提单 `SNKO000000000001` 的 tracking 给 `QINGDAO VOYAGER / 2606N`、ETA **2026-09-14 14:00**;
> 船期接口 `vsl=QDVY&yyyymm=202609` 里 SHANGHAI 那行是 **到 09-07 18:30 / 靠泊 09-14 14:00 / 离 09-15 13:00** —— ETA 与**靠泊时间完全一致**。
> 兴亚同理:`LCVY` 当月 18 个港次,含航次 2605E/2605W/2606N/2607W/2607E。

#### 赫伯罗特 Hapag-Lloyd(浏览器桥)

官网 `www.hapag-lloyd.cn`(同域 `.com` 会 302 过来)**全站** Cloudflare Managed Challenge:
实测纯 HTTP 连首页/公司页都 403+挑战,所以这一家必须走项目既有的**真实 Chrome 桥**。

```
入口(匿名可用):/en/online-business/track/vessel-tracker-solution.html   ← Vessel Tracker,就是船期页
  · 页面是 JSF 表单 + ExtJS 2.2.1 组合框:
      可见输入框 id=ext-gen118;真正提交的是隐藏域 schedules_vessel_tracing_f:hl16;
      船列表在 combo 的 store 里(实测 936 条,字段 value/text/col,value 即提交值);
  · 查询 = JSF 回发,结果 HTML 在 POST 响应体里(页面 DOM 不刷新):
      POST /en/online-business/track/vessel-tracker-solution.html?_a=schedules_vessel_tracing
      body: hl16=<船序号>&hl24=Find&schedules_vessel_tracing_f_SUBMIT=1
            &autoScroll=&javax.faces.ViewState=<页面里的>
  · 响应两张表:
      航次表:Voyage No. | Internal Voyage No. | Service | Departure | Arrival | Transit Time
      挂靠港表:(rowspan 空列) | Internal Voyage No. | Port | Arrival(星期/日期/时间/Status) |
                Departure(…) | Omit
```

三个踩坑点(都已在代码里处理):

| # | 坑 | 处理 |
|---|---|---|
| 1 | 结果只在**回发响应体**里,DOM 查不到(陷阱 #11) | 页内 `fetch` 重放回发,直接读响应 HTML |
| 2 | "加粗 = 最新靠泊港"**不是 `<b>` 标签**,而是 `class="strong"`(陷阱 #10,语义藏在样式里) | 逐行判定 `class="strong"` → `PortCall.remark="最新靠泊"` |
| 3 | 挂靠港表前导空列数量不定(`rowspan="8"` 造成),航次按 **Internal Voyage No.** 分组 | 先剥前导空单元格,再按 6 位内部航次号识别分组行;用户填的 `630E` 走航次表映射到内部号 |

> **实测样例(交叉验证)**:`ROTTERDAM EXPRESS`(官网 936 条船名里按名解析)→ 航次表
> `630E/682296/NE2`、`637W/689018`、`644E/689016`、`652W/212492`、`706E/212491`;
> 航次 `630E` 的 8 个港次末港 **SHANGHAI 到 2026-09-25 00:37(实际) / 离 09-28 03:30(预计)** ——
> 与提单 `HLCUTST260000003` 跟踪得到的 ETA **2026-09-25 00:37** 完全一致,且该行正是官网标"最新靠泊"的行。

> **该源的额外开销与取舍**:
> · 浏览器桥用**独立端口 9402 + 独立 profile**(`.browser_profile_hl_sched`),不与提单查询的 Chrome 抢端口;
> · 船名自动补全**只读本地缓存**(`output/hapag_schedule_vessels.json`,由在线查询写入)——
>   若缓存为空就直接输入完整船名,避免"敲一个字就拉起一个 Chrome";
> · 官网没有可深链的船期 URL(靠回发选船),所以"官网核查"按钮打开的是入口页;
> · 未接入按钮:`Show feeder only`(支线船过滤)、`Vessel Details`、`Terminal` 弹窗。

#### 以星 ZIM

```
① 船名 → 船代码
   GET https://apigw.zimchina.com/digitalMasterData/Vessels/v1
       ?searchTerm=ZIM OPAL&subscription-key=<TRACKTOOL_ZIM_SUBSCRIPTION_KEY>
   → {"count":1,"results":[{"vesselCode":"ZO4","vesselName":"Zim Opal"}]}
   (也支持精确代码 ?code=ZO4;值须匹配 ^[A-Z0-9]{2,10}$)

② (船代码, 航次) → 挂靠港表
   GET https://apigw.zimchina.com/digitalSchedules/Vessels/v2/{vesselCode}/result
       ?voyageNo=<整数>&subscription-key=<TRACKTOOL_ZIM_SUBSCRIPTION_KEY>
   → vesselName / vesselCode / lloyd(IMO) / callSign / flag / built /
     lineCode+lineName(航线) / currentVoyageNo / nextVoyage / availableVoyageNumbers /
     items[]:portName,portCode,depotName(码头),arrivalDate,berthArrivalDate(靠泊),departDate,
             docClosingDate(单证截止),containerClosingDate(截港),vgmClosingDate,firstGateInDate
```

实测要点(踩过/验证过,写进来免得重踩):

> ZIM 的 `subscription-key` 不随仓库分发，请从 ZIM 官网当前页面请求中自行取得并设置环境变量 `TRACKTOOL_ZIM_SUBSCRIPTION_KEY`（货物跟踪与船期共用）。未设置时程序会直接提示缺少订阅键。

| 项 | 实测结论 |
|---|---|
| 网站 vs 接口 | `zimchina.com` 页面在 Cloudflare 后、提交还弹 hCaptcha;**接口网关可纯 HTTP 直连**,需提供使用者自行取得的订阅键 |
| 航次格式 | **必须能解析成整数**:`11W` / `12E` → HTTP 400(`could not be parsed as type 'Integer'`) |
| 航次留空 | **合法** → 返回该船当前航次(响应里 `voyageNo=null`、`currentVoyageNo=11`),适配器回填为当前航次 |
| countryCode | 可省略(带 `CN` 与不带结果一致;填 `ZZ` 略有差异)→ 默认不传,需要时用 `TRACKTOOL_ZIM_COUNTRY` 覆盖 |
| 查无此航次/此船 | HTTP **200** 但响应极小、`vesselName=null`、`items=[]`,且 `isSuccess=false` + `message="common.Error"` ⇒ 适配器**先按"有无挂靠港"判「未查到该航次」**,再才轮到真错误 |
| 订阅键 | 不随仓库分发,不带 → 401;需从自己访问 ZIM 官网时的页面请求中取得,并设置环境变量 `TRACKTOOL_ZIM_SUBSCRIPTION_KEY` |

> **实测样例**:`ZIM OPAL / 航次 12` → IMO 9967988、航线 ZCP(Zim Container Service Pacific)、
> 12 个挂靠港:QINGDAO 09-10 到 / 09-12 离(单证截止 09-08 09:57)→ **SHANGHAI 09-13 21:30 到** →
> PUSAN → MANZANILLO → PANAMA CANAL → CHARLESTON → SAVANNAH → JACKSONVILLE → KINGSTON → 回 QINGDAO。
> **交叉验证**:SHANGHAI 到港 `2026-09-13 21:30` 与提单号 `ZIMUTST0000001` 查出的 Current ETA **完全一致**。

> **再加一家船期源**(如长锦/兴亚的 `Schedule` 菜单、赫伯罗特的 `vessel-tracker-solution.html`):
> 新建文件继承 `BaseScheduleAdapter` → 实现 `search_vessels` / `query_voyage` → 在 `SCHEDULE_ADAPTERS` 注册,
> 弹窗下拉与导出自动生效。各船司航次号形态不同(ZIM 是整数,别家常见 `2620S`/`11W`),归一化写在各自适配器里。

统一数据模型见 `tracktool/models.py`:`TrackRecord` 含状态 / 船名航次 / 装港开船 / 卸港到港 /
事件时间线(`TrackEvent`)/ 集装箱(`ContainerInfo`);船期另用 `VoyageRecord` / `PortCall`,UI 与导出均以此为准。

"""新海丰 SITC(海丰国际 / SITC Container Lines)适配器。

接入方式(2026-09 实测):**官网公开 JSON 接口,免登录、免 API Key、无需浏览器**。

现行入口是新版 e-Business(Vue SPA):https://ebusiness.sitcline.com/#/topMenu/cargoTrack
页面数据来自一个简单的 GET JSON 接口 —— 实测纯 HTTP 可直接调用:

    GET https://ebusiness.sitcline.com/api/equery/cargoTrack/searchTrack?blNo=<提单号>
    → {"data":{
         "list1":[{blNo, pol, del, polEn, delEn}],                     # 基本信息(中英港口名)
         "list2":[{vesselName, voyageNo, voyageLeg,                   # 航程/船期(逐航段)
                   portFrom, portFromName, portTo, portToName,
                   etd, eta, atd, ata, agtb, ctd, cctd, agta, cta, …}],
         "list3":[{containerNo, sealNo1, voyageNo, containerType,      # 箱信息 + 当前状态
                   weight, currentPort, movementName, movementNameEn}],
         "movementcode":[{"movementCode":"3"}],
         "blNo":…, "containerNo":…}}

字段语义(只映射**含义明确**的字段,不对未公开的缩写臆测):
  · etd / eta = 预计离港 / 预计到港;**atd / ata = 实际离港 / 实际到港**(到港时间优先取 ata)
  · list2 的 `agtb / ctd / cctd / agta / cta / cctb / ctb` 等缩写字段官方未公开含义,故不使用
  · list3 的 `movementName`(如"进口重箱入场")是当前箱状态,放进备注;`movementcode` 不臆测其枚举含义

旧版入口(已不采用):`http://www.sitcline.com/track/biz/trackCargoTrack.do?method=billNoIndex*New`
属于 jqGrid 体系(queryInfo 里带 `queryObjectName` 类名 + blNo 独立字段),
实测免登录可访问页面但接口返回 **HTTP 500**,已半废弃,故改用新版接口。

前缀归属(实测):`SITT…` 与 `SITY…` 均为 SITC 提单号 —— 两个前缀都能在 SITC 自家接口查到数据;
SITC 自身/历史前缀还包括 SITC、SITG(如 SITGSHTYK…),故识别规则统一为 `^SIT[A-Z]…`。
"""
from __future__ import annotations

import re

import requests

from ..models import ContainerInfo, TrackEvent, TrackRecord, TrackStatus
from .base import (
    AdapterError, AccessDeniedError, BaseAdapter, NotFoundError, ParseError,
    RateLimitError, retry_after_seconds,
)

_API = "https://ebusiness.sitcline.com/api/equery/cargoTrack/searchTrack"
_PAGE = "https://ebusiness.sitcline.com/#/topMenu/cargoTrack"
_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/152.0.0.0 Safari/537.36")

_SEP_RE = re.compile(r"[\s\-_.]")
_BL_RE = re.compile(r"^SIT[A-Z][A-Z0-9]{6,16}$")
_CNTR_RE = re.compile(r"^[A-Z]{4}\d{7}$")


def _s(v) -> str:
    return str(v).strip() if v is not None else ""


def _vv(leg: dict) -> str:
    """船名 / 航次:voyageNo 2620 + voyageLeg S → 2620S"""
    name = _s(leg.get("vesselName"))
    voy = f"{_s(leg.get('voyageNo'))}{_s(leg.get('voyageLeg'))}"
    return f"{name} / {voy}" if name and voy else (name or voy)


class SitcAdapter(BaseAdapter):
    key = "sitc"
    display_name = "新海丰 SITC(海丰国际)"
    id_label = "提单号 / 箱号"
    home_url = _PAGE
    help_text = (
        "支持新海丰 SITC 的**提单号**(如 SITTKSH0000000、SITYKSH0000000)与箱号。\n"
        "无需登录、无需 Key,查询通常 1~3 秒。"
    )
    example_id = "SITTKSH0000000"
    id_pattern_hint = r"^SIT[A-Z][A-Z0-9]{6,16}$"
    request_timeout = 45.0
    warmup_url = None                      # 实测无需预热

    # ---------------------------------------------------------------- 会话
    def create_session(self) -> requests.Session:
        s = requests.Session()
        s.headers.update({
            "User-Agent": _UA,
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Referer": _PAGE,
            "Origin": "https://ebusiness.sitcline.com",
        })
        return s

    def normalize_input(self, raw: str) -> str:
        return _SEP_RE.sub("", (raw or "").strip()).upper()

    # ---------------------------------------------------------------- 查询
    def query_one(self, sid: str, session: requests.Session) -> TrackRecord:
        sid = self.normalize_input(sid)
        if not sid:
            raise AdapterError("单号为空")
        try:
            r = session.get(_API, params={"blNo": sid}, timeout=self.request_timeout)
        except requests.RequestException as e:
            raise AdapterError(f"请求 SITC 接口失败: {e}") from e
        if r.status_code == 429:
            raise RateLimitError(
                "SITC 接口限流(HTTP 429),将按退避策略延迟重试",
                retry_after=retry_after_seconds(r),
            )
        if r.status_code == 403:
            raise AccessDeniedError("被 SITC 官网风控拦截(HTTP 403),本票停止自动重试")
        if r.status_code != 200:
            raise AdapterError(f"SITC 接口返回 HTTP {r.status_code}")
        try:
            j = r.json()
        except ValueError as e:
            raise ParseError("SITC 接口未返回 JSON(站点可能改版)") from e
        data = (j or {}).get("data") if isinstance(j, dict) else None
        if not isinstance(data, dict):
            raise ParseError("SITC 响应结构异常")
        return self._parse(sid, data)

    # ---------------------------------------------------------------- 解析
    def _parse(self, sid: str, data: dict) -> TrackRecord:
        basic = [x for x in (data.get("list1") or []) if isinstance(x, dict)]
        legs = [x for x in (data.get("list2") or []) if isinstance(x, dict)]
        boxes = [x for x in (data.get("list3") or []) if isinstance(x, dict)]
        if not (basic or legs or boxes):
            raise NotFoundError(f"官网无此单号记录: {sid}")

        bl = _s((basic[0].get("blNo") if basic else "")) or _s(data.get("blNo")) or sid
        containers: list[ContainerInfo] = []
        for b in boxes:
            num = _s(b.get("containerNo"))
            if not num:
                continue
            bits = [x for x in (f"封号 {_s(b.get('sealNo1'))}" if _s(b.get("sealNo1")) else "",
                                f"重量 {b.get('weight')}" if b.get("weight") not in (None, "") else "",
                                f"当前状态 {_s(b.get('movementName'))}"
                                f" @ {_s(b.get('currentPort'))}"
                                if _s(b.get("movementName")) else "") if x]
            containers.append(ContainerInfo(number=num, type_size=_s(b.get("containerType")),
                                            note=" · ".join(bits)))

        events: list[TrackEvent] = []
        vessels: list[str] = []
        for leg in legs:
            vv = _vv(leg)
            if vv and vv not in vessels:
                vessels.append(vv)
            frm, to = _s(leg.get("portFromName")), _s(leg.get("portToName"))
            atd, etd = _s(leg.get("atd")), _s(leg.get("etd"))
            ata, eta = _s(leg.get("ata")), _s(leg.get("eta"))
            if atd or etd:
                events.append(TrackEvent(label="开船" if atd else "预计开船",
                                         reference=vv, location=frm,
                                         datetime=atd or etd,
                                         raw_label="ATD" if atd else "ETD"))
            if ata or eta:
                events.append(TrackEvent(label="到港" if ata else "预计到港",
                                         reference=vv, location=to,
                                         datetime=ata or eta,
                                         raw_label="ATA" if ata else "ETA"))

        arrived = any(e.raw_label == "ATA" for e in events)
        eta = ""
        for e in reversed(events):                        # 取最后一段的实际/预计到港
            if "到港" in e.label:
                eta = e.datetime
                break
        etd = next((e.datetime for e in events if e.raw_label in ("ATD", "ETD")), "")
        pol = _s(legs[0].get("portFromName")) if legs else _s(basic[0].get("polEn") if basic else "")
        pod = _s(legs[-1].get("portToName")) if legs else _s(basic[0].get("delEn") if basic else "")

        status = (TrackStatus.OK_ARRIVED if arrived else
                  TrackStatus.OK_SCHEDULED if eta else TrackStatus.NO_ARRIVAL)

        notes = []
        if bl and bl != sid:
            notes.append(f"官网返回提单号 {bl}")
        if len(containers) > 1:
            notes.append(f"{len(containers)} 箱")
        if containers and containers[0].type_size:
            notes.append(f"箱型 {containers[0].type_size}")
        if containers and containers[0].note:
            notes.append(containers[0].note)
        if basic:
            zh = f"{_s(basic[0].get('pol'))} → {_s(basic[0].get('del'))}"
            if zh.strip(" →"):
                notes.append(f"航线 {zh}")
        notes.append("已到港" if arrived else "在途")

        return TrackRecord(
            query_id=sid,
            source_key=self.key,
            source_name=self.display_name,
            status=status,
            message=" · ".join(notes),
            vessel_voyage=" → ".join(vessels),
            service="",                    # 该接口未提供航线服务代码
            pol=pol,
            etd=etd,
            pod=pod,
            eta=eta,
            eta_scheduled=not arrived,
            containers=containers,
            events=sorted(events, key=lambda e: e.datetime or "9999"),
        )

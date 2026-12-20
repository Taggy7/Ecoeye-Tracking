#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
탄소배출권 가격 수집 v3 (2026-10-11)

v2 → v3 에서 바뀐 것
 1. 빠진 날 자동 보충 — 최근 15영업일 중 비어 있는 날을 모두 조회한다
    (v2는 실행 1회에 하루치만 받아 7~10월 평일 10일이 비어 있었다)
 2. 바뀐 값이 없으면 파일을 쓰지 않는다 — 주말·휴장일의 빈 커밋과 사이트 재배포를 없앤다
 3. 종목 이름을 규칙으로 구분한다 — KOC 와 i-KOC 를 섞지 않고, KAU27 같은 새 연물은 자동 추가한다
 4. 거래량을 함께 저장한다 — 거래 없이 기준가만 이어진 날을 화면에서 구분한다
 5. 환율을 자동 갱신한다 — ECB 기준환율(Frankfurter, 키 불필요)
 6. 수동 지표 입력 — GitHub Actions 「Run workflow」 입력칸으로 CORSIA·VCM 등을 휴대폰에서도 갱신한다
 7. 시각을 한국시간으로 기록한다 (v2는 UTC 시각에 KST 를 붙였다)

실행
  자동 수집 : SERVICE_KEY=발급키 python3 fetch_prices.py
  수동 지표 : MANUAL_SERIES=CORSIA MANUAL_VALUE=12.4 MANUAL_DATE=2026-10-10 \
              MANUAL_SOURCE="출처" python3 fetch_prices.py --manual
"""

import os
import re
import sys
import json
import ssl
import datetime
import time
import html
import urllib.request
import xml.etree.ElementTree as ET
import urllib.parse
import urllib.error
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")
HERE = os.path.dirname(os.path.abspath(__file__))
DATA_FILE = os.path.join(HERE, "data", "prices.json")

SERVICE_KEY = os.environ.get("SERVICE_KEY", "").strip()
# 2026-12 금융위원회가 V3 로 개편(구 주소 …/service/GetGeneralProductInfoService 는 「서비스 없음·폐기」 응답). 활용자가이드 V3 기준
SERVICE_URL = "https://apis.data.go.kr/1160100/GetGeneralProductInfoService_V3"
OP_NAME = "getCertifiedEmissionReductionPriceInfo_V3"
BACKFILL_WEEKDAYS = 25                               # 최근 25영업일(약 5주)을 매번 점검 — 포털이 며칠 막혀도 나중에 채운다
KRX_GIVE_UP_AFTER = 3                                # 재시도 후에도 연속 3일 무응답이면 이번 실행은 접고 다음 실행에 맡긴다
HEALTH_MAX_WEEKDAYS = 5                              # 국내 시세가 이보다 오래 안 들어오면 실행을 실패로 표시(메일 알림)
STOP_AFTER_WEEKDAYS = 10                             # 이만큼 안 들어오면 「수집 중단」으로 표시
UA = {"User-Agent": "carbon-tracker/3.0"}

# 수동 입력을 받는 지표 (자동 수집 원천이 없는 것)
MANUAL_KEYS = ["CORSIA", "EU_ETS", "UK_ETS", "CN_CEA", "CA_ETS", "RGGI", "VCM"]

# v2는 종목명 부분일치로 'KOC21-26'을 'KOC' 로 받아 왔다 → 같은 종목이므로 기존 키를 이어 쓴다
# (에코아이 지속점검이 /series/KOC 를 읽고 있어 키 이름을 바꾸지 않는다)
LEGACY_KEY = {"KOC21": "KOC"}
DERIVED = {"KOC_TRD": ("KOC", "KOC 실거래 가중평균 (전 연물)"), "IKOC_TRD": ("IKOC", "i-KOC 실거래 가중평균 (전 연물)")}

# 새로 생기는 국내 종목의 기본 색
NEW_COLORS = ["#3b82f6", "#22d3ee", "#a5b4fc", "#38bdf8", "#818cf8", "#06b6d4"]

_UNVERIFIED = ssl.create_default_context()
_UNVERIFIED.check_hostname = False
_UNVERIFIED.verify_mode = ssl.CERT_NONE
_ssl_warned = False


# ───────────────────────── 공통 ─────────────────────────
def now_kst():
    return datetime.datetime.now(KST)


def log(msg):
    print(f"[{now_kst().strftime('%H:%M:%S')}] {msg}", flush=True)


def http_get(url, headers=None, timeout=30):
    """인증서 검증을 먼저 시도하고, data.go.kr 처럼 인증서 체인이 불완전한 곳만 검증 없이 재시도"""
    global _ssl_warned
    req = urllib.request.Request(url, headers=headers or UA)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read().decode("utf-8", "replace")
    except urllib.error.URLError as e:
        if isinstance(getattr(e, "reason", None), ssl.SSLError):
            if not _ssl_warned:
                log("  ℹ️ 인증서 검증 실패 → 검증 없이 재시도 (data.go.kr 인증서 체인 문제)")
                _ssl_warned = True
            with urllib.request.urlopen(req, timeout=timeout, context=_UNVERIFIED) as r:
                return r.read().decode("utf-8", "replace")
        raise


def label_of(d):
    """date → 'yy.mm.dd'"""
    return d.strftime("%y.%m.%d")


def parse_label(s):
    p = [int(x) for x in s.split(".")]
    y = p[0] + 2000 if p[0] < 100 else p[0]
    return datetime.date(y, p[1] if len(p) > 1 else 1, p[2] if len(p) > 2 else 1)


def recent_weekdays(n, today):
    out, d = [], today
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= datetime.timedelta(days=1)
    return sorted(out)


def weekdays_between(a, b):
    """a < b 일 때 (a, b] 사이 평일 수"""
    n, d = 0, a
    while d < b:
        d += datetime.timedelta(days=1)
        if d.weekday() < 5:
            n += 1
    return n


# ───────────────────────── 파일 ─────────────────────────
def load_data():
    if not os.path.exists(DATA_FILE):
        log("⛔ data/prices.json 이 없습니다. 기존 완전판을 먼저 올려 주세요.")
        return None
    try:
        with open(DATA_FILE, encoding="utf-8") as f:
            d = json.load(f)
    except Exception as e:
        log(f"⛔ data/prices.json 을 읽지 못했습니다({e}). 덮어쓰기를 막기 위해 중단합니다.")
        return None
    d.setdefault("series", {})
    d.setdefault("meta", {})
    return d


def snapshot(d):
    return json.dumps({k: v for k, v in d.items() if k != "updated"}, ensure_ascii=False, sort_keys=True)


def save_if_changed(data, before):
    if snapshot(data) == before:
        log("변경 없음 — 파일을 쓰지 않습니다 (빈 커밋 없음)")
        return False
    data["updated"] = now_kst().strftime("%Y-%m-%d %H:%M KST")
    os.makedirs(os.path.dirname(DATA_FILE), exist_ok=True)
    tmp = DATA_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, DATA_FILE)
    log(f"저장: series {len(data['series'])}종 · {data['updated']}")
    return True


# ───────────────────────── 구조 정리 (매 실행, 여러 번 돌려도 결과 동일) ─────────────────────────
def migrate(data):
    meta, series = data["meta"], data["series"]
    status = data.setdefault("status", {})
    data.setdefault("volume", {})

    # v2에서 수집은 되는데 화면에 안 보이던 KCU26
    if "KCU26" in series and "KCU26" not in meta:
        meta["KCU26"] = {"label": "KCU26 (26년물 상쇄)", "cat": "kr", "cur": "KRW",
                         "color": "#3b5bab", "eco": True, "auto": True}

    # 로컬 사본에만 있고 사이트에 올라가지 않았던 수동 입력 2건 (한 번만 반영)
    seeds = data.setdefault("_seeded", [])
    one_off = [
        ("EU_ETS", "26.08", 83.83, "2026-08-24 수동 입력(로컬 사본) — 출처 기록 없음"),
        ("CORSIA", "26.08", 12.4, "ICE Futures Europe CORSIA EEU(2024-2026) 선물 — 블로그(빤딱이 26.8.12) 인용, 원문 미확인"),
    ]
    for key, lab, val, src in one_off:
        tag = f"{key}@{lab}"
        if tag in seeds:
            continue
        series.setdefault(key, {})
        if lab not in series[key]:
            series[key][lab] = val
            status[key] = {"mode": "manual", "last": lab, "source": src}
        seeds.append(tag)

    # v3b: 'KOC' 의 정체(KOC21-26) 정리 — 첫 v3 실행이 따로 만든 KOC21 을 KOC 로 합친다
    if "koc_split_v3b" not in seeds:
        for part in ("series", "volume"):
            src = data.get(part, {}).pop("KOC21", None)
            if src:
                data[part].setdefault("KOC", {}).update(src)
        meta.pop("KOC21", None)
        status.pop("KOC21", None)
        if "KOC" in meta:
            meta["KOC"].update({"label": "KOC21-26 (구 'KOC' 시리즈)", "eco": False, "emph": False, "vintage": True})
            status.setdefault("KOC", {})["note"] = ("v2는 종목명 부분일치로 KOC21-26 을 'KOC'로 받아 왔음 — 거래가 거의 없어 기준가가 이어진 값이 대부분. "
                                                    "26.03·26.06 월값은 v2 이전 수동 입력(연물 불명)")
        seeds.append("koc_split_v3b")
    for key, m in meta.items():
        if m.get("cat") == "kr" and key not in DERIVED and "vintage" not in m:
            m["vintage"] = is_vintage(key)
        if m.get("vintage"):
            m["eco"] = False

    # 상태표 초기화 — 수동 지표는 기존 meta.asof·note 를 출처로 옮긴다
    for key, m in meta.items():
        s = series.get(key) or {}
        last = max(s, key=parse_label) if s else None
        st = status.setdefault(key, {})
        if m.get("auto"):
            st.setdefault("mode", "auto")
        else:
            st["mode"] = "manual"
            st.setdefault("source", m.get("asof") or "기존 대표값(출처는 note 참조)")
        if last:
            st["last"] = max(last, st.get("last") or last, key=parse_label)

    data["note"] = ("KAU·KCU·KOC 는 공공데이터포털 일반상품시세(KRX 배출권시장)에서 평일 하루 두 번 자동 수집하고 빠진 날을 보충한다. "
                    "환율은 ECB 기준환율(Frankfurter) 자동. CORSIA 는 ICE 선물 12월물 정산가(eSignal 지연시세)를, CORSIA_ABX 는 Abaxx CP1 12월물 정산가(거래소 SPAN 파일)를 자동 수집(실패 시 기존 값 유지)하고, "
                    "VCM·EU·영국·중국·캘리포니아·RGGI 는 무료 공개 원천이 없어 GitHub Actions 「Run workflow」로 값·날짜·출처를 입력한다(status.<지표>.source 에 출처 보관). "
                    "거래량 0 인 날은 거래 없이 기준가가 이어진 값이다.")
    return data


# ───────────────────────── KRX 배출권 (공공데이터포털) ─────────────────────────
def krx_call(day):
    """그 날짜의 종목 목록. 데이터 없음 → [], 호출 실패 → None"""
    params = {"serviceKey": SERVICE_KEY, "resultType": "json", "basDt": day.strftime("%Y%m%d"),
              "numOfRows": "100", "pageNo": "1"}
    url = f"{SERVICE_URL}/{OP_NAME}?" + urllib.parse.urlencode(params, safe="")
    try:
        raw = http_get(url, timeout=20)
    except Exception as e:
        log(f"  {day} 호출 실패: {str(e)[:80]}")
        return None
    try:
        j = json.loads(raw)
    except json.JSONDecodeError:
        if "SERVICE_KEY" in raw or "SERVICE ERROR" in raw or "인증" in raw:
            log("  ⚠️ 인증 오류 — GitHub Secrets 의 SERVICE_KEY 확인 필요")
        else:
            log(f"  {day} 응답 형식 오류: {raw[:80]}")
        return None
    body = (j.get("response") or {}).get("body") or {}
    items = (body.get("items") or {}).get("item") if isinstance(body.get("items"), dict) else None
    if not items:
        code = ((j.get("response") or {}).get("header") or {}).get("resultCode", "")
        if code and code != "00":
            log(f"  {day} 응답코드 {code}")
        return []
    return [items] if isinstance(items, dict) else items


def classify(name):
    """KRX 종목명 → 시리즈 키. 국제(i-) 종목과 국내 종목을 섞지 않는다."""
    n = re.sub(r"\s+", "", str(name)).upper()
    intl = re.search(r"(^|[^A-Z])I-?(KCU|KOC)", n) is not None
    m = re.search(r"(KAU|KCU|KOC)[-_]?(\d{2})(?!\d)", n)
    if intl:
        kind = "IKCU" if "KCU" in n else "IKOC"
        return kind + (m.group(2) if m else "")
    if m:
        key = m.group(1) + m.group(2)
        return LEGACY_KEY.get(key, key)
    if "KOC" in n:
        return "KOC"
    if "KAU" in n or "KCU" in n:
        return None   # 연물 표시 없는 KAU/KCU 는 어느 해인지 몰라 받지 않는다
    return None


def to_num(x):
    try:
        return float(str(x).replace(",", ""))
    except (TypeError, ValueError):
        return None


def is_vintage(key):
    """화면 기본에서 접어 둘 세부 연물: KOC·i-KOC·i-KCU 연물 전부, 올해보다 뒤 연물의 KAU·KCU"""
    m = re.fullmatch(r"(KAU|KCU|KOC|IKOC|IKCU)(\d{2})", key)
    if not m:
        return key == "KOC"
    if m.group(1) in ("KOC", "IKOC", "IKCU"):
        return True
    return int(m.group(2)) > now_kst().year % 100


def ensure_meta(data, key):
    meta = data["meta"]
    if key in meta:
        return
    m = re.fullmatch(r"(KAU|KCU|KOC|IKOC|IKCU)(\d{2})?", key)
    kind, yy = (m.group(1), m.group(2)) if m else (key, None)
    names = {"KAU": "할당", "KCU": "상쇄", "KOC": "외부사업", "IKOC": "국제 외부사업", "IKCU": "국제 상쇄"}
    shown = {"IKOC": "i-KOC", "IKCU": "i-KCU"}.get(kind, kind)
    label = f"{shown}{yy or ''} ({'20' + yy + '년물 ' if yy else ''}{names.get(kind, '')})"
    color = NEW_COLORS[len([k for k in meta if meta[k].get('cat') == 'kr']) % len(NEW_COLORS)]
    meta[key] = {"label": label, "cat": "kr", "cur": "KRW", "color": color,
                 "eco": False, "auto": True, "vintage": is_vintage(key)}
    log(f"  ➕ 새 종목 추가: {key} ({label})")


def apply_krx_day(data, day, items):
    """하루치 응답을 시리즈에 반영. 반영한 키 목록을 돌려준다."""
    lab = label_of(day)
    groups = {}
    for it in items:
        name = str(it.get("itmsNm", "")).strip()
        key = classify(name)
        close = to_num(it.get("clpr") or it.get("basPrc") or it.get("trdPrc"))
        if not key or close is None or close <= 0:
            continue
        groups.setdefault(key, []).append((name, close, to_num(it.get("trqu"))))
    done = []
    for key, rows in groups.items():
        note = ""
        if len({r[0] for r in rows}) > 1:
            exact = [r for r in rows if re.sub(r"\s+", "", r[0]).upper() == key]
            rows = exact or rows
            note = "같은 분류에 종목명이 여럿: " + ", ".join(sorted({r[0] for r in groups[key]})) + f" → '{rows[0][0]}' 사용"
            log(f"  ⚠️ {key}: {note}")
        name, close, vol = rows[0]
        ensure_meta(data, key)
        data["series"].setdefault(key, {})[lab] = close
        if vol is not None:
            data["volume"].setdefault(key, {})[lab] = int(vol)
        st = data["status"].setdefault(key, {})
        st.update({"mode": "auto", "name": name, "source": "공공데이터포털 일반상품시세정보(KRX 배출권시장)"})
        st["last"] = max(lab, st.get("last") or lab, key=parse_label)
        if note:
            st["note"] = note
        else:
            st.pop("note", None)
        done.append(key)
    if groups:
        data["krx_names"] = {"date": lab, "names": sorted({str(it.get('itmsNm', '')).strip() for it in items})}
    return done


def fetch_krx(data, today=None, caller=krx_call, pause=time.sleep):
    if not SERVICE_KEY and caller is krx_call:
        log("⚠️ SERVICE_KEY 미설정 — GitHub Secrets 에 SERVICE_KEY 를 등록하세요. KRX 수집을 건너뜁니다.")
        return 0
    today = today or now_kst().date()
    done_set = set(data.get("krx_done") or [])
    window = recent_weekdays(BACKFILL_WEEKDAYS, today)
    deep = not done_set
    if deep:   # 처음 1회: 일별 기록이 시작된 날부터 모든 평일을 전 종목으로 다시 받는다
        start = datetime.date(2026, 6, 30)
        window = [start + datetime.timedelta(days=i) for i in range((today - start).days + 1)]
        window = [d for d in window if d.weekday() < 5]
    todo = [d for d in window if label_of(d) not in done_set]
    log(f"KRX: {'전 종목 전체 재수집 — ' if deep else ''}최근 {len(window)}영업일 중 안 받은 날 {len(todo)}일 조회")
    filled, answered, misses = 0, 0, 0
    for i, d in enumerate(todo):
        items = caller(d)
        if items is None:                 # 시간 초과·연결 끊김 — 잠시 뒤 한 번 더
            pause(5)
            items = caller(d)
        if items is None:
            misses += 1
            if misses >= KRX_GIVE_UP_AFTER:
                log(f"  ⚠️ 연속 {misses}일 무응답 — 포털 접속 불안정. 남은 {len(todo) - i - 1}일은 다음 실행에서 다시 시도")
                break
            continue
        misses = 0
        answered += 1
        if not items:
            continue
        keys = apply_krx_day(data, d, items)
        if keys:
            done_set.add(label_of(d))
            filled += 1
            main = [k for k in sorted(keys) if not data["meta"].get(k, {}).get("vintage")]
            log(f"  ✅ {label_of(d)}: {len(keys)}종목 · " + ", ".join(f"{k} {data['series'][k][label_of(d)]:,.0f}" for k in main))
    data["krx_done"] = sorted(done_set, key=parse_label)
    mark_stopped(data)
    compute_traded(data)
    log(f"KRX: {filled}일 새로 채움")
    return filled


def mark_stopped(data):
    """다른 종목은 들어오는데 이 종목만 오래 안 들어오면 「수집 중단」으로 표시"""
    kr = [k for k, m in data["meta"].items() if m.get("auto") and m.get("cat") == "kr" and k not in DERIVED]
    lasts = {}
    for k in kr:
        daily = [l for l in (data["series"].get(k) or {}) if l.count(".") == 2]
        if daily:
            lasts[k] = max(daily, key=parse_label)
    if not lasts:
        return
    newest = max(lasts.values(), key=parse_label)
    for k, l in lasts.items():
        st = data["status"].setdefault(k, {})
        gap = weekdays_between(parse_label(l), parse_label(newest))
        if gap > STOP_AFTER_WEEKDAYS:
            st["mode"] = "stopped"
            st["note"] = f"{l} 이후 API 응답에 이 종목이 없음"
        elif st.get("mode") == "stopped":
            st["mode"] = "auto"
            st.pop("note", None)


def compute_traded(data):
    """연물별 종가 × 거래량으로 실거래 가중평균을 만든다 (거래가 있었던 날만). 매번 처음부터 다시 계산."""
    for dkey, (kind, label) in DERIVED.items():
        members = [k for k in data["series"]
                   if (k == "KOC" and kind == "KOC") or re.fullmatch(kind + r"\d{2}", k)]
        acc = {}
        for k in members:
            vols = data["volume"].get(k) or {}
            for lab, v in vols.items():
                p = (data["series"].get(k) or {}).get(lab)
                if v and p:
                    a = acc.setdefault(lab, [0.0, 0])
                    a[0] += p * v
                    a[1] += v
        if not acc:
            continue
        data["series"][dkey] = {lab: round(a[0] / a[1]) for lab, a in sorted(acc.items(), key=lambda x: parse_label(x[0]))}
        data["volume"][dkey] = {lab: a[1] for lab, a in sorted(acc.items(), key=lambda x: parse_label(x[0]))}
        data["meta"].setdefault(dkey, {"label": label, "cat": "kr", "cur": "KRW", "color": "#d95926",
                                       "eco": True, "emph": True, "auto": True, "derived": True})
        last = max(acc, key=parse_label)
        data["status"][dkey] = {"mode": "auto", "last": last,
                                "source": f"{kind} 연물별 종가×거래량 가중평균 — 거래가 있었던 날만 점이 찍힘"}


# ───────────────────────── 환율 (ECB 기준, 키 불필요) ─────────────────────────
FX_URLS = [
    "https://api.frankfurter.dev/v1/latest?base=KRW&symbols=USD,EUR,GBP,CNY",
    "https://api.frankfurter.app/latest?from=KRW&to=USD,EUR,GBP,CNY",
]


def fetch_fx(data, getter=http_get):
    for url in FX_URLS:
        try:
            j = json.loads(getter(url, UA, 20))
            rates = j.get("rates") or {}
            fx = {c: round(1 / rates[c]) for c in ("USD", "EUR", "GBP", "CNY") if rates.get(c)}
            if not (900 <= fx.get("USD", 0) <= 2500):
                raise ValueError(f"USD/KRW 범위 이상: {fx.get('USD')}")
            data["fx"] = fx
            data["fx_asof"] = f"{j.get('date')} ECB 기준환율(Frankfurter)"
            log(f"✅ 환율 {j.get('date')}: " + ", ".join(f"{c} {v:,}" for c, v in fx.items()))
            return True
        except Exception as e:
            log(f"  환율 실패({url.split('/')[2]}): {str(e)[:60]}")
    log("  환율: 기존 값 유지")
    return False


# ───────────────────────── EU ETS (선택: 무료 키가 있으면 자동) ─────────────────────────
def fetch_eu(data, getter=http_get):
    key = os.environ.get("OILPRICE_KEY", "").strip()
    if not key:
        log("  ℹ️ OILPRICE_KEY 없음 — EU ETS 는 수동 입력")
        return False
    try:
        j = json.loads(getter("https://api.oilpriceapi.com/v1/prices/latest?by_code=EU_CARBON",
                              {"Authorization": f"Token {key}", "Content-Type": "application/json"}, 20))
        price = (j.get("data") or {}).get("price")
        created = (j.get("data") or {}).get("created_at", "")[:10]
        if not price:
            raise ValueError("가격 없음")
        d = datetime.date.fromisoformat(created) if created else now_kst().date()
        lab = label_of(d)
        data["series"].setdefault("EU_ETS", {})[lab] = round(float(price), 2)
        data["meta"]["EU_ETS"]["auto"] = True
        data["status"]["EU_ETS"] = {"mode": "auto", "last": lab, "source": "OilPriceAPI EU_CARBON (ICE EUA 선물)"}
        log(f"✅ EU ETS {lab}: €{price}")
        return True
    except Exception as e:
        log(f"  EU ETS 자동 실패(기존 값 유지): {str(e)[:60]}")
        return False


# ───────────────────────── CORSIA (ICE 선물 정산가, eSignal 지연시세 페이지) ─────────────────────────
# ICE 'CORSIA Eligible Emissions Units (2024-2026) Futures'(CP1). ICE 자체 공개 시세는 비어 있어(구독 필요)
# 같은 상품의 정산가를 보여 주는 eSignal 지연시세 페이지에서 읽는다. 화면용 페이지라 약관상 자동 수집이
# 허용되는지는 확인하지 못했다(개인 분석용 전제). 실패하면 기존 값을 유지하고, 수동 입력(--manual)도 그대로 쓴다.
ESIGNAL_CORSIA = "https://quotes.esignal.com/esignalprod/quote.action?symbol=CP1-ICE"
CORSIA_SRC = "ICE CORSIA EEU(2024-26) 선물 12월물 정산가 — eSignal 지연시세"
CORSIA_RANGE = (1.0, 200.0)   # USD/t 밖이면 오수집으로 보고 버린다
BROWSER_UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"}
MONTHS = {m: i for i, m in enumerate(("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"), 1)}


def _cells(page):
    """표의 각 행 → 빈칸을 뺀 셀 글자 목록"""
    for tr in re.findall(r"<tr.*?</tr>", page, flags=re.S | re.I):
        cells = [html.unescape(re.sub(r"<[^>]+>", " ", td)).replace("\xa0", " ").strip()
                 for td in re.findall(r"<t[dh].*?</t[dh]>", tr, flags=re.S | re.I)]
        yield [re.sub(r"\s+", " ", c) for c in cells if c.strip()]


def parse_esignal(page):
    """→ (조회일, [(만기 date, 가격, 표시)]). 표시 s=당일 정산가, y=전일 정산가, 없음=장중 체결가"""
    text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", page)))
    m = re.search(r"retrieved on ([A-Z][a-z]{2}) ?(\d{1,2}),? (\d{4})", text)
    asof = datetime.datetime.strptime(" ".join(m.groups()), "%b %d %Y").date() if m else None
    quotes = []
    for cells in _cells(page):
        for i, c in enumerate(cells[:-1]):
            mm = re.fullmatch(r"([A-Z][a-z]{2})'(\d{2})", c)
            if not mm or mm.group(1) not in MONTHS:
                continue
            price = to_num(cells[i + 1])
            if price is None:
                break
            flag = cells[i + 2] if i + 2 < len(cells) and cells[i + 2] in ("s", "y", "e") else ""
            quotes.append((datetime.date(2000 + int(mm.group(2)), MONTHS[mm.group(1)], 1), price, flag))
            break
    return asof, quotes


def fetch_corsia(data, getter=http_get):
    try:
        asof, quotes = parse_esignal(getter(ESIGNAL_CORSIA, BROWSER_UA, 30))
        if not asof:
            raise ValueError("조회 시각 문구를 찾지 못함 (페이지 구조 변경?)")
        # 기준물: 아직 만기 전인 가장 가까운 12월물 (시장 관행 벤치마크)
        decs = sorted(q for q in quotes if q[0].month == 12 and q[0] >= asof.replace(day=1))
        if not decs:
            raise ValueError(f"12월물 시세 없음 (읽은 계약 {len(quotes)}개)")
        month, price, flag = decs[0]
        if flag not in ("s", "y"):
            raise ValueError(f"정산가가 아닌 값({flag or '장중'}) — 기존 값 유지")
        if not CORSIA_RANGE[0] <= price <= CORSIA_RANGE[1]:
            raise ValueError(f"비정상 가격 {price}")
        d = asof
        if flag == "y":                       # 전일 정산가 → 직전 평일 (거래소 휴일은 반영하지 않음)
            d -= datetime.timedelta(days=1)
            while d.weekday() >= 5:
                d -= datetime.timedelta(days=1)
        lab = label_of(d)
        contract = month.strftime("%b%y")
        data["series"].setdefault("CORSIA", {})[lab] = round(price, 2)
        data["meta"].setdefault("CORSIA", {})["auto"] = True
        data["status"]["CORSIA"] = {"mode": "auto", "last": lab, "source": CORSIA_SRC, "contract": contract}
        # 원천이 기존 수동 대표값과 다르므로 보고서는 첫 자동 수집일 이후만 비교한다 (build_report 의 sources.since)
        src = data.setdefault("sources", {}).setdefault("CORSIA", {"src": CORSIA_SRC, "since": lab})
        src.setdefault("since", lab)
        log(f"✅ CORSIA {lab}: ${price} (ICE {contract} 정산가)")
        return True
    except Exception as e:
        log(f"  CORSIA 자동 실패(기존 값 유지): {str(e)[:80]}")
        return False


# Abaxx(싱가포르) CORSIA Phase One 선물(CP1) 12월물 정산가 — 거래소가 공개하는 일일 SPAN 파일.
# ICE 와 다른 시장이라 CORSIA 줄을 대신하지 않고 CORSIA_ABX 로 따로 기록한다 (교차 확인·ICE 끊김 대비).
ABAXX_SPAN_LIST = "https://abaxx.exchange/api/eod-span"
ABAXX_SPAN_FILE = "https://abaxx.exchange/api/eod-span/download?asof={}"
ABAXX_SRC = "Abaxx CP1(CORSIA Phase One) 선물 12월물 정산가 — 거래소 일일 SPAN 파일"
ABAXX_META = {"label": "CORSIA 참고 (Abaxx CP1)", "cat": "vcm", "cur": "USD", "color": "#e0a84a", "eco": True, "auto": True}


def parse_abaxx_span(xml_text):
    """SPAN XML → [(만기 date, 정산가, 최종거래일 date|None)] (CP1 선물만)"""
    out = []
    for pf in ET.fromstring(xml_text).iter("futPf"):
        if (pf.findtext("pfCode") or "").strip() != "CP1":
            continue
        for f in pf.iter("fut"):
            pe, price, ld = (f.findtext("pe") or "").strip(), to_num(f.findtext("p")), (f.findtext("ldot") or "").strip()
            if re.fullmatch(r"\d{6}", pe) and price is not None:
                out.append((datetime.date(int(pe[:4]), int(pe[4:]), 1), price,
                            datetime.datetime.strptime(ld, "%Y%m%d").date() if re.fullmatch(r"\d{8}", ld) else None))
    return out


def fetch_corsia_abaxx(data, getter=http_get):
    key = "CORSIA_ABX"
    try:
        days = sorted(r.get("clear_date") for r in json.loads(getter(ABAXX_SPAN_LIST, BROWSER_UA, 30)).get("data", [])
                      if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(r.get("clear_date"))))
        if not days:
            raise ValueError("정산일 목록 없음")
        clear = datetime.date.fromisoformat(days[-1])
        futs = parse_abaxx_span(getter(ABAXX_SPAN_FILE.format(days[-1]), BROWSER_UA, 60))
        live = sorted(f for f in futs if f[0].month == 12 and (f[2] is None or f[2] >= clear))
        if not live:
            raise ValueError(f"CP1 12월물 없음 (CP1 계약 {len(futs)}개)")
        month, price, _ = live[0]
        if not CORSIA_RANGE[0] <= price <= CORSIA_RANGE[1]:
            raise ValueError(f"비정상 가격 {price}")
        lab = label_of(clear)
        contract = month.strftime("%b%y")
        data["series"].setdefault(key, {})[lab] = round(price, 2)
        data["meta"].setdefault(key, dict(ABAXX_META))
        data["status"][key] = {"mode": "auto", "last": lab, "source": ABAXX_SRC, "contract": contract}
        log(f"✅ {key} {lab}: ${price} (Abaxx CP1 {contract} 정산가)")
        return True
    except Exception as e:
        log(f"  {key} 자동 실패(기존 값 유지): {str(e)[:80]}")
        return False


# ───────────────────────── 수동 입력 ─────────────────────────
def manual_update(data):
    key = os.environ.get("MANUAL_SERIES", "").strip()
    val = to_num(os.environ.get("MANUAL_VALUE", ""))
    date = os.environ.get("MANUAL_DATE", "").strip()
    src = os.environ.get("MANUAL_SOURCE", "").strip()
    if key not in MANUAL_KEYS:
        raise SystemExit(f"⛔ 지표 이름 오류: '{key}' (가능: {', '.join(MANUAL_KEYS)})")
    if val is None or val <= 0:
        raise SystemExit(f"⛔ 값 오류: '{os.environ.get('MANUAL_VALUE')}' — 숫자만 입력 (원통화 기준, 예: 12.4)")
    if not src:
        raise SystemExit("⛔ 출처를 비워 둘 수 없습니다")
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        d = datetime.date.fromisoformat(date)
        lab = label_of(d)
    elif re.fullmatch(r"\d{4}-\d{2}", date):
        d = datetime.date.fromisoformat(date + "-01")
        lab = d.strftime("%y.%m")
    else:
        raise SystemExit(f"⛔ 날짜 오류: '{date}' — 2026-10-10 또는 2026-10 형식")
    if d > now_kst().date():
        raise SystemExit("⛔ 미래 날짜는 입력할 수 없습니다")
    old = (data["series"].get(key) or {}).get(lab)
    data["series"].setdefault(key, {})[lab] = val
    data["meta"].setdefault(key, {})["asof"] = date
    st = data["status"].setdefault(key, {})
    st.update({"mode": "manual", "source": src})
    st["last"] = max(lab, st.get("last") or lab, key=parse_label)
    cur = data["meta"][key].get("cur", "")
    log(f"✅ 수동 입력 {key} {lab} = {val} {cur}" + (f" (기존 {old} → 교체)" if old is not None else "") + f" · 출처: {src}")


# ───────────────────────── 실행 ─────────────────────────
def health(data, today=None):
    """국내 시세 마지막 수집일이 HEALTH_MAX_WEEKDAYS 영업일보다 오래됐으면 1 (실행 실패로 표시해 메일 알림)"""
    today = today or now_kst().date()
    done = data.get("krx_done") or []
    if not done:
        log("⛔ 국내 시세 수집 기록 없음")
        return 1
    last = max(done, key=parse_label)
    gap = weekdays_between(parse_label(last), today)
    if gap > HEALTH_MAX_WEEKDAYS:
        log(f"⛔ 국내 시세가 {last} 이후 {gap}영업일째 안 들어옴 — 공공데이터포털 API 주소·키·접속을 확인하세요")
        return 1
    log(f"✅ 국내 시세 정상 (마지막 {last}, {gap}영업일 전)")
    return 0


def main(argv):
    log("=== 탄소배출권 가격 수집 v3 ===")
    data = load_data()
    if data is None:
        sys.exit(1)
    if "--health" in argv:
        sys.exit(health(data))
    before = snapshot(data)
    migrate(data)
    if "--manual" in argv:
        manual_update(data)
    else:
        fetch_krx(data)
        fetch_fx(data)
        fetch_eu(data)
        fetch_corsia(data)
        fetch_corsia_abaxx(data)
    changed = save_if_changed(data, before)
    for k in data["meta"]:
        s = data["series"].get(k) or {}
        if s:
            last = max(s, key=parse_label)
            mode = (data.get("status", {}).get(k) or {}).get("mode", "?")
            log(f"  {k:7s} {s[last]:>10,.2f}  ({last}, {mode})")
    log("=== 끝 ===" + (" (저장함)" if changed else " (변경 없음)"))


if __name__ == "__main__":
    main(sys.argv[1:])

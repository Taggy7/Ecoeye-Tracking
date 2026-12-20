#!/usr/bin/env python3
"""V3 배출권 API 확인 (작업 브랜치 전용 · 머지하지 않음). 키 값은 출력하지 않는다."""
import json, os, time, urllib.parse, urllib.request, urllib.error

KEY = os.environ.get("SERVICE_KEY", "").strip()
BASE = "https://apis.data.go.kr/1160100/GetGeneralProductInfoService_V3"
OPS = ["getCertifiedEmissionReductionPriceInfo", "getOilPriceInfo"]
for op in OPS:
    for day in ("20261218",):
        url = f"{BASE}/{op}?serviceKey={urllib.parse.quote(KEY, safe='')}&resultType=json&basDt={day}&numOfRows=100&pageNo=1"
        t = time.time()
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "carbon-tracker/3.0"}), timeout=25) as r:
                st, body = r.status, r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            st, body = e.code, e.read(500).decode("utf-8", "replace")
        except Exception as e:
            st, body = None, f"{type(e).__name__}: {e}"
        body = body.replace(KEY, "<KEY>") if KEY else body
        print(f"\n### {op} basDt={day} status={st} {time.time() - t:.1f}s len={len(body)}")
        try:
            j = json.loads(body)
            hdr = j.get("response", {}).get("header")
            items = (j.get("response", {}).get("body", {}).get("items") or {}).get("item") or []
            items = [items] if isinstance(items, dict) else items
            print("  header:", hdr, " 건수:", len(items))
            if hdr is None:
                print("  본문:", " ".join(body.split())[:300])
            if items:
                print("  항목 이름:", sorted(items[0].keys()))
                for it in items[:4]:
                    print("  ", {k: it.get(k) for k in ("basDt", "itmsNm", "srtnCd", "clpr", "trqu", "mkp", "vs")})
        except Exception:
            print("  ", " ".join(body.split())[:300])
        if op != OPS[0]:
            break

for op in ("getCertifiedEmissionReductionPriceInfo",):
    url = f"{BASE}/{op}?resultType=json&basDt=20261218&numOfRows=3&pageNo=1"
    try:
        with urllib.request.urlopen(url, timeout=25) as r:
            b = r.read(400).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        b = f"HTTP {e.code} " + e.read(400).decode("utf-8", "replace")
    print("\n### 키 없이:", " ".join(b.split())[:300])

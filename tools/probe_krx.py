#!/usr/bin/env python3
"""공공데이터포털 배출권 API 새 주소 찾기 (작업 브랜치 전용 · 머지하지 않음). 키 값은 출력하지 않는다."""
import html, json, os, re, time, urllib.parse, urllib.request, urllib.error

KEY = os.environ.get("SERVICE_KEY", "").strip()
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Chrome/124.0 Safari/537.36"}


def get(url, n=None):
    t = time.time()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=25) as r:
            st, body = r.status, r.read(n).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        st, body = e.code, e.read(600).decode("utf-8", "replace")
    except Exception as e:
        st, body = None, f"{type(e).__name__}: {e}"
    return st, (body.replace(KEY, "<KEY>") if KEY else body), time.time() - t


def flat(t):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<script.*?</script>|<style.*?</style>|<[^>]+>", " ", t, flags=re.S)))


st, page, _ = get("https://www.data.go.kr/data/15094805/openapi.do")
print(f"### 상세 페이지 status={st} len={len(page)}")
text = flat(page)
for kw in ("End Point", "서비스URL", "서비스 URL", "Base URL", "수정일", "등록일", "변경", "폐기", "배출권", "V2", "버전"):
    for m in list(re.finditer(kw, text))[:2]:
        print(f"  [{kw}] …{text[max(0, m.start() - 60):m.end() + 160]}")
apis = sorted(set(re.findall(r"https?://apis\.data\.go\.kr/[A-Za-z0-9_/.-]+", page)))
ops = sorted(set(re.findall(r"\bget[A-Z][A-Za-z0-9]+Info\b", page)))
print("  apis 주소:", apis[:20])
print("  기능 이름:", ops[:30])
oas = sorted(set(re.findall(r"[\"'](\S*(?:swagger|oas|openapi\.json|api-docs)\S*?)[\"']", page)))[:10]
print("  명세 링크 후보:", oas)

# 찾은 주소 × 배출권 기능 이름 조합으로 호출
bases = {a.rstrip("/") for a in apis}
bases |= {re.sub(r"/get[A-Z]\w+$", "", a) for a in bases}
cands = [o for o in ops if re.search(r"Emission|Carbon|Ets|ETS|Cer", o)] or ["getCertifiedEmissionReductionPriceInfo"]
q = "resultType=json&basDt=20261218&numOfRows=3&pageNo=1"
tried = 0
for b in sorted(bases):
    for op in cands:
        url = b if b.endswith(op) else f"{b}/{op}"
        s, body, dt = get(f"{url}?serviceKey={urllib.parse.quote(KEY, safe='')}&{q}", 600)
        print(f"\n### 호출 {url}  status={s} {dt:.1f}s\n  {' '.join(body.split())[:400]}")
        tried += 1
        if tried >= 8:
            raise SystemExit

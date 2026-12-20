#!/usr/bin/env python3
"""V3 기능 이름 찾기: 공개 상세 페이지에서 요청주소 추출 (작업 브랜치 전용 · 머지하지 않음)"""
import html, os, re, time, urllib.request, urllib.error

UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
      "Accept": "text/html,application/xhtml+xml", "Accept-Language": "ko-KR,ko;q=0.9"}
for url in ("https://www.data.go.kr/data/15094805/openapi.do",
            "https://www.data.go.kr/tcs/dss/selectApiDataDetailView.do?publicDataPk=15094805"):
    t = time.time()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
            st, page = r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        st, page = e.code, e.read(300).decode("utf-8", "replace")
    except Exception as e:
        st, page = None, f"{type(e).__name__}: {e!r}"
    print(f"\n### {url} status={st} {time.time() - t:.1f}s len={len(page)}")
    if st != 200:
        print("  ", page[:300])
        continue
    print("  V3 주소:", sorted(set(re.findall(r"GetGeneralProductInfoService_V3/[A-Za-z0-9_]+", page)))[:20])
    print("  get…Info 이름:", sorted(set(re.findall(r"\bget[A-Z][A-Za-z0-9_]+\b", page)))[:30])
    text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<script.*?</script>|<[^>]+>", " ", page, flags=re.S)))
    for kw in ("배출권", "상세기능", "요청주소"):
        for m in list(re.finditer(kw, text))[:3]:
            print(f"  [{kw}] …{text[max(0, m.start() - 80):m.end() + 200]}")

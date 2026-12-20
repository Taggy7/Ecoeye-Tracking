#!/usr/bin/env python3
"""공공데이터포털 배출권 API 접속 진단 (작업 브랜치 전용 · 머지하지 않음). 키 값은 출력하지 않는다."""
import os, socket, time, urllib.parse, urllib.request, urllib.error

KEY = os.environ.get("SERVICE_KEY", "").strip()
BASE = "apis.data.go.kr/1160100/service/GetGeneralProductInfoService/getCertifiedEmissionReductionPriceInfo"
print(f"키 길이 {len(KEY)}, '%' 포함={'%' in KEY}, '+' 포함={'+' in KEY}, '/' 포함={'/' in KEY}, '=' 포함={'=' in KEY}")
try:
    print("DNS:", sorted({a[4][0] for a in socket.getaddrinfo("apis.data.go.kr", 443)}))
except Exception as e:
    print("DNS 실패:", e)


def probe(name, url):
    t = time.time()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "carbon-tracker/3.0"}), timeout=20) as r:
            st, body, srv = r.status, r.read(400).decode("utf-8", "replace"), r.headers.get("Server")
    except urllib.error.HTTPError as e:
        st, body, srv = e.code, e.read(400).decode("utf-8", "replace"), e.headers.get("Server")
    except Exception as e:
        st, body, srv = None, f"{type(e).__name__}: {e}", None
    body = body.replace(KEY, "<KEY>") if KEY else body
    print(f"\n### {name}  status={st} server={srv} {time.time() - t:.1f}s\n  {' '.join(body.split())[:350]}")


q = "resultType=json&basDt=20261218&numOfRows=3&pageNo=1"
enc = urllib.parse.quote(KEY, safe="")
dec = urllib.parse.unquote(KEY)
probe("A 현재 코드 방식(키를 한 번 더 인코딩)", f"https://{BASE}?serviceKey={enc}&{q}")
probe("B 키 그대로", f"https://{BASE}?serviceKey={KEY}&{q}")
probe("C 디코딩 키를 인코딩", f"https://{BASE}?serviceKey={urllib.parse.quote(dec, safe='')}&{q}")
probe("D 키 없이", f"https://{BASE}?{q}")
probe("E http(비암호화) 키 그대로", f"http://{BASE}?serviceKey={KEY}&{q}")
probe("F 포털 첫 화면", "https://www.data.go.kr/")

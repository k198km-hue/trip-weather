#!/usr/bin/env python3
"""Playwright 전수 검사 — 폭 320·360·390·768·1280에서 넘침 0, 터치칸 44px 이상,
날짜/시간/동반 전환 시 결과 변화, 복사·.ics 다운로드, 직접 검색해 추가(Open-Meteo 지명 검색 + 예보),
메타 태그·OG·404·sitemap·robots 확인.

사용:
  python tests/qa_playwright.py                 # 로컬 dist/ 를 임시 서버로 띄워 검사
  python tests/qa_playwright.py --url https://k198km-hue.github.io/trip-weather   # 배포 주소 검사
  (선택) --out 결과.json
"""
from __future__ import annotations

import argparse
import asyncio
import functools
import http.server
import json
import socketserver
import sys
import threading
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
SITE = "https://k198km-hue.github.io/trip-weather"
SOURCE_LINE = "출처: Open-Meteo.com · GenRank.com · © OpenStreetMap contributors"


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):  # noqa: D401
        pass


class ThreadingServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True


def start_server(port=8765):
    handler = functools.partial(QuietHandler, directory=str(DIST))
    httpd = ThreadingServer(("127.0.0.1", port), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


# ── 검색 시험용 가짜 응답 ──────────────────────────────────────────────
GEO_TAEBAEK = {
    "results": [
        {"id": 1835000, "name": "태백", "latitude": 37.1641, "longitude": 128.9856,
         "country": "대한민국", "admin1": "강원특별자치도"},
        {"id": 1835001, "name": "태백산", "latitude": 37.0973, "longitude": 128.9167,
         "country": "대한민국", "admin1": "강원특별자치도"},
    ]
}


def times_for(days=("2027-01-02", "2027-01-03")):
    return [f"{d}T{h:02d}:00" for d in days for h in range(0, 24)]


def mock_single_weather(lat: float):
    """추가할 후보 하나의 예보·대기질 가짜 응답. 토요일은 아이와 무리, 일요일은 가도 좋음."""
    times = times_for()
    is_sat = [t.startswith("2027-01-02") for t in times]
    app = [-8.0 if s else -2.0 for s in is_sat]
    wind = [3.0] * len(times)
    prec = [10] * len(times)
    code = [1] * len(times)
    pm = [20.0] * len(times)
    return {
        "hourly": {
            "time": times,
            "apparent_temperature": app,
            "wind_speed_10m": wind,
            "precipitation_probability": prec,
            "weather_code": code,
            "pm2_5": pm,
        }
    }


async def async_state_checks(base):
    """재확인 버튼의 로딩 → 느린 응답 → 실패/[다시 시도] → 정상 갱신을 요청 지연·차단·목 응답으로 검사한다."""
    from urllib.parse import parse_qs, urlparse
    from playwright.async_api import async_playwright

    weather = json.loads((ROOT / "data" / "weather.json").read_text(encoding="utf-8"))
    out = []

    def ck(name, cond, extra=""):
        out.append((name, bool(cond), str(extra)[:200]))

    coord_map = {}
    for slug, entry in (weather.get("places") or {}).items():
        if entry.get("lat") is not None:
            coord_map[str(entry["lat"])] = slug

    def mock_payload(url: str):
        u = urlparse(url)
        qs = parse_qs(u.query)
        lats = qs.get("latitude", [""])[0].split(",")
        times = [f"{d}T{h:02d}:00" for d in ("2027-01-02", "2027-01-03") for h in range(8, 19)]
        is_air = "air-quality" in u.netloc
        rows = []
        for lat in lats:
            slug = coord_map.get(lat)
            hourly = ((weather.get("places") or {}).get(slug) or {}).get("hourly") or {}
            if is_air:
                rows.append({"hourly": {"time": times, "pm2_5": [(hourly.get(t) or {}).get("pm25") for t in times]}})
            else:
                rows.append({"hourly": {
                    "time": times,
                    "apparent_temperature": [(hourly.get(t) or {}).get("apparent") for t in times],
                    "wind_speed_10m": [(hourly.get(t) or {}).get("wind") for t in times],
                    "precipitation_probability": [(hourly.get(t) or {}).get("precip") for t in times],
                    "weather_code": [(hourly.get(t) or {}).get("code") for t in times],
                }})
        return rows

    async with async_playwright() as apw:
        br = await apw.chromium.launch(args=["--no-sandbox"])
        c2 = await br.new_context(viewport={"width": 390, "height": 844}, locale="ko-KR")
        pg2 = await c2.new_page()
        mode = {"action": "slow"}

        async def handler(route):
            if mode["action"] == "slow":
                await asyncio.sleep(6.3)
                await route.abort()
            elif mode["action"] == "abort":
                await route.abort()
            else:
                body = mock_payload(route.request.url)
                await route.fulfill(status=200, content_type="application/json", body=json.dumps(body))

        await pg2.route("**/api.open-meteo.com/**", handler)
        await pg2.route("**/air-quality-api.open-meteo.com/**", handler)
        await pg2.goto(base + "/", wait_until="load")
        await pg2.wait_for_timeout(300)

        await pg2.click("#btn-live")
        await pg2.wait_for_timeout(500)
        loading = await pg2.locator("#live-status").is_visible()
        spin = await pg2.locator("#live-spinner").is_visible()
        busy = await pg2.get_attribute("#ledger", "aria-busy")
        skel = await pg2.evaluate("document.getElementById('ledger').classList.contains('is-loading')")
        t1 = await pg2.inner_text("#live-status-text")
        ck("재확인 클릭 → 로딩(스피너·스켈레톤·aria-busy)",
           loading and spin and busy == "true" and skel and "다시 받는 중" in t1, (loading, spin, busy, skel, t1))

        await pg2.wait_for_timeout(5100)
        slow = await pg2.inner_text("#live-status-text")
        slow_cls = await pg2.evaluate("document.getElementById('live-status').classList.contains('slow')")
        ck("5초 지나면 느린 응답 안내", "느립니다" in slow and slow_cls, (slow, slow_cls))

        await pg2.wait_for_timeout(1700)
        err_vis = await pg2.locator("#live-error").is_visible()
        err_txt = await pg2.inner_text("#live-error-text")
        retry_vis = await pg2.locator("#btn-live-retry").is_visible()
        busy2 = await pg2.get_attribute("#ledger", "aria-busy")
        skel2 = await pg2.evaluate("document.getElementById('ledger').classList.contains('is-loading')")
        ck("요청 실패 → 오류 안내 + [다시 시도]",
           err_vis and retry_vis and "다시 받지 못했습니다" in err_txt and "예보 기준" in err_txt
           and busy2 is None and not skel2, (err_vis, err_txt))

        mode["action"] = "ok"
        await pg2.click("#btn-live-retry")
        ok_txt = ""
        for _ in range(40):
            await pg2.wait_for_timeout(250)
            if await pg2.locator("#live-status").is_visible():
                ok_txt = await pg2.inner_text("#live-status-text")
                if "다시 받았습니다" in ok_txt:
                    break
        err_gone = not await pg2.locator("#live-error").is_visible()
        cnt = (await pg2.inner_text("#cnt-pass"), await pg2.inner_text("#cnt-fail"))
        ck("다시 시도 → 정상 갱신·오류 사라짐·수치 유지(7·34)",
           "다시 받았습니다" in ok_txt and err_gone and cnt == ("7", "34"), (ok_txt, err_gone, cnt))
        await br.close()
    return out


async def async_search_checks(base):
    """직접 검색해 추가 — 로딩 → 느린 응답 → 오류/다시 시도 → 후보 → 추가(로딩) → 표시·저장."""
    from playwright.async_api import async_playwright

    out = []

    def ck(name, cond, extra=""):
        out.append((name, bool(cond), str(extra)[:240]))

    async with async_playwright() as apw:
        br = await apw.chromium.launch(args=["--no-sandbox"])
        ctx = await br.new_context(viewport={"width": 390, "height": 844}, locale="ko-KR")
        pg = await ctx.new_page()
        mode = {"geo": "slow", "fc": "ok"}

        async def geo_handler(route):
            url = route.request.url
            if mode["geo"] == "slow":
                await asyncio.sleep(5.6)
                await route.fulfill(status=200, content_type="application/json", body=json.dumps(GEO_TAEBAEK))
            elif mode["geo"] == "abort":
                await route.abort()
            elif mode["geo"] in ("empty", "fallback"):
                await route.fulfill(status=200, content_type="application/json", body=json.dumps({"results": []}))
            else:
                await route.fulfill(status=200, content_type="application/json", body=json.dumps(GEO_TAEBAEK))

        async def fc_handler(route):
            url = route.request.url
            if "air-quality" in url:
                if mode["fc"] == "slow":
                    await asyncio.sleep(5.5)
                await route.fulfill(status=200, content_type="application/json", body=json.dumps(mock_single_weather(0)))
                return
            if mode["fc"] == "slow":
                await asyncio.sleep(5.5)
            if mode["fc"] == "abort":
                await route.abort()
                return
            await route.fulfill(status=200, content_type="application/json", body=json.dumps(mock_single_weather(0)))

        async def nom_handler(route):
            if mode["geo"] == "fallback":
                body = [{"name": "태백", "lat": "37.1759", "lon": "128.9840",
                         "display_name": "태백, 황지동, 태백시, 강원특별자치도, 대한민국",
                         "address": {"province": "강원특별자치도", "city": "태백시", "country": "대한민국"}}]
            else:
                body = []
            await route.fulfill(status=200, content_type="application/json", body=json.dumps(body, ensure_ascii=False))

        await pg.route("**/geocoding-api.open-meteo.com/**", geo_handler)
        await pg.route("**/nominatim.openstreetmap.org/**", nom_handler)
        await pg.route("**/api.open-meteo.com/**", fc_handler)
        await pg.route("**/air-quality-api.open-meteo.com/**", fc_handler)
        await pg.goto(base + "/", wait_until="load")
        await pg.wait_for_timeout(300)
        await pg.evaluate("localStorage.removeItem('tripweather_custom')")
        await pg.reload(wait_until="load")
        await pg.wait_for_timeout(300)

        # 1) 검색 → 로딩 → 느린 응답 → 결과
        await pg.fill("#search-input", "태백")
        await pg.click("#btn-search")
        await pg.wait_for_timeout(500)
        loading = await pg.locator("#search-status").is_visible()
        spin = await pg.locator("#search-spinner").is_visible()
        t1 = await pg.inner_text("#search-status-text")
        disabled = await pg.get_attribute("#btn-search", "disabled")
        ck("검색 클릭 → 로딩(스피너·‘검색 중’)·버튼 잠금",
           loading and spin and "검색 중" in t1 and disabled is not None, (loading, spin, t1, disabled))

        await pg.wait_for_timeout(4800)
        slow_txt = await pg.inner_text("#search-status-text")
        slow_cls = await pg.evaluate("document.getElementById('search-status').classList.contains('slow')")
        ck("검색 5초 지나면 느린 응답 안내", "느립니다" in slow_txt and slow_cls, (slow_txt, slow_cls))

        await pg.wait_for_timeout(900)
        res_vis = await pg.locator("#search-results").is_visible()
        n_res = await pg.locator("#search-results li").count()
        names = await pg.locator("#search-results .sr-name").all_inner_texts()
        ck("검색 결과 후보 표시(태백·태백산)", res_vis and n_res == 2 and names == ["태백", "태백산"], (res_vis, n_res, names))

        # 1-2) Open-Meteo 지명 검색에 한글 결과가 없을 때 → OpenStreetMap Nominatim으로 찾기
        mode["geo"] = "fallback"
        await pg.fill("#search-input", "태백")
        await pg.click("#btn-search")
        await pg.wait_for_timeout(700)
        fb_vis = await pg.locator("#search-results").is_visible()
        fb_cnt = await pg.locator("#search-results li").count()
        fb_txt = await pg.locator("#search-results li").nth(0).inner_text() if fb_cnt else ""
        ck("한글 지명 결과 없음 → OpenStreetMap 지명 검색으로 후보 표시(태백·강원특별자치도)",
           fb_vis and fb_cnt == 1 and "태백" in fb_txt and "강원특별자치도" in fb_txt, (fb_vis, fb_cnt, fb_txt))

        # 2) 검색 결과 없음 (두 곳 모두 결과 없음)
        mode["geo"] = "empty"
        await pg.fill("#search-input", "없는곳xyz")
        await pg.click("#btn-search")
        await pg.wait_for_timeout(500)
        empty_txt = await pg.inner_text("#search-status-text")
        ck("검색 결과 없음 안내", "검색 결과가 없습니다" in empty_txt and not await pg.locator("#search-results").is_visible(), empty_txt)

        # 3) 검색 오류 → [다시 시도] → 후보
        mode["geo"] = "abort"
        await pg.fill("#search-input", "태백")
        await pg.click("#btn-search")
        await pg.wait_for_timeout(500)
        err_vis = await pg.locator("#search-error").is_visible()
        err_txt = await pg.inner_text("#search-error-text")
        retry_vis = await pg.locator("#btn-search-retry").is_visible()
        ck("검색 실패 → 오류 안내 + [다시 시도]", err_vis and retry_vis and "검색을 하지 못했습니다" in err_txt, (err_vis, err_txt))
        mode["geo"] = "ok"
        await pg.click("#btn-search-retry")
        await pg.wait_for_timeout(500)
        err_gone = not await pg.locator("#search-error").is_visible()
        n_res2 = await pg.locator("#search-results li").count()
        ck("다시 시도 → 오류 사라지고 후보 표시", err_gone and n_res2 == 2, (err_gone, n_res2))

        # 4) 예보 실패 → 오류 + 다시 시도 → 성공
        mode["fc"] = "abort"
        await pg.locator("#search-results .sr-add").nth(0).click()
        await pg.wait_for_timeout(600)
        fc_err = await pg.inner_text("#search-error-text")
        ck("예보 받기 실패 → 오류 안내", await pg.locator("#search-error").is_visible() and "예보를 받지 못했습니다" in fc_err, fc_err)
        mode["fc"] = "slow"
        await pg.click("#btn-search-retry")
        await pg.wait_for_timeout(500)
        fc_loading = await pg.locator("#search-status").is_visible()
        fc_txt = await pg.inner_text("#search-status-text")
        ck("추가 클릭 → 예보 받는 중 로딩", fc_loading and "예보를 받는 중" in fc_txt, (fc_loading, fc_txt))
        await pg.wait_for_timeout(4700)
        fc_slow = await pg.inner_text("#search-status-text")
        ck("예보 응답 5초 초과 → 느림 안내", "느립니다" in fc_slow, fc_slow)
        await pg.wait_for_timeout(1000)
        done_txt = await pg.inner_text("#search-status-text")
        ck("다시 시도 → 예보 받아 ‘내가 추가한 곳’에 추가",
           "추가했습니다" in done_txt and await pg.locator("#custom-ledger").is_visible()
           and await pg.locator("#custom-body tr").count() == 1,
           (done_txt, await pg.locator("#custom-body tr").count()))
        cust = await pg.evaluate("JSON.parse(localStorage.getItem('tripweather_custom')||'[]')")
        ck("localStorage에 저장(tripweather_custom)", isinstance(cust, list) and len(cust) == 1 and cust[0]["name"] == "태백",
           cust[0].get("name") if isinstance(cust, list) and cust else cust)
        await br.close()
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    from playwright.sync_api import sync_playwright

    httpd = None
    if args.url:
        base = args.url.rstrip("/")
    else:
        httpd = start_server(8765)
        base = "http://127.0.0.1:8765"

    results = []

    def check(name, cond, extra=""):
        results.append({"name": name, "ok": bool(cond), "extra": str(extra)[:300]})
        print(("PASS " if cond else "FAIL ") + name + ((" :: " + str(extra)[:200]) if (extra and not cond) else ""))

    q = urllib.parse.quote
    pages = {
        "home": "/",
        "day": "/d/2027-01-02/",
        "place": f"/p/{q('설악산')}/",
        "place_pass": f"/p/{q('강릉-경포대해수욕장')}/",
        "category": "/c/places-travel-beaches/",
        "indoor": "/indoor/",
        "about": "/about/",
    }

    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox"])

        # ── 1) 폭별 넘침·터치칸 ────────────────────────────────
        for w, h in [(320, 640), (360, 740), (390, 844), (768, 1024), (1280, 900)]:
            ctx = browser.new_context(viewport={"width": w, "height": h}, locale="ko-KR")
            pg = ctx.new_page()
            errors = []
            pg.on("pageerror", lambda e: errors.append(str(e)))
            pg.on("console", lambda m: errors.append("console:" + m.text) if m.type == "error" else None)
            for key, path in pages.items():
                pg.goto(base + path, wait_until="load")
                pg.wait_for_timeout(250)
                sw = pg.evaluate("document.documentElement.scrollWidth")
                cw = pg.evaluate("document.documentElement.clientWidth")
                check(f"[{w}] {key} 가로 넘침 없음", sw <= cw + 1, f"scrollWidth {sw} > clientWidth {cw}")
                if w <= 768:
                    small = pg.evaluate(
                        """
                        () => {
                          const bad = [];
                          const els = document.querySelectorAll('button, a.tap, .strip-link');
                          for (const el of els) {
                            const cs = getComputedStyle(el);
                            if (cs.display === 'none' || cs.visibility === 'hidden') continue;
                            const r = el.getBoundingClientRect();
                            if (r.width === 0 || r.height === 0) continue;
                            if (r.height < 43.5) bad.push((el.textContent || '').trim().slice(0, 24) + ' h=' + Math.round(r.height));
                          }
                          return bad;
                        }
                        """
                    )
                    check(f"[{w}] {key} 터치칸 44px 이상", len(small) == 0, small[:6])
            check(f"[{w}] 콘솔·페이지 오류 없음", len(errors) == 0, errors[:5])
            ctx.close()

        # ── 2) 홈: 기본 상태·전환·저장 ────────────────────────
        ctx = browser.new_context(viewport={"width": 390, "height": 844}, locale="ko-KR")
        pg = ctx.new_page()
        pg.goto(base + "/", wait_until="load")
        pg.wait_for_timeout(300)
        check("첫 화면 h1", pg.inner_text("h1").strip() == "여행 전 날씨 확인하세요", pg.inner_text("h1"))
        rows = pg.locator("#ledger-body tr.lrow").count()
        check("판정 41줄이 첫 HTML에", rows == 41, rows)
        body = pg.inner_text("body")
        check("첫 화면 출처 문구", SOURCE_LINE in body)
        check("측정 주 표기", "2026-12-27 주 측정" in body)
        p0 = pg.inner_text("#cnt-pass"); f0 = pg.inner_text("#cnt-fail")
        check("기본(토 12시 아이와) 수치 7·34", (p0, f0) == ("7", "34"), (p0, f0))
        # 날짜 전환
        pg.click('#seg-day button[data-day="1"]')
        pg.wait_for_timeout(150)
        p1 = pg.inner_text("#cnt-pass")
        check("일요일로 바꾸면 결과가 달라짐", p1 != p0, (p0, p1))
        check("일요일 버튼 aria-pressed", pg.get_attribute('#seg-day button[data-day="1"]', "aria-pressed") == "true")
        check("힌트 카드 숫자도 상태 따라 바뀜", pg.inner_text("#sum-pass") == p1, (pg.inner_text("#sum-pass"), p1))
        # 시간 전환
        pg.click('#seg-hour button[data-hour="14"]')
        pg.wait_for_timeout(150)
        p2 = pg.inner_text("#cnt-pass")
        check("14시로 바꾸면 결과가 달라짐", p2 != p1, (p1, p2))
        # 동반 전환
        pg.click('#seg-who button[data-who="solo"]')
        pg.wait_for_timeout(150)
        p3 = pg.inner_text("#cnt-pass")
        check("혼자로 바꾸면 결과가 달라짐", p3 != p2, (p2, p3))
        crit = pg.inner_text("#criteria-line")
        check("기준 문구가 동반에 맞게 바뀜", "혼자 기준" in crit and "-10℃ 미만" in crit, crit)
        check("히어로 눈금 임계선 문구", "혼자 기준 -10℃" in pg.inner_text("#gThrLabel"), pg.inner_text("#gThrLabel"))
        url = pg.url
        check("주소에 상태 반영", ("d=1" in url and "h=14" in url and "w=solo" in url), url)
        first_group = pg.evaluate("document.querySelector('#ledger-body tr.lrow').dataset.group")
        check("통과한 곳이 목록 맨 위", first_group == "pass", first_group)
        # 새로고침 후 저장된 선택 유지
        pg.reload(wait_until="load")
        pg.wait_for_timeout(300)
        check("새로고침 후 선택 유지(localStorage)", pg.inner_text("#cnt-pass") == p3, (pg.inner_text("#cnt-pass"), p3))
        # 장소 페이지: 동반 전환·복사·.ics
        pg.goto(base + "/", wait_until="load")
        pg.evaluate("localStorage.clear()")
        pg.goto(base + pages["place_pass"], wait_until="load")
        pg.wait_for_timeout(300)
        ctx.grant_permissions(["clipboard-read", "clipboard-write"])
        b0 = pg.inner_text("#pd-badge")
        check("강릉 경포대 첫 상태: 겨울엔 무리", b0 == "겨울엔 무리", b0)
        pg.click('#seg-who button[data-who="solo"]')
        pg.wait_for_timeout(200)
        b1 = pg.inner_text("#pd-badge")
        check("혼자로 바꾸면 가도 좋음으로 바뀜", b1 == "가도 좋음", b1)
        rs = pg.inner_text("#pd-reasons")
        check("통과 사유 문구", "기준" in rs, rs)
        pg.click("#btn-copy")
        pg.wait_for_timeout(300)
        st = pg.inner_text("#action-status")
        check("가족에게 보내기(복사) 동작", "복사했습니다" in st and "출처: Open-Meteo.com · GenRank.com" in st, st)
        clip = pg.evaluate("navigator.clipboard.readText()")
        check("복사된 문장에 출처·측정 주", ("출처: Open-Meteo.com · GenRank.com" in clip) and ("2026-12-27 주 기준" in clip), clip)
        try:
            with pg.expect_download(timeout=5000) as dl:
                pg.click("#btn-ics")
            d = dl.value
            txt = Path(d.path()).read_text(encoding="utf-8", errors="ignore")
            check(".ics 다운로드", d.suggested_filename.endswith(".ics"), d.suggested_filename)
            check(".ics 내용", "BEGIN:VCALENDAR" in txt and "SUMMARY:주말 나들이 날씨" in txt and "DTSTART;TZID=Asia/Seoul" in txt, txt[:120])
        except Exception as exc:  # noqa: BLE001
            check(".ics 다운로드", False, str(exc)[:200])
        # 정한 곳 띠
        pg.goto(base + "/", wait_until="load")
        pg.wait_for_timeout(300)
        picked = pg.locator("#picked")
        check("정한 곳 띠 노출", picked.is_visible() and "강릉 경포대해수욕장" in picked.inner_text(), picked.inner_text() if picked.count() else "")
        # 길찾기 링크
        pg.goto(base + pages["place_pass"], wait_until="load")
        pg.wait_for_timeout(200)
        k = pg.get_attribute("#link-kakao", "href"); n = pg.get_attribute("#link-naver", "href")
        check("길찾기 링크(카카오·네이버)", "map.kakao.com/link/search/" in k and "map.naver.com/p/search/" in n, (k, n))
        # 장소 페이지 시간표
        pg.goto(base + pages["place"], wait_until="load")
        pg.wait_for_timeout(200)
        check("장소 페이지에 토·일 시간표", pg.locator(".hours").count() == 2 and pg.locator(".hours tbody tr").count() == 8,
              (pg.locator(".hours").count(), pg.locator(".hours tbody tr").count()))
        ctx.close()

        # ── 2-2) TOP 3·재방문·첫 화면 동작 (390×844) ────────────────
        ctx = browser.new_context(viewport={"width": 390, "height": 844}, locale="ko-KR")
        pg = ctx.new_page()
        pg.goto(base + "/", wait_until="load")
        pg.wait_for_timeout(300)
        items = pg.locator("#top3-list .audit-item")
        check("가도 좋은 곳 TOP 3 표시", items.count() == 3, items.count())
        names = [items.nth(i).locator(".au-name").inner_text() for i in range(items.count())]
        temps = [items.nth(i).locator(".au-gap").inner_text() for i in range(items.count())]
        check("TOP 3 = 세렝게티 · Isla Pasion · 제주 협재 (체감 21.9·20.8·0.3℃)",
              names == ["세렝게티 국립공원", "Isla Pasion", "제주 협재해수욕장"] and temps == ["21.9℃", "20.8℃", "0.3℃"], (names, temps))
        a0 = items.nth(0)
        check("TOP 3 항목에 저장·.ics·카카오맵·네이버지도",
              a0.locator(".savebtn").count() == 1 and a0.locator("a.act-ics").count() == 1
              and "map.kakao.com/link/search/" in (a0.locator("a[href*='map.kakao.com']").get_attribute("href") or "")
              and "map.naver.com/p/search/" in (a0.locator("a[href*='map.naver.com']").get_attribute("href") or ""))
        # 저장 목록 (localStorage)
        pg.evaluate("localStorage.clear()")
        pg.reload(wait_until="load")
        pg.wait_for_timeout(300)
        check("저장 목록 빈 상태 안내", pg.locator("#saved-empty").is_visible() and not pg.locator("#saved-clear").is_visible())
        pg.locator("#top3-list .audit-item").nth(0).locator(".savebtn").click()
        pg.wait_for_timeout(150)
        saved = pg.evaluate("JSON.parse(localStorage.getItem('tripweather_saved')||'[]')")
        check("저장 → localStorage·목록 표시", len(saved) == 1 and saved[0]["slug"] == "세렝게티-국립공원" and "세렝게티" in pg.inner_text("#saved-list"), saved)
        check("저장 버튼이 ‘저장됨’으로 바뀜", pg.locator("#top3-list .audit-item").nth(0).locator(".savebtn").inner_text().strip() == "저장됨")
        pg.locator('#ledger-body tr.lrow[data-slug="설악산"] .savebtn').click()
        pg.wait_for_timeout(150)
        saved2 = pg.evaluate("JSON.parse(localStorage.getItem('tripweather_saved')||'[]')")
        check("행 [저장] 버튼도 저장", len(saved2) == 2 and any(x["slug"] == "설악산" for x in saved2), saved2)
        pg.reload(wait_until="load")
        pg.wait_for_timeout(300)
        check("새로고침 후 저장 목록 유지", pg.locator("#saved-list li").count() == 2, pg.locator("#saved-list li").count())
        pg.click("#saved-clear")
        pg.wait_for_timeout(150)
        check("저장 목록 비우기", pg.locator("#saved-list li").count() == 0 and pg.evaluate("JSON.parse(localStorage.getItem('tripweather_saved')||'[]').length") == 0)
        # 주간 재확인 .ics
        w = ctx.request.get(base + "/weekly-friday.ics")
        wt = w.body().decode("utf-8").replace("\r\n ", "")
        check("매주 금요일 반복 .ics (RRULE·VALARM·출처)",
              w.status == 200 and "RRULE:FREQ=WEEKLY;BYDAY=FR" in wt and "BEGIN:VALARM" in wt and "출처: Open-Meteo.com · GenRank.com" in wt, w.status)
        check("재확인 .ics 링크가 첫 화면에", (pg.get_attribute("#link-weekly-ics", "href") or "").endswith("weekly-friday.ics"))
        # 행별 .ics 저장(지금 설정대로) · 첫 화면 길찾기
        pg.evaluate("localStorage.clear()")
        pg.goto(base + "/", wait_until="load")
        pg.wait_for_timeout(300)
        row = pg.locator('#ledger-body tr.lrow[data-slug="설악산"]')
        check("행마다 .ics·카카오맵·네이버지도",
              row.locator("a.act-ics").count() == 1 and row.locator("a[href*='map.kakao.com']").count() == 1
              and row.locator("a[href*='map.naver.com']").count() == 1)
        try:
            with pg.expect_download(timeout=5000) as dl:
                row.locator("a.act-ics").click()
            d = dl.value
            txt = Path(d.path()).read_text(encoding="utf-8", errors="ignore")
            check("첫 화면 행 .ics 다운로드(토 12시)",
                  d.suggested_filename == "trip-weather-2027-01-02-12시-설악산.ics"
                  and "DTSTART;TZID=Asia/Seoul:20270102T120000" in txt and "출처: Open-Meteo.com · GenRank.com" in txt, d.suggested_filename)
            pg.click('#seg-day button[data-day="1"]')
            pg.wait_for_timeout(150)
            pg.click('#seg-who button[data-who="solo"]')
            pg.wait_for_timeout(150)
            with pg.expect_download(timeout=5000) as dl2:
                pg.locator('#ledger-body tr.lrow[data-slug="설악산"] a.act-ics').click()
            d2 = dl2.value
            txt2 = Path(d2.path()).read_text(encoding="utf-8", errors="ignore")
            check("상태를 바꾸면 행 .ics도 일·혼자로 바뀜",
                  d2.suggested_filename == "trip-weather-2027-01-03-12시-설악산.ics" and "20270103T120000" in txt2 and "혼자" in txt2,
                  d2.suggested_filename)
            check("행 .ics 후 안내 문구", "일정 파일(.ics)을 저장했습니다" in pg.inner_text("#saved-status"), pg.inner_text("#saved-status"))
        except Exception as exc:  # noqa: BLE001
            check("첫 화면 행 .ics 다운로드", False, str(exc)[:200])
        ctx.close()

        # ── 2-3) 브라우저 알림 권한 흐름 (Notification 스텁) ──
        ctx = browser.new_context(viewport={"width": 390, "height": 844}, locale="ko-KR")
        ctx.add_init_script(
            """
          (function () {
            function FakeNotification(title, opts) {
              window.__notified = window.__notified || [];
              window.__notified.push({ title: title, body: (opts || {}).body || '' });
            }
            FakeNotification.permission = 'default';
            FakeNotification.requestPermission = function () {
              FakeNotification.permission = 'granted';
              return Promise.resolve('granted');
            };
            window.Notification = FakeNotification;
          })();
        """
        )
        pg = ctx.new_page()
        pg.goto(base + "/", wait_until="load")
        pg.wait_for_timeout(300)
        check("알림 버튼 초기 문구", pg.inner_text("#btn-notify").strip() == "브라우저 알림 켜기", pg.inner_text("#btn-notify"))
        pg.click("#btn-notify")
        pg.wait_for_timeout(250)
        check("브라우저 알림 켜기 동작", pg.inner_text("#btn-notify").strip() == "브라우저 알림 켜짐"
              and "알림을 켰습니다" in pg.inner_text("#notify-status")
              and pg.evaluate("(window.__notified||[]).length") >= 1,
              (pg.inner_text("#btn-notify"), pg.inner_text("#notify-status")))
        ctx.close()

        # ── 2-4) 직접 검색해 추가 (동기 검색·후보·추가·상태 전환·.ics·저장·빼기) ──
        ctx = browser.new_context(viewport={"width": 390, "height": 844}, locale="ko-KR")
        pg = ctx.new_page()
        pg_errors = []
        pg.on("pageerror", lambda e: pg_errors.append(str(e)))

        def geo_route(route):
            parsed = urllib.parse.urlparse(route.request.url)
            qs = urllib.parse.parse_qs(parsed.query)
            name = qs.get("name", [""])[0]
            if name == "태백":
                body = GEO_TAEBAEK
            else:
                body = {"results": []}
            route.fulfill(status=200, content_type="application/json", body=json.dumps(body, ensure_ascii=False))

        def fc_route(route):
            route.fulfill(status=200, content_type="application/json", body=json.dumps(mock_single_weather(0), ensure_ascii=False))

        pg.route("**/geocoding-api.open-meteo.com/**", geo_route)
        pg.route("**/nominatim.openstreetmap.org/**", lambda route: route.fulfill(status=200, content_type="application/json", body="[]"))
        pg.route("**/api.open-meteo.com/**", fc_route)
        pg.route("**/air-quality-api.open-meteo.com/**", fc_route)
        pg.goto(base + "/", wait_until="load")
        pg.evaluate("localStorage.removeItem('tripweather_custom')")
        pg.reload(wait_until="load")
        pg.wait_for_timeout(300)
        check("검색 칸·버튼이 첫 화면에", pg.locator("#search-input").is_visible() and pg.locator("#btn-search").is_visible()
              and pg.locator("#custom-empty").is_visible() and not pg.locator("#custom-ledger").is_visible())
        # 빈 검색은 아무 일도 하지 않는다
        pg.fill("#search-input", "   ")
        pg.click("#btn-search")
        pg.wait_for_timeout(150)
        check("빈 검색어는 검색하지 않음", not pg.locator("#search-status").is_visible() and pg.locator("#search-results li").count() == 0)
        # 태백 검색 (Enter 제출)
        pg.fill("#search-input", "태백")
        pg.press("#search-input", "Enter")
        pg.wait_for_selector("#search-results li", timeout=5000)
        check("엔터로 검색 → 후보 2곳", pg.locator("#search-results li").count() == 2, pg.locator("#search-results li").count())
        firstp = pg.locator("#search-results li").nth(0)
        check("후보 이름·지역 표시", "태백" in firstp.inner_text() and "강원특별자치도" in firstp.inner_text() and "대한민국" in firstp.inner_text(), firstp.inner_text())
        firstp.locator(".sr-add").click()
        pg.wait_for_selector("#custom-body tr", timeout=5000)
        pg.wait_for_timeout(200)
        cname = pg.locator("#custom-body tr .c-name .pname").inner_text()
        cbadge = pg.locator("#custom-body tr .c-verdict .badge").inner_text()
        cwhy = pg.locator("#custom-body tr .c-verdict .why").inner_text()
        check("후보 추가 → ‘내가 추가한 곳’에 표시(태백·겨울엔 무리)",
              cname == "태백" and cbadge == "겨울엔 무리" and "체감 -8.0℃" in cwhy, (cname, cbadge, cwhy))
        check("추가 결과 안내", "추가했습니다" in pg.inner_text("#search-status-text"), pg.inner_text("#search-status-text"))
        check("후보 목록 닫힘", not pg.locator("#search-results").is_visible())
        check("추가한 곳 개수 1", pg.inner_text("#custom-count") == "1" and not pg.locator("#custom-empty").is_visible())
        crow = pg.locator("#custom-body tr").nth(0)
        ck = crow.locator("a[href*='map.kakao.com']").get_attribute("href") or ""
        cn = crow.locator("a[href*='map.naver.com']").get_attribute("href") or ""
        check("추가한 곳에 카카오맵·네이버지도 길찾기", "map.kakao.com/link/search/" in ck and "map.naver.com/p/search/" in cn and "%ED%83%9C%EB%B0%B1" in ck, (ck, cn))
        # 동반 전환 → 혼자: 가도 좋음 (-8 > -10)
        pg.click('#seg-who button[data-who="solo"]')
        pg.wait_for_timeout(200)
        check("동반을 혼자로 바꾸면 추가한 곳 판정도 바뀜(가도 좋음)", pg.locator("#custom-body tr .c-verdict .badge").inner_text() == "가도 좋음",
              pg.locator("#custom-body tr .c-verdict .badge").inner_text())
        pg.click('#seg-who button[data-who="child"]')
        pg.wait_for_timeout(150)
        # 날짜 전환 → 일요일(-2℃): 아이와 가도 좋음
        pg.click('#seg-day button[data-day="1"]')
        pg.wait_for_timeout(200)
        check("날짜를 일요일로 바꾸면 추가한 곳 판정도 바뀜(가도 좋음)", pg.locator("#custom-body tr .c-verdict .badge").inner_text() == "가도 좋음",
              pg.locator("#custom-body tr .c-verdict .badge").inner_text())
        # .ics 다운로드 (일요일 12시 · 아이와)
        try:
            with pg.expect_download(timeout=5000) as dl:
                pg.locator("#custom-body tr a.act-ics").click()
            d = dl.value
            raw_bytes = Path(d.path()).read_bytes()
            txt = raw_bytes.decode("utf-8", errors="ignore")
            unfolded = txt.replace("\r\n ", "")
            check("추가한 곳 .ics 다운로드",
                  d.suggested_filename.startswith("trip-weather-2027-01-03-12시-custom-") and d.suggested_filename.endswith(".ics")
                  and raw_bytes.startswith(b"BEGIN:VCALENDAR\r\n") and "SUMMARY:주말 나들이 날씨 — 태백" in unfolded
                  and "직접 검색해 추가한 곳" in unfolded and "출처: Open-Meteo.com" in unfolded,
                  (d.suggested_filename, unfolded[:200]))
            check("추가한 곳 .ics 안내 문구", "일정 파일(.ics)을 저장했습니다" in pg.inner_text("#custom-status"), pg.inner_text("#custom-status"))
        except Exception as exc:  # noqa: BLE001
            check("추가한 곳 .ics 다운로드", False, str(exc)[:200])
        # 새로고침 후 유지
        pg.reload(wait_until="load")
        pg.wait_for_timeout(300)
        check("새로고침 후 추가한 곳 유지(localStorage)", pg.locator("#custom-body tr").count() == 1
              and pg.locator("#custom-body tr .c-name .pname").inner_text() == "태백", pg.locator("#custom-body tr").count())
        # 빼기
        pg.locator("#custom-body tr [data-custom-remove]").click()
        pg.wait_for_timeout(150)
        check("빼기 → 목록에서 삭제·localStorage 비움",
              pg.locator("#custom-body tr").count() == 0 and not pg.locator("#custom-ledger").is_visible()
              and pg.locator("#custom-empty").is_visible()
              and pg.evaluate("JSON.parse(localStorage.getItem('tripweather_custom')||'[]').length") == 0
              and "뺐습니다" in pg.inner_text("#custom-status"), pg.inner_text("#custom-status"))
        check("검색 기능 콘솔·페이지 오류 없음", len(pg_errors) == 0, pg_errors[:5])
        ctx.close()

        # ── 3) 메타 태그·OG·사이트맵·404 ─────────────────────
        meta = {}
        for key in ("home", "day", "place", "category", "indoor", "about"):
            ctx = browser.new_context(viewport={"width": 1280, "height": 900}, locale="ko-KR")
            pg = ctx.new_page()
            pg.goto(base + pages[key], wait_until="load")
            pg.wait_for_timeout(150)
            t = pg.title()
            desc = pg.get_attribute('meta[name="description"]', "content")
            can = pg.get_attribute('link[rel="canonical"]', "href")
            og = pg.get_attribute('meta[property="og:image"]', "content")
            ogt = pg.get_attribute('meta[property="og:title"]', "content")
            ogd = pg.get_attribute('meta[property="og:description"]', "content")
            meta[key] = (t, desc, can, og)
            check(f"{key}: title·description·canonical·og:title·og:description·og:image",
                  all([t, desc, can, og, ogt == t, ogd == desc]), (t, desc, can, og, ogt, ogd))
            og_local = og.replace(SITE, base) if not args.url else og
            resp = ctx.request.get(og_local)
            check(f"{key}: og:image 200", resp.status == 200 and len(resp.body()) > 5000, resp.status)
            ctx.close()
        titles = [v[0] for v in meta.values()]
        check("페이지마다 title이 다름", len(set(titles)) == len(titles), titles)
        canons = [v[2] for v in meta.values()]
        check("페이지마다 canonical이 다름", len(set(canons)) == len(canons), canons)
        ctx = browser.new_context()
        pg = ctx.new_page()
        r = ctx.request.get(base + "/sitemap.xml")
        check("sitemap.xml 200", r.status == 200 and b"<urlset" in r.body(), r.status)
        r2 = ctx.request.get(base + "/robots.txt")
        check("robots.txt 200·허용", r2.status == 200 and b"Allow: /" in r2.body(), r2.status)
        r404 = ctx.request.get(base + "/404.html")
        check("404.html 존재·출처 표기", r404.status == 200 and SOURCE_LINE in r404.text())
        ctx.close()
        browser.close()

    # ── 4) 느린 응답·오류·다시 시도 (async — with 블록 밖에서 실행) ──
    for name, ok, extra in asyncio.run(async_state_checks(base)):
        check(name, ok, extra)
    for name, ok, extra in asyncio.run(async_search_checks(base)):
        check(name, ok, extra)

    failed = [r for r in results if not r["ok"]]
    print(f"\n총 {len(results)}개 검사 · 통과 {len(results) - len(failed)} · 실패 {len(failed)}")
    if args.out:
        Path(args.out).write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    if httpd:
        httpd.shutdown()
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

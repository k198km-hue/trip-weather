"""생성된 사이트(dist/) 전수 검사 — 출처 문구, 비밀값 미노출, 메타 태그, sitemap, OG 이미지."""
from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import unquote, urlparse

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
SITE = "https://k198km-hue.github.io/trip-weather"
SOURCE_LINE = "출처: Open-Meteo.com · GenRank.com · © OpenStreetMap contributors"

import pytest

if not DIST.exists():
    pytest.skip("dist/ 가 없습니다. 먼저 python build.py 를 실행하세요.", allow_module_level=True)


def html_files():
    return sorted(DIST.rglob("*.html"))


def test_every_page_has_source_and_no_key():
    files = html_files()
    assert len(files) >= 58
    for f in files:
        t = f.read_text(encoding="utf-8")
        assert SOURCE_LINE in t, f
        assert "grk_" not in t, f
        assert "GRK_" not in t, f


def test_no_secret_in_any_dist_file():
    for f in DIST.rglob("*"):
        if f.is_file() and f.suffix in {".html", ".js", ".css", ".json", ".xml", ".txt", ".ics", ".svg"}:
            t = f.read_text(encoding="utf-8", errors="ignore")
            assert "grk_" not in t, f
            assert "GENRANK_API_KEY" not in t, f


def test_meta_tags_on_every_page():
    for f in html_files():
        t = f.read_text(encoding="utf-8")
        assert re.search(r"<title>[^<]{5,}</title>", t), f
        assert re.search(r'<meta name="description" content="[^"]{10,}"', t), f
        assert re.search(r'<link rel="canonical" href="https://k198km-hue\.github\.io/trip-weather/[^"]*"', t), f
        assert re.search(r'property="og:image" content="https://k198km-hue\.github\.io/trip-weather/og/[^"]+\.png"', t), f
        assert re.search(r'property="og:title" content="[^"]+"', t), f
        assert re.search(r'property="og:description" content="[^"]+"', t), f
        if not f.name == "404.html":
            assert 'name="robots" content="noindex"' not in t, f


def test_titles_descriptions_unique():
    titles = {}
    for f in html_files():
        if f.name == "404.html":
            continue
        t = f.read_text(encoding="utf-8")
        m = re.search(r"<title>([^<]+)</title>", t)
        titles.setdefault(m.group(1), []).append(str(f.relative_to(DIST)))
    dupes = {k: v for k, v in titles.items() if len(v) > 1}
    assert not dupes, dupes


def test_home_first_html_contains_results():
    t = (DIST / "index.html").read_text(encoding="utf-8")
    assert "<h1>여행 전 날씨 확인하세요</h1>" in t
    assert t.count('class="lrow') == 41
    assert "가도 좋음" in t and "겨울엔 무리" in t
    assert "2026-12-27 주 측정" in t
    assert "www.genrank.com/ko-kr/e/" in t
    assert "www.genrank.com/ko-kr/c/" in t or "/c/places-" in t
    assert SOURCE_LINE in t
    # 홈 메타 설명은 요청한 부제와 같다
    assert "이번 주말 여행지·나들이 명소 41곳, 실제 체감온도·강수확률·미세먼지로 &#39;가도 좋음 / 겨울엔 무리&#39;를 1초 만에 확인하세요." in t


def test_day_pages():
    for d in ("2027-01-02", "2027-01-03"):
        t = (DIST / "d" / d / "index.html").read_text(encoding="utf-8")
        assert t.count('class="lrow') == 41
        assert f'canonical" href="{SITE}/d/{d}/' in t


def test_place_pages_and_ics():
    places = json.loads((ROOT / "data" / "snapshot" / "places.json").read_text(encoding="utf-8"))
    judged = [p for p in places if p["kind"] == "outdoor" and not p.get("indoor_site")]
    assert len(judged) == 41
    for p in judged:
        d = DIST / "p" / p["slug"]
        assert (d / "index.html").exists(), p["slug"]
        raw = (d / "weather.ics").read_bytes().decode("utf-8")
        assert raw.startswith("BEGIN:VCALENDAR\r\n") and raw.endswith("END:VCALENDAR\r\n")
        unfolded = raw.replace("\r\n ", "")
        assert "출처: Open-Meteo.com · GenRank.com" in unfolded, p["slug"]
        assert "DTSTART;TZID=Asia/Seoul:20270102T120000" in unfolded
        assert "SUMMARY:주말 나들이 날씨 — " + p["name"] in unfolded
        for ln in raw.split("\r\n"):
            assert len(ln.encode("utf-8")) <= 75, (p["slug"], ln)
        t = (d / "index.html").read_text(encoding="utf-8")
        assert p["name"] in t
        assert "GenRank.com" in t
        assert "이날로 정하기" in t and "가족에게 보내기" in t
        assert 'id="btn-save"' in t
        assert 'id="pd-gap"' not in t


def test_category_pages():
    cats = json.loads((ROOT / "data" / "snapshot" / "categories.json").read_text(encoding="utf-8"))
    for c in cats["outdoor"] + cats["indoor"]:
        t = (DIST / "c" / c["key"] / "index.html").read_text(encoding="utf-8")
        assert c["name"] in t
        assert "GenRank.com" in t


def test_sitemap_and_robots():
    sm = (DIST / "sitemap.xml").read_text(encoding="utf-8")
    locs = re.findall(r"<loc>([^<]+)</loc>", sm)
    assert len(locs) == 58
    for u in locs:
        path = unquote(urlparse(u).path)
        rel = path.replace("/trip-weather/", "", 1)
        target = DIST / rel / "index.html" if not rel.endswith(".html") else DIST / rel
        assert target.exists(), u
    robots = (DIST / "robots.txt").read_text(encoding="utf-8")
    assert "Allow: /" in robots
    assert f"Sitemap: {SITE}/sitemap.xml" in robots
    assert (DIST / "404.html").exists()


def test_state_messages_exist_in_templates():
    tpl = ROOT / "templates"
    idx = (tpl / "index.html").read_text(encoding="utf-8")
    search = (tpl / "_search.html").read_text(encoding="utf-8")
    place = (tpl / "place.html").read_text(encoding="utf-8")
    appjs = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
    assert "판정할 야외 장소가 없습니다" in idx
    assert "예보 기준 시각" in idx
    assert "위치를 찾지 못해 날씨를 확인할 수 없음" in place
    assert "날씨 확인 못 함" in (ROOT / "pipeline" / "verdict.py").read_text(encoding="utf-8")
    assert "미세먼지 예보가 없어" in place
    assert "아직 저장한 곳이 없습니다" in idx
    assert "다시 받지 못했습니다" in idx and "다시 시도" in idx and "예보 기준입니다" in idx
    assert "응답이 평소보다 느립니다" in appjs and "15초" in appjs
    assert "브라우저 알림" in idx and "지원하지 않습니다" in appjs
    # 직접 검색해 추가 — 검색·후보·로딩/없음/오류 안내
    for elem in ("search-form", "search-input", "btn-search", "search-status", "search-spinner", "search-error", "btn-search-retry", "search-results", "custom-body", "custom-ledger", "custom-count", "custom-empty", "custom-status"):
        assert f'id="{elem}"' in search, elem
    assert "검색 결과가 없습니다" in appjs
    assert "검색하지 못했습니다" in search or "검색하지 못했습니다" in appjs


def test_home_top3_revisit_and_actions():
    t = (DIST / "index.html").read_text(encoding="utf-8")
    # 1) 이번 주말 가도 좋은 곳 TOP 3
    assert 'id="top3"' in t and t.count('class="audit-item"') == 3
    assert "이번 주말 가도 좋은 곳 TOP 3" in t and "체감온도" in t
    # 2) 재방문 장치 — 저장 목록(localStorage)·매주 금요일 알림(.ics·Notification)
    assert 'id="saved-list"' in t and 'id="saved-clear"' in t and 'id="saved-count"' in t
    assert 'id="link-weekly-ics"' in t and "weekly-friday.ics" in t
    assert 'id="btn-notify"' in t and 'id="notify-status"' in t
    # 3) 행마다 보이는 저장·.ics·카카오맵·네이버지도 (41곳 + TOP 3)
    assert t.count('class="savebtn"') >= 41 + 3
    assert t.count('class="act act-ics"') >= 41 + 3
    assert t.count("map.kakao.com/link/search/") >= 41 + 3
    assert t.count("map.naver.com/p/search/") >= 41 + 3
    # 4) 상태 안내 — 로딩(스피너·스켈레톤)·느린 응답·오류·다시 시도
    for elem_id in ("livecheck", "btn-live", "live-status", "live-spinner", "live-error", "btn-live-retry"):
        assert f'id="{elem_id}"' in t, elem_id
    assert "aria-busy" in (ROOT / "static" / "app.js").read_text(encoding="utf-8")
    # 5) 이모지 아이콘 없이 글자·도형만 쓴다
    for ch in ("📅", "🗺", "⭐", "🔔"):
        assert ch not in t
    # 6) 공모전·감사·괴리 표현이 없다
    for word in ("괴리", "AI는 날씨를 모른다", "AI 6개사", "AI 6곳", "감사(Audit)"):
        assert word not in t, word


def test_weekly_ics_file():
    raw = (DIST / "weekly-friday.ics").read_bytes().decode("utf-8")
    assert raw.startswith("BEGIN:VCALENDAR\r\n") and raw.endswith("END:VCALENDAR\r\n")
    unfolded = raw.replace("\r\n ", "")
    assert "RRULE:FREQ=WEEKLY;BYDAY=FR" in unfolded
    assert "BEGIN:VALARM" in unfolded and "출처: Open-Meteo.com · GenRank.com" in unfolded
    assert "DTSTART;TZID=Asia/Seoul:" in unfolded
    for ln in raw.split("\r\n"):
        assert len(ln.encode("utf-8")) <= 75, ln


def test_about_sections():
    t = (DIST / "about" / "index.html").read_text(encoding="utf-8")
    for sec in ("what", "criteria", "states", "sources", "updates", "limits"):
        assert f'id="{sec}"' in t, sec
    assert "느린 응답" in t and "요청 실패" in t and "다시 시도" in t
    assert "Open-Meteo.com" in t and "GenRank.com" in t and "OpenStreetMap contributors" in t


def test_og_images_1200x630():
    pngs = list((DIST / "og").glob("*.png"))
    assert len(pngs) >= 58
    for p in pngs[:6]:
        with Image.open(p) as im:
            assert im.size == (1200, 630), p


def test_internal_links_resolve():
    bad = []
    for f in html_files():
        t = f.read_text(encoding="utf-8")
        base = f.parent
        for m in re.finditer(r'href="([^"]+)"', t):
            href = m.group(1)
            if href.startswith("http://") or href.startswith("https://") or href.startswith("mailto:") or href.startswith("tel:") or href.startswith("#"):
                continue
            href_clean = href.split("#")[0]
            if not href_clean:
                continue
            if href_clean.startswith("/"):
                if href_clean.startswith("/trip-weather/"):
                    target = DIST / unquote(href_clean[len("/trip-weather/"):])
                else:
                    continue
            else:
                path = unquote(href_clean.split("?")[0])
                target = base / path
            if str(target).endswith("/") or target.is_dir():
                target = target / "index.html"
            if not target.exists() and not (base / unquote(href_clean)).exists():
                bad.append((str(f.relative_to(DIST)), href))
    assert not bad, bad[:20]

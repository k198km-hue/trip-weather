# 여행 전 날씨 확인하세요

> 이번 주말 여행지·나들이 명소 41곳, 실제 체감온도·강수확률·미세먼지로 '가도 좋음 / 겨울엔 무리'를 1초 만에 확인하세요.

**배포** https://k198km-hue.github.io/trip-weather/ · **저장소** https://github.com/k198km-hue/trip-weather
출처: Open-Meteo.com · GenRank.com · © OpenStreetMap contributors

주말 여행·나들이를 정하기 전에, 이번 주말(토·일)의 10·12·14·16시와 동반(혼자 · 아이와 · 어르신과) 기준으로
여행지·나들이 명소 41곳을 **가도 좋음 / 겨울엔 무리**로 판정해 보여 주는 무료 정적 웹사이트입니다.

## 무엇이 있나

| 주소 | 내용 |
|---|---|
| `/` | 이번 주말 판정(기본: 토 12시 · 아이와). 체감온도 눈금, **내가 정한 곳**(localStorage), 매주 금요일 재확인(.ics·브라우저 알림), 날짜/시간/동반 전환, 예보 지금 다시 확인(로딩·느림·오류/다시 시도), **이번 주말 가도 좋은 곳 TOP 3**, 판정 장부 41줄(저장·.ics·카카오맵·네이버지도), **가고 싶은 곳 직접 검색해 추가** |
| `/d/2027-01-02/`, `/d/2027-01-03/` | 그날(토·일) 판정 |
| `/p/{장소}/` | 장소 하나: 시간별 표, 사유, .ics 저장, 저장, 문장 복사, 카카오맵·네이버지도 길찾기 |
| `/c/{카테고리}/` | 카테고리별 상위 명소와 판정 (야외 9 · 실내 3) |
| `/indoor/` | 비·추위·미세먼지가 나쁜 날 실내 대안 |
| `/about/` | 기준과 한계, 데이터 출처, 갱신 때, 상태 안내 |
| `404.html`, `robots.txt`, `sitemap.xml`, `og/*.png` | — |

페이지 58개(홈 1 · 날짜 2 · 장소 41 · 카테고리 12 · 실내 1 · about 1) + 404, OG 이미지 59장(1200×630).

## 가고 싶은 곳 직접 검색해 추가

목록 41곳에 없는 여행지·지역(예: 태백, 가평, 춘천, 여수)도 첫 화면에서 이름으로 검색해 이번 주말 판정을 바로 받습니다.

1. **지명 검색** — 무료 **Open-Meteo Geocoding API** (`https://geocoding-api.open-meteo.com/v1/search?name=…&count=5&language=ko&format=json`, API 키 없음).
   Open-Meteo가 한글 지명 일부(태백·춘천 등)를 찾지 못하면 무료 **OpenStreetMap Nominatim**으로 한 번 더 찾습니다(키 없음).
2. **후보 선택** — 최대 5곳의 후보(이름·지역·국가·좌표) 중 [이곳 추가].
3. **즉시 판정** — 기존 Open-Meteo Forecast + Air Quality API로 이번 주말 토·일 × 10·12·14·16시 × 동반 3종의 판정을 브라우저에서 계산합니다. 41곳과 같은 기준·같은 문구입니다.
4. **저장·삭제·공유** — '내가 추가한 곳'(localStorage `tripweather_custom`)에 남고, 날짜·시간·동반을 바꾸면 즉시 다시 계산됩니다. **.ics 저장**, **카카오맵·네이버지도 길찾기**, **빼기**가 있습니다.
5. **상태 안내** — 검색 로딩(스피너) · 5초 지나면 느림 안내 · 15초 중단 · 검색 결과 없음 · 검색/예보 실패 + [다시 시도]를 모두 처리합니다.
6. **예보 다시 확인** — 첫 화면 [이번 주말 예보 지금 다시 확인]을 누르면 41곳과 함께 직접 추가한 곳의 예보도 새로 받습니다.

## 자동 갱신 (비밀값 0건)

- **매일 05:30 KST** — GitHub Actions `daily-weather.yml`이 `python pipeline/weather.py`로 Open-Meteo 최신 주말 예보·미세먼지를 받아 `data/weather.json`에 커밋하고 사이트를 다시 배포합니다.
- 장소 목록·순위는 GenRank.com 2026-12-27 주 측정 스냅샷(`data/snapshot/`)으로 고정되어 있습니다.
- API 키·토큰·비밀값을 쓰지 않습니다. (`GENRANK_API_KEY` 없음, 저장소에 비밀값 0건)

## 파일 지도

| 경로 | 역할 |
|---|---|
| `build.py` | 정적 사이트 생성기 (HTML·OG PNG·sitemap·robots·ICS) |
| `pipeline/verdict.py` | 판정 순수 함수 (체감·바람·강수·미세먼지, ±1시간 창, 동반별 임계값) |
| `pipeline/weather.py` | Open-Meteo 예보·대기질 수집 |
| `config/categories.yml` | 카테고리 짧은 이름 |
| `config/verification.json` | 검색 등록 소유권 확인 값 (`google`, `naver` — 비면 `<head>`에 넣지 않음) |
| `templates/` | `base.html`, `index.html`, `day.html`, `place.html`, `category.html`, `indoor.html`, `about.html`, `404.html`, `_macros.html`, `_search.html` |
| `static/app.js` · `style.css` · `favicon.svg` | 상태 전환·저장·.ics·알림·예보 재확인·직접 검색 |
| `tests/test_site.py` | dist 전수 검사 (15 passed) |
| `tests/qa_playwright.py` | Playwright QA — 폭 320·360·390·768·1280, 터치칸 44px, 동작·검색·상태·메타·sitemap (159 / 159) |
| `.github/workflows/pages.yml` · `daily-weather.yml` | 배포 · 매일 05:30 KST 예보 갱신 |

## 검수 결과

```
python build.py                 → 페이지 58개 · OG 이미지 59개
python -m pytest -q             → 15 passed
python tests/qa_playwright.py   → 159 / 159 (로컬 dist)
```

Playwright QA는 다음을 검사합니다.
- 폭 320·360·390·768·1280에서 가로 넘침 없음, 터치칸 44px 이상, 콘솔·페이지 오류 0
- 날짜·시간·동반 전환 시 표·숫자·눈금·TOP 3·추가한 곳 판정 변화, 주소 반영, 새로고침 유지
- 저장(localStorage)·.ics 다운로드(.ics 내용·파일명)·매주 금요일 반복 .ics·브라우저 알림
- 예보 다시 확인: 로딩 → 5초 느림 → 실패/[다시 시도] → 정상 갱신
- 직접 검색해 추가: 로딩 → 5초 느림 → 후보 → 결과 없음 → 검색 실패/[다시 시도] → 한글 지명 Nominatim 대체 검색 → 예보 실패/[다시 시도] → 추가 → 상태 전환 → .ics → 새로고침 유지 → 빼기
- 메타 태그(title·description·canonical·og:title·og:description·og:image)·OG 200·sitemap 200·robots 200·404

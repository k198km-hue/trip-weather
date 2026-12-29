"""판정 로직 — 같은 입력이면 같은 출력을 내는 순수 함수 모음.

판정은 '그 시각 전후 1시간(±1시간 창)'의 값으로 한다:
  - 체감온도(apparent_temperature) 최솟값
  - 풍속(wind_speed_10m) 최댓값
  - 강수확률(precipitation_probability) 최댓값
  - 초미세먼지(pm2_5) 최댓값  (값이 없으면 판정에 넣지 않고 '미세먼지 확인 못 함'으로 표시)

동반(companion)마다 임계값이 다르다. 사유는 체감 → 바람 → 강수 → 미세먼지 순서로 모두 나열한다.
이 기준은 이 서비스가 정한 자체 기준이며 건강 지침이 아니다.
"""
from __future__ import annotations

from typing import Optional

# 시간 칸(시)
SLOTS = [10, 12, 14, 16]

COMPANIONS = [
    {
        "key": "solo",
        "label": "혼자",
        "apparent_lt": -10.0,   # 체감이 이 값보다 낮으면(미만) 보류
        "wind_ge": 12.0,        # 풍속이 이 값 이상이면 보류 (m/s)
        "precip_ge": 60,        # 강수확률이 이 값 이상이면 보류 (%)
        "pm25_ge": 50.0,        # PM2.5가 이 값 이상이면 보류 (㎍/㎥)
    },
    {
        "key": "child",
        "label": "아이와",
        "apparent_lt": -5.0,
        "wind_ge": 9.0,
        "precip_ge": 50,
        "pm25_ge": 35.0,
    },
    {
        "key": "elder",
        "label": "어르신과",
        "apparent_lt": -3.0,
        "wind_ge": 9.0,
        "precip_ge": 50,
        "pm25_ge": 35.0,
    },
]
COMPANION_BY_KEY = {c["key"]: c for c in COMPANIONS}

# 체온계 눈금 범위(℃)
SCALE_MIN = -20.0
SCALE_MAX = 30.0

PASS_LABEL = "가도 좋음"
FAIL_LABEL = "겨울엔 무리"
UNKNOWN_LABEL = "날씨 확인 못 함"


def pm_grade(pm25: Optional[float]) -> Optional[str]:
    """환경부 미세먼지 등급(PM2.5, ㎍/㎥ 일평균 기준): 좋음 0~15, 보통 16~35, 나쁨 36~75, 매우나쁨 76~."""
    if pm25 is None:
        return None
    if pm25 <= 15:
        return "좋음"
    if pm25 <= 35:
        return "보통"
    if pm25 <= 75:
        return "나쁨"
    return "매우나쁨"


def weather_window(hourly: dict, day: str, hour: int) -> dict:
    """그날 그 시각(±1시간 창)의 값을 뽑는다. 자료가 없으면 None."""
    rows = []
    for h in (hour - 1, hour, hour + 1):
        row = hourly.get(f"{day}T{h:02d}:00")
        if row:
            rows.append(row)

    def vals(key):
        return [r.get(key) for r in rows if r.get(key) is not None]

    if not rows:
        return {
            "apparent": None, "wind": None, "precip": None, "pm25": None,
            "temp": None, "code": None,
            "available": False, "pm25_missing": True, "hours": 0,
        }
    app = vals("apparent")
    wind = vals("wind")
    precip = vals("precip")
    pm = vals("pm25")
    at = hourly.get(f"{day}T{hour:02d}:00") or {}
    pm25_missing = len(pm) == 0
    return {
        "apparent": round(min(app), 1) if app else None,
        "wind": round(max(wind), 1) if wind else None,
        "precip": max(precip) if precip else None,
        "pm25": round(max(pm), 1) if pm else None,
        "temp": at.get("temp"),
        "code": at.get("code"),
        "available": bool(app or wind or precip),
        "pm25_missing": pm25_missing,
        "hours": len(rows),
    }


def verdict(window: dict, companion: str) -> dict:
    """판정 결과. companion은 'solo' | 'child' | 'elder'."""
    spec = COMPANION_BY_KEY[companion]
    reasons: list[dict] = []
    if not window or not window.get("available"):
        return {
            "ok": None,
            "label": UNKNOWN_LABEL,
            "reasons": [],
            "pm25_missing": True,
        }

    app = window.get("apparent")
    if app is not None and app < spec["apparent_lt"]:
        reasons.append({
            "code": "apparent",
            "text": f"체감 {app:.1f}℃ — {spec['label']} 기준 {spec['apparent_lt']:g}℃ 미만",
            "value": app,
            "threshold": spec["apparent_lt"],
        })
    wind = window.get("wind")
    if wind is not None and wind >= spec["wind_ge"]:
        reasons.append({
            "code": "wind",
            "text": f"바람 {wind:.1f}m/s — 기준 {spec['wind_ge']:g}m/s 이상",
            "value": wind,
            "threshold": spec["wind_ge"],
        })
    precip = window.get("precip")
    if precip is not None and precip >= spec["precip_ge"]:
        reasons.append({
            "code": "precip",
            "text": f"강수확률 {precip:g}% — 기준 {spec['precip_ge']:g}% 이상",
            "value": precip,
            "threshold": spec["precip_ge"],
        })
    pm25 = window.get("pm25")
    if pm25 is not None and pm25 >= spec["pm25_ge"]:
        reasons.append({
            "code": "pm25",
            "text": f"미세먼지 PM2.5 {pm25:.1f}㎍/㎥ — 기준 {spec['pm25_ge']:g}㎍/㎥ 이상 (나쁨 이상)",
            "value": pm25,
            "threshold": spec["pm25_ge"],
        })

    ok = len(reasons) == 0
    return {
        "ok": ok,
        "label": PASS_LABEL if ok else FAIL_LABEL,
        "reasons": reasons,
        "pm25_missing": bool(window.get("pm25_missing")),
    }


def scale_position(value: Optional[float]) -> Optional[float]:
    """체온계 눈금 위 위치(0~100%). 범위 밖은 양 끝으로 자른다."""
    if value is None:
        return None
    pct = (value - SCALE_MIN) / (SCALE_MAX - SCALE_MIN) * 100.0
    return max(0.0, min(100.0, pct))


# WMO 날씨 코드 → 한국어
WEATHER_CODES = {
    0: "맑음", 1: "대체로 맑음", 2: "구름 조금", 3: "흐림",
    45: "안개", 48: "안개",
    51: "약한 이슬비", 53: "이슬비", 55: "짙은 이슬비",
    56: "어는 이슬비", 57: "어는 이슬비",
    61: "약한 비", 63: "비", 65: "강한 비",
    66: "어는 비", 67: "어는 비",
    71: "약한 눈", 73: "눈", 75: "강한 눈", 77: "눈 알갱이",
    80: "소나기", 81: "소나기", 82: "강한 소나기",
    85: "눈 소나기", 86: "눈 소나기",
    95: "뇌우", 96: "뇌우·우박", 99: "뇌우·우박",
}


def weather_text(code) -> str:
    if code is None:
        return "—"
    try:
        return WEATHER_CODES.get(int(code), "—")
    except (TypeError, ValueError):
        return "—"

#!/usr/bin/env python3
"""날씨·대기질 예보 — Open-Meteo (키 없음, 무료, CC BY 4.0).

매일 05:30 KST에 돈다. Open-Meteo 예보·대기질만 받는다(비밀값 없음).
- 예보: https://api.open-meteo.com/v1/forecast  (10일, 지난 하루 포함)
- 대기질: https://air-quality-api.open-meteo.com/v1/air-quality  (7일)
- 좌표 여러 곳을 쉼표로 묶어 한 번에 요청한다(20곳씩).

결과는 data/weather.json 에 저장한다. 이번 주말(토·일)의 8~18시 시간별 값만 담는다.
실패하면 기존 파일을 그대로 두고 경고만 남긴다.
"""
from __future__ import annotations

import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
SNAP_DIR = ROOT / "data" / "snapshot"
GEOCACHE = ROOT / "data" / "geocache.json"
OUT_FILE = ROOT / "data" / "weather.json"
KST = timezone(timedelta(hours=9))

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
AIR_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
UA = "trip-weather/1.0 (+https://github.com/k198km-hue/trip-weather)"

HOURS = list(range(8, 19))  # 08시~18시 (판정은 10·12·14·16시 ±1시간 창 → 09~17시)
BATCH = 20
FORECAST_DAYS = 10
AIR_DAYS = 7
PAST_DAYS = 1


def iso_now() -> str:
    return datetime.now(KST).isoformat(timespec="seconds")


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def target_weekend(today: date) -> tuple[date, date]:
    """이번 주말(토, 일). 일요일에는 어제(토)와 오늘(일)을 본다."""
    if today.weekday() <= 5:  # 월~토
        sat = today + timedelta(days=(5 - today.weekday()) % 7)
    else:  # 일요일
        sat = today - timedelta(days=1)
    return sat, sat + timedelta(days=1)


def _chunks(seq, n):
    for i in range(0, len(seq), n):
        yield seq[i : i + n]


def _as_list(data):
    return data if isinstance(data, list) else [data]


def fetch_forecast(client: httpx.Client, coords: list[tuple[float, float]]):
    params = {
        "latitude": ",".join(f"{lat}" for lat, _ in coords),
        "longitude": ",".join(f"{lon}" for _, lon in coords),
        "hourly": "temperature_2m,apparent_temperature,precipitation_probability,wind_speed_10m,weather_code",
        "daily": "temperature_2m_max,temperature_2m_min",
        "timezone": "Asia/Seoul",
        "forecast_days": FORECAST_DAYS,
        "past_days": PAST_DAYS,
        "wind_speed_unit": "ms",
    }
    r = client.get(FORECAST_URL, params=params, headers={"User-Agent": UA})
    r.raise_for_status()
    return _as_list(r.json())


def fetch_air(client: httpx.Client, coords: list[tuple[float, float]]):
    params = {
        "latitude": ",".join(f"{lat}" for lat, _ in coords),
        "longitude": ",".join(f"{lon}" for _, lon in coords),
        "hourly": "pm2_5,us_aqi",
        "timezone": "Asia/Seoul",
        "forecast_days": AIR_DAYS,
        "past_days": PAST_DAYS,
    }
    r = client.get(AIR_URL, params=params, headers={"User-Agent": UA})
    if r.status_code == 400:
        params.pop("past_days", None)
        r = client.get(AIR_URL, params=params, headers={"User-Agent": UA})
    r.raise_for_status()
    return _as_list(r.json())


def _f(v):
    return None if v is None else round(float(v), 1)


def build_place_entry(name, lat, lon, fc, aq, days: list[str]):
    hourly: dict[str, dict] = {}
    daily: dict[str, dict] = {}
    fh = (fc or {}).get("hourly") or {}
    ftimes = fh.get("time") or []
    f_index = {t: i for i, t in enumerate(ftimes)}
    ah = (aq or {}).get("hourly") or {}
    atimes = ah.get("time") or []
    a_index = {t[:13]: i for i, t in enumerate(atimes)}  # 'YYYY-MM-DDTHH'
    fd = (fc or {}).get("daily") or {}
    dtimes = fd.get("time") or []

    for d in days:
        for h in HOURS:
            key = f"{d}T{h:02d}:00"
            i = f_index.get(key)
            if i is None:
                continue
            row = {
                "temp": _f(fh.get("temperature_2m", [None] * len(ftimes))[i]),
                "apparent": _f(fh.get("apparent_temperature", [None] * len(ftimes))[i]),
                "wind": _f(fh.get("wind_speed_10m", [None] * len(ftimes))[i]),
                "precip": fh.get("precipitation_probability", [None] * len(ftimes))[i],
                "code": fh.get("weather_code", [None] * len(ftimes))[i],
            }
            ai = a_index.get(key[:13])
            pm = None
            aqi = None
            if ai is not None:
                pm = ah.get("pm2_5", [None] * len(atimes))[ai]
                aqi = ah.get("us_aqi", [None] * len(atimes))[ai]
            row["pm25"] = _f(pm)
            row["aqi"] = None if aqi is None else int(round(aqi))
            hourly[key] = row
        di = dtimes.index(d) if d in dtimes else None
        if di is not None:
            daily[d] = {
                "tmax": _f(fd.get("temperature_2m_max", [None] * len(dtimes))[di]),
                "tmin": _f(fd.get("temperature_2m_min", [None] * len(dtimes))[di]),
            }
    status = "ok" if hourly else "missing"
    if hourly and all(v.get("pm25") is None for v in hourly.values()):
        status = "partial"
    return {
        "name": name,
        "lat": lat,
        "lon": lon,
        "hourly": hourly,
        "daily": daily,
        "status": status,
    }


def main() -> int:
    places = load_json(SNAP_DIR / "places.json", [])
    geocache = load_json(GEOCACHE, {})
    targets = [
        p for p in places if p.get("kind") == "outdoor" and not p.get("indoor_site")
    ]
    targets = [p for p in targets if geocache.get(p["slug"], {}).get("lat") is not None]

    today_env = None
    if len(sys.argv) > 1:
        today_env = sys.argv[1]
    today = date.fromisoformat(today_env) if today_env else datetime.now(KST).date()
    sat, sun = target_weekend(today)
    days = [sat.isoformat(), sun.isoformat()]
    print(f"날씨 갱신 기준일 {today} → 이번 주말 {days[0]} · {days[1]}, 장소 {len(targets)}곳")

    previous = load_json(OUT_FILE, {})

    result = {
        "fetched_at": iso_now(),
        "source": "Open-Meteo.com (forecast + air-quality)",
        "license": "Weather data by Open-Meteo.com (CC BY 4.0)",
        "timezone": "Asia/Seoul",
        "target_date": today.isoformat(),
        "weekend": {"saturday": days[0], "sunday": days[1]},
        "hours": HOURS,
        "places": {},
        "errors": [],
    }

    try:
        with httpx.Client(timeout=60.0) as client:
            for i, group in enumerate(_chunks(targets, BATCH)):
                coords = [(geocache[p["slug"]]["lat"], geocache[p["slug"]]["lon"]) for p in group]
                fc_list = fetch_forecast(client, coords)
                if len(fc_list) != len(group):
                    raise RuntimeError(f"예보 응답 개수 불일치: {len(fc_list)} != {len(group)}")
                aq_list = []
                try:
                    aq_list = fetch_air(client, coords)
                except Exception as exc:  # noqa: BLE001
                    result["errors"].append(f"air-quality: {type(exc).__name__}")
                if len(aq_list) != len(group):
                    aq_list = [None] * len(group)
                for p, fc, aq in zip(group, fc_list, aq_list):
                    g = geocache[p["slug"]]
                    entry = build_place_entry(p["name"], g["lat"], g["lon"], fc, aq, days)
                    result["places"][p["slug"]] = entry
    except Exception as exc:  # noqa: BLE001
        msg = f"Open-Meteo 요청 실패: {type(exc).__name__}: {exc}"
        print("경고:", msg)
        if previous.get("places"):
            print("직전 예보 파일을 그대로 둡니다.")
            return 0
        result["errors"].append(msg)

    # 이번에 받지 못한 장소는 직전 예보가 있으면 그대로 둔다(시각은 직전 것).
    for p in targets:
        if p["slug"] not in result["places"]:
            prev = (previous.get("places") or {}).get(p["slug"])
            if prev:
                result["places"][p["slug"]] = {**prev, "stale": True}
            else:
                g = geocache.get(p["slug"], {})
                result["places"][p["slug"]] = {
                    "name": p["name"],
                    "lat": g.get("lat"),
                    "lon": g.get("lon"),
                    "hourly": {},
                    "daily": {},
                    "status": "missing",
                }

    ok = sum(1 for v in result["places"].values() if v.get("status") == "ok")
    partial = sum(1 for v in result["places"].values() if v.get("status") == "partial")
    missing = sum(1 for v in result["places"].values() if v.get("status") == "missing")
    if ok + partial == 0:
        print("경고: 날씨를 받은 장소가 없습니다. 기존 파일을 유지합니다.")
        return 0

    OUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUT_FILE.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(
        f"날씨 저장 완료: 정상 {ok} · 대기질 없음 {partial} · 실패 {missing} / {len(targets)}곳 "
        f"· 파일 {OUT_FILE.relative_to(ROOT)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

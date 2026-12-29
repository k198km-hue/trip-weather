#!/usr/bin/env python3
"""「여행 전 날씨 확인하세요」 정적 사이트 생성기.

입력: data/snapshot/*.json (장소·카테고리 스냅샷) + data/weather.json (Open-Meteo 예보·대기질)
출력: dist/ — 정적 HTML, CSS, JS, OG 이미지(PNG), sitemap.xml, robots.txt, 404.html

- 브라우저는 어떤 API 키도 쓰지 않는다(비밀값 0). 판정 결과는 첫 HTML 안에 정적으로 들어 있다.
- 페이지: `/`, `/d/{날짜}/`, `/p/{장소}/`, `/c/{카테고리}/`, `/indoor/`, `/about/`, `404.html`
"""
from __future__ import annotations

import json
import shutil
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

import yaml
from jinja2 import Environment, FileSystemLoader, select_autoescape
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from pipeline.verdict import (  # noqa: E402
    COMPANIONS,
    COMPANION_BY_KEY,
    FAIL_LABEL,
    PASS_LABEL,
    SCALE_MAX,
    SCALE_MIN,
    SLOTS,
    UNKNOWN_LABEL,
    pm_grade,
    scale_position,
    verdict,
    weather_text,
    weather_window,
)

SITE_URL = "https://k198km-hue.github.io/trip-weather"
SITE_NAME = "여행 전 날씨 확인하세요"
SUBTITLE = (
    "이번 주말 여행지·나들이 명소 {n}곳, 실제 체감온도·강수확률·미세먼지로 "
    "'가도 좋음 / 겨울엔 무리'를 1초 만에 확인하세요."
)
SNAP = ROOT / "data" / "snapshot"
DATA = ROOT / "data"
TPL = ROOT / "templates"
STATIC = ROOT / "static"
DIST = ROOT / "dist"
KST = timezone(timedelta(hours=9))
WEEKDAYS = ["월", "화", "수", "목", "금", "토", "일"]
DOW_KO = ["월요일", "화요일", "수요일", "목요일", "금요일", "토요일", "일요일"]

DEFAULT_DAY = 0      # 토요일
DEFAULT_SLOT = 1     # 12시  (SLOTS[1])
DEFAULT_WHO = 1      # 아이와 (COMPANIONS[1])

EMPTY_WINDOW = {
    "apparent": None, "wind": None, "precip": None, "pm25": None,
    "temp": None, "code": None, "available": False, "pm25_missing": True, "hours": 0,
}


# --------------------------------------------------------------------------
# 읽기 도우미
# --------------------------------------------------------------------------
def load_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def js_json(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")


def fmt1(v) -> str:
    return "—" if v is None else f"{v:.1f}"


def ts_txt(iso) -> str:
    """'2026-12-29T11:40:08+09:00' → '2026-12-29 11:40 KST'."""
    if not iso:
        return "—"
    try:
        return iso[:16].replace("T", " ") + " KST"
    except Exception:
        return str(iso)


def reason_text(code: str, g: dict, comp: dict) -> str:
    """판정 사유 문장(화면·JS와 같은 형식)."""
    if code == "apparent":
        return f"체감 {g['apparent']:.1f}℃ — {comp['label']} 기준 {comp['apparent_lt']:g}℃ 미만"
    if code == "wind":
        return f"바람 {g['wind']:.1f}m/s — 기준 {comp['wind_ge']:g}m/s 이상"
    if code == "precip":
        return f"강수확률 {g['precip']:g}% — 기준 {comp['precip_ge']:g}% 이상"
    if code == "pm25":
        return f"미세먼지 PM2.5 {g['pm25']:.1f}㎍/㎥ — 기준 {comp['pm25_ge']:g}㎍/㎥ 이상 (나쁨 이상)"
    return code


def criteria_text(comp: dict) -> str:
    return (
        f"{comp['label']} 기준 — 체감 {comp['apparent_lt']:g}℃ 미만 · 바람 {comp['wind_ge']:g}m/s 이상 · "
        f"강수확률 {comp['precip_ge']:g}% 이상 · 미세먼지 PM2.5 {comp['pm25_ge']:g}㎍/㎥ 이상이면 겨울엔 무리"
    )


def load_verification() -> dict:
    """검색 등록 소유권 확인 값(있으면 <head>에 넣는다). 비어 있으면 아무것도 넣지 않는다."""
    v = load_json(ROOT / "config" / "verification.json", {}) or {}
    return {
        "google": (v.get("google") or "").strip(),
        "naver": (v.get("naver") or "").strip(),
    }


def build_model():
    meta = load_json(SNAP / "meta.json") or {}
    cats = load_json(SNAP / "categories.json") or {"outdoor": [], "indoor": []}
    places = load_json(SNAP / "places.json") or []
    weather = load_json(DATA / "weather.json") or {}
    geocache = load_json(DATA / "geocache.json") or {}
    config = yaml.safe_load((ROOT / "config" / "categories.yml").read_text(encoding="utf-8")) or {}

    short_names: dict[str, str] = {}
    for group in ("outdoor", "indoor"):
        for c in config.get(group, []) or []:
            short_names[c["key"]] = c.get("short") or c["key"]

    for group in ("outdoor", "indoor"):
        for c in cats.get(group, []):
            c["short"] = short_names.get(c["key"], c["name"])

    cat_by_key = {c["key"]: c for c in cats["outdoor"] + cats["indoor"]}

    wk = weather.get("weekend") or {}
    sat_s, sun_s = wk.get("saturday"), wk.get("sunday")
    days = []
    if sat_s and sun_s:
        for i, ds in enumerate([sat_s, sun_s]):
            dt = date.fromisoformat(ds)
            days.append({
                "date": ds,
                "dow": WEEKDAYS[dt.weekday()],
                "dow_long": DOW_KO[dt.weekday()],
                "md": f"{dt.month}/{dt.day}",
                "label": f"{dt.month}월 {dt.day}일 {DOW_KO[dt.weekday()]}",
                "short_label": f"{dt.month}월 {dt.day}일 {WEEKDAYS[dt.weekday()]}",
            })

    build_date_env = (sys.argv[1] if len(sys.argv) > 1 else None) or None
    today = date.fromisoformat(build_date_env) if build_date_env else datetime.now(KST).date()
    built_at = datetime.now(KST).strftime("%Y-%m-%d %H:%M KST")

    stale = False
    if days and today > date.fromisoformat(days[-1]["date"]):
        stale = True

    judged = [p for p in places if p.get("kind") == "outdoor" and not p.get("indoor_site")]
    indoor_sites = [p for p in places if p.get("kind") == "outdoor" and p.get("indoor_site")]
    indoor_places = [p for p in places if p.get("kind") == "indoor"]

    cat_order = {c["key"]: i for i, c in enumerate(cats["outdoor"])}

    place_views = []
    for p in judged:
        entry = (weather.get("places") or {}).get(p["slug"]) or {}
        hourly = entry.get("hourly") or {}
        g_list, v_list = [], []
        for d in days:
            for h in SLOTS:
                win = weather_window(hourly, d["date"], h) if hourly else dict(EMPTY_WINDOW)
                g_list.append({
                    "apparent": win["apparent"], "wind": win["wind"], "precip": win["precip"],
                    "pm25": win["pm25"], "code": win["code"], "avail": win["available"],
                    "pm_missing": win["pm25_missing"],
                })
                vv = {}
                for c in COMPANIONS:
                    vr = verdict(win, c["key"])
                    vv[c["key"]] = {"ok": vr["ok"], "reasons": [r["code"] for r in vr["reasons"]]}
                v_list.append(vv)

        ranks = sorted(p.get("ranks") or [], key=lambda r: (r.get("rank") is None, r.get("rank") or 999))
        rank_txt = " · ".join(
            f"{cat_by_key.get(r['category'], {}).get('short', r['category'])} {r['rank']}위" for r in ranks
        )
        best = min(ranks, key=lambda r: r.get("rank") or 999) if ranks else None
        geo = geocache.get(p["slug"], {})

        place_views.append({
            "slug": p["slug"],
            "name": p["name"],
            "ranks": ranks,
            "rank_txt": rank_txt,
            "cat": ranks[0]["category"] if ranks else "",
            "cat_name": cat_by_key.get(ranks[0]["category"], {}).get("name", "") if ranks else "",
            "cat_short": cat_by_key.get(ranks[0]["category"], {}).get("short", "") if ranks else "",
            "score": p.get("score"),
            "best_rank": best.get("rank") if best else None,
            "best_score": best.get("score") if best else p.get("score"),
            "lat": geo.get("lat"),
            "lon": geo.get("lon"),
            "previous_rank": p.get("previous_rank"),
            "gUrl": p.get("genrank_url"),
            "url": f"/p/{quote(p['slug'])}/",
            "g": g_list,
            "v": v_list,
            "status": entry.get("status") or "missing",
            "hourly": hourly,
            "daily": entry.get("daily") or {},
            "has_coords": geocache.get(p["slug"], {}).get("lat") is not None,
            "no_weather": all(not g["avail"] for g in g_list),
        })

    # 기본 상태(토 12시·아이와) 기준 정렬: 가도 좋음 먼저, 그다음 체감온도 높은 순
    def default_sort_key(pv):
        g = pv["g"][DEFAULT_DAY * 4 + DEFAULT_SLOT]
        v = pv["v"][DEFAULT_DAY * 4 + DEFAULT_SLOT]["child"]
        grp = 0 if v["ok"] is True else (1 if v["ok"] is False else 2)
        t = g["apparent"] if g["apparent"] is not None else -999
        return (grp, -t, cat_order.get(pv["cat"], 99), pv["ranks"][0]["rank"] if pv["ranks"] else 99)

    place_views.sort(key=default_sort_key)

    counts = []
    for i in range(len(days) * len(SLOTS)):
        row = []
        for c in COMPANIONS:
            p_ = f_ = u_ = 0
            for pv in place_views:
                v = pv["v"][i][c["key"]]
                if v["ok"] is True:
                    p_ += 1
                elif v["ok"] is False:
                    f_ += 1
                else:
                    u_ += 1
            row.append([p_, f_, u_])
        counts.append(row)

    model = {
        "meta": meta,
        "weather": weather,
        "cats": cats,
        "cat_by_key": cat_by_key,
        "days": days,
        "today": today,
        "stale": stale,
        "built_at": built_at,
        "judged": place_views,
        "indoor_sites": indoor_sites,
        "indoor_places": indoor_places,
        "counts": counts,
        "places_all": places,
        "verification": load_verification(),
    }
    return model


# --------------------------------------------------------------------------
# 기본 상태 행 데이터 (첫 HTML에 정적으로 들어가는 내용)
# --------------------------------------------------------------------------
def window_texts(g: dict) -> dict:
    return {
        "temp_txt": f"{g['apparent']:.1f}℃" if g["apparent"] is not None else "—",
        "wind_txt": f"{g['wind']:.1f}m/s" if g["wind"] is not None else "—",
        "precip_txt": f"{g['precip']:g}%" if g["precip"] is not None else "—",
        "pm_txt": (f"{pm_grade(g['pm25'])} {g['pm25']:.0f}" if g["pm25"] is not None else "확인 못 함"),
        "wx_txt": weather_text(g["code"]),
        "dot_pct": round(scale_position(g["apparent"]), 1) if g["apparent"] is not None else None,
    }


def default_rows(model):
    comp = COMPANIONS[DEFAULT_WHO]
    thr_pct = round(scale_position(comp["apparent_lt"]), 1)
    rows = []
    for pv in model["judged"]:
        i = DEFAULT_DAY * 4 + DEFAULT_SLOT
        g = pv["g"][i]
        v = pv["v"][i][comp["key"]]
        ok = v["ok"]
        texts = window_texts(g)
        reasons = [reason_text(code, g, comp) for code in v["reasons"]]
        rows.append({
            **pv,
            "g_now": g,
            "v_now": v,
            "ok": ok,
            "group": "pass" if ok is True else ("fail" if ok is False else "unknown"),
            "label": PASS_LABEL if ok is True else (FAIL_LABEL if ok is False else UNKNOWN_LABEL),
            "reasons": reasons,
            "thr_pct": thr_pct,
            "thr_label": f"{comp['label']} 기준 {comp['apparent_lt']:g}℃",
            "score_txt": f"{pv['best_score']:.1f}" if pv.get("best_score") is not None else "—",
            **texts,
            "pm_missing": bool(g["pm_missing"]),
        })
    return rows


def row_view(pv, i, comp):
    """한 상태(날짜·시간·동반) 기준의 행 표시값."""
    g = pv["g"][i]
    v = pv["v"][i][comp["key"]]
    ok = v["ok"]
    texts = window_texts(g)
    return {
        **pv,
        "g_now": g,
        "v_now": v,
        "ok": ok,
        "group": "pass" if ok is True else ("fail" if ok is False else "unknown"),
        "label": PASS_LABEL if ok is True else (FAIL_LABEL if ok is False else UNKNOWN_LABEL),
        "reasons": [reason_text(code, g, comp) for code in v["reasons"]],
        "thr_pct": round(scale_position(comp["apparent_lt"]), 1),
        "thr_label": f"{comp['label']} 기준 {comp['apparent_lt']:g}℃",
        "score_txt": f"{pv['best_score']:.1f}" if pv.get("best_score") is not None else "—",
        **texts,
        "pm_missing": bool(g["pm_missing"]),
    }


def top_pass_rows(rows, n=3):
    """기본 상태에서 가도 좋음 판정을 받은 곳 가운데 체감온도가 높은 순 n곳."""
    passes = [r for r in rows if r["ok"] is True]
    passes.sort(key=lambda r: (-(r["g_now"]["apparent"] if r["g_now"]["apparent"] is not None else -999), r.get("best_rank") or 99))
    return passes[:n]


# --------------------------------------------------------------------------
# 페이지에 넣는 JSON (홈·날짜 페이지의 상태 전환용)
# --------------------------------------------------------------------------
def public_places_json(model):
    out = []
    for pv in model["judged"]:
        out.append({
            "slug": pv["slug"],
            "name": pv["name"],
            "url": pv["url"],
            "rankTxt": pv["rank_txt"],
            "rank": pv.get("best_rank") or 5,
            "score": pv.get("best_score"),
            "lat": pv.get("lat"),
            "lon": pv.get("lon"),
            "gUrl": pv["gUrl"],
            "g": [[g["apparent"], g["wind"], g["precip"], g["pm25"], g["code"]] for g in pv["g"]],
            "v": [
                {k: [1 if vv[k]["ok"] is True else (0 if vv[k]["ok"] is False else -1), vv[k]["reasons"]] for k in ("solo", "child", "elder")}
                for vv in pv["v"]
            ],
        })
    return {
        "weekStart": model["meta"].get("week_start"),
        "weekLabel": model["meta"].get("week_label"),
        "fetchedAt": model["weather"].get("fetched_at"),
        "days": [{"date": d["date"], "dow": d["dow"], "md": d["md"], "label": d["label"], "shortLabel": d["short_label"]} for d in model["days"]],
        "slots": SLOTS,
        "companions": [
            {"key": c["key"], "label": c["label"], "t": c["apparent_lt"], "w": c["wind_ge"], "p": c["precip_ge"], "pm": c["pm25_ge"]}
            for c in COMPANIONS
        ],
        "counts": model["counts"],
        "places": out,
    }


# --------------------------------------------------------------------------
# OG 이미지 (1200×630)
# --------------------------------------------------------------------------
FONT_CANDIDATES = [
    ROOT / "static" / "fonts" / "NotoSansCJKkr-Regular.ttf",
    Path("/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.ttf"),
    Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
    Path("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc"),
    Path("/usr/share/fonts/truetype/unfonts-core/UnDotum.ttf"),
]
_font_path = None
for _p in FONT_CANDIDATES:
    if _p.exists():
        _font_path = _p
        break


def get_font(size: int):
    if _font_path is None:
        return ImageFont.load_default()
    try:
        return ImageFont.truetype(str(_font_path), size)
    except Exception:
        try:
            return ImageFont.truetype(str(_font_path), size, index=1)
        except Exception:
            return ImageFont.load_default()


def wrap_text(draw, text, font, max_width):
    lines, cur = [], ""
    for ch in text:
        if ch == "\n":
            lines.append(cur)
            cur = ""
            continue
        if draw.textlength(cur + ch, font=font) <= max_width:
            cur += ch
        else:
            lines.append(cur)
            cur = ch
    if cur:
        lines.append(cur)
    return lines


def make_og(path: Path, title: str, subtitle: str = "", kicker: str = ""):
    W, H = 1200, 630
    paper = (246, 247, 245)
    ink = (21, 33, 43)
    line = (199, 208, 213)
    muted = (91, 106, 117)
    red = (192, 57, 43)

    img = Image.new("RGB", (W, H), paper)
    d = ImageDraw.Draw(img)

    d.rectangle([72, 56, W - 72, 58], fill=ink)
    d.line([72, H - 104, W - 72, H - 104], fill=line, width=2)

    f_kick = get_font(26)
    f_title = get_font(64)
    f_sub = get_font(30)
    f_small = get_font(26)

    if kicker:
        d.text((72, 84), kicker, font=f_kick, fill=muted)

    y = 150
    for ln in wrap_text(d, title, f_title, W - 144)[:3]:
        d.text((72, y), ln, font=f_title, fill=ink, stroke_width=1, stroke_fill=ink)
        y += 82

    if subtitle:
        y += 14
        for ln in wrap_text(d, subtitle, f_sub, W - 144)[:2]:
            d.text((72, y), ln, font=f_sub, fill=muted)
            y += 42

    gy = H - 138
    d.line([72, gy, W - 72, gy], fill=ink, width=2)
    for t in [-20, -10, 0, 10, 20, 30]:
        x = 72 + (W - 144) * (t - SCALE_MIN) / (SCALE_MAX - SCALE_MIN)
        d.line([x, gy - 8, x, gy + 8], fill=ink, width=2)
        d.text((x + 6, gy + 2), f"{t}℃", font=get_font(20), fill=muted)
    thr = 72 + (W - 144) * (COMPANIONS[DEFAULT_WHO]["apparent_lt"] - SCALE_MIN) / (SCALE_MAX - SCALE_MIN)
    d.line([thr, gy - 26, thr, gy + 12], fill=red, width=3)

    d.text((72, H - 76), "Open-Meteo.com · GenRank.com · © OpenStreetMap contributors", font=f_small, fill=ink)

    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, "PNG", optimize=True)


# --------------------------------------------------------------------------
# 렌더링
# --------------------------------------------------------------------------
def write(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def build():
    model = build_model()
    meta = model["meta"]
    days = model["days"]
    cats = model["cats"]
    weather = model["weather"]
    verification = model["verification"]

    if DIST.exists():
        shutil.rmtree(DIST)
    DIST.mkdir(parents=True)

    for item in STATIC.rglob("*"):
        if item.is_file():
            dest = DIST / "static" / item.relative_to(STATIC)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, dest)

    env = Environment(
        loader=FileSystemLoader(str(TPL)),
        autoescape=select_autoescape(["html", "xml"]),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.filters["g"] = lambda v: ("%g" % v) if v is not None else "—"

    def render(template_name: str, out_path: Path, depth: int, root_override: str | None = None, **ctx):
        root = root_override or (("../" * depth) if depth else "./")
        base = {
            "root": root,
            "site_url": SITE_URL,
            "site_name": SITE_NAME,
            "snap": meta,
            "weather": weather,
            "fetched_txt": ts_txt(weather.get("fetched_at")),
            "days": days,
            "built_at": model["built_at"],
            "stale": model["stale"],
            "judged_total": len(model["judged"]),
            "companions": COMPANIONS,
            "slots": SLOTS,
            "default_day": DEFAULT_DAY,
            "default_slot": DEFAULT_SLOT,
            "default_who": DEFAULT_WHO,
            "criteria_default": criteria_text(COMPANIONS[DEFAULT_WHO]),
            "cat_by_key": model["cat_by_key"],
            "counts": model["counts"],
            "verify_google": verification["google"],
            "verify_naver": verification["naver"],
        }
        base.update(ctx)
        html = env.get_template(template_name).render(**base)
        write(out_path, html)
        return html

    # ---------- OG 이미지 ----------
    og_dir = DIST / "og"
    og_dir.mkdir(parents=True, exist_ok=True)
    week_kicker = f"GenRank.com {meta.get('week_start')} 주 기준 · Open-Meteo 예보"

    dp, df, du = model["counts"][DEFAULT_DAY * 4 + DEFAULT_SLOT][DEFAULT_WHO]
    d0, d1 = (days[0], days[1]) if len(days) == 2 else (None, None)
    weekend_txt = f"{d0['short_label']}·{d1['short_label']}" if d0 else "이번 주말"

    make_og(
        og_dir / "home.png",
        SITE_NAME,
        f"이번 주말 여행지·나들이 {len(model['judged'])}곳 · {weekend_txt} 가도 좋음 {dp}곳",
        "이번 주말 나들이 날씨",
    )

    # ---------- 홈 ----------
    rows_default = default_rows(model)
    top3 = top_pass_rows(rows_default, 3)
    public = public_places_json(model)
    home_desc = SUBTITLE.format(n=len(model["judged"]))
    render(
        "index.html",
        DIST / "index.html",
        depth=0,
        page_title=f"여행 전 날씨 확인하세요 — 이번 주말 여행지·나들이 {len(model['judged'])}곳 날씨 판정",
        page_description=home_desc,
        canonical=f"{SITE_URL}/",
        og_image="og/home.png",
        rows=rows_default,
        top3=top3,
        counts_default={"pass": dp, "fail": df, "unknown": du},
        data_json=js_json(public),
        home=True,
    )

    # ---------- 날짜 페이지 ----------
    for di, d in enumerate(days):
        p_, f_, u_ = model["counts"][di * 4 + DEFAULT_SLOT][DEFAULT_WHO]
        make_og(
            og_dir / f"day-{d['date']}.png",
            f"{d['label']} 나들이 날씨",
            f"여행지·나들이 {len(model['judged'])}곳 중 {p_}곳 가도 좋음 ({d['md']} 12시·아이와)",
            week_kicker,
        )
        comp = COMPANIONS[DEFAULT_WHO]
        day_rows = [row_view(pv, di * 4 + DEFAULT_SLOT, comp) for pv in model["judged"]]
        day_rows.sort(key=lambda r: (0 if r["group"] == "pass" else (1 if r["group"] == "fail" else 2),
                                     -(r["g_now"]["apparent"] if r["g_now"]["apparent"] is not None else -999)))
        render(
            "day.html",
            DIST / "d" / d["date"] / "index.html",
            depth=2,
            page_title=f"{d['label']} 나들이 날씨 — 여행 전 날씨 확인하세요",
            page_description=(
                f"{d['label']} 여행지·나들이 명소 {len(model['judged'])}곳 중 {p_}곳 가도 좋음, {f_}곳 겨울엔 무리. "
                f"체감온도·강수확률·미세먼지로 확인. 출처: Open-Meteo.com · GenRank.com"
            ),
            canonical=f"{SITE_URL}/d/{d['date']}/",
            og_image=f"og/day-{d['date']}.png",
            day=d,
            day_index=di,
            rows=day_rows,
            counts_day={"pass": p_, "fail": f_, "unknown": u_},
            data_json=js_json(public),
        )

    # ---------- 장소 페이지 ----------
    for idx, pv in enumerate(model["judged"]):
        i0 = DEFAULT_DAY * 4 + DEFAULT_SLOT
        g0 = pv["g"][i0]
        v0 = pv["v"][i0][COMPANIONS[DEFAULT_WHO]["key"]]
        comp0 = COMPANIONS[DEFAULT_WHO]
        p_label = PASS_LABEL if v0["ok"] is True else (FAIL_LABEL if v0["ok"] is False else UNKNOWN_LABEL)
        og_name = f"place-{idx + 1:02d}.png"
        make_og(
            og_dir / og_name,
            pv["name"],
            f"{pv['rank_txt']} · {days[DEFAULT_DAY]['md']} 12시 아이와: {p_label}",
            week_kicker,
        )
        place_json = {
            "slug": pv["slug"], "name": pv["name"], "url": pv["url"],
            "rankTxt": pv["rank_txt"], "gUrl": pv["gUrl"],
            "rank": pv.get("best_rank") or 5, "score": pv.get("best_score"),
            "g": [[g["apparent"], g["wind"], g["precip"], g["pm25"], g["code"]] for g in pv["g"]],
            "v": [
                {k: [1 if vv[k]["ok"] is True else (0 if vv[k]["ok"] is False else -1), vv[k]["reasons"]] for k in ("solo", "child", "elder")}
                for vv in pv["v"]
            ],
        }
        cat_keys = [r["category"] for r in pv["ranks"]]
        siblings = [o for o in model["judged"] if o["slug"] != pv["slug"] and o["cat"] in cat_keys][:5]

        ics_txt = make_ics(
            pv["name"], pv["slug"], days[DEFAULT_DAY]["date"], SLOTS[DEFAULT_SLOT],
            comp0["label"], p_label, g0, meta, SITE_URL + pv["url"],
            f"{pv['rank_txt']} ({meta.get('week_start')} 주 기준)",
        )
        write(DIST / "p" / pv["slug"] / "weather.ics", ics_txt)

        tables = []
        for di, d in enumerate(days):
            trows = []
            for si, h in enumerate(SLOTS):
                gi = di * 4 + si
                g = pv["g"][gi]
                vv = {}
                for ckey in ("solo", "child", "elder"):
                    v = pv["v"][gi][ckey]
                    vv[ckey] = {
                        "ok": v["ok"],
                        "label": PASS_LABEL if v["ok"] is True else (FAIL_LABEL if v["ok"] is False else UNKNOWN_LABEL),
                        "reasons": [reason_text(code, g, COMPANION_BY_KEY[ckey]) for code in v["reasons"]],
                    }
                trows.append({"hour": h, **window_texts(g), "v": vv})
            tables.append({"day": d, "rows": trows})

        shared_json = js_json({
            "weekStart": meta.get("week_start"), "weekLabel": meta.get("week_label"),
            "fetchedAt": weather.get("fetched_at"),
            "days": public["days"], "slots": SLOTS, "companions": public["companions"],
            "counts": model["counts"],
        })

        render(
            "place.html",
            DIST / "p" / pv["slug"] / "index.html",
            depth=2,
            page_title=f"{pv['name']} — {pv['rank_txt']} · 이번 주말 날씨 판정 | 여행 전 날씨 확인하세요",
            page_description=(
                f"{pv['name']} {pv['rank_txt']} (GenRank.com {meta.get('week_start')} 주 기준). "
                f"{days[DEFAULT_DAY]['short_label']} 12시 아이와 기준: {p_label}. "
                f"체감온도·강수확률·미세먼지로 확인. 출처: Open-Meteo.com · GenRank.com"
            ),
            canonical=f"{SITE_URL}/p/{quote(pv['slug'])}/",
            og_image=f"og/{og_name}",
            place=pv,
            place_json=js_json(place_json),
            shared_json=shared_json,
            tables=tables,
            default_label=p_label,
            default_ok=v0["ok"],
            default_reasons=[reason_text(code, g0, comp0) for code in v0["reasons"]],
            default_texts=window_texts(g0),
            default_thr_pct=round(scale_position(comp0["apparent_lt"]), 1),
            default_thr_label=f"{comp0['label']} 기준 {comp0['apparent_lt']:g}℃",
            siblings=siblings,
            week_kicker=week_kicker,
        )

    # ---------- 카테고리 페이지 ----------
    for kind in ("outdoor", "indoor"):
        for ci, c in enumerate(cats[kind]):
            key = c["key"]
            cat_places = []
            if kind == "outdoor":
                judged_by_slug = {pv["slug"]: pv for pv in model["judged"]}
                found = []
                for p in model["places_all"]:
                    if p.get("kind") != "outdoor":
                        continue
                    for r in p.get("ranks") or []:
                        if r["category"] == key and r.get("rank") is not None:
                            found.append((r["rank"], p, r))
                found.sort(key=lambda x: x[0])
                for rank, p, r in found:
                    pv = judged_by_slug.get(p["slug"])
                    if pv is None:
                        cat_places.append({
                            "rank": rank, "name": p["name"], "slug": p["slug"], "url": "",
                            "ext_url": p.get("genrank_url"),
                            "score": r.get("score"), "previous_rank": r.get("previous_rank"),
                            "gUrl": p.get("genrank_url"), "ok": None, "label": "실내 시설 · 판정 제외",
                            "temp_txt": "",
                        })
                        continue
                    i0 = DEFAULT_DAY * 4 + DEFAULT_SLOT
                    g0 = pv["g"][i0]
                    v0 = pv["v"][i0][COMPANIONS[DEFAULT_WHO]["key"]]
                    cat_places.append({
                        "rank": rank, "name": pv["name"], "slug": pv["slug"], "url": pv["url"],
                        "ext_url": None,
                        "score": r.get("score"), "previous_rank": r.get("previous_rank"),
                        "gUrl": pv["gUrl"], "ok": v0["ok"],
                        "label": PASS_LABEL if v0["ok"] is True else (FAIL_LABEL if v0["ok"] is False else UNKNOWN_LABEL),
                        "temp_txt": window_texts(g0)["temp_txt"],
                    })
            else:
                for p in model["indoor_places"]:
                    for r in p.get("ranks") or []:
                        if r["category"] == key and r.get("rank") is not None:
                            cat_places.append({
                                "rank": r["rank"], "name": p["name"], "slug": p["slug"],
                                "url": p.get("genrank_url"), "score": r.get("score"),
                                "previous_rank": r.get("previous_rank"), "gUrl": p.get("genrank_url"),
                                "ok": None, "label": "", "temp_txt": "",
                            })
                cat_places.sort(key=lambda x: x["rank"])

            og_name = f"cat-{key}.png"
            make_og(
                og_dir / og_name,
                f"{c['name']} — 이번 주말 날씨",
                f"{kind == 'outdoor' and '이번 주말 날씨 판정' or '실내 대안'} · 상위 {len(cat_places)}곳",
                week_kicker,
            )
            render(
                "category.html",
                DIST / "c" / key / "index.html",
                depth=2,
                page_title=f"{c['name']} — 이번 주말 날씨 판정 | 여행 전 날씨 확인하세요",
                page_description=(
                    f"GenRank.com {meta.get('week_start')} 주 기준 {c['name']} 인기 명소 상위 {len(cat_places)}곳"
                    + ("과 이번 주말 날씨 판정." if kind == "outdoor" else " 실내 대안.")
                    + " 출처: Open-Meteo.com · GenRank.com"
                ),
                canonical=f"{SITE_URL}/c/{key}/",
                og_image=f"og/{og_name}",
                cat=c,
                kind=kind,
                cat_places=cat_places,
            )

    # ---------- 실내 대안 ----------
    indoor_cats = []
    for c in cats["indoor"]:
        key = c["key"]
        members = []
        for p in model["indoor_places"]:
            for r in p.get("ranks") or []:
                if r["category"] == key and r.get("rank") is not None:
                    members.append({"rank": r["rank"], "name": p["name"], "score": r.get("score"),
                                    "gUrl": p.get("genrank_url"), "previous_rank": r.get("previous_rank")})
        members.sort(key=lambda x: x["rank"])
        indoor_cats.append({"cat": c, "members": members})
    make_og(
        og_dir / "indoor.png",
        "실내 대안 — 비·추위·미세먼지 나쁜 날",
        f"박물관·온천·카페 · {len(indoor_cats)}개 카테고리",
        week_kicker,
    )
    render(
        "indoor.html",
        DIST / "indoor" / "index.html",
        depth=1,
        page_title="실내 대안 — 비·추위·미세먼지 나쁜 날 갈 곳 | 여행 전 날씨 확인하세요",
        page_description=(
            f"비·추위·미세먼지가 나쁜 날 갈 실내 대안. GenRank.com {meta.get('week_start')} 주 기준 "
            f"박물관·문화 명소, 사우나·목욕 시설, 카페 인기 순위와 아쿠아리움. 출처: Open-Meteo.com · GenRank.com"
        ),
        canonical=f"{SITE_URL}/indoor/",
        og_image="og/indoor.png",
        indoor_cats=indoor_cats,
        indoor_sites=model["indoor_sites"],
    )

    # ---------- about ----------
    make_og(
        og_dir / "about.png",
        "이용 안내와 기준 · 데이터 출처",
        "판정 기준 · 데이터 출처 · 갱신 때 · 한계",
        week_kicker,
    )
    render(
        "about.html",
        DIST / "about" / "index.html",
        depth=1,
        page_title="기준과 한계 — 여행 전 날씨 확인하세요",
        page_description=(
            "판정 기준(체감·바람·강수·미세먼지 임계값), 데이터 출처(Open-Meteo.com, GenRank.com, "
            "OpenStreetMap contributors), 다시 갱신되는 때, 한계."
        ),
        canonical=f"{SITE_URL}/about/",
        og_image="og/about.png",
        criteria=[criteria_text(c) for c in COMPANIONS],
        place_total=len(model["judged"]),
        counts_default={"pass": dp, "fail": df, "unknown": du},
    )

    # ---------- 404 ----------
    make_og(og_dir / "404.png", "찾는 페이지가 없습니다", SITE_NAME, week_kicker)
    render(
        "404.html",
        DIST / "404.html",
        depth=0,
        root_override="/trip-weather/",
        page_title="찾는 페이지가 없습니다 — 여행 전 날씨 확인하세요",
        page_description="찾는 페이지가 없습니다. 이번 주말 여행지·나들이 날씨 판정으로 돌아가세요.",
        canonical=f"{SITE_URL}/404.html",
        og_image="og/404.png",
        noindex=True,
    )

    # ---------- 주간 재확인 알림 .ics (매주 금요일 18:00 반복) ----------
    write(DIST / "weekly-friday.ics", make_weekly_ics(model["today"], SITE_URL + "/"))

    # ---------- robots.txt / sitemap.xml ----------
    write(DIST / "robots.txt", f"User-agent: *\nAllow: /\n\nSitemap: {SITE_URL}/sitemap.xml\n")

    urls = [f"{SITE_URL}/", f"{SITE_URL}/indoor/", f"{SITE_URL}/about/"]
    urls += [f"{SITE_URL}/d/{d['date']}/" for d in days]
    urls += [f"{SITE_URL}/p/{quote(pv['slug'])}/" for pv in model["judged"]]
    urls += [f"{SITE_URL}/c/{c['key']}/" for c in cats["outdoor"] + cats["indoor"]]
    lastmod = model["today"].isoformat()
    sm = ['<?xml version="1.0" encoding="UTF-8"?>', '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for u in urls:
        sm.append(f"  <url><loc>{u}</loc><lastmod>{lastmod}</lastmod></url>")
    sm.append("</urlset>")
    write(DIST / "sitemap.xml", "\n".join(sm) + "\n")

    print(f"빌드 완료: 페이지 {len(urls)}개 · OG 이미지 {len(list(og_dir.glob('*.png')))}개 → {DIST}")
    return 0


def make_ics(name: str, slug: str, day: str, hour: int, who_label: str, label: str,
             g: dict, meta: dict, url: str, rank_txt: str) -> str:
    """1시간 일정 .ics 문자열(CRLF)."""
    dt = date.fromisoformat(day)
    start = f"{dt.strftime('%Y%m%d')}T{hour:02d}0000"
    end = f"{dt.strftime('%Y%m%d')}T{hour + 1:02d}0000"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    temp = "체감 —" if g.get("apparent") is None else f"체감 {g['apparent']:.1f}℃"
    desc = (
        f"{who_label} · {label} ({temp}). "
        f"{rank_txt} ({meta.get('week_start')} 주 기준). 출처: Open-Meteo.com · GenRank.com"
    )
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//여행 전 날씨 확인하세요//trip-weather//KO",
        "CALSCALE:GREGORIAN",
        "BEGIN:VEVENT",
        f"UID:{start}-{slug}@trip-weather",
        f"DTSTAMP:{stamp}",
        f"DTSTART;TZID=Asia/Seoul:{start}",
        f"DTEND;TZID=Asia/Seoul:{end}",
        f"SUMMARY:주말 나들이 날씨 — {name}",
        f"LOCATION:{name}",
        f"DESCRIPTION:{desc}",
        f"URL:{url}",
        "END:VEVENT",
        "END:VCALENDAR",
    ]
    return "\r\n".join(fold_ics_line(ln) for ln in lines) + "\r\n"


def make_weekly_ics(today: date, url: str) -> str:
    """매주 금요일 18:00(KST)에 반복되는 ‘이번 주말 날씨 재확인’ 알림 일정 .ics."""
    ahead = (4 - today.weekday()) % 7
    first = today + timedelta(days=ahead)
    start = f"{first.strftime('%Y%m%d')}T180000"
    end = f"{first.strftime('%Y%m%d')}T181500"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//여행 전 날씨 확인하세요//trip-weather//KO",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "BEGIN:VEVENT",
        "UID:weekly-friday@trip-weather",
        f"DTSTAMP:{stamp}",
        f"DTSTART;TZID=Asia/Seoul:{start}",
        f"DTEND;TZID=Asia/Seoul:{end}",
        "RRULE:FREQ=WEEKLY;BYDAY=FR",
        "SUMMARY:이번 주말 날씨 재확인 — 여행 전 날씨 확인하세요",
        "DESCRIPTION:이번 주말 여행지·나들이 날씨를 다시 확인하세요. 예보는 매일 05:30 갱신. 출처: Open-Meteo.com · GenRank.com",
        f"URL:{url}",
        "BEGIN:VALARM",
        "ACTION:DISPLAY",
        "DESCRIPTION:이번 주말 날씨 재확인 — 여행 전 날씨 확인하세요",
        "TRIGGER:PT0M",
        "END:VALARM",
        "END:VEVENT",
        "END:VCALENDAR",
    ]
    return "\r\n".join(fold_ics_line(ln) for ln in lines) + "\r\n"


def fold_ics_line(line: str, limit: int = 74) -> str:
    """RFC 5545 줄 접기(UTF-8 바이트 75 이내, 이어지는 줄은 공백으로 시작)."""
    b = line.encode("utf-8")
    if len(b) <= limit:
        return line
    parts, cur, cur_len = [], "", 0
    for ch in line:
        cl = len(ch.encode("utf-8"))
        if cur_len + cl > limit:
            parts.append(cur)
            cur = " " + ch
            cur_len = 1 + cl
        else:
            cur += ch
            cur_len += cl
    if cur:
        parts.append(cur)
    return "\r\n".join(parts)


if __name__ == "__main__":
    raise SystemExit(build())

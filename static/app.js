/* 「여행 전 날씨 확인하세요」 — 정적 페이지의 상태 전환 스크립트.
   서버(HTML)가 기본 상태(토 12시 · 아이와)를 이미 그려 두었고, 이 스크립트는 날짜/시간/동반을
   바꿀 때 같은 데이터(첫 HTML 안에 들어 있는 JSON)로 표·눈금·TOP 3·문구를 다시 그린다.
   - 내가 정한 곳: localStorage(tripweather_saved)
   - 행별 .ics 저장: 지금 설정 그대로 Blob 다운로드
   - 이번 주말 예보 지금 다시 확인: Open-Meteo를 브라우저에서 다시 불러 갱신 (로딩·느린 응답·오류/다시 시도) */
(function () {
  "use strict";

  var D = window.__TRIPWEATHER__;
  if (!D) return;

  var SCALE_MIN = -20, SCALE_MAX = 30;
  var PASS_LABEL = "가도 좋음", FAIL_LABEL = "겨울엔 무리", UNKNOWN_LABEL = "날씨 확인 못 함";
  var PLACE = window.__PLACE__ || null;
  var FIXED_DAY = (typeof window.__TRIPWEATHER_DAY__ === "number") ? window.__TRIPWEATHER_DAY__ : null;
  var ROOT = document.body.getAttribute("data-root") || "./";
  var SAVED_KEY = "tripweather_saved";
  var SLOW_MS = 5000, TIMEOUT_MS = 15000, LIVE_BATCH = 20;

  var bySlug = {};
  (D.places || []).forEach(function (p) { bySlug[p.slug] = p; });
  if (PLACE) bySlug[PLACE.slug] = PLACE;

  var COMP = D.companions || [];
  var WHO_IDX = {};
  COMP.forEach(function (c, i) { WHO_IDX[c.key] = i; });
  var SLOTS = D.slots || [10, 12, 14, 16];

  var state = { day: FIXED_DAY === null ? 0 : FIXED_DAY, slot: 1, who: 1 };

  // ── 저장값·주소 읽기 ────────────────────────────────────────────
  function readJSON(key) {
    try { return JSON.parse(window.localStorage.getItem(key) || "null"); } catch (e) { return null; }
  }
  function writeJSON(key, val) {
    try { window.localStorage.setItem(key, JSON.stringify(val)); } catch (e) {}
  }
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = text;
    return e;
  }

  function initState() {
    var pref = readJSON("tripweather_pref") || {};
    if (FIXED_DAY === null && typeof pref.day === "number" && pref.day >= 0 && pref.day < D.days.length) {
      state.day = pref.day;
    }
    if (typeof pref.who === "string" && pref.who in WHO_IDX) state.who = WHO_IDX[pref.who];
    if (typeof pref.hour === "number") {
      var si = SLOTS.indexOf(pref.hour);
      if (si >= 0) state.slot = si;
    }
    var sp;
    try { sp = new URLSearchParams(window.location.search); } catch (e) { sp = null; }
    if (sp) {
      var qd = sp.get("d"), qh = sp.get("h"), qw = sp.get("w");
      if (FIXED_DAY === null && qd !== null) {
        var di = parseInt(qd, 10);
        if (!isNaN(di) && di >= 0 && di < D.days.length) state.day = di;
      }
      if (qh !== null) {
        var hi = SLOTS.indexOf(parseInt(qh, 10));
        if (hi >= 0) state.slot = hi;
      }
      if (qw !== null && qw in WHO_IDX) state.who = WHO_IDX[qw];
    }
  }

  // ── 도우미 ─────────────────────────────────────────────────────
  function pct(v) {
    if (v === null || v === undefined) return null;
    var x = (v - SCALE_MIN) / (SCALE_MAX - SCALE_MIN) * 100;
    return Math.max(0, Math.min(100, x));
  }
  function f1(v) { return (v === null || v === undefined) ? "—" : Number(v).toFixed(1); }
  function pmGrade(pm) {
    if (pm === null || pm === undefined) return null;
    if (pm <= 15) return "좋음";
    if (pm <= 35) return "보통";
    if (pm <= 75) return "나쁨";
    return "매우나쁨";
  }
  function pmText(pm) {
    if (pm === null || pm === undefined) return "확인 못 함";
    return pmGrade(pm) + " " + Math.round(pm);
  }
  function okNum(v) { return v && v[0] === 1 ? 1 : (v && v[0] === 0 ? 0 : -1); }
  function groupOf(n) { return n === 1 ? "pass" : (n === 0 ? "fail" : "unknown"); }
  function labelOf(n) { return n === 1 ? PASS_LABEL : (n === 0 ? FAIL_LABEL : UNKNOWN_LABEL); }
  function reasonText(code, g, comp) {
    if (code === "apparent") return "체감 " + f1(g[0]) + "℃ — " + comp.label + " 기준 " + comp.t + "℃ 미만";
    if (code === "wind") return "바람 " + f1(g[1]) + "m/s — 기준 " + comp.w + "m/s 이상";
    if (code === "precip") return "강수확률 " + g[2] + "% — 기준 " + comp.p + "% 이상";
    if (code === "pm25") return "미세먼지 PM2.5 " + f1(g[3]) + "㎍/㎥ — 기준 " + comp.pm + "㎍/㎥ 이상 (나쁨 이상)";
    return code;
  }
  function criteriaText(comp) {
    return comp.label + " 기준 — 체감 " + comp.t + "℃ 미만 · 바람 " + comp.w + "m/s 이상 · 강수확률 " +
      comp.p + "% 이상 · 미세먼지 PM2.5 " + comp.pm + "㎍/㎥ 이상이면 겨울엔 무리";
  }
  function comboIndex() { return state.day * SLOTS.length + state.slot; }

  // ── 홈·날짜 페이지: 장부 다시 그리기 ───────────────────────────
  function applyLedger() {
    var tbody = document.getElementById("ledger-body");
    if (!tbody) return;
    var comp = COMP[state.who];
    var ci = comboIndex();
    var thr = pct(comp.t);
    var rows = Array.prototype.slice.call(tbody.querySelectorAll("tr.lrow"));

    rows.forEach(function (row) {
      var p = bySlug[row.dataset.slug];
      if (!p) return;
      var g = p.g[ci];          // [apparent, wind, precip, pm25, code]
      var v = p.v[ci][comp.key]; // [okNum, codes]
      var n = okNum(v);

      row.dataset.group = groupOf(n);
      row.dataset.temp = (g[0] === null || g[0] === undefined) ? "-999" : String(g[0]);
      row.className = "lrow " + groupOf(n);

      var tempEl = row.querySelector(".c-temp .n");
      var windEl = row.querySelector(".c-wind .n");
      var precEl = row.querySelector(".c-precip .n");
      var pmEl = row.querySelector(".c-pm .n");
      if (tempEl) tempEl.textContent = (g[0] === null || g[0] === undefined) ? "—" : f1(g[0]) + "℃";
      if (windEl) windEl.textContent = (g[1] === null || g[1] === undefined) ? "—" : f1(g[1]) + "m/s";
      if (precEl) precEl.textContent = (g[2] === null || g[2] === undefined) ? "—" : String(g[2]) + "%";
      if (pmEl) pmEl.textContent = pmText(g[3]);

      var badge = row.querySelector(".c-verdict .badge");
      if (badge) { badge.className = "badge " + groupOf(n); badge.textContent = labelOf(n); }
      var why = row.querySelector(".c-verdict .why");
      if (why) {
        var txt = (v[1] || []).map(function (code) { return reasonText(code, g, comp); }).join(" · ");
        why.textContent = txt || (n === 1 ? "기준 안" : "");
        why.title = txt;
      }

      var gauge = row.querySelector(".mgauge");
      if (gauge) {
        var dot = gauge.querySelector(".mg-dot");
        var zone = gauge.querySelector(".mg-zone");
        var tline = gauge.querySelector(".mg-thr");
        if (zone) zone.style.width = thr + "%";
        if (tline) tline.style.left = thr + "%";
        var dp = pct(g[0]);
        if (dot) {
          if (dp === null) { dot.style.display = "none"; }
          else { dot.style.display = ""; dot.style.left = dp + "%"; }
        }
        gauge.setAttribute("aria-label", p.name + " 체감 " + ((g[0] === null || g[0] === undefined) ? "—" : f1(g[0]) + "℃") + ", " + comp.label + " 기준 " + comp.t + "℃");
      }
    });

    // 가도 좋음 → 겨울엔 무리 → 확인 못 함, 각 묶음 안에서는 체감 높은 순
    var order = { pass: 0, fail: 1, unknown: 2 };
    rows.sort(function (a, b) {
      var ga = order[a.dataset.group], gb = order[b.dataset.group];
      if (ga !== gb) return ga - gb;
      return parseFloat(b.dataset.temp) - parseFloat(a.dataset.temp);
    });
    rows.forEach(function (r) { tbody.appendChild(r); });

    // 숫자·기준 문구
    var c = (D.counts && D.counts[ci] && D.counts[ci][state.who]) || [0, 0, 0];
    var ep = document.getElementById("cnt-pass"), ef = document.getElementById("cnt-fail"),
        eu = document.getElementById("cnt-unk"), euw = document.getElementById("cnt-unk-wrap");
    if (ep) ep.textContent = c[0];
    if (ef) ef.textContent = c[1];
    if (eu) eu.textContent = c[2];
    if (euw) euw.hidden = !c[2];
    var lc = document.getElementById("lede-count");
    if (lc) lc.textContent = c[0];
    var sp = document.getElementById("sum-pass"), sf = document.getElementById("sum-fail");
    if (sp) sp.textContent = c[0];
    if (sf) sf.textContent = c[1];
    var cl = document.getElementById("criteria-line");
    if (cl) cl.textContent = criteriaText(comp);

    // 히어로 체온계 눈금
    var gThr = document.getElementById("gThr"), gCold = document.getElementById("gCold"),
        gLab = document.getElementById("gThrLabel");
    if (gThr) gThr.style.left = thr + "%";
    if (gCold) gCold.style.width = thr + "%";
    if (gLab) { gLab.style.left = thr + "%"; gLab.textContent = comp.label + " 기준 " + comp.t + "℃"; }
    var dots = document.querySelectorAll("#heroGauge .g-dot");
    Array.prototype.forEach.call(dots, function (dot) {
      var p = bySlug[dot.dataset.slug];
      if (!p) return;
      var g = p.g[ci];
      var dp = pct(g[0]);
      if (dp === null) { dot.style.display = "none"; return; }
      dot.style.display = "";
      dot.style.left = dp + "%";
      var nn = okNum(p.v[ci][comp.key]);
      dot.className = "g-dot lane" + (dot.dataset.lane || "0") + " " + groupOf(nn);
    });
    var cap = document.getElementById("gcap-when");
    if (cap) cap.textContent = D.days[state.day].md + " " + D.days[state.day].dow + " " + SLOTS[state.slot] + "시";

    // 버튼 상태
    setPressed("seg-day", "data-day", String(state.day));
    setPressed("seg-hour", "data-hour", String(SLOTS[state.slot]));
    setPressed("seg-who", "data-who", comp.key);

    renderTop3();
    renderCustom();
  }

  function setPressed(segId, attr, val) {
    var seg = document.getElementById(segId);
    if (!seg) return;
    var btns = seg.querySelectorAll("button");
    Array.prototype.forEach.call(btns, function (b) {
      var on = b.getAttribute(attr) === val;
      b.classList.toggle("on", on);
      b.setAttribute("aria-pressed", on ? "true" : "false");
    });
  }

  // ── 이번 주말 가도 좋은 곳 TOP 3 ──────────────────────────────
  function makeActs(p) {
    var box = el("div", "acts");
    var b = el("button", "savebtn", "저장");
    b.type = "button";
    b.setAttribute("data-save", p.slug);
    b.setAttribute("aria-pressed", "false");
    b.title = p.name + "을(를) ‘내가 정한 곳’에 저장";
    box.appendChild(b);

    var ics = el("a", "act act-ics", ".ics 저장");
    ics.href = ROOT + p.url.replace(/^\//, "") + "weather.ics";
    ics.setAttribute("download", "");
    ics.setAttribute("data-ics", p.slug);
    ics.title = p.name + " 일정을 지금 설정(날짜·시간·동반)대로 캘린더에 저장 (.ics)";
    box.appendChild(ics);

    var kak = el("a", "act", "카카오맵");
    kak.href = "https://map.kakao.com/link/search/" + encodeURIComponent(p.name);
    kak.target = "_blank";
    kak.rel = "noopener";
    kak.title = p.name + " 카카오맵에서 찾기";
    box.appendChild(kak);

    var nav = el("a", "act", "네이버지도");
    nav.href = "https://map.naver.com/p/search/" + encodeURIComponent(p.name);
    nav.target = "_blank";
    nav.rel = "noopener";
    nav.title = p.name + " 네이버지도에서 찾기";
    box.appendChild(nav);
    return box;
  }

  function renderTop3() {
    var list = document.getElementById("top3-list");
    if (!list) return;
    var comp = COMP[state.who];
    var ci = comboIndex();
    var passes = [];
    (D.places || []).forEach(function (p) {
      if (okNum(p.v[ci][comp.key]) !== 1) return;
      var g = p.g[ci];
      passes.push({ p: p, g: g, temp: (g[0] === null || g[0] === undefined) ? -999 : g[0] });
    });
    passes.sort(function (a, b) {
      if (b.temp !== a.temp) return b.temp - a.temp;
      return (a.p.rank || 99) - (b.p.rank || 99);
    });
    list.textContent = "";
    var day = D.days[state.day];
    var when = day.md + " " + day.dow + " " + SLOTS[state.slot] + "시 · " + comp.label;
    passes.slice(0, 3).forEach(function (f) {
      var p = f.p, g = f.g;
      var li = el("li", "audit-item");
      li.setAttribute("data-slug", p.slug);
      var sc = el("p", "au-score");
      var tTxt = (g[0] === null || g[0] === undefined) ? "—" : f1(g[0]) + "℃";
      sc.appendChild(el("span", "au-gap", tTxt));
      sc.appendChild(el("span", "au-gapk", "체감온도"));
      var main = el("div", "au-main");
      var a = el("a", "au-name tap", p.name);
      a.href = ROOT + p.url.replace(/^\//, "");
      main.appendChild(a);
      main.appendChild(el("p", "au-ai", p.rankTxt + " · GenRank.com " + D.weekStart + " 주 측정"));
      main.appendChild(el("p", "au-real", when + " — 체감 " + tTxt + " · 강수 " + ((g[2] === null || g[2] === undefined) ? "—" : g[2] + "%") + " · 미세먼지 " + pmText(g[3])));
      li.appendChild(sc);
      li.appendChild(main);
      li.appendChild(makeActs(p));
      list.appendChild(li);
    });
    if (!passes.length) {
      list.appendChild(el("li", "audit-none", "이 설정에서는 가도 좋아요인 곳이 없습니다. 다른 날짜·시간·동반을 골라 보세요."));
    }
    var lede = document.getElementById("top3-lede");
    if (lede) {
      lede.textContent = "가도 좋음 판정을 받은 곳 가운데 체감온도가 가장 높은 3곳입니다.";
    }
    updateSaveButtons();
  }

  // ── 내가 정한 곳 (localStorage) ───────────────────────────────
  function getSaved() {
    var a = readJSON(SAVED_KEY);
    if (!Array.isArray(a)) return [];
    return a.filter(function (x) { return x && x.slug; });
  }
  function setSaved(a) { writeJSON(SAVED_KEY, a); }

  function updateSaveButtons() {
    var map = {};
    getSaved().forEach(function (s) { map[s.slug] = true; });
    Array.prototype.forEach.call(document.querySelectorAll("[data-save]"), function (b) {
      var on = !!map[b.getAttribute("data-save")];
      b.setAttribute("aria-pressed", on ? "true" : "false");
      b.textContent = on ? "저장됨" : "저장";
    });
    var ps = document.getElementById("btn-save");
    if (ps && PLACE) {
      var onp = !!map[PLACE.slug];
      ps.setAttribute("aria-pressed", onp ? "true" : "false");
      ps.textContent = onp ? "저장됨 — 빼기" : "내가 정한 곳에 저장";
    }
  }

  function renderSaved() {
    var list = document.getElementById("saved-list");
    var saved = getSaved();
    if (list) {
      list.textContent = "";
      saved.forEach(function (s) {
        var p = bySlug[s.slug];
        var name = p ? p.name : s.name;
        var url = p ? p.url : (s.url || "");
        var li = el("li");
        var a = el("a", "saved-name tap", name);
        a.href = ROOT + url.replace(/^\//, "");
        li.appendChild(a);
        var ics = el("a", "act act-ics", ".ics 저장");
        ics.href = ROOT + url.replace(/^\//, "") + "weather.ics";
        ics.setAttribute("download", "");
        ics.setAttribute("data-ics", s.slug);
        ics.title = name + " 일정을 지금 설정(날짜·시간·동반)대로 캘린더에 저장 (.ics)";
        li.appendChild(ics);
        var rm = el("button", "savebtn", "빼기");
        rm.type = "button";
        rm.setAttribute("data-unsave", s.slug);
        li.appendChild(rm);
        list.appendChild(li);
      });
    }
    var cnt = document.getElementById("saved-count");
    if (cnt) cnt.textContent = String(saved.length);
    var empty = document.getElementById("saved-empty");
    if (empty) empty.hidden = saved.length > 0;
    var clear = document.getElementById("saved-clear");
    if (clear) clear.hidden = saved.length === 0;
    updateSaveButtons();
  }

  function toggleSave(slug) {
    var p = bySlug[slug];
    if (!p) return;
    var saved = getSaved();
    var idx = -1;
    saved.forEach(function (s, i) { if (s.slug === slug) idx = i; });
    var st = document.getElementById("saved-status") || document.getElementById("action-status");
    if (idx >= 0) {
      saved.splice(idx, 1);
      if (st) st.textContent = "「" + p.name + "」을(를) ‘내가 정한 곳’에서 뺐습니다.";
    } else {
      saved.push({ slug: p.slug, name: p.name, url: p.url });
      if (st) st.textContent = "「" + p.name + "」을(를) ‘내가 정한 곳’에 저장했습니다. 이 브라우저에 남습니다.";
    }
    setSaved(saved);
    renderSaved();
  }

  // ── 장소 페이지 ────────────────────────────────────────────────
  function applyPlace() {
    if (!PLACE) return;
    var comp = COMP[state.who];
    var ci = comboIndex();
    var g = PLACE.g[ci];
    var v = PLACE.v[ci][comp.key];
    var n = okNum(v);
    var day = D.days[state.day];

    var badge = document.getElementById("pd-badge");
    if (badge) { badge.className = "badge " + groupOf(n); badge.textContent = labelOf(n); }

    var reasons = document.getElementById("pd-reasons");
    if (reasons) {
      reasons.textContent = "";
      (v[1] || []).forEach(function (code) {
        var li = document.createElement("li");
        li.textContent = reasonText(code, g, comp);
        reasons.appendChild(li);
      });
      if (n === 1) {
        var liOk = document.createElement("li");
        liOk.className = "ok";
        liOk.textContent = "기준(체감·바람·강수·미세먼지) 안에 듭니다.";
        reasons.appendChild(liOk);
      }
    }
    var pmm = document.getElementById("pd-pmmiss");
    if (pmm) pmm.hidden = !(g[3] === null || g[3] === undefined);

    var nums = document.getElementById("pd-numbers");
    if (nums) {
      nums.textContent = "체감 " + ((g[0] === null || g[0] === undefined) ? "—" : f1(g[0]) + "℃") +
        " · 바람 " + ((g[1] === null || g[1] === undefined) ? "—" : f1(g[1]) + "m/s") +
        " · 강수 " + ((g[2] === null || g[2] === undefined) ? "—" : g[2] + "%") +
        " · 미세먼지 " + pmText(g[3]) +
        " · 하늘 " + weatherName(g[4]);
    }
    var when = document.getElementById("pd-when");
    if (when) when.textContent = day.md + " " + day.dow + " " + SLOTS[state.slot] + "시";
    var who = document.getElementById("pd-who");
    if (who) who.textContent = comp.key === "solo" ? "혼자" : comp.label;
    var lab = document.getElementById("pd-lede-label");
    if (lab) lab.textContent = labelOf(n);

    var thr = pct(comp.t);
    var pdThr = document.getElementById("pdThr"), pdCold = document.getElementById("pdCold"),
        pdLab = document.getElementById("pdThrLabel"), pdDot = document.getElementById("pdDot");
    if (pdThr) pdThr.style.left = thr + "%";
    if (pdCold) pdCold.style.width = thr + "%";
    if (pdLab) { pdLab.style.left = thr + "%"; pdLab.textContent = comp.label + " 기준 " + comp.t + "℃"; }
    if (pdDot) {
      var dp = pct(g[0]);
      if (dp === null) pdDot.style.display = "none";
      else { pdDot.style.display = ""; pdDot.style.left = dp + "%"; pdDot.className = "g-dot " + groupOf(n); }
    }
    var cl = document.getElementById("criteria-line");
    if (cl) cl.textContent = criteriaText(comp);

    setPressed("seg-day", "data-day", String(state.day));
    setPressed("seg-hour", "data-hour", String(SLOTS[state.slot]));
    setPressed("seg-who", "data-who", comp.key);

    // 길찾기 링크 (검색어 방식)
    var enc = encodeURIComponent(PLACE.name);
    var kakao = document.getElementById("link-kakao");
    if (kakao) kakao.href = "https://map.kakao.com/link/search/" + enc;
    var naver = document.getElementById("link-naver");
    if (naver) naver.href = "https://map.naver.com/p/search/" + enc;

    updateIcsLink(day, g, comp, n);
  }

  var WX = {0: "맑음", 1: "대체로 맑음", 2: "구름 조금", 3: "흐림", 45: "안개", 48: "안개", 51: "약한 이슬비", 53: "이슬비", 55: "짙은 이슬비", 56: "어는 이슬비", 57: "어는 이슬비", 61: "약한 비", 63: "비", 65: "강한 비", 66: "어는 비", 67: "어는 비", 71: "약한 눈", 73: "눈", 75: "강한 눈", 77: "눈 알갱이", 80: "소나기", 81: "소나기", 82: "강한 소나기", 85: "눈 소나기", 86: "눈 소나기", 95: "뇌우", 96: "뇌우·우박", 99: "뇌우·우박"};
  function weatherName(code) {
    if (code === null || code === undefined) return "—";
    return WX[code] || "—";
  }

  function pad2(n) { return (n < 10 ? "0" : "") + n; }
  function fmtTs(iso) {
    if (!iso) return "—";
    var s = String(iso);
    return (s.length >= 16) ? (s.slice(0, 10) + " " + s.slice(11, 16) + " KST") : s;
  }

  // 지금 상태(날짜·시간·동반) 그대로 장소 하나의 .ics 문자열
  function buildIcsFor(p) {
    var comp = COMP[state.who];
    var ci = comboIndex();
    var g = p.g[ci];
    var v = p.v[ci][comp.key];
    var n = okNum(v);
    var day = D.days[state.day];
    var dstr = day.date.replace(/-/g, "");
    var hh = SLOTS[state.slot];
    var start = dstr + "T" + pad2(hh) + "0000";
    var end = dstr + "T" + pad2(hh + 1) + "0000";
    var now = new Date();
    var stamp = now.getUTCFullYear() + pad2(now.getUTCMonth() + 1) + pad2(now.getUTCDate()) + "T" +
      pad2(now.getUTCHours()) + pad2(now.getUTCMinutes()) + pad2(now.getUTCSeconds()) + "Z";
    var temp = (g[0] === null || g[0] === undefined) ? "체감 —" : "체감 " + f1(g[0]) + "℃";
    var desc = comp.label + " · " + labelOf(n) + " (" + temp + "). " +
      (p.custom ? "직접 검색해 추가한 곳" : (p.rankTxt + " (" + D.weekStart + " 주 기준)")) +
      ". 출처: Open-Meteo.com" + (p.custom ? "" : " · GenRank.com");
    var lines = [
      "BEGIN:VCALENDAR",
      "VERSION:2.0",
      "PRODID:-//여행 전 날씨 확인하세요//trip-weather//KO",
      "CALSCALE:GREGORIAN",
      "BEGIN:VEVENT",
      "UID:" + start + "-" + p.slug + "@trip-weather",
      "DTSTAMP:" + stamp,
      "DTSTART;TZID=Asia/Seoul:" + start,
      "DTEND;TZID=Asia/Seoul:" + end,
      "SUMMARY:주말 나들이 날씨 — " + p.name,
      "LOCATION:" + p.name,
      "DESCRIPTION:" + desc,
      "URL:" + (p.custom ? (location.origin + location.pathname) : (location.origin + p.url)),
      "END:VEVENT",
      "END:VCALENDAR"
    ];
    return lines.map(foldIcs).join("\r\n") + "\r\n";
  }
  function foldIcs(line) {
    // UTF-8 바이트 74 이내로 접기
    var enc = unescape(encodeURIComponent(line));
    if (enc.length <= 74) return line;
    var out = [], cur = "", curLen = 0;
    for (var i = 0; i < line.length; i++) {
      var ch = line.charAt(i);
      var cl = unescape(encodeURIComponent(ch)).length;
      if (curLen + cl > 74) { out.push(cur); cur = " " + ch; curLen = 1 + cl; }
      else { cur += ch; curLen += cl; }
    }
    if (cur) out.push(cur);
    return out.join("\r\n");
  }

  function downloadIcsFor(p) {
    try {
      var blob = new Blob([buildIcsFor(p)], { type: "text/calendar;charset=utf-8" });
      var url = URL.createObjectURL(blob);
      var a = document.createElement("a");
      var day = D.days[state.day];
      a.href = url;
      a.download = "trip-weather-" + day.date + "-" + SLOTS[state.slot] + "시-" + p.slug + ".ics";
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      setTimeout(function () { URL.revokeObjectURL(url); }, 2000);
      var st = p.custom ? document.getElementById("custom-status") : (document.getElementById("saved-status") || document.getElementById("action-status"));
      if (st) st.textContent = "「" + p.name + "」 일정 파일(.ics)을 저장했습니다 — " + day.md + " " + day.dow + " " +
        SLOTS[state.slot] + "시 · " + COMP[state.who].label + ". 캘린더 앱에서 열어 주세요.";
    } catch (e) {
      var st2 = p.custom ? document.getElementById("custom-status") : (document.getElementById("saved-status") || document.getElementById("action-status"));
      if (st2) st2.textContent = "일정 파일(.ics)을 만들지 못했습니다. 다시 시도해 주세요.";
    }
  }

  function copySentence() {
    var comp = COMP[state.who];
    var ci = comboIndex();
    var g = PLACE.g[ci];
    var v = PLACE.v[ci][comp.key];
    var n = okNum(v);
    var day = D.days[state.day];
    var hh = SLOTS[state.slot];
    var who = comp.label;
    var head = day.dow + "요일 " + hh + "시 " + PLACE.name + ", ";
    var tail = " " + PLACE.rankTxt + " (" + D.weekStart + " 주 기준). 출처: Open-Meteo.com · GenRank.com";
    if (n === 1) {
      return head + "체감 " + f1(g[0]) + "℃라 " + who + " 가도 괜찮아." + tail;
    }
    if (n === 0) {
      var txt = (v[1] || []).map(function (code) { return reasonText(code, g, comp); }).join(", ");
      return head + "체감 " + f1(g[0]) + "℃라 " + who + "는 겨울엔 무리야(" + txt + ")." + tail;
    }
    return head + "날씨를 확인하지 못했어." + tail;
  }

  function copyText(text, done) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(function () { done(true); }, function () { done(fallbackCopy(text)); });
    } else {
      done(fallbackCopy(text));
    }
  }
  function fallbackCopy(text) {
    try {
      var ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.left = "-9999px";
      document.body.appendChild(ta);
      ta.select();
      var ok = document.execCommand("copy");
      document.body.removeChild(ta);
      return ok;
    } catch (e) { return false; }
  }

  function updateIcsLink(day, g, comp, n) {
    var a = document.getElementById("link-ics");
    if (!a) return;
    a.href = "weather.ics";
  }

  function savePick() {
    var comp = COMP[state.who];
    var ci = comboIndex();
    var day = D.days[state.day];
    var v = PLACE.v[ci][comp.key];
    writeJSON("tripweather_pick", {
      slug: PLACE.slug, name: PLACE.name, url: PLACE.url,
      day: day.date, dow: day.dow, md: day.md, hour: SLOTS[state.slot],
      who: comp.key, whoLabel: comp.label, label: labelOf(okNum(v))
    });
  }

  // ── '정한 곳' 띠 (홈·날짜 페이지) ──────────────────────────────
  function renderPicked() {
    var box = document.getElementById("picked");
    if (!box) return;
    var pick = readJSON("tripweather_pick");
    if (!pick || !pick.slug) { box.hidden = true; box.textContent = ""; return; }
    box.textContent = "";
    box.hidden = false;
    var inner = document.createElement("div");
    inner.className = "picked-inner";
    var k = document.createElement("span");
    k.className = "picked-k";
    k.textContent = "정한 곳";
    var a = document.createElement("a");
    a.className = "picked-name tap";
    a.href = pick.url;
    a.textContent = pick.name;
    var w = document.createElement("span");
    w.className = "picked-when";
    w.textContent = pick.md + " " + pick.dow + " " + pick.hour + "시 · " + pick.whoLabel + " · " + pick.label;
    var btn = document.createElement("button");
    btn.type = "button";
    btn.className = "tap";
    btn.textContent = "지우기";
    btn.addEventListener("click", function () {
      try { window.localStorage.removeItem("tripweather_pick"); } catch (e) {}
      renderPicked();
    });
    inner.appendChild(k); inner.appendChild(a); inner.appendChild(w); inner.appendChild(btn);
    box.appendChild(inner);
  }

  // ── 상태 저장·주소 반영 ─────────────────────────────────────────
  function persist(pushUrl) {
    var comp = COMP[state.who];
    writeJSON("tripweather_pref", { day: state.day, hour: SLOTS[state.slot], who: comp.key });
    if (!pushUrl) return;
    try {
      var sp = new URLSearchParams(window.location.search);
      if (FIXED_DAY === null) sp.set("d", String(state.day));
      sp.set("h", String(SLOTS[state.slot]));
      sp.set("w", comp.key);
      var q = sp.toString();
      window.history.replaceState(null, "", window.location.pathname + (q ? "?" + q : "") + window.location.hash);
    } catch (e) {}
  }

  function refresh(save) {
    if (PLACE) applyPlace(); else applyLedger();
    if (save) persist(true);
  }

  // ── 이벤트 ────────────────────────────────────────────────────
  function bindControls() {
    var segDay = document.getElementById("seg-day");
    if (segDay && FIXED_DAY === null) {
      segDay.addEventListener("click", function (ev) {
        var b = ev.target.closest ? ev.target.closest("button[data-day]") : null;
        if (!b) return;
        state.day = parseInt(b.getAttribute("data-day"), 10);
        refresh(true);
      });
    }
    var segHour = document.getElementById("seg-hour");
    if (segHour) {
      segHour.addEventListener("click", function (ev) {
        var b = ev.target.closest ? ev.target.closest("button[data-hour]") : null;
        if (!b) return;
        var h = parseInt(b.getAttribute("data-hour"), 10);
        var i = SLOTS.indexOf(h);
        if (i >= 0) { state.slot = i; refresh(true); }
      });
    }
    var segWho = document.getElementById("seg-who");
    if (segWho) {
      segWho.addEventListener("click", function (ev) {
        var b = ev.target.closest ? ev.target.closest("button[data-who]") : null;
        if (!b) return;
        var w = b.getAttribute("data-who");
        if (w in WHO_IDX) { state.who = WHO_IDX[w]; refresh(true); }
      });
    }
  }

  function bindPlaceActions() {
    if (!PLACE) return;
    var btnIcs = document.getElementById("btn-ics");
    var status = document.getElementById("action-status");
    if (btnIcs) {
      btnIcs.addEventListener("click", function () {
        downloadIcsFor(PLACE);
        savePick();
        if (status) status.textContent = "캘린더 파일(.ics)을 저장했습니다. ‘정한 곳’으로 남겨 두었습니다.";
      });
    }
    var btnCopy = document.getElementById("btn-copy");
    if (btnCopy) {
      btnCopy.addEventListener("click", function () {
        var text = copySentence();
        copyText(text, function (ok) {
          if (status) status.textContent = ok ? "문장을 복사했습니다: " + text : "복사하지 못했습니다. 문장: " + text;
        });
      });
    }
    var btnSave = document.getElementById("btn-save");
    if (btnSave) {
      btnSave.addEventListener("click", function () { toggleSave(PLACE.slug); });
    }
  }

  // 저장·빼기·행별 .ics (문서 전체에 위임)
  function bindRowActions() {
    document.addEventListener("click", function (ev) {
      var t = ev.target;
      if (!t || !t.closest) return;
      var ca = t.closest("a[data-ics-custom]");
      if (ca) {
        ev.preventDefault();
        var cid = ca.getAttribute("data-ics-custom");
        var c = getCustom().filter(function (x) { return x.id === cid; })[0];
        if (c) downloadIcsFor(customAsPlace(c));
        return;
      }
      var a = t.closest("a.act-ics");
      if (a) {
        var slug = a.getAttribute("data-ics");
        var p = slug ? bySlug[slug] : null;
        if (!p) return;
        ev.preventDefault();
        downloadIcsFor(p);
        return;
      }
      var sb = t.closest("[data-save]");
      if (sb) { toggleSave(sb.getAttribute("data-save")); return; }
      var ub = t.closest("[data-unsave]");
      if (ub) { toggleSave(ub.getAttribute("data-unsave")); return; }
    });
    var clear = document.getElementById("saved-clear");
    if (clear) {
      clear.addEventListener("click", function () {
        setSaved([]);
        renderSaved();
        var st = document.getElementById("saved-status");
        if (st) st.textContent = "저장 목록을 비웠습니다.";
      });
    }
  }

  // ── 매주 금요일 재확인 — 브라우저 알림 ─────────────────────────
  function initNotify() {
    var btn = document.getElementById("btn-notify");
    var st = document.getElementById("notify-status");
    if (!btn || !st) return;
    var supported = ("Notification" in window);

    function render() {
      if (!supported) {
        btn.disabled = true;
        btn.textContent = "브라우저 알림 지원 안 함";
        st.textContent = "이 브라우저는 알림을 지원하지 않습니다. [매주 금요일 반복 .ics 받기]로 캘린더 알림을 걸어 주세요.";
        return;
      }
      if (Notification.permission === "granted") {
        btn.textContent = "브라우저 알림 켜짐";
        btn.setAttribute("aria-pressed", "true");
        st.textContent = "매주 금요일 15시 이후 이 사이트를 열면 이번 주말 재확인 알림이 뜹니다.";
      } else if (Notification.permission === "denied") {
        btn.textContent = "브라우저 알림 막힘";
        st.textContent = "브라우저 설정에서 이 사이트 알림을 허용하거나, .ics 파일로 캘린더 알림을 걸어 주세요.";
      } else {
        btn.textContent = "브라우저 알림 켜기";
        btn.setAttribute("aria-pressed", "false");
        st.textContent = "";
      }
    }
    function showTest() {
      try {
        new Notification("이번 주말 날씨 재확인 — 여행 전 날씨 확인하세요", {
          body: "매주 금요일 알림이 켜졌습니다. 예보가 바뀌면 판정이 바뀝니다.",
          tag: "tripweather-remind"
        });
      } catch (e) {}
      st.textContent = "알림을 켰습니다. 매주 금요일 15시 이후 이 사이트를 열면 이번 주말 재확인 알림이 뜹니다.";
    }
    btn.addEventListener("click", function () {
      if (!supported) return;
      if (Notification.permission === "granted") { showTest(); return; }
      if (Notification.permission === "denied") { render(); return; }
      try {
        Notification.requestPermission().then(function (res) {
          render();
          if (res === "granted") showTest();
          else st.textContent = "알림이 허용되지 않았습니다. [매주 금요일 반복 .ics 받기]로 캘린더 알림을 걸어 두세요.";
        });
      } catch (e) {
        st.textContent = "알림 권한을 요청하지 못했습니다. .ics 파일로 캘린더 알림을 걸어 두세요.";
      }
    });
    render();
    maybeFridayRemind();
  }

  function maybeFridayRemind() {
    if (!("Notification" in window) || Notification.permission !== "granted") return;
    var k = new Date(Date.now() + 9 * 3600 * 1000);
    if (k.getUTCDay() !== 5) return;        // 금요일
    if (k.getUTCHours() < 15) return;
    var key = k.getUTCFullYear() + "-" + pad2(k.getUTCMonth() + 1) + "-" + pad2(k.getUTCDate());
    var last = null;
    try { last = window.localStorage.getItem("tripweather_notify_last"); } catch (e) {}
    if (last === key) return;
    try {
      new Notification("이번 주말 날씨 재확인 — 여행 전 날씨 확인하세요", {
        body: "이번 주말 판정을 다시 확인하세요. 예보는 매일 05:30 갱신됩니다.",
        tag: "tripweather-weekly"
      });
      window.localStorage.setItem("tripweather_notify_last", key);
    } catch (e) {}
  }

  // ── 이번 주말 예보 지금 다시 확인 (로딩·느린 응답·오류/다시 시도) ──
  var live = { busy: false, slowTimer: null, timeoutTimer: null, ctrl: null, customs: null };

  function liveSetStatus(kind, text) {
    var box = document.getElementById("live-status");
    var sp = document.getElementById("live-spinner");
    var tx = document.getElementById("live-status-text");
    var err = document.getElementById("live-error");
    if (err) err.hidden = true;
    if (!box) return;
    if (kind === "hide") { box.hidden = true; return; }
    box.hidden = false;
    box.className = "live-status" + (kind === "loading" ? "" : " " + kind);
    if (sp) sp.hidden = (kind !== "loading");
    if (tx) tx.textContent = text;
  }

  function showLiveError(text) {
    var box = document.getElementById("live-status");
    var err = document.getElementById("live-error");
    var tx = document.getElementById("live-error-text");
    if (box) box.hidden = true;
    if (tx) tx.textContent = text;
    if (err) err.hidden = false;
  }

  function liveTargets() {
    var arr = [];
    (D.places || []).forEach(function (p) {
      if (p.lat !== null && p.lat !== undefined && p.lon !== null && p.lon !== undefined) arr.push(p);
    });
    live.customs = getCustom();
    live.customs.forEach(function (c) {
      c.slug = c.id;
      c.isCustom = true;
      arr.push(c);
    });
    return arr;
  }

  function fetchJSON(url, opts) {
    return window.fetch(url, opts).then(function (r) {
      if (!r.ok) throw new Error("HTTP " + r.status);
      return r.json();
    });
  }
  function asList(x, n) {
    if (Array.isArray(x)) return x;
    return (n === 1) ? [x] : [];
  }

  function recomputeCounts() {
    var counts = [];
    for (var ci = 0; ci < D.days.length * SLOTS.length; ci++) {
      var row = [];
      for (var wi = 0; wi < COMP.length; wi++) {
        var p_ = 0, f_ = 0, u_ = 0;
        (D.places || []).forEach(function (p) {
          var n = okNum(p.v[ci][COMP[wi].key]);
          if (n === 1) p_++; else if (n === 0) f_++; else u_++;
        });
        row.push([p_, f_, u_]);
      }
      counts.push(row);
    }
    D.counts = counts;
  }

  function applyLiveGroups(groups) {
    var changed = 0;
    var ciNow = comboIndex();
    var compNow = COMP[state.who];
    groups.forEach(function (grp) {
      var chunk = grp.chunk;
      var fcs = asList(grp.fc, chunk.length);
      var aqs = asList(grp.aq, chunk.length);
      chunk.forEach(function (p, idx) {
        var fc = fcs[idx], aq = aqs[idx];
        if (!fc || !fc.hourly || !fc.hourly.time) return;
        var h = fc.hourly;
        var times = h.time || [];
        var app = h.apparent_temperature || [];
        var wind = h.wind_speed_10m || [];
        var prec = h.precipitation_probability || [];
        var code = h.weather_code || [];
        var pmMap = {};
        if (aq && aq.hourly && aq.hourly.time) {
          var at = aq.hourly.time, ap = aq.hourly.pm2_5 || [];
          for (var k = 0; k < at.length; k++) pmMap[at[k]] = ap[k];
        }
        var map = {};
        for (var t = 0; t < times.length; t++) {
          map[times[t]] = {
            app: app[t], wind: wind[t], prec: prec[t], code: code[t],
            pm: Object.prototype.hasOwnProperty.call(pmMap, times[t]) ? pmMap[times[t]] : null
          };
        }
        var oldOkNow = okNum(p.v[ciNow][compNow.key]);
        for (var di = 0; di < D.days.length; di++) {
          for (var si = 0; si < SLOTS.length; si++) {
            var ci = di * SLOTS.length + si;
            var hr = SLOTS[si];
            var day = D.days[di].date;
            var appV = [], windV = [], precV = [], pmV = [];
            for (var dh = -1; dh <= 1; dh++) {
              var key = day + "T" + pad2(hr + dh) + ":00";
              var r = map[key];
              if (!r) continue;
              if (r.app !== null && r.app !== undefined) appV.push(r.app);
              if (r.wind !== null && r.wind !== undefined) windV.push(r.wind);
              if (r.prec !== null && r.prec !== undefined) precV.push(r.prec);
              if (r.pm !== null && r.pm !== undefined) pmV.push(r.pm);
            }
            var atRow = map[day + "T" + pad2(hr) + ":00"] || {};
            var avail = appV.length || windV.length || precV.length;
            var w = {
              apparent: appV.length ? Math.round(Math.min.apply(null, appV) * 10) / 10 : null,
              wind: windV.length ? Math.round(Math.max.apply(null, windV) * 10) / 10 : null,
              precip: precV.length ? Math.max.apply(null, precV) : null,
              pm25: pmV.length ? Math.round(Math.max.apply(null, pmV) * 10) / 10 : null,
              code: (atRow.code === undefined) ? null : atRow.code
            };
            p.g[ci] = [w.apparent, w.wind, w.precip, w.pm25, w.code];
            var vs = {};
            ["solo", "child", "elder"].forEach(function (ck) {
              var comp = COMP[WHO_IDX[ck]];
              if (!avail) { vs[ck] = [-1, []]; return; }
              var codes = [];
              if (w.apparent !== null && w.apparent < comp.t) codes.push("apparent");
              if (w.wind !== null && w.wind >= comp.w) codes.push("wind");
              if (w.precip !== null && w.precip >= comp.p) codes.push("precip");
              if (w.pm25 !== null && w.pm25 >= comp.pm) codes.push("pm25");
              vs[ck] = [codes.length === 0 ? 1 : 0, codes];
            });
            p.v[ci] = vs;
          }
        }
        if (okNum(p.v[ciNow][compNow.key]) !== oldOkNow) changed++;
      });
    });
    recomputeCounts();
    return changed;
  }

  function finishLive(ok, changed, why) {
    clearTimeout(live.slowTimer);
    clearTimeout(live.timeoutTimer);
    live.busy = false;
    live.ctrl = null;
    var btn = document.getElementById("btn-live");
    var ledger = document.getElementById("ledger");
    if (btn) { btn.disabled = false; btn.textContent = "이번 주말 예보 지금 다시 확인"; }
    if (ledger) { ledger.classList.remove("is-loading"); ledger.removeAttribute("aria-busy"); }
    if (ok) {
      if (live.customs && live.customs.length) {
        setCustom(live.customs);
      }
      live.customs = null;
      applyLedger();
      var k = new Date(Date.now() + 9 * 3600 * 1000);
      var hh = pad2(k.getUTCHours()) + ":" + pad2(k.getUTCMinutes());
      liveSetStatus("ok", "방금 Open-Meteo에서 다시 받았습니다 (" + hh + " KST). 이 설정에서 판정이 바뀐 곳: " + changed + "곳.");
    } else {
      var base = D.fetchedAt ? (" 아래 판정은 " + fmtTs(D.fetchedAt) + " 예보 기준입니다.") : "";
      var msg = (why === "timeout")
        ? "예보 응답이 15초 안에 오지 않아 확인을 멈췄습니다. 잠시 후 다시 시도해 주세요." + base
        : "날씨 예보를 다시 받지 못했습니다. 네트워크 연결이나 Open-Meteo 응답을 확인해 주세요." + base;
      showLiveError(msg);
    }
  }

  function startLiveCheck() {
    if (live.busy) return;
    var btn = document.getElementById("btn-live");
    var ledger = document.getElementById("ledger");
    if (!btn || !ledger) return;
    if (typeof window.fetch !== "function") {
      showLiveError("이 브라우저는 예보를 다시 불러오는 기능(fetch)을 지원하지 않습니다. 페이지를 새로고침해 주세요.");
      return;
    }
    var targets = liveTargets();
    if (!targets.length) {
      showLiveError("다시 확인할 좌표가 없습니다. 잠시 후 다시 시도해 주세요.");
      return;
    }
    live.busy = true;
    btn.disabled = true;
    btn.textContent = "다시 확인 중…";
    ledger.classList.add("is-loading");
    ledger.setAttribute("aria-busy", "true");
    liveSetStatus("loading", "Open-Meteo에서 예보를 다시 받는 중… (5초가 지나면 느림 안내, 15초가 지나면 멈춥니다)");

    live.slowTimer = setTimeout(function () {
      liveSetStatus("slow", "응답이 평소보다 느립니다(5초 경과). 계속 기다리는 중입니다…");
    }, SLOW_MS);

    var ctrl = (typeof AbortController === "function") ? new AbortController() : null;
    live.ctrl = ctrl;
    var timedOut = false;
    live.timeoutTimer = setTimeout(function () {
      timedOut = true;
      if (ctrl) ctrl.abort();
    }, TIMEOUT_MS);

    var day0 = D.days[0].date, day1 = D.days[D.days.length - 1].date;
    var chunks = [];
    for (var i = 0; i < targets.length; i += LIVE_BATCH) chunks.push(targets.slice(i, i + LIVE_BATCH));
    var opts = ctrl ? { signal: ctrl.signal, cache: "no-store" } : { cache: "no-store" };

    var jobs = chunks.map(function (chunk) {
      var lats = chunk.map(function (p) { return p.lat; }).join(",");
      var lons = chunk.map(function (p) { return p.lon; }).join(",");
      var q = "latitude=" + lats + "&longitude=" + lons + "&timezone=Asia%2FSeoul&start_date=" + day0 + "&end_date=" + day1 + "&wind_speed_unit=ms";
      var fc = "https://api.open-meteo.com/v1/forecast?" + q +
        "&hourly=apparent_temperature,wind_speed_10m,precipitation_probability,weather_code";
      var aq = "https://air-quality-api.open-meteo.com/v1/air-quality?" + q + "&hourly=pm2_5";
      return Promise.all([fetchJSON(fc, opts), fetchJSON(aq, opts)]).then(function (res) {
        return { chunk: chunk, fc: res[0], aq: res[1] };
      });
    });

    Promise.all(jobs).then(function (groups) {
      var changed = applyLiveGroups(groups);
      finishLive(true, changed);
    }).catch(function () {
      finishLive(false, 0, timedOut ? "timeout" : "error");
    });
  }

  function initLive() {
    var btn = document.getElementById("btn-live");
    if (!btn) return;
    btn.addEventListener("click", startLiveCheck);
    var retry = document.getElementById("btn-live-retry");
    if (retry) retry.addEventListener("click", startLiveCheck);
  }

  // ── 가고 싶은 곳 직접 검색해 추가 (Open-Meteo Geocoding + Forecast + Air Quality) ──
  var CUSTOM_KEY = "tripweather_custom";
  var GEO_URL = "https://geocoding-api.open-meteo.com/v1/search";
  var NOM_URL = "https://nominatim.openstreetmap.org/search";
  var SEARCH_SLOW_MS = 5000, SEARCH_TIMEOUT_MS = 15000;
  var searchState = { busy: false, slowTimer: null, timeoutTimer: null, ctrl: null, timedOut: false, retry: null };

  function getCustom() {
    var a = readJSON(CUSTOM_KEY);
    if (!Array.isArray(a)) return [];
    var want = D.days.length * SLOTS.length;
    return a.filter(function (x) {
      return x && x.id && Array.isArray(x.g) && Array.isArray(x.v) && x.g.length === want && x.v.length === want;
    });
  }
  function setCustom(a) { writeJSON(CUSTOM_KEY, a); }
  function customAsPlace(c) {
    return { slug: c.id, name: c.name, rankTxt: "직접 검색한 곳", url: "", custom: true, g: c.g, v: c.v };
  }

  function searchSetStatus(kind, text) {
    var box = document.getElementById("search-status");
    var sp = document.getElementById("search-spinner");
    var tx = document.getElementById("search-status-text");
    var err = document.getElementById("search-error");
    if (err) err.hidden = true;
    if (!box) return;
    if (kind === "hide") { box.hidden = true; return; }
    box.hidden = false;
    box.className = "search-status" + (kind === "loading" ? "" : " " + kind);
    if (sp) sp.hidden = (kind !== "loading");
    if (tx) tx.textContent = text;
  }

  function showSearchError(text, retryFn) {
    var box = document.getElementById("search-status");
    var err = document.getElementById("search-error");
    var tx = document.getElementById("search-error-text");
    if (box) box.hidden = true;
    if (tx) tx.textContent = text;
    if (err) err.hidden = false;
    searchState.retry = retryFn || null;
  }

  function beginSearchOp() {
    clearTimeout(searchState.slowTimer);
    clearTimeout(searchState.timeoutTimer);
    var ctrl = (typeof AbortController === "function") ? new AbortController() : null;
    searchState.ctrl = ctrl;
    searchState.timedOut = false;
    searchState.timeoutTimer = setTimeout(function () {
      searchState.timedOut = true;
      if (ctrl) ctrl.abort();
    }, SEARCH_TIMEOUT_MS);
    return ctrl;
  }

  function endSearchOp() {
    clearTimeout(searchState.slowTimer);
    clearTimeout(searchState.timeoutTimer);
    searchState.ctrl = null;
    searchState.busy = false;
    var btn = document.getElementById("btn-search");
    if (btn) { btn.disabled = false; btn.textContent = "검색"; }
  }

  function doSearch(query) {
    if (searchState.busy) return;
    var q = String(query || "").trim();
    var input = document.getElementById("search-input");
    var results = document.getElementById("search-results");
    if (!q) {
      searchSetStatus("hide", "");
      if (results) { results.hidden = true; results.textContent = ""; }
      if (input) input.focus();
      return;
    }
    if (input && input.value !== q) input.value = q;
    searchState.busy = true;
    var btn = document.getElementById("btn-search");
    if (btn) { btn.disabled = true; btn.textContent = "검색 중…"; }
    if (results) { results.hidden = true; results.textContent = ""; }
    searchSetStatus("loading", "‘" + q + "’ 검색 중… (Open-Meteo 지명 검색)");
    var ctrl = beginSearchOp();
    searchState.slowTimer = setTimeout(function () {
      searchSetStatus("slow", "응답이 평소보다 느립니다(5초 경과). 계속 기다리는 중입니다…");
    }, SEARCH_SLOW_MS);
    var url = GEO_URL + "?name=" + encodeURIComponent(q) + "&count=5&language=ko&format=json";
    var opts = ctrl ? { signal: ctrl.signal } : {};
    window.fetch(url, opts).then(function (r) {
      if (!r.ok) throw new Error("HTTP " + r.status);
      return r.json();
    }).then(function (data) {
      var list = mapOpenMeteo(data);
      if (list.length) {
        endSearchOp();
        showSearchResults(q, list);
        return;
      }
      // Open-Meteo 지명 검색은 한글 지명 일부(태백·춘천 등)를 못 찾는다. 그때는 무료 OpenStreetMap Nominatim으로 한 번 더 찾는다.
      searchSetStatus("loading", "‘" + q + "’을(를) 다른 지명 검색(OpenStreetMap)으로 다시 찾는 중…");
      var nomUrl = NOM_URL + "?q=" + encodeURIComponent(q) + "&format=jsonv2&limit=5&accept-language=ko&addressdetails=1";
      return window.fetch(nomUrl, { headers: { "Accept": "application/json" } }).then(function (r2) {
        if (!r2.ok) throw new Error("HTTP " + r2.status);
        return r2.json();
      }).then(function (arr) {
        endSearchOp();
        var list2 = mapNominatim(arr);
        if (!list2.length) {
          searchSetStatus("ok", "‘" + q + "’ 검색 결과가 없습니다. 다른 이름으로 검색해 보세요(예: 태백, 가평, 춘천).");
          return;
        }
        showSearchResults(q, list2);
      });
    }).catch(function () {
      var timedOut = searchState.timedOut;
      endSearchOp();
      showSearchError(timedOut
        ? "검색 응답이 15초 안에 오지 않아 멈췄습니다. 잠시 후 다시 시도해 주세요."
        : "장소 검색을 하지 못했습니다. 네트워크 연결을 확인하고 다시 시도해 주세요.",
        function () { doSearch(q); });
    });
  }

  function showSearchResults(q, list) {
    searchSetStatus("ok", "‘" + q + "’ 검색 결과 " + list.length + "곳 — 추가할 곳을 골라 주세요.");
    renderSearchResults(list, q);
  }

  function mapOpenMeteo(data) {
    var arr = (data && data.results) || [];
    var out = [];
    arr.forEach(function (r) {
      if (!r || r.latitude === undefined || r.longitude === undefined) return;
      out.push({
        name: r.name || "", admin1: r.admin1 || "", country: r.country || "",
        latitude: r.latitude, longitude: r.longitude
      });
    });
    return out;
  }

  function mapNominatim(arr) {
    if (!Array.isArray(arr)) return [];
    var out = [];
    arr.forEach(function (r) {
      if (!r || r.lat === undefined || r.lon === undefined) return;
      var a = r.address || {};
      var nm = r.name || String(r.display_name || "").split(",")[0].trim();
      if (!nm) return;
      var admin1 = a.province || a.state || a.region || a.county || a.city || "";
      out.push({
        name: nm, admin1: admin1, country: a.country || "",
        latitude: parseFloat(r.lat), longitude: parseFloat(r.lon)
      });
    });
    return out.slice(0, 5);
  }

  function renderSearchResults(list, q) {
    var ul = document.getElementById("search-results");
    if (!ul) return;
    ul.textContent = "";
    ul.hidden = false;
    list.forEach(function (r) {
      var name = r.name || q;
      var sub = [r.admin1, r.country].filter(Boolean).join(" · ");
      var li = el("li", "search-item");
      var info = el("div", "sr-info");
      info.appendChild(el("span", "sr-name", name));
      info.appendChild(el("span", "sr-sub", sub + (r.latitude !== undefined ? " (" + Number(r.latitude).toFixed(2) + ", " + Number(r.longitude).toFixed(2) + ")" : "")));
      var btn = el("button", "tap btn-primary sr-add", "이곳 추가");
      btn.type = "button";
      btn.setAttribute("aria-label", name + " 추가");
      btn.setAttribute("data-add-name", name);
      btn.setAttribute("data-add-admin", r.admin1 || "");
      btn.setAttribute("data-add-country", r.country || "");
      btn.setAttribute("data-add-lat", String(r.latitude));
      btn.setAttribute("data-add-lon", String(r.longitude));
      li.appendChild(info);
      li.appendChild(btn);
      ul.appendChild(li);
    });
  }

  function buildCustomVerdicts(fc, aq) {
    var h = (fc && fc.hourly) || {};
    var times = h.time || [];
    var app = h.apparent_temperature || [], wind = h.wind_speed_10m || [],
      prec = h.precipitation_probability || [], code = h.weather_code || [];
    var pmMap = {};
    if (aq && aq.hourly && aq.hourly.time) {
      var at = aq.hourly.time, ap = aq.hourly.pm2_5 || [];
      for (var k = 0; k < at.length; k++) pmMap[at[k]] = ap[k];
    }
    var map = {};
    for (var t = 0; t < times.length; t++) {
      map[times[t]] = {
        app: app[t], wind: wind[t], prec: prec[t], code: code[t],
        pm: Object.prototype.hasOwnProperty.call(pmMap, times[t]) ? pmMap[times[t]] : null
      };
    }
    var g = [], v = [], availCount = 0, pmMissing = true;
    for (var di = 0; di < D.days.length; di++) {
      for (var si = 0; si < SLOTS.length; si++) {
        var hr = SLOTS[si], day = D.days[di].date;
        var appV = [], windV = [], precV = [], pmV = [];
        for (var dh = -1; dh <= 1; dh++) {
          var rr = map[day + "T" + pad2(hr + dh) + ":00"];
          if (!rr) continue;
          if (rr.app !== null && rr.app !== undefined) appV.push(rr.app);
          if (rr.wind !== null && rr.wind !== undefined) windV.push(rr.wind);
          if (rr.prec !== null && rr.prec !== undefined) precV.push(rr.prec);
          if (rr.pm !== null && rr.pm !== undefined) pmV.push(rr.pm);
        }
        var atRow = map[day + "T" + pad2(hr) + ":00"] || {};
        var avail = appV.length || windV.length || precV.length;
        if (avail) availCount++;
        var w = {
          apparent: appV.length ? Math.round(Math.min.apply(null, appV) * 10) / 10 : null,
          wind: windV.length ? Math.round(Math.max.apply(null, windV) * 10) / 10 : null,
          precip: precV.length ? Math.max.apply(null, precV) : null,
          pm25: pmV.length ? Math.round(Math.max.apply(null, pmV) * 10) / 10 : null,
          code: (atRow.code === undefined) ? null : atRow.code
        };
        if (w.pm25 !== null) pmMissing = false;
        g.push([w.apparent, w.wind, w.precip, w.pm25, w.code]);
        var vs = {};
        ["solo", "child", "elder"].forEach(function (ck) {
          var comp = COMP[WHO_IDX[ck]];
          if (!avail) { vs[ck] = [-1, []]; return; }
          var codes = [];
          if (w.apparent !== null && w.apparent < comp.t) codes.push("apparent");
          if (w.wind !== null && w.wind >= comp.w) codes.push("wind");
          if (w.precip !== null && w.precip >= comp.p) codes.push("precip");
          if (w.pm25 !== null && w.pm25 >= comp.pm) codes.push("pm25");
          vs[ck] = [codes.length === 0 ? 1 : 0, codes];
        });
        v.push(vs);
      }
    }
    return { g: g, v: v, avail: availCount, pmMissing: pmMissing };
  }

  function addCandidate(info) {
    if (searchState.busy) return;
    if (!isFinite(info.lat) || !isFinite(info.lon)) {
      showSearchError("좌표를 읽지 못했습니다. 다른 후보를 골라 보세요.", function () { addCandidate(info); });
      return;
    }
    searchState.busy = true;
    searchSetStatus("loading", "‘" + info.name + "’ 이번 주말 예보를 받는 중… (Open-Meteo)");
    var ctrl = beginSearchOp();
    searchState.slowTimer = setTimeout(function () {
      searchSetStatus("slow", "응답이 평소보다 느립니다(5초 경과). 계속 기다리는 중입니다…");
    }, SEARCH_SLOW_MS);
    var day0 = D.days[0].date, day1 = D.days[D.days.length - 1].date;
    var q = "latitude=" + info.lat + "&longitude=" + info.lon + "&timezone=Asia%2FSeoul&start_date=" + day0 + "&end_date=" + day1 + "&wind_speed_unit=ms";
    var fcUrl = "https://api.open-meteo.com/v1/forecast?" + q + "&hourly=apparent_temperature,wind_speed_10m,precipitation_probability,weather_code";
    var aqUrl = "https://air-quality-api.open-meteo.com/v1/air-quality?" + q + "&hourly=pm2_5";
    var opts = ctrl ? { signal: ctrl.signal, cache: "no-store" } : { cache: "no-store" };
    var fcJob = fetchJSON(fcUrl, opts);
    var aqJob = fetchJSON(aqUrl, opts).catch(function () { return null; });
    Promise.all([fcJob, aqJob]).then(function (res) {
      var fc = res[0], aq = res[1];
      if (!fc || !fc.hourly || !fc.hourly.time) throw new Error("no hourly");
      endSearchOp();
      var hv = buildCustomVerdicts(fc, aq);
      if (!hv.avail) {
        showSearchError("‘" + info.name + "’의 이번 주말 예보를 찾지 못했습니다. 다른 후보를 골라 보세요.", function () { addCandidate(info); });
        return;
      }
      var id = "custom-" + Number(info.lat).toFixed(4) + "-" + Number(info.lon).toFixed(4);
      var item = {
        id: id, name: info.name, admin1: info.admin1 || "", country: info.country || "",
        lat: Number(info.lat), lon: Number(info.lon),
        g: hv.g, v: hv.v, fetchedAt: new Date().toISOString(), pmMissing: hv.pmMissing
      };
      var list = getCustom();
      var replaced = false;
      list.forEach(function (x, i) { if (x.id === id) { list[i] = item; replaced = true; } });
      if (!replaced) list.push(item);
      setCustom(list);
      var ul = document.getElementById("search-results");
      if (ul) { ul.hidden = true; ul.textContent = ""; }
      renderCustom();
      var ci = comboIndex();
      var comp = COMP[state.who];
      var n = okNum(item.v[ci][comp.key]);
      var day = D.days[state.day];
      searchSetStatus("ok", "‘" + info.name + "’을(를) 내가 추가한 곳에 " + (replaced ? "새 예보로 업데이트" : "추가") + "했습니다 — " +
        day.md + " " + day.dow + " " + SLOTS[state.slot] + "시 · " + comp.label + ": " + labelOf(n) +
        (hv.pmMissing ? " (미세먼지는 예보가 없어 뺐습니다)" : "") + ".");
      var cs = document.getElementById("custom-status");
      if (cs) cs.textContent = "‘" + info.name + "’을(를) 추가했습니다. 판정은 지금 고른 날짜·시간·동반 기준으로 표시합니다.";
      updateSaveButtons();
    }).catch(function () {
      var timedOut = searchState.timedOut;
      endSearchOp();
      showSearchError(timedOut
        ? "예보 응답이 15초 안에 오지 않아 멈췄습니다. 잠시 후 다시 시도해 주세요."
        : "‘" + info.name + "’의 예보를 받지 못했습니다. 네트워크 연결을 확인하고 다시 시도해 주세요.",
        function () { addCandidate(info); });
    });
  }

  function removeCustom(id) {
    var list = getCustom();
    var item = null;
    var next = list.filter(function (x) { if (x.id === id) { item = x; return false; } return true; });
    if (!item) return;
    setCustom(next);
    renderCustom();
    var cs = document.getElementById("custom-status");
    if (cs) cs.textContent = "‘" + item.name + "’을(를) 내가 추가한 곳에서 뺐습니다.";
  }

  function renderCustom() {
    var body = document.getElementById("custom-body");
    if (!body) return;
    var list = getCustom();
    var table = document.getElementById("custom-ledger");
    var empty = document.getElementById("custom-empty");
    var cnt = document.getElementById("custom-count");
    if (cnt) cnt.textContent = String(list.length);
    if (empty) empty.hidden = list.length > 0;
    if (table) table.hidden = list.length === 0;
    body.textContent = "";
    var comp = COMP[state.who];
    var ci = comboIndex();
    var thr = pct(comp.t);

    function cell(cls, label, text) {
      var td = el("td", cls);
      td.setAttribute("data-label", label);
      td.appendChild(el("span", "n", text));
      return td;
    }

    list.forEach(function (c) {
      var g = c.g[ci];
      var v = c.v[ci][comp.key];
      var n = okNum(v);
      var tempTxt = (g[0] === null || g[0] === undefined) ? "—" : f1(g[0]) + "℃";
      var tr = el("tr", "lrow " + groupOf(n));
      tr.setAttribute("data-custom-id", c.id);
      tr.setAttribute("data-group", groupOf(n));

      var tdRank = el("td", "c-rank");
      tdRank.setAttribute("data-label", "구분");
      tdRank.appendChild(el("span", "custom-tag", "직접 추가"));
      var sub = [c.admin1, c.country].filter(Boolean).join(" · ");
      if (sub) tdRank.appendChild(el("span", "custom-sub", sub));

      var tdName = el("td", "c-name");
      tdName.setAttribute("data-label", "장소");
      tdName.appendChild(el("span", "pname", c.name));

      var tdGauge = el("td", "c-gauge");
      tdGauge.setAttribute("data-label", "체감 눈금");
      var mg = el("div", "mgauge");
      mg.setAttribute("role", "img");
      mg.setAttribute("aria-label", c.name + " 체감 " + tempTxt + ", " + comp.label + " 기준 " + comp.t + "℃");
      var zone = el("span", "mg-zone"); zone.style.width = thr + "%"; mg.appendChild(zone);
      var tline = el("span", "mg-thr"); tline.style.left = thr + "%"; mg.appendChild(tline);
      if (g[0] !== null && g[0] !== undefined) {
        var dot = el("span", "mg-dot"); dot.style.left = pct(g[0]) + "%"; mg.appendChild(dot);
      }
      tdGauge.appendChild(mg);

      var tdV = el("td", "c-verdict");
      tdV.setAttribute("data-label", "판정");
      tdV.appendChild(el("span", "badge " + groupOf(n), labelOf(n)));
      var whyTxt = (v[1] || []).map(function (code) { return reasonText(code, g, comp); }).join(" · ") || (n === 1 ? "기준 안" : "");
      var why = el("span", "why", whyTxt); why.title = whyTxt; tdV.appendChild(why);

      var tdA = el("td", "c-act");
      tdA.setAttribute("data-label", "저장·길찾기");
      var acts = el("div", "acts");
      var ics = el("a", "act act-ics", ".ics 저장");
      ics.href = "#";
      ics.setAttribute("download", "");
      ics.setAttribute("data-ics-custom", c.id);
      ics.title = c.name + " 일정을 지금 설정(날짜·시간·동반)대로 캘린더에 저장 (.ics)";
      acts.appendChild(ics);
      var kak = el("a", "act", "카카오맵");
      kak.href = "https://map.kakao.com/link/search/" + encodeURIComponent(c.name);
      kak.target = "_blank"; kak.rel = "noopener"; kak.title = c.name + " 카카오맵에서 찾기";
      acts.appendChild(kak);
      var nav = el("a", "act", "네이버지도");
      nav.href = "https://map.naver.com/p/search/" + encodeURIComponent(c.name);
      nav.target = "_blank"; nav.rel = "noopener"; nav.title = c.name + " 네이버지도에서 찾기";
      acts.appendChild(nav);
      var rm = el("button", "savebtn custom-remove", "빼기");
      rm.type = "button";
      rm.setAttribute("data-custom-remove", c.id);
      rm.title = c.name + "을(를) 내가 추가한 곳에서 빼기";
      acts.appendChild(rm);
      tdA.appendChild(acts);

      tr.appendChild(tdRank);
      tr.appendChild(tdName);
      tr.appendChild(tdGauge);
      tr.appendChild(cell("c-temp", "체감", tempTxt));
      tr.appendChild(cell("c-wind", "바람", (g[1] === null || g[1] === undefined) ? "—" : f1(g[1]) + "m/s"));
      tr.appendChild(cell("c-precip", "강수", (g[2] === null || g[2] === undefined) ? "—" : g[2] + "%"));
      tr.appendChild(cell("c-pm", "미세먼지", pmText(g[3])));
      tr.appendChild(tdV);
      tr.appendChild(tdA);
      body.appendChild(tr);
    });
  }

  function initSearch() {
    var form = document.getElementById("search-form");
    if (!form) return;
    form.addEventListener("submit", function (ev) {
      ev.preventDefault();
      var input = document.getElementById("search-input");
      doSearch(input ? input.value : "");
    });
    var retry = document.getElementById("btn-search-retry");
    if (retry) retry.addEventListener("click", function () {
      var fn = searchState.retry;
      if (typeof fn === "function") fn();
    });
    var ul = document.getElementById("search-results");
    if (ul) ul.addEventListener("click", function (ev) {
      var b = ev.target.closest ? ev.target.closest("button.sr-add") : null;
      if (!b) return;
      addCandidate({
        name: b.getAttribute("data-add-name") || "",
        admin1: b.getAttribute("data-add-admin") || "",
        country: b.getAttribute("data-add-country") || "",
        lat: parseFloat(b.getAttribute("data-add-lat")),
        lon: parseFloat(b.getAttribute("data-add-lon"))
      });
    });
    document.addEventListener("click", function (ev) {
      var rm = ev.target.closest ? ev.target.closest("[data-custom-remove]") : null;
      if (rm) removeCustom(rm.getAttribute("data-custom-remove"));
    });
    renderCustom();
  }

  // ── 시작 ──────────────────────────────────────────────────────
  function start() {
    initState();
    if (PLACE) applyPlace(); else applyLedger();
    bindControls();
    bindPlaceActions();
    bindRowActions();
    renderPicked();
    renderSaved();
    initNotify();
    initLive();
    initSearch();
    persist(false);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();

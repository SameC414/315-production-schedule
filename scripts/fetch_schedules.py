#!/usr/bin/env python3
"""Fetch live Idolmaster SideM schedules from 3 official sources using a rolling JST window.

Sources:
  1. アイドルマスター ポータル (cmsapi-frontend.idolmaster-official.jp)
  2. Lantis SideM 公式サイト (releaseinfo / event / radio)
  3. 315 PASSION CONTENTS / ASOBI STORE (asobistory.asobistore.jp/info/list/)

Outputs ../data/schedules.json relative to this script.
"""

from __future__ import annotations

import calendar
import datetime
import html as html_lib
import json
import pathlib
import re
import unicodedata
import urllib.parse
import urllib.request

JST = datetime.timezone(datetime.timedelta(hours=9))
USER_AGENT = "Mozilla/5.0 (compatible; 315ScheduleBot/1.0; +https://github.com/SameC414/315-production-schedule)"
CATALOG_RE = re.compile(r"(?<![A-Za-z0-9])(LA[A-Z]{2}-\d{4,6})(?![A-Za-z0-9])", re.IGNORECASE)
CMS_PATH_RE = re.compile(r"^cms_content/[^\s]+\.html$", re.IGNORECASE)

TICKET_TITLE_KWS = ("先行", "チケット", "抽選", "一般発売", "開催決定", "受付開始", "販売開始", "申込")
TICKET_SKIP_KWS = ("グッズ", "物販", "生配信", "告知まとめ", "舞台挨拶", "続映", "カレーパン", "業務報告書")
PERIOD_LABEL_RE = re.compile(
    r"^[★✦■◆●▼◇・]?\s*(?:チケット)?(?:抽選)?(?:先行)?(?:受付期間|申込期間|申込み期間|応募期間|販売期間)(?:[：:].*)?$"
)
DATE_RANGE_RE = re.compile(
    r"(\d{4})年\s*(\d{1,2})月\s*(\d{1,2})日[^\n～〜~]*?[～〜~]\s*(?:(\d{4})年\s*)?(\d{1,2})月\s*(\d{1,2})日(?:\s*[\(（][^\)）]*[\)）])?(?:\s*(\d{1,2}\s*[:：]\s*\d{2}))?"
)
TIER_HEADING_RE = re.compile(
    r"(アソビストア[^\n。、]{0,20}先行|一般会員先行|プレミアム会員[^\n。、]{0,12}先行|[^\n。、]{0,16}最速先行|CD封入先行|プレイガイド[^\n。、]{0,12}先行|一般発売[^\n。、]{0,14}|配信チケット[^\n。、]{0,8}|現地チケット[^\n。、]{0,8})"
)
STOP_RE = re.compile(r"(長野|幕張|東京|大阪|横浜|名古屋|神戸|福岡)公演")
DIRECT_TICKET_URL_RE = re.compile(r"https?://(?:asobiticket\d*\.asobistore\.jp|asobistage\.asobistore\.jp|eplus\.jp)[^\s\"'<>）)]+")

OUT_PATH = pathlib.Path(__file__).resolve().parent.parent / "data" / "schedules.json"


def add_months(year: int, month: int, delta: int) -> tuple[int, int]:
    total = (year * 12 + (month - 1)) + delta
    return total // 12, (total % 12) + 1


def month_last_day(year: int, month: int) -> int:
    return calendar.monthrange(year, month)[1]


def build_rolling_window(now_jst: datetime.datetime) -> tuple[str, str, list[tuple[str, str]], datetime.date]:
    sy, sm = add_months(now_jst.year, now_jst.month, -1)
    ey, em = add_months(now_jst.year, now_jst.month, 7)
    range_start = f"{sy:04d}-{sm:02d}-01"
    range_end = f"{ey:04d}-{em:02d}-{month_last_day(ey, em):02d}"

    chunks: list[tuple[str, str]] = []
    for offset in range(-1, 8, 2):
        cy1, cm1 = add_months(now_jst.year, now_jst.month, offset)
        cy2, cm2 = add_months(now_jst.year, now_jst.month, offset + 1)
        c_start = f"{cy1:04d}-{cm1:02d}-01 00:00:00"
        c_end = f"{cy2:04d}-{cm2:02d}-{month_last_day(cy2, cm2):02d} 23:59:59"
        chunks.append((c_start, c_end))

    ry, rm = add_months(now_jst.year, now_jst.month, 4)
    radio_end = datetime.date(ry, rm, month_last_day(ry, rm))
    return range_start, range_end, chunks, radio_end


def http_get(url: str, timeout: int = 20) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def strip_html(text: str | None) -> str:
    if not text:
        return ""
    s = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    s = re.sub(r"</(?:p|div|li|tr|h[1-6])>", "\n", s, flags=re.IGNORECASE)
    s = re.sub(r"<[^>]+>", "", s)
    s = html_lib.unescape(s)
    lines = [re.sub(r"[ \t\u3000]+", " ", ln).strip() for ln in s.splitlines()]
    lines = [ln for ln in lines if ln]
    return "\n".join(lines)


def clean_description(text: str, limit: int = 240) -> str:
    clean = re.sub(r"\s+", " ", text or "").strip()
    if not clean or CMS_PATH_RE.match(clean):
        return ""
    if len(clean) <= limit:
        return clean
    return clean[: limit - 1].rstrip() + "…"


def normalize_category(raw_cat: str) -> str:
    c = (raw_cat or "").strip()
    if not c:
        return "その他"
    if any(k in c for k in ["ミュージック", "CD", "音楽", "リリース"]):
        return "ミュージック"
    if "ラジオ" in c:
        return "ラジオ"
    if any(k in c for k in ["配信番組", "動画", "ムービー", "アニメ"]):
        return "配信番組"
    if any(k in c for k in ["ゲーム", "1コマ"]):
        return "ゲーム"
    if any(k in c for k in ["ライブ", "イベント"]):
        return "ライブ・イベント"
    return "コラボ・グッズ"


def extract_catalog(text: str) -> str:
    m = CATALOG_RE.search(text or "")
    return m.group(1).upper() if m else ""


def fetch_portal(range_start: str, range_end: str, chunks: list[tuple[str, str]]) -> list[dict]:
    token_data = json.loads(
        http_get("https://cmsapi-frontend.idolmaster-official.jp/sitern/api/cmsbase/Token/get")
    )
    token = token_data["data"]["token"]

    seen_keys: set[tuple[str, str, str]] = set()
    results: list[dict] = []

    for start_dt, end_dt in chunks:
        params = urllib.parse.urlencode(
            {
                "site": "jp",
                "ip": "idolmaster",
                "token": token,
                "sort": "asc",
                "limit": "200",
                "data": json.dumps(
                    {
                        "category": ["SCHEDULE"],
                        "brand": ["SIDEM"],
                        "target_start_date": start_dt,
                        "target_end_date": end_dt,
                    }
                ),
            }
        )
        url = f"https://cmsapi-frontend.idolmaster-official.jp/sitern/api/idolmaster/Article/list?{params}"
        payload = json.loads(http_get(url))
        articles = (payload.get("data") or {}).get("article_list") or []
        print(f"[portal] {start_dt[:10]}..{end_dt[:10]}: {len(articles)} raw")

        for a in articles:
            es = a.get("event_startdate")
            if not es:
                continue
            start_str = datetime.datetime.fromtimestamp(int(es), JST).strftime("%Y-%m-%d")
            ee = a.get("event_enddate") or es
            end_str = datetime.datetime.fromtimestamp(int(ee), JST).strftime("%Y-%m-%d")
            if end_str < range_start or start_str > range_end:
                continue

            title = strip_html(a.get("title") or "").replace("\n", " ")
            if not title:
                continue

            art_id = str(a.get("_id") or a.get("_p_key") or title)
            dedup_key = (art_id, start_str, title)
            if dedup_key in seen_keys:
                continue
            seen_keys.add(dedup_key)

            subcats = (a.get("categories") or {}).get("subcategory") or []
            raw_cat = subcats[0].get("name", "") if subcats else ""
            if len(subcats) > 1 and any(s.get("name") == "ライブ・イベント" for s in subcats):
                raw_cat = "ライブ・イベント"
            cat = normalize_category(raw_cat)

            event_url = (a.get("event_url") or "").strip()
            target_url = event_url or "https://idolmaster-official.jp/schedule"

            raw_info = strip_html(a.get("information") or "")
            raw_content = strip_html(a.get("content") or "")
            desc = clean_description(raw_info if raw_info else raw_content, 240)
            if not desc and raw_info and raw_content:
                desc = clean_description(raw_content, 240)

            venue = strip_html(a.get("event_place") or "").replace("\n", " ")
            time_text = strip_html(a.get("event_dspdate") or "").replace("\n", " ")
            if len(time_text) > 56:
                time_text = clean_description(time_text, 56)

            catalog = extract_catalog(f"{title} {event_url} {raw_info}")
            is_multi_day = end_str > start_str

            results.append(
                {
                    "id": f"portal-{art_id}-{start_str}",
                    "source": "portal",
                    "startDate": start_str,
                    "endDate": end_str,
                    "isMultiDay": is_multi_day,
                    "timeText": time_text,
                    "title": title,
                    "rawTitle": title,
                    "category": cat,
                    "rawCategory": raw_cat or "スケジュール",
                    "venue": venue,
                    "description": desc,
                    "url": target_url,
                    "externalUrl": "",
                    "catalogCode": catalog,
                    "repeat": bool(a.get("repeat")),
                }
            )
    return results


def fetch_lantis_releases(range_start: str) -> list[dict]:
    base_url = "https://www.lantis.jp/sidem/releaseinfo/"
    body = http_get(base_url)
    boxes = body.split('<div class="release_box">')[1:]
    results: list[dict] = []
    seen: set[tuple[str, str]] = set()

    for idx, box in enumerate(boxes):
        dm = re.search(r'<div class="date">.*?(\d{4})[./](\d{1,2})[./](\d{1,2})', box, re.S)
        tm = re.search(r"<h2>(.*?)</h2>", box, re.S)
        if not dm or not tm:
            continue
        dt = f"{dm.group(1)}-{int(dm.group(2)):02d}-{int(dm.group(3)):02d}"
        if dt < range_start:
            continue
        title = strip_html(tm.group(1)).replace("\n", " ")
        lm = re.search(r'href="(release_[^"]+)"', box)
        url = (base_url + lm.group(1)) if lm else base_url

        rc = re.search(r'<div class="release_contents">(.*?)(?:</div>\s*</div>|<h3>)', box, re.S)
        raw_desc = strip_html(rc.group(1) if rc else box)
        raw_desc = re.sub(r"詳細はこちら>+.*", "", raw_desc).strip()
        catalog = extract_catalog(f"{url} {title} {raw_desc}")
        desc = clean_description(raw_desc, 240)

        key = (dt, catalog or title)
        if key in seen:
            continue
        seen.add(key)

        results.append(
            {
                "id": f"lantis-rel-{catalog or idx}-{dt}",
                "source": "lantis",
                "startDate": dt,
                "endDate": dt,
                "isMultiDay": False,
                "timeText": "発売日",
                "title": title,
                "rawTitle": title,
                "category": "ミュージック",
                "rawCategory": "リリース情報",
                "venue": "",
                "description": desc,
                "url": url,
                "externalUrl": "",
                "catalogCode": catalog,
                "repeat": False,
            }
        )
    print(f"[lantis-release] {len(results)} items >= {range_start}")
    return results


def fetch_lantis_events(range_start: str) -> list[dict]:
    base_url = "https://www.lantis.jp/sidem/event/"
    body = http_get(base_url)
    boxes = body.split('<div class="event_box">')[1:]
    results: list[dict] = []

    for idx, box in enumerate(boxes):
        tm = re.search(r"<h2>(.*?)</h2>", box, re.S)
        if not tm:
            continue
        plain = strip_html(box)
        dm = re.search(r"(?:日程|開催日|日時)[：:]\s*(\d{4})年(\d{1,2})月(\d{1,2})日", plain)
        if not dm:
            continue
        dt = f"{dm.group(1)}-{int(dm.group(2)):02d}-{int(dm.group(3)):02d}"
        if dt < range_start:
            continue

        title = strip_html(tm.group(1)).replace("\n", " ")
        anchor_m = re.search(r'<div class="date"\s+id="([^"]+)"', box)
        url = f"{base_url}#{anchor_m.group(1)}" if anchor_m else base_url

        venue_m = re.search(r"会場[：:]\s*([^\n]+)", plain)
        venue = clean_description(venue_m.group(1), 80) if venue_m else ""

        time_m = re.search(r"(1回目[：:][^\n]+)", plain)
        if not time_m:
            time_m = re.search(r"(\d{1,2}:\d{2}\s*開場[^\n]{0,40})", plain)
        time_text = clean_description(time_m.group(1), 56) if time_m else ""

        ev_start = plain.find("■イベント概要■")
        snippet_src = plain[ev_start:] if ev_start != -1 else plain
        desc = clean_description(snippet_src, 240)

        results.append(
            {
                "id": f"lantis-ev-{idx}-{dt}",
                "source": "lantis",
                "startDate": dt,
                "endDate": dt,
                "isMultiDay": False,
                "timeText": time_text,
                "title": title,
                "rawTitle": title,
                "category": "ライブ・イベント",
                "rawCategory": "イベント情報",
                "venue": venue,
                "description": desc,
                "url": url,
                "externalUrl": "",
                "catalogCode": extract_catalog(plain),
                "repeat": False,
            }
        )

        # Also extract multi-day ticket lottery/application period inside Lantis event_box
        lines = [ln.strip() for ln in plain.splitlines() if ln.strip()]
        for li, ln in enumerate(lines):
            if not PERIOD_LABEL_RE.match(ln):
                continue
            block = " ".join(lines[li : li + 3])
            dm_r = DATE_RANGE_RE.search(block)
            if not dm_r:
                continue
            sy, sm, sd = int(dm_r.group(1)), int(dm_r.group(2)), int(dm_r.group(3))
            ey = int(dm_r.group(4)) if dm_r.group(4) else (sy + 1 if int(dm_r.group(5)) < sm else sy)
            em, ed = int(dm_r.group(5)), int(dm_r.group(6))
            end_t = (dm_r.group(7) or "").replace("：", ":").replace(" ", "")
            s_str = f"{sy:04d}-{sm:02d}-{sd:02d}"
            e_str = f"{ey:04d}-{em:02d}-{ed:02d}"
            if s_str == e_str or e_str < range_start:
                continue
            eplus_m = DIRECT_TICKET_URL_RE.search(" ".join(lines[max(0, li - 3) : li + 5]))
            results.append(
                {
                    "id": f"lantis-tkt-{idx}-{s_str}-{e_str}",
                    "source": "lantis",
                    "startDate": s_str,
                    "endDate": e_str,
                    "isMultiDay": True,
                    "subKind": "ticket_lottery",
                    "endTime": end_t,
                    "timeText": f"{sm}/{sd}〜{em}/{ed}" + (f" {end_t}まで" if end_t else ""),
                    "title": f"【チケット抽選】{title}",
                    "rawTitle": title,
                    "category": "ライブ・イベント",
                    "rawCategory": "チケット受付",
                    "venue": venue,
                    "description": desc,
                    "url": url,
                    "externalUrl": eplus_m.group(0) if eplus_m else "",
                    "catalogCode": extract_catalog(plain),
                    "repeat": False,
                }
            )
    print(f"[lantis-event] {len(results)} items (incl. ticket periods) >= {range_start}")
    return results


def _extract_live_name(article_title: str) -> str:
    t = unicodedata.normalize("NFKC", article_title or "").strip()
    if "SideMF@NFES" in t or "Wanna step in" in t or "F@NTASTIC BATTLE FES" in t:
        return "F＠NTASTIC BATTLE FES ～Wanna step in～"
    m_d = re.search(r"『([^』]{4,80})』", t)
    if m_d:
        return m_d.group(1).strip()
    m_s = re.search(r"「([^」]{4,80})」", t)
    if m_s:
        return m_s.group(1).strip()
    return re.sub(r"^【[^】]+】\s*", "", t)[:52].strip()


def _canon_key_part(s: str) -> str:
    n = unicodedata.normalize("NFKC", s or "").lower()
    return re.sub(r"[\s\u3000()（）【】・:：~～\-_]+", "", n)


def fetch_portal_ticket_periods(range_start: str) -> list[dict]:
    token_data = json.loads(
        http_get("https://cmsapi-frontend.idolmaster-official.jp/sitern/api/cmsbase/Token/get")
    )
    token = token_data["data"]["token"]
    params = urllib.parse.urlencode(
        {
            "site": "jp",
            "ip": "idolmaster",
            "token": token,
            "sort": "desc",
            "limit": "80",
            "data": json.dumps({"category": ["NEWS"], "brand": ["SIDEM"]}),
        }
    )
    payload = json.loads(
        http_get(f"https://cmsapi-frontend.idolmaster-official.jp/sitern/api/idolmaster/Article/list?{params}")
    )
    articles = (payload.get("data") or {}).get("article_list") or []

    candidates: list[dict] = []
    for a in articles:
        title = strip_html(a.get("title") or "").replace("\n", " ")
        subcats = [s.get("name", "") for s in (a.get("categories") or {}).get("subcategory") or []]
        if "ライブ・イベント" not in subcats:
            continue
        if not any(k in title for k in TICKET_TITLE_KWS):
            continue
        if any(bad in title for bad in TICKET_SKIP_KWS) and not any(
            tk in title for tk in ("先行", "チケット", "一般発売", "開催決定")
        ):
            continue
        url = re.sub(r"\.html$", "", (a.get("url") or "").strip())
        if not url:
            continue
        candidates.append({"url": url, "title": title, "id": str(a.get("_id") or ""), "dspdate": a.get("dspdate") or ""})
        if len(candidates) >= 25:
            break

    raw_periods: list[dict] = []
    for cand in candidates:
        try:
            html_body = http_get(cand["url"])
        except Exception as err:
            print(f"[portal-ticket] skip {cand['url']}: {err}")
            continue
        nd_m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html_body, re.S)
        if not nd_m:
            continue
        try:
            page_data = json.loads(nd_m.group(1))["props"]["pageProps"]["data"]
        except (KeyError, ValueError):
            continue
        lines = [ln.strip() for ln in strip_html(page_data.get("content") or "").splitlines() if ln.strip()]
        live_name = _extract_live_name(cand["title"])
        title_stops = STOP_RE.findall(cand["title"])
        default_stop = (title_stops[0] + "公演") if len(set(title_stops)) == 1 else ""

        for idx, ln in enumerate(lines):
            if not PERIOD_LABEL_RE.match(ln):
                continue
            block = " ".join(lines[idx : idx + 3])
            dm = DATE_RANGE_RE.search(block)
            if not dm:
                continue
            sy, sm, sd = int(dm.group(1)), int(dm.group(2)), int(dm.group(3))
            ey = int(dm.group(4)) if dm.group(4) else (sy + 1 if int(dm.group(5)) < sm else sy)
            em, ed = int(dm.group(5)), int(dm.group(6))
            end_time = (dm.group(7) or "").replace("：", ":").replace(" ", "")
            start_str = f"{sy:04d}-{sm:02d}-{sd:02d}"
            end_str = f"{ey:04d}-{em:02d}-{ed:02d}"
            if start_str == end_str or end_str < range_start:
                continue

            # Look back across short heading lines for tier name & stop qualifier
            prev_lines = lines[max(0, idx - 12) : idx]
            tier = ""
            stop = ""
            for pl in reversed(prev_lines):
                if not stop:
                    sm_hit = STOP_RE.search(pl)
                    if sm_hit and len(pl) <= 45:
                        stop = sm_hit.group(1) + "公演"
                if not tier and len(pl) <= 38 and "。" not in pl and "、" not in pl:
                    # Skip generic section wrappers
                    if pl.strip() in ("現地チケット情報", "チケット情報", "チケット販売情報", "販売情報"):
                        continue
                    tm = TIER_HEADING_RE.search(pl)
                    if tm:
                        tier = tm.group(1).strip("◆★✦■●▼◇・ ")
            # Direct reception link within next 6 lines
            direct_url = ""
            for nl in lines[idx + 1 : idx + 7]:
                um = DIRECT_TICKET_URL_RE.search(nl)
                if um:
                    direct_url = um.group(0).rstrip(".,、。")
                    break

            if not stop:
                stop = default_stop
            used_fallback_tier = False
            if not tier:
                used_fallback_tier = True
                if "asobistage" in direct_url:
                    tier = "配信チケット"
                elif any("配信チケット" in pl for pl in prev_lines[-3:]):
                    tier = "配信チケット"
                elif "一般発売" in cand["title"]:
                    tier = "一般発売(先着)"
                elif "先行" in cand["title"]:
                    tier = "先行受付"
                else:
                    tier = "チケット受付"
            # Normalize generic 配信チケット情報 -> 配信チケット
            tier = re.sub(r"情報$", "", tier).strip()

            if "先行" in tier or "抽選" in tier:
                sub_kind = "ticket_lottery"
                prefix = "【チケット抽選】"
            elif "配信" in tier:
                sub_kind = "ticket_stream"
                prefix = "【配信チケット】"
            else:
                sub_kind = "ticket_sale"
                prefix = "【チケット販売】"

            parts = [live_name]
            if stop and stop not in live_name:
                parts.append(stop)
            if tier and tier not in live_name:
                parts.append(tier)
            full_title = prefix + " ".join(parts)

            time_text = f"{sm}/{sd}〜{em}/{ed}" + (f" {end_time}まで" if end_time else "")
            desc = f"{tier}（{start_str}〜{end_str}" + (f" {end_time}まで" if end_time else "") + "）。詳細は公式ニュースまたは受付ページをご確認ください。"

            raw_periods.append(
                {
                    "id": f"portal-tkt-{cand['id']}-{start_str}-{end_str}-{len(raw_periods)}",
                    "source": "portal",
                    "startDate": start_str,
                    "endDate": end_str,
                    "isMultiDay": True,
                    "subKind": sub_kind,
                    "endTime": end_time,
                    "timeText": time_text,
                    "title": full_title,
                    "rawTitle": cand["title"],
                    "category": "ライブ・イベント",
                    "rawCategory": "チケット受付",
                    "venue": stop,
                    "description": clean_description(desc, 240),
                    "url": cand["url"],
                    "externalUrl": direct_url,
                    "catalogCode": "",
                    "repeat": False,
                    "_dedupKey": (
                        _canon_key_part(live_name),
                        _canon_key_part(stop),
                        start_str,
                        end_str,
                        _canon_key_part(tier),
                    ),
                    "_isFallback": used_fallback_tier,
                    "_tierLen": len(tier),
                    "_dspdate": cand["dspdate"],
                }
            )

    # Deduplicate across repeat/reminder news articles (prefer non-fallback, direct reception URL & newer article)
    chosen: dict[tuple, dict] = {}
    for item in raw_periods:
        dk = item["_dedupKey"]
        prev = chosen.get(dk)
        if prev is None:
            chosen[dk] = item
        else:
            prev_score = (0 if prev["_isFallback"] else 1, 1 if prev["externalUrl"] else 0, prev["_tierLen"], prev["_dspdate"])
            cur_score = (0 if item["_isFallback"] else 1, 1 if item["externalUrl"] else 0, item["_tierLen"], item["_dspdate"])
            if cur_score > prev_score:
                chosen[dk] = item

    # Drop fallback/generic entries when a specific tier exists for the exact same (live, stop, start, end)
    by_slot: dict[tuple, list[dict]] = {}
    for item in chosen.values():
        slot = (item["_dedupKey"][0], item["_dedupKey"][1], item["startDate"], item["endDate"])
        by_slot.setdefault(slot, []).append(item)

    results: list[dict] = []
    for slot_items in by_slot.values():
        specific = [x for x in slot_items if not x["_isFallback"]]
        keep = specific if specific else slot_items
        for item in keep:
            item.pop("_dedupKey", None)
            item.pop("_isFallback", None)
            item.pop("_tierLen", None)
            item.pop("_dspdate", None)
            results.append(item)

    results.sort(key=lambda e: (e["endDate"], e["startDate"], e["title"]))
    print(f"[portal-ticket] {len(results)} deduplicated ticket periods from {len(candidates)} articles")
    return results


def fetch_lantis_radio(range_start: str, radio_end: datetime.date) -> list[dict]:
    url = "https://www.lantis.jp/sidem/radio/"
    body = http_get(url)
    plain = strip_html(body)
    results: list[dict] = []

    if "毎週金曜" in plain and "21:00" in plain:
        sy, sm, sd = map(int, range_start.split("-"))
        cur = datetime.date(sy, sm, sd)
        while cur <= radio_end:
            if cur.weekday() == 4:  # Friday
                dt = cur.strftime("%Y-%m-%d")
                results.append(
                    {
                        "id": f"lantis-radio-{dt}",
                        "source": "lantis",
                        "startDate": dt,
                        "endDate": dt,
                        "isMultiDay": False,
                        "timeText": "21:00〜",
                        "title": "アイドルマスター SideM ラジオ 315プロNight!",
                        "rawTitle": "アイドルマスター SideM ラジオ 315プロNight!",
                        "category": "ラジオ",
                        "rawCategory": "ラジオ",
                        "venue": "ニコニコ公式生放送",
                        "description": "毎週金曜日21:00よりニコニコ公式生放送にて配信中。お便り・ふつおた投稿フォームはLantis公式ラジオページから利用できます。",
                        "url": url,
                        "externalUrl": "https://ch.nicovideo.jp/sidem",
                        "catalogCode": "",
                        "repeat": True,
                    }
                )
            cur += datetime.timedelta(days=1)
    print(f"[lantis-radio] {len(results)} weekly Friday items ({range_start}..{radio_end})")
    return results


def fetch_asobistory(range_start: str) -> list[dict]:
    base = "https://asobistory.asobistore.jp"
    url = f"{base}/info/list/"
    body = http_get(url)
    items = re.findall(r'<li class="info">(.*?)</li>', body, re.S)
    results: list[dict] = []

    for idx, item in enumerate(items):
        hm = re.search(r"<header>\s*(\d{4})/(\d{1,2})/(\d{1,2})", item)
        if not hm:
            continue
        dt = f"{hm.group(1)}-{int(hm.group(2)):02d}-{int(hm.group(3)):02d}"
        if dt < range_start:
            continue

        lk = re.search(r'href="([^"]+)"', item)
        detail_url = (base + lk.group(1)) if lk else url
        ps = re.findall(r"<p[^>]*>(.*?)</p>", item, re.S)
        raw_title = strip_html(ps[0]).replace("\n", " ") if ps else "お知らせ"
        raw_body = strip_html(ps[1]) if len(ps) > 1 else ""

        ep_title_m = re.search(r"■タイトル\s*\n\s*([^\n]+)", raw_body)
        ep_cast_m = re.search(r"■登場アイドル\s*\n((?:\s*[・•][^\n]+\n?)+)", raw_body)
        time_m = re.search(r"\d{4}年\d{1,2}月\d{1,2}日\([^)]+\)\s*(\d{1,2}:\d{2})", raw_body)
        time_text = time_m.group(1) if time_m else ""

        title = raw_title
        if "アイドルたちの1コマ" in raw_title and ep_title_m:
            ep_title = ep_title_m.group(1).strip()
            cast_list = (
                [re.sub(r"^[・•\s]+", "", ln).strip() for ln in ep_cast_m.group(1).splitlines() if ln.strip()]
                if ep_cast_m
                else []
            )
            cast_str = "・".join(cast_list)
            title = f"「アイドルたちの1コマ」{ep_title}" + (f"（{cast_str}）" if cast_str else "")
        elif "315プロダクション エピソード" in raw_title:
            sub_m = re.search(r"「(CONNECT WITH [^」]+)」", raw_body)
            if sub_m:
                title = f"{sub_m.group(1)} 新ストーリー公開"

        desc_body = re.sub(r"^いつも本サービスをご利用いただき、ありがとうございます。\s*", "", raw_body).strip()
        desc = clean_description(desc_body, 240)

        results.append(
            {
                "id": f"asobi-{idx}-{dt}",
                "source": "asobi",
                "startDate": dt,
                "endDate": dt,
                "isMultiDay": False,
                "timeText": time_text,
                "title": title,
                "rawTitle": raw_title,
                "category": "ゲーム",
                "rawCategory": "315コンテンツ",
                "venue": "ASOBI STORE（315 PASSION CONTENTS）",
                "description": desc,
                "url": detail_url,
                "externalUrl": "",
                "catalogCode": "",
                "repeat": False,
            }
        )
    print(f"[asobi] {len(results)} items >= {range_start}")
    return results


def _stable_event_keys(ev: dict) -> list[tuple]:
    keys: list[tuple] = []
    ev_id = ev.get("id") or ""
    if ev_id:
        keys.append(("id", ev_id))
    src = ev.get("source") or ""
    s_dt = ev.get("startDate") or ""
    e_dt = ev.get("endDate") or s_dt
    url = ev.get("url") or ""
    if src == "asobi" and url:
        keys.append(("asobi-url", s_dt, url))
    sub_kind = ev.get("subKind") or ""
    if sub_kind:
        keys.append(("tkt", sub_kind, s_dt, e_dt, _canon_key_part(ev.get("title") or "")))
    cat_code = ev.get("catalogCode") or ""
    if src == "lantis" and cat_code:
        keys.append(("lantis-cat", ev.get("category") or "", s_dt, cat_code))
    keys.append(("canon", src, s_dt, e_dt, _canon_key_part(ev.get("title") or "")))
    return keys


def load_existing_added_at(path: pathlib.Path) -> dict[tuple, str]:
    mapping: dict[tuple, str] = {}
    if not path.exists():
        return mapping
    try:
        old_data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return mapping
    for ev in old_data.get("events") or []:
        ts = (ev.get("addedAt") or "").strip()
        if not ts:
            continue
        for k in _stable_event_keys(ev):
            prev = mapping.get(k)
            if prev is None or ts < prev:
                mapping[k] = ts
    return mapping


def main() -> None:
    now_jst = datetime.datetime.now(JST)
    now_iso = now_jst.isoformat(timespec="seconds")
    range_start, range_end, chunks, radio_end = build_rolling_window(now_jst)
    print(f"Rolling JST window: {range_start} .. {range_end} (radio through {radio_end})")

    existing_added = load_existing_added_at(OUT_PATH)

    events: list[dict] = []
    errors: list[dict] = []

    fetchers = [
        ("portal", lambda: fetch_portal(range_start, range_end, chunks)),
        ("portal-ticket", lambda: fetch_portal_ticket_periods(range_start)),
        ("lantis-release", lambda: fetch_lantis_releases(range_start)),
        ("lantis-event", lambda: fetch_lantis_events(range_start)),
        ("lantis-radio", lambda: fetch_lantis_radio(range_start, radio_end)),
        ("asobi", lambda: fetch_asobistory(range_start)),
    ]

    for name, fn in fetchers:
        try:
            events.extend(fn())
        except Exception as err:
            print(f"[ERROR] {name}: {err}")
            errors.append({"source": name, "message": str(err)})

    if not events:
        raise RuntimeError(f"No events fetched from any source: {errors}")

    new_count = 0
    for ev in events:
        found = ""
        for k in _stable_event_keys(ev):
            ts = existing_added.get(k)
            if ts:
                found = ts
                break
        if found:
            ev["addedAt"] = found
        else:
            ev["addedAt"] = now_iso
            new_count += 1

    events.sort(key=lambda e: (e["startDate"], e["isMultiDay"], e["source"], e["title"]))

    max_end = max(e["endDate"] for e in events)
    effective_end = max(range_end, max_end)

    source_counts: dict[str, int] = {"portal": 0, "lantis": 0, "asobi": 0}
    for e in events:
        source_counts[e["source"]] = source_counts.get(e["source"], 0) + 1

    print(f"[addedAt] preserved {len(events) - new_count}, newly stamped {new_count} at {now_iso}")

    payload = {
        "fetchedAt": now_iso,
        "range": {"start": range_start, "end": effective_end},
        "sourceCounts": source_counts,
        "errors": errors,
        "sources": {
            "portal": {
                "id": "portal",
                "name": "ポータル",
                "fullName": "アイマス ポータル",
                "url": "https://idolmaster-official.jp/schedule",
                "color": "#009b82",
            },
            "lantis": {
                "id": "lantis",
                "name": "Lantis",
                "fullName": "Lantis 公式",
                "url": "https://www.lantis.jp/sidem/",
                "color": "#d81b60",
            },
            "asobi": {
                "id": "asobi",
                "name": "315コンテンツ",
                "fullName": "315 PASSION CONTENTS",
                "url": "https://asobistory.asobistore.jp/info/list/",
                "color": "#d97706",
            },
        },
        "events": events,
    }

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Saved {len(events)} total events to {OUT_PATH} ({OUT_PATH.stat().st_size} bytes)")
    print("Source counts:", source_counts)
    if errors:
        print("Non-fatal source errors:", errors)


if __name__ == "__main__":
    main()

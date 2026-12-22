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
import urllib.parse
import urllib.request

JST = datetime.timezone(datetime.timedelta(hours=9))
USER_AGENT = "Mozilla/5.0 (compatible; 315ScheduleBot/1.0; +https://github.com/SameC414/315-production-schedule)"
CATALOG_RE = re.compile(r"(?<![A-Za-z0-9])(LA[A-Z]{2}-\d{4,6})(?![A-Za-z0-9])", re.IGNORECASE)
CMS_PATH_RE = re.compile(r"^cms_content/[^\s]+\.html$", re.IGNORECASE)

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

            article_url = (a.get("url") or "").strip()
            event_url = (a.get("event_url") or "").strip()
            external_url = event_url if event_url and event_url != article_url else ""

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
                    "url": article_url or event_url or "https://idolmaster-official.jp/schedule",
                    "externalUrl": external_url,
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
    print(f"[lantis-event] {len(results)} items >= {range_start}")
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


def main() -> None:
    now_jst = datetime.datetime.now(JST)
    range_start, range_end, chunks, radio_end = build_rolling_window(now_jst)
    print(f"Rolling JST window: {range_start} .. {range_end} (radio through {radio_end})")

    events: list[dict] = []
    errors: list[dict] = []

    fetchers = [
        ("portal", lambda: fetch_portal(range_start, range_end, chunks)),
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

    events.sort(key=lambda e: (e["startDate"], e["isMultiDay"], e["source"], e["title"]))

    max_end = max(e["endDate"] for e in events)
    effective_end = max(range_end, max_end)

    source_counts: dict[str, int] = {"portal": 0, "lantis": 0, "asobi": 0}
    for e in events:
        source_counts[e["source"]] = source_counts.get(e["source"], 0) + 1

    payload = {
        "fetchedAt": now_jst.isoformat(timespec="seconds"),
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

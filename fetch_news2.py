import json
import os
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
YOUTUBE_API_KEY = os.environ.get("YOUTUBE_API_KEY", "").strip()

SOURCES_FILE = "sources2.json"
NEWS_FILE = "news2.json"
MODEL_NAME = "gemini-3.1-flash-lite"


def http_get(url, timeout=15):
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36"
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def format_date_ddmmyyyy(date_str):
    if not date_str:
        return datetime.now(timezone.utc).strftime("%d.%m.%Y")
    try:
        dt = parsedate_to_datetime(date_str)
        return dt.strftime("%d.%m.%Y")
    except Exception:
        pass
    for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(date_str[:19], fmt[:19])
            return dt.strftime("%d.%m.%Y")
        except Exception:
            continue
    return datetime.now(timezone.utc).strftime("%d.%m.%Y")


def is_valid_relevant_image(img_url):
    if not img_url or not img_url.startswith("http"):
        return False
    low = img_url.lower()
    bad_markers = [
        "logo", "favicon", "icon", "avatar", "banner", "default",
        "placeholder", "sprite", "pixel", "1x1", "spacer", "share",
        "og-default", "google.com/images", "gstatic.com", "googleusercontent.com",
        "yastatic.net/s3/home-static", "habrastorage.org/getpro/habr/images/og",
        ".svg", ".gif"
    ]
    if any(m in low for m in bad_markers):
        return False
    return True


def extract_og_image(article_url):
    try:
        html = http_get(article_url, timeout=8)
        patterns = [
            r'<meta[^>]+property=["']og:image["'][^>]+content=["']([^"']+)["']',
            r'<meta[^>]+content=["']([^"']+)["'][^>]+property=["']og:image["']',
            r'<meta[^>]+name=["']twitter:image["'][^>]+content=["']([^"']+)["']',
        ]
        for pat in patterns:
            m = re.search(pat, html, re.IGNORECASE)
            if m:
                candidate = m.group(1).strip()
                if is_valid_relevant_image(candidate):
                    return candidate
    except Exception:
        pass
    return ""


def fetch_rss_items(rss_urls, limit_per_feed=15):
    items = []
    for url in rss_urls:
        try:
            xml_text = http_get(url, timeout=15)
            root = ET.fromstring(xml_text)
            for item in root.findall(".//item")[:limit_per_feed]:
                title = (item.findtext("title") or "").strip()
                link = (item.findtext("link") or "").strip()
                pub_date = (item.findtext("pubDate") or "").strip()
                desc = (item.findtext("description") or "").strip()
                desc_clean = re.sub(r"<[^>]+>", " ", desc)
                desc_clean = re.sub(r"\s+", " ", desc_clean).strip()
                source_el = item.find("source")
                source_name = source_el.text.strip() if (source_el is not None and source_el.text) else ""
                if title and link:
                    items.append({
                        "title": title,
                        "link": link,
                        "date": format_date_ddmmyyyy(pub_date),
                        "raw_date": pub_date,
                        "summary": desc_clean[:600],
                        "source": source_name,
                    })
        except Exception as e:
            print(f"RSS error for {url}: {e}")
    return items


def resolve_youtube_channels(sources_data):
    channels = sources_data.get("youtube_channels", [])
    updated = False
    if not YOUTUBE_API_KEY:
        return channels
    for ch in channels:
        if ch.get("channel_id"):
            continue
        query = ch.get("handle") or ch.get("name")
        if not query:
            continue
        try:
            q = urllib.parse.quote(query)
            api_url = (
                f"https://www.googleapis.com/youtube/v3/search"
                f"?part=snippet&type=channel&maxResults=1&q={q}&key={YOUTUBE_API_KEY}"
            )
            data = json.loads(http_get(api_url, timeout=10))
            items = data.get("items", [])
            if items:
                ch["channel_id"] = items[0]["snippet"]["channelId"]
                updated = True
                time.sleep(0.2)
        except Exception as e:
            print(f"YouTube resolve error for {query}: {e}")
    if updated:
        with open(SOURCES_FILE, "w", encoding="utf-8") as f:
            json.dump(sources_data, f, ensure_ascii=False, indent=2)
    return channels


def fetch_youtube_videos(channels, max_per_channel=3):
    videos = []
    ns = {
        "atom": "http://www.w3.org/2005/Atom",
        "yt": "http://www.youtube.com/xml/schemas/2015",
        "media": "http://search.yahoo.com/mrss/",
    }
    for ch in channels:
        cid = ch.get("channel_id")
        if not cid:
            continue
        feed_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}"
        try:
            xml_text = http_get(feed_url, timeout=12)
            root = ET.fromstring(xml_text)
            ch_title = root.findtext("atom:title", default=ch.get("name", "YouTube"), namespaces=ns)
            for entry in root.findall("atom:entry", ns)[:max_per_channel]:
                vid = entry.findtext("yt:videoId", default="", namespaces=ns)
                title = entry.findtext("atom:title", default="", namespaces=ns).strip()
                published = entry.findtext("atom:published", default="", namespaces=ns)
                link_el = entry.find("atom:link", ns)
                link = link_el.attrib.get("href", f"https://www.youtube.com/watch?v={vid}") if link_el is not None else f"https://www.youtube.com/watch?v={vid}"
                if "/shorts/" in link:
                    continue
                videos.append({
                    "id": f"yt_{vid}",
                    "type": "youtube",
                    "video_id": vid,
                    "title": title,
                    "channel": ch_title,
                    "date": format_date_ddmmyyyy(published),
                    "timestamp": published or datetime.now(timezone.utc).isoformat(),
                    "url": link,
                    "thumbnail": f"https://i.ytimg.com/vi/{vid}/mqdefault.jpg",
                })
        except Exception as e:
            print(f"YouTube RSS error for {cid}: {e}")
    return videos


def analyze_with_gemini(raw_items, companies):
    if not GEMINI_API_KEY or not raw_items:
        return []

    companies_str = ", ".join(companies)
    prompt = f"""Ты — технологический аналитик. Проанализируй список свежих новостей ниже.

ТВОЯ ЗАДАЧА:
1. Отбери ТОЛЬКО реальные технологические релизы, обновления софта, выход новых ИИ-моделей, нейросетей, ОС и гаджетов от этих компаний (и смежных техно-лидеров): {companies_str}.
2. Полностью ОТБРОСЬ финансовые отчёты, акции, суды, слухи, скидки, кадровые перестановки, корпоративные мероприятия и воду. Если значимых технологических релизов нет — верни пустой массив [].
3. ГРУППИРОВКА И ДЕДУПЛИКАЦИЯ: Если об одном и том же релизе (например, выходе устройства или модели) написали сразу несколько источников — ОБЪЕДИНИ их в ОДНУ общую карточку!
4. ФОРМАТ КАРТОЧКИ (строго как в примере):
   - "title": заголовок события (БЕЗ даты в скобках, дата пойдёт в отдельное поле).
   - "date": дата события строго в формате ДД.ММ.ГГГГ (например, 24.11.2026).
   - "intro": краткий вводный абзац, что именно произошло, с указанием главного источника в конце в скобках, например: (источник: пресс-релиз «Яндекса»).
   - "intro_source_name": название главного источника (например, пресс-релиз «Яндекса» или TechCrunch).
   - "intro_source_url": точный URL главного источника из входных данных.
   - "bullets": массив из 2–4 тематических пунктов. Для каждого пункта подбери точный смысловой подзаголовок (например: "Техническая начинка и функции", "Интеграция и безопасность", "Цена и старт продаж", "Производительность и API"). Каждый элемент массива bullets должен быть объектом:
     {{
       "heading": "Название подпункта",
       "text": "Подробное описание с цифрами, характеристиками и фактами (без повтора названия источника внутри текста)",
       "source_name": "Название источника этого факта (например: Habr, Forbes.ru, X)",
       "source_url": "Точный URL источника из входных данных"
     }}
   - "best_article_url": URL статьи из объединённой группы, где с наибольшей вероятностью есть фото самого устройства, интерфейса или продукта (иначе URL главного источника).

Пиши на русском языке, чётко, технически грамотно, без воды. Верни ТОЛЬКО валидный JSON-массив объектов (без markdown-обёртки ```json).

ВХОДНЫЕ НОВОСТИ:
{json.dumps(raw_items[:80], ensure_ascii=False)}
"""

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL_NAME}:generateContent?key={GEMINI_API_KEY}"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.2,
            "responseMimeType": "application/json",
        },
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            res = json.loads(resp.read().decode("utf-8"))
            text = res["candidates"][0]["content"]["parts"][0]["text"].strip()
            text = re.sub(r"^```json\s*|\s*```$", "", text)
            parsed = json.loads(text)
            if isinstance(parsed, list):
                return parsed
    except Exception as e:
        print(f"Gemini API error: {e}")
    return []


def main():
    if not os.path.exists(SOURCES_FILE):
        print(f"Missing {SOURCES_FILE}")
        return

    with open(SOURCES_FILE, "r", encoding="utf-8") as f:
        sources_data = json.load(f)

    existing_items = []
    if os.path.exists(NEWS_FILE):
        try:
            with open(NEWS_FILE, "r", encoding="utf-8") as f:
                old_data = json.load(f)
                existing_items = old_data.get("items", []) if isinstance(old_data, dict) else old_data
        except Exception:
            existing_items = []

    existing_ids = {item.get("id") for item in existing_items if item.get("id")}
    existing_titles = {item.get("title", "").lower().strip() for item in existing_items}

    # 1. Сбор RSS и обработка через Gemini 3.1 Flash-Lite
    rss_urls = sources_data.get("rss_feeds", [])
    companies = sources_data.get("companies", [])
    raw_rss = fetch_rss_items(rss_urls)
    ai_reports = analyze_with_gemini(raw_rss, companies)

    new_entries = []
    now_iso = datetime.now(timezone.utc).isoformat()

    for idx, rep in enumerate(ai_reports):
        title = (rep.get("title") or "").strip()
        if not title or title.lower() in existing_titles:
            continue
        target_url = rep.get("best_article_url") or rep.get("intro_source_url") or ""
        img_url = extract_og_image(target_url) if target_url else ""
        item_id = f"ai_{int(time.time())}_{idx}"
        new_entries.append({
            "id": item_id,
            "type": "ai_report",
            "title": title,
            "date": rep.get("date") or datetime.now(timezone.utc).strftime("%d.%m.%Y"),
            "timestamp": now_iso,
            "image": img_url,
            "intro": rep.get("intro", ""),
            "intro_source_name": rep.get("intro_source_name", "Источник"),
            "intro_source_url": rep.get("intro_source_url", target_url),
            "bullets": rep.get("bullets", []),
        })
        existing_titles.add(title.lower())

    # 2. Сбор YouTube напрямую без обработки ИИ
    channels = resolve_youtube_channels(sources_data)
    yt_videos = fetch_youtube_videos(channels)
    for vid in yt_videos:
        if vid["id"] not in existing_ids:
            new_entries.append(vid)
            existing_ids.add(vid["id"])

    merged = new_entries + existing_items
    merged = merged[:250]

    output = {
        "updated_at": datetime.now(timezone.utc).strftime("%d.%m.%Y %H:%M UTC"),
        "items": merged,
    }
    with open(NEWS_FILE, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

    print(f"Done. Added {len(new_entries)} new items. Total: {len(merged)}")


if __name__ == "__main__":
    main()

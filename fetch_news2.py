import os
import re
import json
import time
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
YOUTUBE_API_KEY = os.environ.get("YOUTUBE_API_KEY", "").strip()

SOURCES_FILE = "sources2.json"
OUTPUT_FILE = "news2.json"

BAD_IMAGE_PATTERNS = [
    "lh3.googleusercontent.com",
    "news.google.com",
    "gstatic.com",
    "google.com/images",
    "favicon",
    "logo",
    "avatar",
    "placeholder",
    "default",
    "1x1",
    "pixel"
]

def encode_url(url):
    parts = urllib.parse.urlsplit(url)
    path = urllib.parse.quote(parts.path, safe="/:@!$&'()*+,;=")
    query = urllib.parse.quote(parts.query, safe="=&?/:@!$'()*+,;%")
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, query, parts.fragment))

def http_get(url, timeout=15):
    safe_url = encode_url(url)
    req = urllib.request.Request(
        safe_url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"
        }
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")

def parse_date(date_str):
    if not date_str:
        return datetime.now(timezone.utc)
    s = date_str.strip()
    try:
        dt = parsedate_to_datetime(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        pass
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return datetime.now(timezone.utc)

def clean_html(raw):
    if not raw:
        return ""
    text = re.sub(r"<[^>]+>", " ", raw)
    text = (
        text.replace("&quot;", '"')
        .replace("&amp;", "&")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&nbsp;", " ")
        .replace("&#39;", "'")
    )
    return re.sub(r"\s+", " ", text).strip()

def is_valid_image(img_url):
    if not img_url or not img_url.startswith("http"):
        return False
    low = img_url.lower()
    if any(p in low for p in BAD_IMAGE_PATTERNS):
        return False
    if low.endswith(".svg") or low.endswith(".ico"):
        return False
    return True

def extract_og_image(article_url):
    if not article_url or "news.google.com" in article_url:
        return ""
    try:
        html = http_get(article_url, timeout=8)
        m = re.search(r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']', html, re.I)
        if not m:
            m = re.search(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']', html, re.I)
        if m:
            candidate = m.group(1).strip()
            if is_valid_image(candidate):
                return candidate
    except Exception:
        pass
    return ""

def load_sources():
    if not os.path.exists(SOURCES_FILE):
        return [], [], []
    with open(SOURCES_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)

    rss_list = []
    for key in ["rss", "rss_feeds", "feeds", "sources"]:
        val = data.get(key)
        if isinstance(val, list):
            for item in val:
                if isinstance(item, str):
                    rss_list.append({"name": item, "url": item})
                elif isinstance(item, dict) and item.get("url"):
                    rss_list.append({"name": item.get("name", item["url"]), "url": item["url"]})
            if rss_list:
                break

    yt_list = []
    for key in ["youtube", "youtube_channels", "channels"]:
        val = data.get(key)
        if isinstance(val, list):
            yt_list = val
            break

    companies = data.get("companies", [])
    return rss_list, yt_list, companies

def fetch_rss_items(rss_list):
    cutoff = datetime.now(timezone.utc) - timedelta(days=5)
    raw_items = []
    seen_titles = set()

    for feed in rss_list:
        name = feed["name"]
        url = feed["url"]
        try:
            xml_text = http_get(url, timeout=15)
            root = ET.fromstring(xml_text)
        except Exception as e:
            print(f"Ошибка RSS ({name}): {e}")
            continue

        entries = root.findall(".//item")
        is_atom = False
        if not entries:
            entries = root.findall(".//{http://www.w3.org/2005/Atom}entry")
            is_atom = True

        for entry in entries[:25]:
            if not is_atom:
                title = clean_html(entry.findtext("title") or "")
                link = (entry.findtext("link") or "").strip()
                desc = clean_html(entry.findtext("description") or "")
                pub = entry.findtext("pubDate") or entry.findtext("{http://purl.org/dc/elements/1.1/}date") or ""
                src_el = entry.find("source")
                source_name = clean_html(src_el.text) if (src_el is not None and src_el.text) else name
                if src_el is not None and src_el.attrib.get("url") and "news.google.com" in link:
                    pass
                img = ""
                enc = entry.find("enclosure")
                if enc is not None and "image" in (enc.attrib.get("type") or ""):
                    img = enc.attrib.get("url", "")
                if not img:
                    m_thumb = entry.find("{http://search.yahoo.com/mrss/}thumbnail")
                    if m_thumb is not None:
                        img = m_thumb.attrib.get("url", "")
                if not img:
                    m_cont = entry.find("{http://search.yahoo.com/mrss/}content")
                    if m_cont is not None:
                        img = m_cont.attrib.get("url", "")
            else:
                title = clean_html(entry.findtext("{http://www.w3.org/2005/Atom}title") or "")
                link_el = entry.find("{http://www.w3.org/2005/Atom}link")
                link = link_el.attrib.get("href", "").strip() if link_el is not None else ""
                desc = clean_html(
                    entry.findtext("{http://www.w3.org/2005/Atom}summary")
                    or entry.findtext("{http://www.w3.org/2005/Atom}content")
                    or ""
                )
                pub = (
                    entry.findtext("{http://www.w3.org/2005/Atom}published")
                    or entry.findtext("{http://www.w3.org/2005/Atom}updated")
                    or ""
                )
                source_name = name
                img = ""

            if not title or not link:
                continue

            if " - " in title and "Google News" in name:
                parts = title.rsplit(" - ", 1)
                if len(parts[1]) < 45:
                    title = parts[0].strip()
                    source_name = parts[1].strip()

            norm_key = title.lower()[:75]
            if norm_key in seen_titles:
                continue
            seen_titles.add(norm_key)

            dt = parse_date(pub)
            if dt < cutoff:
                continue

            if not is_valid_image(img):
                img = ""

            raw_items.append({
                "title": title,
                "url": link,
                "description": desc[:600],
                "source": source_name,
                "date": dt.strftime("%d.%m.%Y"),
                "timestamp": int(dt.timestamp()),
                "image": img
            })

    print(f"Собрано сырых записей: {len(raw_items)}")
    return raw_items

def call_gemini(raw_items, companies):
    if not GEMINI_API_KEY or not raw_items:
        return []

    compact_feed = []
    for idx, it in enumerate(raw_items[:90]):
        compact_feed.append({
            "idx": idx,
            "title": it["title"],
            "source": it["source"],
            "date": it["date"],
            "url": it["url"],
            "desc": it["description"]
        })

    comp_hint = ", ".join(companies[:35]) if companies else "Яндекс, Сбер, VK, OpenAI, Google, Apple, Microsoft, Meta, Anthropic, NVIDIA, xAI, Huawei, Xiaomi, Alibaba (Qwen), DeepSeek, ByteDance, Baidu"

    prompt = f"""Ты — технический редактор новостного дайджеста. Проанализируй список свежих публикаций и отбери ТОЛЬКО реальные, значимые технологические релизы: новые ИИ-модели, обновления софта/ОС, новые гаджеты, смартфоны, компьютеры, чипы и ИИ-устройства (в приоритете компании: {comp_hint}).

ЖЁСТКО ОТБРОСЬ:
- Курсы акций, финансовые отчёты, суды, штрафы, кадровые перестановки, слухи, подборки скидок и рекламу.
- Мелкие багфиксы и новости не про технологии.

ПРАВИЛА ОБЪЕДИНЕНИЯ И СТРУКТУРЫ (СТРОГО СОБЛЮДАЙ):
1. Если об одном событии или устройстве пишут несколько источников, ОБЪЕДИНИ их в ОДНУ карточку.
2. Поле "title": чёткий заголовок события на русском языке БЕЗ даты в скобках (дату мы выводим отдельно).
3. Поле "intro": один развёрнутый вводный абзац на русском языке (2–3 предложения: кто, что представил и главная суть). НЕ пиши внутри текста "(источник: ...)" — источник прикрепится автоматически по полям "intro_source" и "intro_url".
4. Поле "bullets": массив из 3–4 подробных тематических пунктов.
   - У каждого пункта должно быть конкретное тематическое название ("label") по сути аспекта (например: "Техническая начинка и функции", "Интеграция и безопасность", "Производительность и архитектура", "Цена и старт продаж", "Доступность и API").
   - ЗАПРЕЩЕНО использовать общие слова вроде "Детали", "Подробности", "Описание", "Информация".
   - Поле "text": подробный абзац на русском с конкретными цифрами, характеристиками, сроками и фактами (2–3 предложения). НЕ пиши внутри текста "(источник: ...)" — источник прикрепится автоматически по полям "source" и "url".
5. Если подходящих технологических релизов нет, верни пустой массив [].

Верни СТРОГО валидный JSON-массив объектов без Markdown-обёрток:
[
  {{
    "source_indices": [0, 4],
    "title": "Анонс носимого ИИ-ассистента «Яндекс Пин»",
    "date": "24.11.2026",
    "intro": "«Яндекс» представил собственное носимое устройство со встроенной «Алисой AI» — компактный гаджет Яндекс Пин, который крепится на одежду и работает как персональный ИИ-секретарь.",
    "intro_source": "пресс-релиз «Яндекса»",
    "intro_url": "https://...",
    "bullets": [
      {{
        "label": "Техническая начинка и функции",
        "text": "Устройство оснащено тремя микрофонами, нейропроцессором для выделения голоса на фоне шума, аккумулятором до 24 часов работы и памятью на 32 часа офлайн-записи.",
        "source": "Habr",
        "url": "https://..."
      }}
    ]
  }}
]

Входящие публикации:
{json.dumps(compact_feed, ensure_ascii=False)}"""

    models = [
        "gemini-3.1-flash-lite",
        "gemini-2.5-flash-lite",
        "gemini-2.5-flash"
    ]

    payload = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.2,
            "responseMimeType": "application/json"
        }
    }).encode("utf-8")

    for model in models:
        api_url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_API_KEY}"
        try:
            req = urllib.request.Request(
                api_url,
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST"
            )
            with urllib.request.urlopen(req, timeout=60) as resp:
                res_data = json.loads(resp.read().decode("utf-8"))

            text = (
                res_data.get("candidates", [{}])[0]
                .get("content", {})
                .get("parts", [{}])[0]
                .get("text", "")
                .strip()
            )
            text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.I).strip()
            parsed = json.loads(text)
            if isinstance(parsed, dict) and "items" in parsed:
                parsed = parsed["items"]
            if not isinstance(parsed, list):
                continue

            results = []
            for i, item in enumerate(parsed):
                if not isinstance(item, dict) or not item.get("title"):
                    continue
                indices = item.get("source_indices") or []
                best_img = ""
                best_ts = int(datetime.now(timezone.utc).timestamp())
                fallback_url = item.get("intro_url") or ""
                fallback_src = item.get("intro_source") or "Источник"
                fallback_date = item.get("date") or datetime.now(timezone.utc).strftime("%d.%m.%Y")

                for idx in indices:
                    if isinstance(idx, int) and 0 <= idx < len(raw_items):
                        src_obj = raw_items[idx]
                        best_ts = max(best_ts, src_obj["timestamp"])
                        if not fallback_url:
                            fallback_url = src_obj["url"]
                        if not best_img and src_obj.get("image"):
                            best_img = src_obj["image"]

                if not best_img and fallback_url:
                    best_img = extract_og_image(fallback_url)

                clean_intro = re.sub(r"\s*\(источник:[^)]+\)\.?\s*$", "", item.get("intro", ""), flags=re.I).strip()
                if clean_intro and not clean_intro.endswith("."):
                    clean_intro += "."

                clean_bullets = []
                for b in item.get("bullets") or []:
                    if not isinstance(b, dict):
                        continue
                    b_text = re.sub(r"\s*\(источник:[^)]+\)\.?\s*$", "", b.get("text", ""), flags=re.I).strip()
                    if not b_text:
                        continue
                    if not b_text.endswith("."):
                        b_text += "."
                    clean_bullets.append({
                        "label": (b.get("label") or "Ключевые особенности").strip().rstrip(":"),
                        "text": b_text,
                        "source": (b.get("source") or fallback_src).strip(),
                        "url": (b.get("url") or fallback_url).strip()
                    })

                results.append({
                    "id": f"ai_{best_ts}_{i}",
                    "type": "ai",
                    "title": item["title"].strip(),
                    "date": fallback_date,
                    "timestamp": best_ts,
                    "intro": clean_intro,
                    "intro_source": fallback_src,
                    "intro_url": fallback_url,
                    "bullets": clean_bullets,
                    "image": best_img if is_valid_image(best_img) else ""
                })

            print(f"Успешно обработано моделью {model}: {len(results)} новостей.")
            return results
        except Exception as e:
            print(f"Модель {model} недоступна или вернула ошибку: {e}")

    return []

def resolve_channel_id(item):
    if isinstance(item, dict):
        if item.get("channel_id") and str(item["channel_id"]).startswith("UC"):
            return str(item["channel_id"]).strip(), item.get("name", item["channel_id"])
        query = item.get("handle") or item.get("name") or ""
        name = item.get("name") or query
    else:
        s = str(item).strip()
        if s.startswith("UC") and len(s) >= 20:
            return s, s
        query = s
        name = s

    if not YOUTUBE_API_KEY or not query:
        return "", name

    try:
        q = urllib.parse.quote(query)
        url = f"https://www.googleapis.com/youtube/v3/search?part=snippet&type=channel&maxResults=1&q={q}&key={YOUTUBE_API_KEY}"
        data = json.loads(http_get(url, timeout=12))
        items = data.get("items") or []
        if items:
            cid = items[0]["snippet"]["channelId"]
            cname = items[0]["snippet"].get("title") or name
            return cid, cname
    except Exception:
        pass
    return "", name

def fetch_youtube_videos(yt_list):
    cutoff = datetime.now(timezone.utc) - timedelta(days=5)
    videos = []
    seen_ids = set()

    for ch in yt_list:
        cid, cname = resolve_channel_id(ch)
        if not cid:
            continue
        feed_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}"
        try:
            xml_text = http_get(feed_url, timeout=12)
            root = ET.fromstring(xml_text)
        except Exception:
            continue

        ns = {
            "atom": "http://www.w3.org/2005/Atom",
            "yt": "http://www.youtube.com/xml/schemas/2015",
            "media": "http://search.yahoo.com/mrss/"
        }
        author = root.findtext("atom:title", default=cname, namespaces=ns)

        for entry in root.findall("atom:entry", ns)[:4]:
            vid = entry.findtext("yt:videoId", default="", namespaces=ns).strip()
            title = clean_html(entry.findtext("atom:title", default="", namespaces=ns))
            pub = entry.findtext("atom:published", default="", namespaces=ns)
            link_el = entry.find("atom:link", ns)
            href = link_el.attrib.get("href", "") if link_el is not None else f"https://www.youtube.com/watch?v={vid}"

            if not vid or vid in seen_ids or "/shorts/" in href:
                continue
            dt = parse_date(pub)
            if dt < cutoff:
                continue

            seen_ids.add(vid)
            videos.append({
                "id": f"yt_{vid}",
                "type": "youtube",
                "videoId": vid,
                "title": title,
                "source": author,
                "date": dt.strftime("%d.%m.%Y"),
                "timestamp": int(dt.timestamp()),
                "url": f"https://www.youtube.com/watch?v={vid}",
                "image": f"https://i.ytimg.com/vi/{vid}/maxresdefault.jpg"
            })

    print(f"Собрано видео YouTube: {len(videos)}")
    return videos

def main():
    print("1. Сбор RSS-новостей...")
    rss_list, yt_list, companies = load_sources()
    raw_items = fetch_rss_items(rss_list)

    print("2. Обработка через Gemini...")
    ai_news = call_gemini(raw_items, companies)

    print("3. Сбор роликов YouTube...")
    yt_videos = fetch_youtube_videos(yt_list)

    all_items = ai_news + yt_videos
    all_items.sort(key=lambda x: x.get("timestamp", 0), reverse=True)

    output = {
        "updated_at": datetime.now(timezone.utc).strftime("%d.%m.%Y %H:%M UTC"),
        "items": all_items
    }

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

    print(f"Готово! Всего записей в {OUTPUT_FILE}: {len(all_items)}")

if __name__ == "__main__":
    main()

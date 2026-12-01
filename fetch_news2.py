import json
import os
import re
import ssl
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
YOUTUBE_API_KEY = os.environ.get("YOUTUBE_API_KEY", "").strip()

SOURCES_FILE = "sources2.json"
OUTPUT_FILE = "news2.json"

SSL_CONTEXT = ssl.create_default_context()
SSL_CONTEXT.check_hostname = False
SSL_CONTEXT.verify_mode = ssl.CERT_NONE

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
}

BAD_IMAGE_PATTERNS = [
    "lh3.googleusercontent.com",
    "news.google.com",
    "gstatic.com",
    "favicon",
    "logo",
    "icon",
    "avatar",
    "default",
    "placeholder",
    "blank",
    "pixel",
    "1x1",
    "badge",
    "button",
    "sprite",
    ".svg",
    ".gif"
]


def http_get(url, timeout=15):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout, context=SSL_CONTEXT) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def http_post_json(url, payload, timeout=45):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Content-Type": "application/json",
            "User-Agent": HEADERS["User-Agent"]
        },
        method="POST"
    )
    with urllib.request.urlopen(req, timeout=timeout, context=SSL_CONTEXT) as resp:
        return json.loads(resp.read().decode("utf-8", errors="ignore"))


def is_valid_image(url):
    if not url or not isinstance(url, str):
        return False
    low = url.lower().strip()
    if not low.startswith("http"):
        return False
    for pattern in BAD_IMAGE_PATTERNS:
        if pattern in low:
            return False
    return True


def extract_og_image(article_url):
    if not article_url or "news.google.com" in article_url:
        return ""
    try:
        html = http_get(article_url, timeout=8)
        patterns = [
            r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']',
            r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']',
            r'<meta[^>]+name=["\']twitter:image["\'][^>]+content=["\']([^"\']+)["\']',
            r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+name=["\']twitter:image["\']'
        ]
        for pat in patterns:
            m = re.search(pat, html, re.IGNORECASE)
            if m:
                img = urllib.parse.urljoin(article_url, m.group(1).strip())
                if is_valid_image(img):
                    return img
    except Exception:
        pass
    return ""


def parse_date(date_str):
    if not date_str:
        return None
    date_str = date_str.strip()
    try:
        dt = parsedate_to_datetime(date_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        pass
    try:
        clean = date_str.replace("Z", "+00:00")
        dt = datetime.fromisoformat(clean)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def strip_html(text):
    if not text:
        return ""
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def load_sources():
    if not os.path.exists(SOURCES_FILE):
        print(f"Файл {SOURCES_FILE} не найден!")
        return {"rss": [], "youtube": [], "companies": []}
    with open(SOURCES_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, list):
        return {"rss": data, "youtube": [], "companies": []}
    return data


def normalize_rss_feeds(sources_data):
    raw_feeds = (
        sources_data.get("rss")
        or sources_data.get("rss_feeds")
        or sources_data.get("feeds")
        or []
    )
    normalized = []
    for item in raw_feeds:
        if isinstance(item, str):
            normalized.append({"name": item, "url": item})
        elif isinstance(item, dict):
            url = item.get("url") or item.get("link") or item.get("rss") or ""
            name = item.get("name") or item.get("title") or url
            if url:
                normalized.append({"name": name, "url": url})
    return normalized


def fetch_rss_items(feeds, days_back=5):
    cutoff = datetime.now(timezone.utc) - timedelta(days=days_back)
    collected = []
    seen_links = set()

    for feed in feeds:
        feed_url = feed["url"]
        feed_name = feed["name"]
        try:
            xml_text = http_get(feed_url, timeout=15)
            root = ET.fromstring(xml_text)

            items = root.findall(".//item")
            if not items:
                items = root.findall(".//{http://www.w3.org/2005/Atom}entry")

            for el in items[:25]:
                title_el = el.find("title")
                if title_el is None:
                    title_el = el.find("{http://www.w3.org/2005/Atom}title")
                title = strip_html(title_el.text if title_el is not None else "")

                link = ""
                link_el = el.find("link")
                if link_el is not None:
                    link = (link_el.text or link_el.attrib.get("href") or "").strip()
                if not link:
                    atom_link = el.find("{http://www.w3.org/2005/Atom}link")
                    if atom_link is not None:
                        link = (atom_link.attrib.get("href") or "").strip()

                if not title or not link or link in seen_links:
                    continue

                pub_el = el.find("pubDate")
                if pub_el is None:
                    pub_el = el.find("{http://www.w3.org/2005/Atom}published")
                if pub_el is None:
                    pub_el = el.find("{http://www.w3.org/2005/Atom}updated")

                dt = parse_date(pub_el.text if pub_el is not None else "")
                if dt and dt < cutoff:
                    continue

                desc_el = el.find("description")
                if desc_el is None:
                    desc_el = el.find("{http://www.w3.org/2005/Atom}summary")
                desc = strip_html(desc_el.text if desc_el is not None else "")[:500]

                source_el = el.find("source")
                real_source = strip_html(source_el.text) if (source_el is not None and source_el.text) else feed_name

                img_url = ""
                for child in el:
                    tag_low = child.tag.lower()
                    if "content" in tag_low or "thumbnail" in tag_low or "enclosure" in tag_low:
                        cand = child.attrib.get("url", "")
                        if is_valid_image(cand):
                            img_url = cand
                            break

                seen_links.add(link)
                collected.append({
                    "title": title,
                    "url": link,
                    "source": real_source,
                    "description": desc,
                    "date": (dt or datetime.now(timezone.utc)).strftime("%d.%m.%Y"),
                    "timestamp": int((dt or datetime.now(timezone.utc)).timestamp()),
                    "image": img_url
                })
        except Exception as e:
            print(f"Ошибка RSS ({feed_name}): {e}")

    return collected


def process_with_gemini(raw_items, companies):
    if not raw_items:
        return []
    if not GEMINI_API_KEY:
        print("GEMINI_API_KEY не задан!")
        return []

    items_for_prompt = raw_items[:90]
    companies_str = ", ".join(companies) if companies else "Яндекс, Сбер, VK, OpenAI, Google, Apple, Microsoft, Meta, Anthropic, NVIDIA, xAI, Huawei, Xiaomi, Alibaba, DeepSeek, ByteDance, Tencent, Baidu"

    prompt = f"""Ты технологический аналитик. Проанализируй список свежих новостей и отбери ТОЛЬКО реальные технологические релизы, обновления софта, операционных систем, новых ИИ-моделей, нейросетей и устройств/гаджетов (в первую очередь по компаниям: {companies_str}, а также значимые релизы индустрии ИИ и софта).

Строгие правила отбора и оформления:
1. Полностью игнорируй слухи, суды, финансовые отчёты, акции, маркетинг, скидки, чемпионаты, кадровые перестановки и общую болтовню. Если значимых технологических релизов нет — верни пустой массив [].
2. Объединяй новости об одном и том же событии из разных изданий в ОДНУ общую карточку.
3. Весь текст переводи и пиши на грамотном русском языке.
4. Формат даты строго ДД.ММ.ГГГГ (например, 01.12.2026).
5. Для каждой отобранной новости верни JSON-объект строго со следующими полями:
   - "title": лаконичный заголовок события на русском (без даты внутри заголовка)
   - "date": дата в формате "ДД.ММ.ГГГГ"
   - "intro": краткий вводный абзац на русском (1-2 предложения о сути события)
   - "source": название главного источника (например, "Habr", "пресс-релиз Яндекса", "TechCrunch")
   - "url": точная ссылка на главный источник из входных данных
   - "image": лучшая ссылка на картинку из входных данных по этому событию (или пустая строка "")
   - "bullets": массив из 2–4 тематических пунктов с конкретными техническими деталями, цифрами, характеристиками и сроками. Каждый объект в массиве должен содержать:
       * "label": короткий тематический подзаголовок (например, "Техническая начинка и функции", "Интеграция и API", "Цена и доступность", "Производительность")
       * "text": подробное описание фактов и цифр на русском языке
       * "source": название источника этого факта
       * "url": ссылка на источник этого факта

Верни ТОЛЬКО валидный JSON-массив объектов без markdown-обёрток и лишнего текста.

Входные новости:
{json.dumps(items_for_prompt, ensure_ascii=False)}
"""

    models = [
        "gemini-3.1-flash-lite",
        "gemini-2.5-flash-lite",
        "gemini-2.5-flash"
    ]

    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.2,
            "responseMimeType": "application/json"
        }
    }

    for model in models:
        try:
            api_url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_API_KEY}"
            resp = http_post_json(api_url, payload, timeout=60)
            candidates = resp.get("candidates", [])
            if not candidates:
                continue
            text = candidates[0]["content"]["parts"][0]["text"].strip()
            text = re.sub(r"^```json\s*", "", text)
            text = re.sub(r"\s*```$", "", text)
            parsed = json.loads(text)
            if isinstance(parsed, list):
                print(f"Успешно обработано моделью {model}: {len(parsed)} новостей.")
                result = []
                for idx, item in enumerate(parsed):
                    img = item.get("image", "")
                    if not is_valid_image(img) and item.get("url"):
                        img = extract_og_image(item["url"])
                    if not is_valid_image(img):
                        img = ""

                    date_val = item.get("date") or datetime.now(timezone.utc).strftime("%d.%m.%Y")
                    try:
                        ts = int(datetime.strptime(date_val, "%d.%m.%Y").replace(tzinfo=timezone.utc).timestamp())
                    except Exception:
                        ts = int(datetime.now(timezone.utc).timestamp()) - idx

                    result.append({
                        "id": f"ai_{ts}_{idx}",
                        "type": "ai",
                        "title": item.get("title", ""),
                        "date": date_val,
                        "timestamp": ts,
                        "intro": item.get("intro", ""),
                        "source": item.get("source", ""),
                        "url": item.get("url", ""),
                        "image": img,
                        "bullets": item.get("bullets", [])
                    })
                return result
        except Exception as e:
            print(f"Модель {model} не ответила: {e}")

    return []


def resolve_channel_id(channel_entry):
    if isinstance(channel_entry, dict):
        cid = channel_entry.get("channel_id") or channel_entry.get("id") or ""
        if cid.startswith("UC"):
            return cid, channel_entry.get("name", cid)
        query = channel_entry.get("handle") or channel_entry.get("name") or ""
    else:
        query = str(channel_entry).strip()

    if query.startswith("UC") and len(query) >= 20:
        return query, query

    if not YOUTUBE_API_KEY or not query:
        return "", query

    try:
        q_encoded = urllib.parse.quote(query)
        url = f"https://www.googleapis.com/youtube/v3/search?part=snippet&type=channel&maxResults=1&q={q_encoded}&key={YOUTUBE_API_KEY}"
        data = json.loads(http_get(url, timeout=12))
        items = data.get("items", [])
        if items:
            cid = items[0]["snippet"]["channelId"]
            cname = items[0]["snippet"]["title"]
            return cid, cname
    except Exception as e:
        print(f"Не удалось найти channel_id для {query}: {e}")

    return "", query


def fetch_youtube_videos(sources_data, days_back=5):
    yt_list = sources_data.get("youtube") or sources_data.get("youtube_channels") or []
    if not yt_list:
        return []

    cutoff = datetime.now(timezone.utc) - timedelta(days=days_back)
    videos = []
    seen_ids = set()
    updated_channels = False

    for idx, ch in enumerate(yt_list):
        cid, cname = resolve_channel_id(ch)
        if cid and isinstance(ch, dict) and not ch.get("channel_id"):
            yt_list[idx]["channel_id"] = cid
            updated_channels = True
        elif cid and isinstance(ch, str) and not ch.startswith("UC"):
            yt_list[idx] = {"name": cname, "channel_id": cid}
            updated_channels = True

        if not cid:
            continue

        rss_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}"
        try:
            xml_text = http_get(rss_url, timeout=12)
            root = ET.fromstring(xml_text)
            ns = {
                "atom": "http://www.w3.org/2005/Atom",
                "yt": "http://www.youtube.com/xml/schemas/2015",
                "media": "http://search.yahoo.com/mrss/"
            }
            author_el = root.find("atom:author/atom:name", ns)
            channel_title = author_el.text.strip() if (author_el is not None and author_el.text) else cname

            for entry in root.findall("atom:entry", ns)[:5]:
                vid_el = entry.find("yt:videoId", ns)
                title_el = entry.find("atom:title", ns)
                pub_el = entry.find("atom:published", ns)

                if vid_el is None or title_el is None:
                    continue
                vid = vid_el.text.strip()
                if vid in seen_ids:
                    continue

                dt = parse_date(pub_el.text if pub_el is not None else "")
                if dt and dt < cutoff:
                    continue

                seen_ids.add(vid)
                ts = int((dt or datetime.now(timezone.utc)).timestamp())
                videos.append({
                    "id": f"yt_{vid}",
                    "type": "youtube",
                    "videoId": vid,
                    "title": title_el.text.strip(),
                    "source": channel_title,
                    "date": (dt or datetime.now(timezone.utc)).strftime("%d.%m.%Y"),
                    "timestamp": ts,
                    "url": f"https://www.youtube.com/watch?v={vid}",
                    "image": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
                })
        except Exception as e:
            print(f"Ошибка YouTube RSS ({cname}): {e}")

    if updated_channels:
        try:
            with open(SOURCES_FILE, "w", encoding="utf-8") as f:
                json.dump(sources_data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    return videos


def main():
    sources_data = load_sources()
    feeds = normalize_rss_feeds(sources_data)
    companies = sources_data.get("companies", [])

    print("1. Сбор RSS-новостей...")
    raw_items = fetch_rss_items(feeds, days_back=5)
    print(f"Собрано сырых записей: {len(raw_items)}")

    print("2. Обработка через Gemini...")
    ai_news = process_with_gemini(raw_items, companies)

    print("3. Сбор роликов YouTube...")
    yt_videos = fetch_youtube_videos(sources_data, days_back=5)
    print(f"Собрано видео YouTube: {len(yt_videos)}")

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

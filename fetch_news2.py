import json
import os
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
YOUTUBE_API_KEY = os.environ.get("YOUTUBE_API_KEY", "").strip()
GEMINI_MODEL = "gemini-3.1-flash-lite-preview"

SOURCES_FILE = "sources2.json"
NEWS_FILE = "news2.json"

BAD_IMAGE_PATTERNS = [
    "lh3.googleusercontent.com",
    "news.google.com",
    "gstatic.com",
    "google.com/images",
    "favicon",
    "logo",
    "avatar",
    "icon",
    "placeholder",
    "default",
    "banner",
    "sprite",
    "pixel",
    "1x1",
    "blank"
]

def http_get(url, timeout=15):
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7"
        }
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()

def load_json(path, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print(f"Ошибка чтения {path}: {e}")
        return default

def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def format_date_ru(dt):
    return dt.strftime("%d.%m.%Y")

def parse_rss_date(date_str):
    if not date_str:
        return datetime.now(timezone.utc)
    try:
        return parsedate_to_datetime(date_str)
    except Exception:
        pass
    try:
        clean = date_str.replace("Z", "+00:00")
        return datetime.fromisoformat(clean)
    except Exception:
        return datetime.now(timezone.utc)

def is_valid_image(url):
    if not url or not isinstance(url, str):
        return False
    low = url.lower().strip()
    if not low.startswith(("http://", "https://")):
        return False
    if low.endswith((".svg", ".ico", ".gif")):
        return False
    for bad in BAD_IMAGE_PATTERNS:
        if bad in low:
            return False
    return True

def extract_og_image(article_url):
    if not article_url or "news.google.com" in article_url:
        return ""
    try:
        raw = http_get(article_url, timeout=8)
        html = raw.decode("utf-8", errors="ignore")[:40000]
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

def fetch_rss_items(rss_urls, hours_back=36):
    items = []
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours_back)
    for url in rss_urls:
        try:
            raw = http_get(url, timeout=15)
            root = ET.fromstring(raw)
            for item in root.findall(".//item"):
                title = (item.findtext("title") or "").strip()
                link = (item.findtext("link") or "").strip()
                pub_date_raw = (item.findtext("pubDate") or "").strip()
                desc = (item.findtext("description") or "").strip()
                desc_clean = re.sub(r"<[^>]+>", " ", desc)
                desc_clean = re.sub(r"\s+", " ", desc_clean).strip()

                dt = parse_rss_date(pub_date_raw)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                if dt < cutoff:
                    continue

                source_el = item.find("source")
                source_name = (source_el.text or "").strip() if source_el is not None else ""
                if not source_name and " - " in title:
                    parts = title.rsplit(" - ", 1)
                    if len(parts[1]) < 40:
                        title, source_name = parts[0].strip(), parts[1].strip()

                img_url = ""
                for child in item:
                    tag_low = child.tag.lower()
                    if "content" in tag_low or "thumbnail" in tag_low or "enclosure" in tag_low:
                        cand = child.attrib.get("url", "")
                        if is_valid_image(cand):
                            img_url = cand
                            break

                items.append({
                    "title": title,
                    "link": link,
                    "source": source_name or "Источник",
                    "description": desc_clean[:600],
                    "date": format_date_ru(dt),
                    "timestamp": dt.isoformat(),
                    "image": img_url
                })
        except Exception as e:
            print(f"Ошибка RSS ({url}): {e}")
    return items

def call_gemini(raw_items):
    if not GEMINI_API_KEY:
        print("ВНИМАНИЕ: GEMINI_API_KEY не задан в Secrets репозитория!")
        return []
    if not raw_items:
        print("Нет свежих RSS-записей для обработки.")
        return []

    compact_feed = []
    for idx, it in enumerate(raw_items[:120]):
        compact_feed.append({
            "id": idx,
            "title": it["title"],
            "source": it["source"],
            "date": it["date"],
            "link": it["link"],
            "text": it["description"]
        })

    prompt = (
        "Ты технический редактор. Проанализируй список свежих новостей и оставь ТОЛЬКО значимые фактические технологические релизы "
        "(новые модели ИИ, обновления нейросетей, релизы софта/ОС, анонсы смартфонов, ПК и гаджетов от крупных компаний России, США и Китая). "
        "Жёстко отбрось: финансы, акции, суды, слухи, скидки, кадровые перестановки, корпоративные чемпионаты и воду.\n\n"
        "Правила оформления:\n"
        "1. Объединяй сообщения об одном и том же событии из разных источников в ОДНУ развёрнутую карточку.\n"
        "2. Дата строго в формате ДД.ММ.ГГГГ (например, 01.12.2026).\n"
        "3. Поле intro: 1-2 предложения о сути релиза + название главного источника (поле intro_source) и его ссылка (intro_url).\n"
        "4. Поле bullets: от 2 до 4 конкретных тематических пунктов с фактами, цифрами, характеристиками. У каждого пункта: "
        "label (краткий подзаголовок, например 'Техническая начинка и функции' или 'Цена и доступность'), "
        "text (подробный факт на русском языке), source (название издания), url (ссылка на источник).\n"
        "5. Поле source_id: номер id лучшей исходной новости из списка, откуда взять картинку.\n"
        "6. Если подходящих релизов нет — верни пустой массив [].\n\n"
        "Верни ТОЛЬКО валидный JSON-массив объектов строго такой структуры:\n"
        "[{\"title\": \"...\", \"date\": \"ДД.ММ.ГГГГ\", \"intro\": \"...\", \"intro_source\": \"...\", \"intro_url\": \"...\", "
        "\"bullets\": [{\"label\": \"...\", \"text\": \"...\", \"source\": \"...\", \"url\": \"...\"}], \"source_id\": 0}]\n\n"
        "Входные новости:\n" + json.dumps(compact_feed, ensure_ascii=False)
    )

    models_to_try = [GEMINI_MODEL, "gemini-2.5-flash-lite", "gemini-2.5-flash"]
    for model_name in models_to_try:
        api_url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={GEMINI_API_KEY}"
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.2,
                "responseMimeType": "application/json"
            }
        }
        try:
            req = urllib.request.Request(
                api_url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST"
            )
            with urllib.request.urlopen(req, timeout=45) as resp:
                result = json.loads(resp.read().decode("utf-8"))
                candidates = result.get("candidates", [])
                if not candidates:
                    continue
                parts = candidates[0].get("content", {}).get("parts", [])
                text_out = "".join(p.get("text", "") for p in parts).strip()
                text_out = re.sub(r"^```(?:json)?\s*|\s*```$", "", text_out).strip()
                parsed = json.loads(text_out)
                if isinstance(parsed, list):
                    print(f"Успешный ответ от модели {model_name}: получено {len(parsed)} отчётов.")
                    return parsed
        except Exception as e:
            print(f"Ошибка запроса к {model_name}: {e}")
    return []

def resolve_youtube_channel_id(query):
    if not YOUTUBE_API_KEY:
        return ""
    if query.startswith("UC") and len(query) == 24:
        return query
    try:
        q = urllib.parse.quote(query)
        url = f"https://www.googleapis.com/youtube/v3/search?part=snippet&type=channel&maxResults=1&q={q}&key={YOUTUBE_API_KEY}"
        data = json.loads(http_get(url, timeout=10).decode("utf-8"))
        items = data.get("items", [])
        if items:
            return items[0]["snippet"]["channelId"]
    except Exception as e:
        print(f"Не удалось найти channel_id для '{query}': {e}")
    return ""

def fetch_youtube_videos(channels_config, hours_back=48):
    videos = []
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours_back)
    resolved_ids = []

    for ch in channels_config:
        if isinstance(ch, dict):
            cid = ch.get("channel_id") or resolve_youtube_channel_id(ch.get("name", ""))
        else:
            cid = resolve_youtube_channel_id(str(ch))
        if cid and cid not in resolved_ids:
            resolved_ids.append(cid)

    for cid in resolved_ids:
        rss_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}"
        try:
            raw = http_get(rss_url, timeout=10)
            root = ET.fromstring(raw)
            ns = {"atom": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015"}
            author = root.findtext("atom:title", default="YouTube", namespaces=ns)
            for entry in root.findall("atom:entry", ns)[:3]:
                vid = entry.findtext("yt:videoId", default="", namespaces=ns)
                title = entry.findtext("atom:title", default="", namespaces=ns).strip()
                pub = entry.findtext("atom:published", default="", namespaces=ns)
                dt = parse_rss_date(pub)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                if dt < cutoff or not vid:
                    continue
                videos.append({
                    "id": f"yt_{vid}",
                    "type": "youtube",
                    "title": title,
                    "channel": author,
                    "date": format_date_ru(dt),
                    "timestamp": dt.isoformat(),
                    "video_id": vid,
                    "url": f"https://www.youtube.com/watch?v={vid}",
                    "image": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
                })
        except Exception as e:
            print(f"Ошибка YouTube RSS ({cid}): {e}")
    return videos

def main():
    sources = load_json(SOURCES_FILE, {})
    rss_urls = sources.get("rss_feeds", [])
    yt_channels = sources.get("youtube_channels", [])

    if not rss_urls:
        rss_urls = [
            "https://habr.com/ru/rss/hubs/artificial_intelligence/articles/?fl=ru",
            "https://3dnews.ru/news/rss/",
            "https://news.google.com/rss/search?q=Яндекс+ИИ+OR+GigaChat+OR+OpenAI+OR+Qwen+OR+DeepSeek&hl=ru&gl=RU&ceid=RU:ru"
        ]

    print("1. Сбор RSS-новостей...")
    raw_items = fetch_rss_items(rss_urls, hours_back=36)
    print(f"Собрано сырых записей: {len(raw_items)}")

    print("2. Обработка через Gemini...")
    ai_reports = call_gemini(raw_items)

    new_cards = []
    for rep in ai_reports:
        title = (rep.get("title") or "").strip()
        if not title:
            continue
        src_id = rep.get("source_id")
        img = ""
        if isinstance(src_id, int) and 0 <= src_id < len(raw_items):
            img = raw_items[src_id].get("image", "")
            if not img:
                img = extract_og_image(raw_items[src_id].get("link", ""))
        if not is_valid_image(img):
            img = ""

        intro_url = rep.get("intro_url") or ""
        card_id = f"ai_{abs(hash(title))}"
        new_cards.append({
            "id": card_id,
            "type": "ai",
            "title": title,
            "date": rep.get("date") or format_date_ru(datetime.now(timezone.utc)),
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "intro": rep.get("intro") or "",
            "intro_source": rep.get("intro_source") or "Источник",
            "intro_url": intro_url,
            "bullets": rep.get("bullets") or [],
            "image": img,
            "url": intro_url
        })

    print("3. Сбор роликов YouTube...")
    yt_cards = fetch_youtube_videos(yt_channels, hours_back=48)
    print(f"Собрано видео YouTube: {len(yt_cards)}")

    existing = load_json(NEWS_FILE, [])
    if not isinstance(existing, list):
        existing = []

    seen_ids = set()
    merged = []
    for item in new_cards + yt_cards + existing:
        item_id = item.get("id")
        if not item_id or item_id in seen_ids:
            continue
        seen_ids.add(item_id)
        merged.append(item)

    merged.sort(key=lambda x: x.get("timestamp", ""), reverse=True)
    merged = merged[:80]
    save_json(NEWS_FILE, merged)
    print(f"Готово! Всего записей в {NEWS_FILE}: {len(merged)}")

if __name__ == "__main__":
    main()

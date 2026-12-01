import os
import re
import json
import time
import urllib.request
import urllib.parse
import urllib.error
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
YOUTUBE_API_KEY = os.environ.get("YOUTUBE_API_KEY", "").strip()

SOURCES_FILE = "sources2.json"
OUTPUT_FILE = "news2.json"
DAYS_BACK = 5

def encode_url(url):
    parts = urllib.parse.urlsplit(url)
    path = urllib.parse.quote(urllib.parse.unquote(parts.path), safe="/:@!$&'()*+,;=")
    query = urllib.parse.quote(urllib.parse.unquote(parts.query), safe="=&?:@!$'()*+,;/")
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, query, parts.fragment))

def fetch_bytes(url, headers=None, data=None, timeout=20):
    safe_url = encode_url(url)
    req_headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    }
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(safe_url, data=data, headers=req_headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()

def load_sources():
    if not os.path.exists(SOURCES_FILE):
        return {"rss": [], "youtube": [], "companies": []}
    with open(SOURCES_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, list):
        return {"rss": data, "youtube": [], "companies": []}
    return data

def parse_date(date_str):
    if not date_str:
        return datetime.now(timezone.utc)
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
        return datetime.now(timezone.utc)

def clean_html(raw):
    if not raw:
        return ""
    text = re.sub(r"<[^>]+>", " ", raw)
    text = text.replace("&nbsp;", " ").replace("&quot;", '"').replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&#39;", "'")
    return re.sub(r"\s+", " ", text).strip()

def is_valid_image(img_url):
    if not img_url or not isinstance(img_url, str):
        return False
    low = img_url.lower()
    if not low.startswith("http"):
        return False
    bad_markers = [
        "googleusercontent.com",
        "news.google.com",
        "gstatic.com",
        "favicon",
        "logo",
        "avatar",
        "icon",
        "badge",
        "pixel",
        "1x1",
        "blank",
        "placeholder",
        "default",
        "sprite",
        ".svg",
        ".gif"
    ]
    return not any(m in low for m in bad_markers)

def extract_og_image(article_url):
    if not article_url or "news.google.com" in article_url:
        return ""
    try:
        html = fetch_bytes(article_url, timeout=8).decode("utf-8", errors="ignore")
        patterns = [
            r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']',
            r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']',
            r'<meta[^>]+name=["\']twitter:image["\'][^>]+content=["\']([^"\']+)["\']'
        ]
        for pat in patterns:
            m = re.search(pat, html, re.IGNORECASE)
            if m:
                candidate = m.group(1).strip()
                if is_valid_image(candidate):
                    return candidate
    except Exception:
        pass
    return ""

def collect_rss(rss_list):
    cutoff = datetime.now(timezone.utc) - timedelta(days=DAYS_BACK)
    entries = []
    seen_urls = set()

    for item in rss_list:
        if isinstance(item, dict):
            name = item.get("name", "RSS")
            url = item.get("url", "")
        else:
            name = "RSS"
            url = str(item)
        if not url:
            continue

        try:
            xml_data = fetch_bytes(url, timeout=15)
            root = ET.fromstring(xml_data)
            ns = {
                "atom": "http://www.w3.org/2005/Atom",
                "media": "http://search.yahoo.com/mrss/",
                "content": "http://purl.org/rss/1.0/modules/content/"
            }

            items = root.findall(".//item")
            is_atom = False
            if not items:
                items = root.findall(".//atom:entry", ns) or root.findall(".//{http://www.w3.org/2005/Atom}entry")
                is_atom = True

            for el in items[:25]:
                if not is_atom:
                    title = clean_html(el.findtext("title", ""))
                    link = (el.findtext("link") or "").strip()
                    pub = el.findtext("pubDate") or el.findtext("{http://purl.org/dc/elements/1.1/}date") or ""
                    desc = clean_html(el.findtext("description") or el.findtext("content:encoded", "", ns) or "")
                    src_el = el.find("source")
                    real_source = src_el.text.strip() if (src_el is not None and src_el.text) else name
                else:
                    title = clean_html(el.findtext("{http://www.w3.org/2005/Atom}title", ""))
                    link_el = el.find("{http://www.w3.org/2005/Atom}link")
                    link = link_el.attrib.get("href", "").strip() if link_el is not None else ""
                    pub = el.findtext("{http://www.w3.org/2005/Atom}published") or el.findtext("{http://www.w3.org/2005/Atom}updated") or ""
                    desc = clean_html(el.findtext("{http://www.w3.org/2005/Atom}summary") or el.findtext("{http://www.w3.org/2005/Atom}content") or "")
                    real_source = name

                if not title or not link or link in seen_urls:
                    continue

                dt = parse_date(pub)
                if dt < cutoff:
                    continue

                img = ""
                for tag in el.iter():
                    if tag.tag.endswith("content") or tag.tag.endswith("thumbnail") or tag.tag.endswith("enclosure"):
                        cand = tag.attrib.get("url", "")
                        if is_valid_image(cand):
                            img = cand
                            break

                seen_urls.add(link)
                entries.append({
                    "title": title,
                    "url": link,
                    "source": real_source,
                    "date": dt.strftime("%d.%m.%Y"),
                    "timestamp": int(dt.timestamp()),
                    "summary": desc[:600],
                    "image": img
                })
        except Exception as e:
            print(f"Ошибка RSS ({name}): {e}")

    print(f"Собрано сырых записей: {len(entries)}")
    return entries

def call_gemini(raw_entries, companies):
    if not GEMINI_API_KEY or not raw_entries:
        return []

    compact_feed = []
    for idx, e in enumerate(raw_entries[:90]):
        compact_feed.append({
            "idx": idx,
            "title": e["title"],
            "source": e["source"],
            "date": e["date"],
            "url": e["url"],
            "text": e["summary"]
        })

    comp_str = ", ".join(companies) if companies else "Яндекс, Сбер, VK, OpenAI, Google, Apple, Microsoft, Meta, Anthropic, NVIDIA, xAI, Huawei, Xiaomi, Alibaba, DeepSeek, ByteDance, Tencent"

    prompt = f"""Ты — технический редактор новостной ленты. Проанализируй список свежих новостей ниже и отбери ТОЛЬКО реальные, значимые технологические релизы: выпуск новых ИИ-моделей, крупных обновлений софта/ОС, API, открытых весов, анонсы новых смартфонов, компьютеров и носимых ИИ-устройств.
Особый фокус на компании: {comp_str} (а также другие заметные ИИ-релизы).
ЖЁСТКО ОТБРОСЬ: финансы, акции, суды, слухи, скидки, обзоры без релиза, политику, кадровые перестановки, олимпиады/чемпионаты.

ВАЖНЫЕ ПРАВИЛА ОФОРМЛЕНИЯ:
1. Объединяй дубли: если об одном событии написали несколько источников, объедини их в ОДНУ развёрнутую карточку.
2. Весь текст строго на русском языке.
3. Дата строго в формате ДД.ММ.ГГГГ (например, 01.12.2026).
4. Верни СТРОГО валидный JSON-массив объектов без markdown-обёртки, по такой схеме:
[
  {{
    "title": "Чёткий заголовок события на русском (без даты внутри заголовка)",
    "date": "ДД.ММ.ГГГГ",
    "source_idx": 0,
    "intro": "Вводный абзац в 1-2 предложения: что именно произошло и кто выпустил.",
    "main_source_name": "Название главного источника",
    "main_source_url": "Полный URL главного источника",
    "bullets": [
      {{
        "label": "Тематический подзаголовок (например: Техническая начинка и функции / Интеграция и API / Цена и старт продаж / Производительность)",
        "text": "Конкретные цифры, характеристики и суть без воды.",
        "source_name": "Название источника этого факта",
        "source_url": "Полный URL источника"
      }}
    ]
  }}
]

Если ни одного значимого технологического релиза в списке нет, верни пустой массив [].

Входящие новости:
{json.dumps(compact_feed, ensure_ascii=False)}"""

    models = ["gemini-3.1-flash-lite", "gemini-2.5-flash-lite", "gemini-2.5-flash"]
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
            resp_bytes = fetch_bytes(api_url, headers={"Content-Type": "application/json"}, data=payload, timeout=45)
            resp_json = json.loads(resp_bytes.decode("utf-8"))
            text = resp_json["candidates"][0]["content"]["parts"][0]["text"].strip()
            text = re.sub(r"^```json\s*|\s*```$", "", text).strip()
            parsed = json.loads(text)
            if isinstance(parsed, list):
                print(f"Успешно обработано моделью {model}: {len(parsed)} новостей.")
                result = []
                for idx, item in enumerate(parsed):
                    s_idx = item.get("source_idx", 0)
                    orig = raw_entries[s_idx] if (isinstance(s_idx, int) and 0 <= s_idx < len(raw_entries)) else {}
                    img = orig.get("image", "")
                    main_url = item.get("main_source_url") or orig.get("url", "")
                    if not img and main_url:
                        img = extract_og_image(main_url)
                    if not is_valid_image(img):
                        img = ""

                    date_str = item.get("date") or orig.get("date") or datetime.now(timezone.utc).strftime("%d.%m.%Y")
                    try:
                        ts = int(datetime.strptime(date_str, "%d.%m.%Y").replace(tzinfo=timezone.utc).timestamp())
                    except Exception:
                        ts = orig.get("timestamp", int(time.time()))

                    result.append({
                        "id": f"ai_{ts}_{idx}",
                        "type": "ai",
                        "title": item.get("title", ""),
                        "date": date_str,
                        "timestamp": ts,
                        "intro": item.get("intro", ""),
                        "source": item.get("main_source_name") or orig.get("source", "Источник"),
                        "url": main_url,
                        "bullets": item.get("bullets", []),
                        "image": img
                    })
                return result
        except Exception as e:
            print(f"Модель {model} недоступна или вернула ошибку: {e}")

    return []

def resolve_channel_id(ch_entry):
    if isinstance(ch_entry, dict):
        cid = ch_entry.get("channel_id") or ch_entry.get("id") or ""
        if cid.startswith("UC"):
            return cid, ch_entry.get("name", "")
        query = ch_entry.get("handle") or ch_entry.get("name") or ""
    else:
        s = str(ch_entry).strip()
        if s.startswith("UC") and len(s) >= 20:
            return s, s
        query = s

    if not query or not YOUTUBE_API_KEY:
        return "", query

    try:
        q_enc = urllib.parse.quote(query)
        search_url = f"https://www.googleapis.com/youtube/v3/search?part=snippet&type=channel&maxResults=1&q={q_enc}&key={YOUTUBE_API_KEY}"
        data = json.loads(fetch_bytes(search_url, timeout=12).decode("utf-8"))
        items = data.get("items", [])
        if items:
            cid = items[0]["snippet"]["channelId"]
            title = items[0]["snippet"]["title"]
            return cid, title
    except Exception as e:
        print(f"Не удалось найти channel_id для {query}: {e}")
    return "", query

def collect_youtube(yt_list):
    cutoff = datetime.now(timezone.utc) - timedelta(days=DAYS_BACK)
    videos = []
    seen_vids = set()

    for ch in yt_list:
        cid, ch_name = resolve_channel_id(ch)
        if not cid:
            continue
        feed_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}"
        try:
            xml_data = fetch_bytes(feed_url, timeout=12)
            root = ET.fromstring(xml_data)
            ns = {
                "atom": "http://www.w3.org/2005/Atom",
                "yt": "http://www.youtube.com/xml/schemas/2015"
            }
            author = root.findtext("atom:title", "", ns) or ch_name
            for entry in root.findall("atom:entry", ns)[:5]:
                vid = entry.findtext("yt:videoId", "", ns)
                if not vid or vid in seen_vids:
                    continue
                pub = entry.findtext("atom:published", "", ns)
                dt = parse_date(pub)
                if dt < cutoff:
                    continue
                title = entry.findtext("atom:title", "", ns).strip()
                link = f"https://www.youtube.com/watch?v={vid}"
                seen_vids.add(vid)
                videos.append({
                    "id": f"yt_{vid}",
                    "type": "youtube",
                    "videoId": vid,
                    "title": title,
                    "source": author,
                    "date": dt.strftime("%d.%m.%Y"),
                    "timestamp": int(dt.timestamp()),
                    "url": link,
                    "image": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
                })
        except Exception as e:
            print(f"Ошибка YouTube RSS ({ch_name}): {e}")

    print(f"Собрано видео YouTube: {len(videos)}")
    return videos

def main():
    sources = load_sources()
    print("1. Сбор RSS-новостей...")
    raw_rss = collect_rss(sources.get("rss", []))

    print("2. Обработка через Gemini...")
    ai_news = call_gemini(raw_rss, sources.get("companies", []))

    print("3. Сбор роликов YouTube...")
    yt_videos = collect_youtube(sources.get("youtube", []))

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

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


def encode_url(url):
    parts = urllib.parse.urlsplit(url)
    encoded_path = urllib.parse.quote(parts.path, safe="/:@!$&'()*+,;=-._~")
    encoded_query = urllib.parse.quote(parts.query, safe="=&?:@!$'()*+,;/-._~%")
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, encoded_path, encoded_query, parts.fragment))


def fetch_url(url, timeout=15):
    safe_url = encode_url(url)
    req = urllib.request.Request(
        safe_url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7"
        }
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def clean_html(raw_html):
    if not raw_html:
        return ""
    text = re.sub(r"<[^>]+>", " ", raw_html)
    text = text.replace("&nbsp;", " ").replace("&quot;", '"').replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    return re.sub(r"\s+", " ", text).strip()


def format_date_ru(dt):
    return dt.strftime("%d.%m.%Y")


def parse_pub_date(date_str):
    if not date_str:
        return datetime.now(timezone.utc)
    try:
        dt = parsedate_to_datetime(date_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        pass
    try:
        clean_d = date_str.replace("Z", "+00:00")
        dt = datetime.fromisoformat(clean_d)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return datetime.now(timezone.utc)


def is_valid_image(img_url):
    if not img_url or not isinstance(img_url, str):
        return False
    low = img_url.lower().strip()
    if not low.startswith("http"):
        return False
    bad_keywords = [
        "googleusercontent.com",
        "news.google.com",
        "gstatic.com",
        "favicon",
        "logo",
        "icon",
        "avatar",
        "default",
        "placeholder",
        "blank",
        "1x1",
        "pixel",
        ".svg"
    ]
    for bad in bad_keywords:
        if bad in low:
            return False
    return True


def extract_og_image(article_url):
    if not article_url or "news.google.com" in article_url:
        return ""
    try:
        html = fetch_url(article_url, timeout=8)
        patterns = [
            r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']',
            r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']',
            r'<meta[^>]+name=["\']twitter:image["\'][^>]+content=["\']([^"\']+)["\']'
        ]
        for pat in patterns:
            m = re.search(pat, html, re.I)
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
    for key in ["rss_feeds", "rss", "feeds", "sources"]:
        if isinstance(data.get(key), list):
            for item in data[key]:
                if isinstance(item, str):
                    rss_list.append({"name": "RSS", "url": item})
                elif isinstance(item, dict) and item.get("url"):
                    rss_list.append({"name": item.get("name", "RSS"), "url": item["url"]})
            if rss_list:
                break

    yt_list = []
    for key in ["youtube_channels", "youtube", "channels"]:
        if isinstance(data.get(key), list):
            yt_list = data[key]
            if yt_list:
                break

    companies = data.get("companies", [])
    return rss_list, yt_list, companies


def collect_rss_items(rss_list):
    cutoff = datetime.now(timezone.utc) - timedelta(days=5)
    collected = []
    seen_titles = set()

    for feed in rss_list:
        name = feed.get("name", "RSS")
        url = feed.get("url", "")
        if not url:
            continue
        try:
            xml_data = fetch_url(url, timeout=15)
            root = ET.fromstring(xml_data)
            items = root.findall(".//item")
            if not items:
                items = root.findall(".//{http://www.w3.org/2005/Atom}entry")

            for item in items[:25]:
                title_el = item.find("title")
                if title_el is None:
                    title_el = item.find("{http://www.w3.org/2005/Atom}title")
                title = clean_html(title_el.text if title_el is not None else "")
                if not title or title.lower() in seen_titles:
                    continue

                link_el = item.find("link")
                link = ""
                if link_el is not None:
                    link = (link_el.text or link_el.attrib.get("href") or "").strip()
                if not link:
                    atom_link = item.find("{http://www.w3.org/2005/Atom}link")
                    if atom_link is not None:
                        link = atom_link.attrib.get("href", "").strip()

                pub_el = item.find("pubDate")
                if pub_el is None:
                    pub_el = item.find("{http://www.w3.org/2005/Atom}published")
                if pub_el is None:
                    pub_el = item.find("{http://www.w3.org/2005/Atom}updated")
                dt = parse_pub_date(pub_el.text if pub_el is not None else "")
                if dt < cutoff:
                    continue

                desc_el = item.find("description")
                if desc_el is None:
                    desc_el = item.find("{http://www.w3.org/2005/Atom}summary")
                desc = clean_html(desc_el.text if desc_el is not None else "")

                img = ""
                for child in item:
                    tag_low = child.tag.lower()
                    if "thumbnail" in tag_low or "content" in tag_low or "enclosure" in tag_low:
                        cand = child.attrib.get("url", "")
                        if is_valid_image(cand):
                            img = cand
                            break

                seen_titles.add(title.lower())
                collected.append({
                    "feed_name": name,
                    "title": title,
                    "url": link,
                    "description": desc[:600],
                    "date": format_date_ru(dt),
                    "timestamp": int(dt.timestamp()),
                    "image": img
                })
        except Exception as e:
            print(f"Ошибка RSS ({name}): {e}")

    print(f"Собрано сырых записей: {len(collected)}")
    return collected


def call_gemini(raw_items, companies):
    if not GEMINI_API_KEY or not raw_items:
        return []

    comp_str = ", ".join(companies) if companies else "Яндекс, Сбер, VK, Google, Apple, Microsoft, OpenAI, Meta, Anthropic, NVIDIA, xAI, Huawei, Xiaomi, Alibaba, Qwen, DeepSeek, ByteDance, Baidu, Tencent"

    prompt = f"""Ты — технический редактор новостной ленты. Проанализируй список сырых новостей ниже.
Отбери ТОЛЬКО реальные, значимые технологические релизы: новые ИИ-модели, крупные обновления софта и ОС, анонсы новых гаджетов, смартфонов, компьютеров и чипов (в первую очередь от компаний: {comp_str}, а также важные прорывы в ИИ).
Игнорируй: акции, суды, слухи, скидки, кадровые перестановки, корпоративную воду и мелкие багфиксы.
Если несколько записей описывают одно и то же событие из разных источников — ОБЪЕДИНИ их в одну карточку!

Верни ответ СТРОГО в виде валидного JSON-массива объектов без markdown-обёртки. Формат каждого объекта:
{{
  "title": "Краткий точный заголовок события на русском (без даты в скобках)",
  "date": "ДД.ММ.ГГГГ (возьми дату из исходных записей)",
  "timestamp": 1700000000,
  "intro": "Вводный абзац на русском (1-2 предложения о сути события) с указанием главного источника в конце: (источник: Название)",
  "source": "Название главного источника",
  "url": "Прямая ссылка на главный источник",
  "image": "URL картинки из исходной записи, если она была, иначе пустая строка",
  "bullets": [
    {{
      "heading": "Тематический подзаголовок (например: Техническая начинка, Производительность, Цена и доступность, Архитектура)",
      "text": "Подробное описание с цифрами и фактами на русском",
      "source": "Название источника этого факта",
      "url": "Ссылка на источник этого факта"
    }}
  ]
}}

Если значимых технологических релизов нет — верни пустой массив [].

Сырые записи:
{json.dumps(raw_items[:90], ensure_ascii=False)}"""

    models = ["gemini-3.1-flash-lite", "gemini-2.5-flash-lite", "gemini-2.5-flash"]
    payload = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.2}
    }).encode("utf-8")

    for model in models:
        api_url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_API_KEY}"
        try:
            req = urllib.request.Request(api_url, data=payload, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=45) as resp:
                res_data = json.loads(resp.read().decode("utf-8"))
            text = res_data["candidates"][0]["content"]["parts"][0]["text"].strip()
            text = re.sub(r"^```(?:json)?\s*", "", text)
            text = re.sub(r"\s*```$", "", text)
            parsed = json.loads(text)
            if isinstance(parsed, list):
                print(f"Успешно обработано моделью {model}: {len(parsed)} новостей.")
                return parsed
        except Exception as e:
            print(f"Модель {model} не ответила: {e}")

    return []


def resolve_youtube_channel_id(channel_entry):
    if isinstance(channel_entry, dict):
        cid = channel_entry.get("channel_id") or channel_entry.get("id") or ""
        if cid.startswith("UC"):
            return cid, channel_entry.get("name", "YouTube")
        query = channel_entry.get("handle") or channel_entry.get("name") or ""
    else:
        query = str(channel_entry).strip()
        if query.startswith("UC"):
            return query, query

    if not query or not YOUTUBE_API_KEY:
        return "", query

    try:
        q_enc = urllib.parse.quote(query)
        search_url = f"https://www.googleapis.com/youtube/v3/search?part=snippet&type=channel&maxResults=1&q={q_enc}&key={YOUTUBE_API_KEY}"
        raw = fetch_url(search_url, timeout=10)
        data = json.loads(raw)
        items = data.get("items", [])
        if items:
            cid = items[0]["snippet"]["channelId"]
            title = items[0]["snippet"]["title"]
            return cid, title
    except Exception:
        pass
    return "", query


def collect_youtube_videos(yt_list):
    cutoff = datetime.now(timezone.utc) - timedelta(days=5)
    videos = []
    seen_ids = set()

    for entry in yt_list:
        cid, ch_name = resolve_youtube_channel_id(entry)
        if not cid:
            continue
        rss_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}"
        try:
            xml_data = fetch_url(rss_url, timeout=10)
            root = ET.fromstring(xml_data)
            ns = {
                "atom": "http://www.w3.org/2005/Atom",
                "yt": "http://www.youtube.com/xml/schemas/2015",
                "media": "http://search.yahoo.com/mrss/"
            }
            author_el = root.find("atom:author/atom:name", ns)
            if author_el is not None and author_el.text:
                ch_name = author_el.text.strip()

            for entry_el in root.findall("atom:entry", ns)[:5]:
                vid_el = entry_el.find("yt:videoId", ns)
                if vid_el is None or not vid_el.text:
                    continue
                vid = vid_el.text.strip()
                if vid in seen_ids:
                    continue

                pub_el = entry_el.find("atom:published", ns)
                dt = parse_pub_date(pub_el.text if pub_el is not None else "")
                if dt < cutoff:
                    continue

                title_el = entry_el.find("atom:title", ns)
                title = clean_html(title_el.text if title_el is not None else "")
                if "#shorts" in title.lower():
                    continue

                seen_ids.add(vid)
                videos.append({
                    "id": f"yt_{vid}",
                    "type": "youtube",
                    "videoId": vid,
                    "title": title,
                    "source": ch_name,
                    "date": format_date_ru(dt),
                    "timestamp": int(dt.timestamp()),
                    "url": f"https://www.youtube.com/watch?v={vid}",
                    "image": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
                })
        except Exception:
            pass

    print(f"Собрано видео YouTube: {len(videos)}")
    return videos


def main():
    rss_list, yt_list, companies = load_sources()

    print("1. Сбор RSS-новостей...")
    raw_rss = collect_rss_items(rss_list)

    print("2. Обработка через Gemini...")
    ai_news = call_gemini(raw_rss, companies)

    formatted_ai = []
    for idx, item in enumerate(ai_news):
        url = item.get("url", "")
        img = item.get("image", "")
        if not is_valid_image(img):
            img = extract_og_image(url)
        if not is_valid_image(img):
            img = ""

        formatted_ai.append({
            "id": f"ai_{int(time.time())}_{idx}",
            "type": "ai",
            "title": item.get("title", ""),
            "date": item.get("date", format_date_ru(datetime.now(timezone.utc))),
            "timestamp": int(item.get("timestamp", time.time())),
            "intro": item.get("intro", ""),
            "source": item.get("source", "Источник"),
            "url": url,
            "image": img,
            "bullets": item.get("bullets", [])
        })

    print("3. Сбор роликов YouTube...")
    yt_videos = collect_youtube_videos(yt_list)

    all_items = formatted_ai + yt_videos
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

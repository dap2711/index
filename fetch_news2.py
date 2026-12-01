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

SOURCES_FILE = "sources2.json"
OUTPUT_FILE = "news2.json"

BAD_IMAGE_PATTERNS = [
    "googleusercontent.com",
    "news.google.com",
    "gstatic.com",
    "favicon",
    "logo",
    "icon",
    "avatar",
    "placeholder",
    "default",
    "1x1",
    "pixel",
    "badge",
    "button",
    "banner-ad",
    "sprite"
]

def encode_url(url):
    parts = urllib.parse.urlsplit(url)
    path = urllib.parse.quote(parts.path, safe="/:@!$&'()*+,;=-._~")
    query = urllib.parse.quote(parts.query, safe="=&?:@!$'()*+,;-._~/%")
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, query, parts.fragment))

def http_get(url, timeout=15):
    safe_url = encode_url(url)
    req = urllib.request.Request(
        safe_url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
        }
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="ignore")

def is_valid_image(img_url):
    if not img_url or not isinstance(img_url, str):
        return False
    low = img_url.lower().strip()
    if not low.startswith("http"):
        return False
    if low.endswith(".svg") or low.endswith(".ico") or low.endswith(".gif"):
        return False
    for p in BAD_IMAGE_PATTERNS:
        if p in low:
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

def parse_date(date_str):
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
        clean = date_str.replace("Z", "+00:00")
        dt = datetime.fromisoformat(clean)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return datetime.now(timezone.utc)

def load_sources():
    if not os.path.exists(SOURCES_FILE):
        return [], [], []
    with open(SOURCES_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
    rss_list = []
    for k in ("rss", "rss_feeds", "feeds", "sources"):
        if isinstance(data.get(k), list):
            rss_list = data[k]
            break
    yt_list = []
    for k in ("youtube", "youtube_channels", "channels"):
        if isinstance(data.get(k), list):
            yt_list = data[k]
            break
    companies = data.get("companies", [])
    return rss_list, yt_list, companies

def fetch_rss_items(rss_list):
    items = []
    cutoff = datetime.now(timezone.utc) - timedelta(days=5)
    for entry in rss_list:
        if isinstance(entry, str):
            url = entry
            feed_name = "RSS"
        elif isinstance(entry, dict):
            url = entry.get("url", "")
            feed_name = entry.get("name", "RSS")
        else:
            continue
        if not url:
            continue
        try:
            xml_text = http_get(url, timeout=15)
            root = ET.fromstring(xml_text)
            for item in root.findall(".//item"):
                title = (item.findtext("title") or "").strip()
                link = (item.findtext("link") or "").strip()
                pub = (item.findtext("pubDate") or "").strip()
                desc = (item.findtext("description") or "").strip()
                source_el = item.find("source")
                src_name = source_el.text.strip() if (source_el is not None and source_el.text) else feed_name

                dt = parse_date(pub)
                if dt < cutoff:
                    continue

                clean_desc = re.sub(r"<[^>]+>", " ", desc)
                clean_desc = re.sub(r"\s+", " ", clean_desc).strip()[:600]

                img_url = ""
                for child in item:
                    tag_low = child.tag.lower()
                    if "thumbnail" in tag_low or "content" in tag_low or "enclosure" in tag_low:
                        cand = child.attrib.get("url", "")
                        if is_valid_image(cand):
                            img_url = cand
                            break
                if not img_url:
                    m_img = re.search(r'<img[^>]+src=["\']([^"\']+)["\']', desc, re.I)
                    if m_img and is_valid_image(m_img.group(1)):
                        img_url = m_img.group(1)

                if title and link:
                    items.append({
                        "title": title,
                        "url": link,
                        "source": src_name,
                        "date": dt.strftime("%d.%m.%Y"),
                        "timestamp": int(dt.timestamp()),
                        "snippet": clean_desc,
                        "image": img_url
                    })
        except Exception as e:
            print(f"Ошибка RSS ({feed_name}): {e}")
    return items

def call_gemini(raw_items, companies):
    if not GEMINI_API_KEY or not raw_items:
        return []

    compact = []
    for idx, it in enumerate(raw_items[:80]):
        compact.append({
            "idx": idx,
            "title": it["title"],
            "source": it["source"],
            "url": it["url"],
            "date": it["date"],
            "snippet": it["snippet"]
        })

    comp_hint = ", ".join(companies[:35]) if companies else "Яндекс, Сбер, VK, OpenAI, Google, Apple, Microsoft, Meta, Anthropic, NVIDIA, xAI, Huawei, Xiaomi, Alibaba Qwen, DeepSeek, ByteDance, Tencent, Baidu"

    prompt = f"""Ты — строгий технологический редактор. Проанализируй список свежих новостей и отбери ТОЛЬКО реальные технологические релизы, новые ИИ-модели, обновления софта/ОС, новые гаджеты, смартфоны и компьютеры (в приоритете компании: {comp_hint}, но можно и другие значимые релизы ИИ и технологий).
Игнорируй: акции, финансы, суды, слухи без подтверждения, скидки в магазинах, кадровые перестановки, политику.

ПРАВИЛА ОФОРМЛЕНИЯ КАЖДОЙ НОВОСТИ (СТРОГО СОБЛЮДАЙ):
1. Объединяй дубли об одном событии из разных источников в ОДНУ карточку.
2. Поле "title": чистый заголовок на русском языке БЕЗ даты в скобках (дату мы выводим отдельным полем).
3. Поле "date": дата события строго в формате ДД.ММ.ГГГГ (например, 01.12.2026).
4. Поле "intro": один вводный абзац на русском языке (2-3 предложения, кратко о сути релиза), БЕЗ упоминания источника в конце текста (ссылку на главный источник мы подставим сами из полей source_name и source_url).
5. Поле "bullets": массив из 2–4 тематических пунктов. У каждого пункта:
   - "heading": точный тематический подзаголовок под суть релиза (например: "Техническая начинка и функции", "Интеграция и API", "Производительность и тесты", "Цена и доступность"). ЗАПРЕЩЕНО использовать шаблонные слова "Детали", "Суть", "Почему это важно".
   - "text": конкретные цифры, характеристики, факты и детали на русском языке (БЕЗ текста "(источник: ...)" внутри строки, так как источник передаётся в отдельных полях ниже).
   - "source_name": название источника для этого пункта (например: "Habr", "3DNews", "TechCrunch").
   - "source_url": прямая ссылка на источник этого пункта.

Верни ответ СТРОГО в виде валидного JSON-массива объектов без markdown-обёртки:
[
  {{
    "source_idx": 0,
    "title": "Анонс носимого ИИ-ассистента «Яндекс Пин»",
    "date": "24.11.2026",
    "source_name": "пресс-релиз «Яндекса»",
    "source_url": "https://...",
    "intro": "«Яндекс» представил собственное носимое устройство со встроенной «Алисой AI» — компактный гаджет Яндекс Пин, который крепится на одежду и работает как персональный ИИ-секретарь.",
    "bullets": [
      {{
        "heading": "Техническая начинка и функции",
        "text": "Устройство оснащено тремя микрофонами, нейропроцессором для выделения голоса на фоне шума, аккумулятором до 24 часов работы и памятью на 32 часа офлайн-записи.",
        "source_name": "Habr",
        "source_url": "https://..."
      }}
    ]
  }}
]

Если ни одной подходящей технологической новости нет, верни [].

Входные новости:
{json.dumps(compact, ensure_ascii=False)}"""

    models = ["gemini-3.1-flash-lite", "gemini-2.5-flash-lite", "gemini-2.5-flash"]
    payload = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json"}
    }).encode("utf-8")

    for model in models:
        api_url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_API_KEY}"
        try:
            req = urllib.request.Request(api_url, data=payload, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=45) as resp:
                res_data = json.loads(resp.read().decode("utf-8"))
            text = res_data["candidates"][0]["content"]["parts"][0]["text"].strip()
            text = re.sub(r"^```json\s*|\s*```$", "", text).strip()
            parsed = json.loads(text)
            if isinstance(parsed, list):
                print(f"Успешно обработано моделью {model}: {len(parsed)} новостей.")
                results = []
                for idx_p, p in enumerate(parsed):
                    s_idx = p.get("source_idx", 0)
                    orig = raw_items[s_idx] if (isinstance(s_idx, int) and 0 <= s_idx < len(raw_items)) else raw_items[0]
                    img = orig.get("image", "")
                    if not img:
                        img = extract_og_image(p.get("source_url") or orig.get("url", ""))
                    if not is_valid_image(img):
                        img = ""

                    clean_intro = re.sub(r"\s*\(источник:[^)]+\)\.?", "", (p.get("intro") or "").strip(), flags=re.I).strip()
                    if clean_intro.endswith("."):
                        clean_intro = clean_intro[:-1]

                    clean_bullets = []
                    for b in (p.get("bullets") or []):
                        b_text = re.sub(r"\s*\(источник:[^)]+\)\.?", "", (b.get("text") or "").strip(), flags=re.I).strip()
                        if b_text.endswith("."):
                            b_text = b_text[:-1]
                        b_head = (b.get("heading") or "").strip()
                        if b_head.lower() in ("детали", "суть", "подробности"):
                            b_head = "Ключевые характеристики и детали"
                        if b_head and b_text:
                            clean_bullets.append({
                                "heading": b_head,
                                "text": b_text,
                                "source_name": (b.get("source_name") or orig.get("source") or "Источник").strip(),
                                "source_url": (b.get("source_url") or orig.get("url") or "").strip()
                            })

                    results.append({
                        "id": f"ai_{int(time.time())}_{idx_p}",
                        "type": "news",
                        "title": (p.get("title") or orig["title"]).strip(),
                        "date": (p.get("date") or orig["date"]).strip(),
                        "timestamp": orig.get("timestamp", int(time.time())),
                        "source_name": (p.get("source_name") or orig["source"]).strip(),
                        "source_url": (p.get("source_url") or orig["url"]).strip(),
                        "intro": clean_intro,
                        "bullets": clean_bullets,
                        "image": img
                    })
                return results
        except Exception as e:
            print(f"Модель {model} недоступна или ошибка: {e}")
    return []

def resolve_channel_id(ch_entry):
    if isinstance(ch_entry, dict):
        cid = (ch_entry.get("channel_id") or ch_entry.get("id") or "").strip()
        name = (ch_entry.get("name") or "").strip()
        if cid.startswith("UC"):
            return cid, name
    else:
        name = str(ch_entry).strip()
        cid = ""

    if not YOUTUBE_API_KEY or not name:
        return "", name

    try:
        q = urllib.parse.quote(name)
        url = f"https://www.googleapis.com/youtube/v3/search?part=snippet&type=channel&maxResults=1&q={q}&key={YOUTUBE_API_KEY}"
        data = json.loads(http_get(url, timeout=10))
        items = data.get("items", [])
        if items:
            found_id = items[0]["snippet"]["channelId"]
            found_title = items[0]["snippet"]["title"]
            return found_id, (name or found_title)
    except Exception:
        pass
    return "", name

def fetch_youtube_videos(yt_list):
    videos = []
    cutoff = datetime.now(timezone.utc) - timedelta(days=5)
    seen_ids = set()

    for ch in yt_list:
        cid, ch_name = resolve_channel_id(ch)
        if not cid:
            continue
        rss_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}"
        try:
            xml_text = http_get(rss_url, timeout=12)
            root = ET.fromstring(xml_text)
            ns = {"atom": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015"}
            author = root.findtext("atom:author/atom:name", default=ch_name, namespaces=ns)
            for entry in root.findall("atom:entry", ns)[:4]:
                vid = entry.findtext("yt:videoId", default="", namespaces=ns).strip()
                title = entry.findtext("atom:title", default="", namespaces=ns).strip()
                pub = entry.findtext("atom:published", default="", namespaces=ns).strip()
                link_el = entry.find("atom:link", ns)
                link = link_el.attrib.get("href", f"https://www.youtube.com/watch?v={vid}") if link_el is not None else f"https://www.youtube.com/watch?v={vid}"

                if not vid or vid in seen_ids or "/shorts/" in link:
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
                    "source": author or ch_name,
                    "date": dt.strftime("%d.%m.%Y"),
                    "timestamp": int(dt.timestamp()),
                    "url": link,
                    "image": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
                })
        except Exception:
            pass
    return videos

def main():
    print("1. Сбор RSS-новостей...")
    rss_list, yt_list, companies = load_sources()
    raw_rss = fetch_rss_items(rss_list)
    print(f"Собрано сырых записей: {len(raw_rss)}")

    print("2. Обработка через Gemini...")
    ai_news = call_gemini(raw_rss, companies)

    print("3. Сбор роликов YouTube...")
    yt_videos = fetch_youtube_videos(yt_list)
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

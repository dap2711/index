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

ALLOWED_COMPANIES = [
    # Россия
    "Яндекс", "Yandex", "Алиса", "YandexGPT", "YandexART",
    "Сбер", "Sber", "SberDevices", "GigaChat", "Kandinsky",
    "VK", "ВК", "ВКонтакте", "Маруся",
    "Т-Банк", "Т-Технологии", "Gen-T",
    "Лаборатория Касперского", "Kaspersky",
    "Аквариус", "Aquarius", "Yadro", "Fplus",
    # США
    "Google", "Alphabet", "Gemini", "Gemma", "Android", "ChromeOS",
    "Apple", "iOS", "macOS", "visionOS", "iPhone", "MacBook",
    "Microsoft", "Copilot", "Windows", "Azure", "GitHub", "Phi",
    "OpenAI", "ChatGPT", "GPT", "Sora",
    "Meta", "Llama", "Quest", "Horizon OS",
    "Anthropic", "Claude",
    "Amazon", "AWS", "Alexa",
    "NVIDIA", "Nemotron", "CUDA", "Omniverse",
    "xAI", "Grok",
    "HP", "Dell",
    "Epic Games", "Unreal Engine", "Unreal", "UE5", "MetaHuman", "Fab",
    # Китай
    "Huawei", "Pangu", "HarmonyOS",
    "Xiaomi", "Redmi", "POCO", "HyperOS", "MiLM",
    "Alibaba", "Qwen",
    "Baidu", "Ernie",
    "ByteDance", "Doubao", "TikTok", "Seedance",
    "Tencent", "Hunyuan",
    "DeepSeek",
    "Lenovo", "Motorola",
    "Honor", "MagicOS", "MagicLM",
    "Oppo", "ColorOS",
    "Vivo", "OriginOS",
    "Zhipu", "GLM",
    "Moonshot", "Kimi"
]

EXTRA_RSS_FEEDS = [
    {"name": "Google News: Unreal Engine", "url": "https://news.google.com/rss/search?q=Unreal+Engine+OR+Epic+Games+3D+release&hl=en-US&gl=US&ceid=US:en"},
    {"name": "Google News: Unreal Engine RU", "url": "https://news.google.com/rss/search?q=Unreal+Engine+релиз+OR+обновление&hl=ru&gl=RU&ceid=RU:ru"}
]

EXTRA_YOUTUBE_CHANNELS = [
    {"name": "Unreal Engine", "handle": "@UnrealEngine", "channel_id": "UCBobmJyzsJ6Ll7UbfhI4iwQ"}
]

BANNED_HEADINGS = {
    "детали", "основное", "суть", "подробности", "информация",
    "описание", "характеристики", "главное", "факты", "обзор"
}

BANNED_IMAGE_PATTERNS = [
    "lh3.googleusercontent.com",
    "news.google.com",
    "gstatic.com",
    "favicon",
    "logo",
    "icon",
    "default",
    "placeholder",
    "avatar",
    "banner",
    "1x1"
]


def encode_url(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    path = urllib.parse.quote(urllib.parse.unquote(parts.path), safe="/:@!$&'()*+,;=")
    query = urllib.parse.quote(urllib.parse.unquote(parts.query), safe="=&?:@!$'()*+,;/")
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, query, parts.fragment))


def fetch_url(url: str, timeout: int = 15) -> bytes:
    safe_url = encode_url(url)
    req = urllib.request.Request(
        safe_url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def clean_html(text: str) -> str:
    if not text:
        return ""
    text = re.sub(r"<[^>]+>", " ", text)
    text = (
        text.replace("&nbsp;", " ")
        .replace("&amp;", "&")
        .replace("&quot;", '"')
        .replace("&#39;", "'")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
    )
    return re.sub(r"\s+", " ", text).strip()


def parse_date(date_str: str):
    if not date_str:
        return None
    try:
        dt = parsedate_to_datetime(date_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        pass
    try:
        clean_s = date_str.replace("Z", "+00:00")
        dt = datetime.fromisoformat(clean_s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def is_valid_image(img_url: str) -> bool:
    if not img_url or not img_url.startswith("http"):
        return False
    low = img_url.lower()
    if low.endswith(".svg") or low.endswith(".gif") or low.endswith(".ico"):
        return False
    for bad in BANNED_IMAGE_PATTERNS:
        if bad in low:
            return False
    return True


def extract_og_image(article_url: str) -> str:
    if not article_url or "news.google.com" in article_url:
        return ""
    try:
        raw = fetch_url(article_url, timeout=8)
        html = raw.decode("utf-8", errors="ignore")[:150000]
        patterns = [
            r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']',
            r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']',
            r'<meta[^>]+name=["\']twitter:image["\'][^>]+content=["\']([^"\']+)["\']',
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
    rss_list = []
    yt_list = []
    if os.path.exists("sources2.json"):
        with open("sources2.json", "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            for key in ("rss", "rss_feeds", "feeds", "sources"):
                if isinstance(data.get(key), list):
                    for item in data[key]:
                        if isinstance(item, str):
                            rss_list.append({"name": "RSS", "url": item})
                        elif isinstance(item, dict) and item.get("url"):
                            rss_list.append({"name": item.get("name", "Источник"), "url": item["url"]})
            for key in ("youtube", "youtube_channels", "channels"):
                if isinstance(data.get(key), list):
                    for item in data[key]:
                        if isinstance(item, dict):
                            yt_list.append(item)
                        elif isinstance(item, str):
                            yt_list.append({"name": item, "channel_id": item if item.startswith("UC") else ""})

    existing_urls = {r["url"] for r in rss_list}
    for extra in EXTRA_RSS_FEEDS:
        if extra["url"] not in existing_urls:
            rss_list.append(extra)

    existing_yt = {y.get("channel_id") or y.get("name") for y in yt_list}
    for extra_y in EXTRA_YOUTUBE_CHANNELS:
        if extra_y["channel_id"] not in existing_yt and extra_y["name"] not in existing_yt:
            yt_list.append(extra_y)

    return rss_list, yt_list


def collect_rss(rss_list, days_back: int = 5):
    print("1. Сбор RSS-новостей...")
    cutoff = datetime.now(timezone.utc) - timedelta(days=days_back)
    articles = []
    seen_links = set()

    for feed in rss_list:
        url = feed.get("url", "").strip()
        feed_name = feed.get("name", "Источник").strip()
        if not url:
            continue
        try:
            xml_bytes = fetch_url(url, timeout=15)
            root = ET.fromstring(xml_bytes)
            items = root.findall(".//item")
            if not items:
                items = root.findall(".//{http://www.w3.org/2005/Atom}entry")

            for item in items[:25]:
                title_el = item.find("title")
                if title_el is None:
                    title_el = item.find("{http://www.w3.org/2005/Atom}title")
                title = clean_html(title_el.text if title_el is not None else "")

                link = ""
                link_el = item.find("link")
                if link_el is not None:
                    link = (link_el.text or link_el.attrib.get("href") or "").strip()
                if not link:
                    atom_link = item.find("{http://www.w3.org/2005/Atom}link")
                    if atom_link is not None:
                        link = atom_link.attrib.get("href", "").strip()

                if not title or not link or link in seen_links:
                    continue

                pub_el = item.find("pubDate")
                if pub_el is None:
                    pub_el = item.find("{http://www.w3.org/2005/Atom}published")
                if pub_el is None:
                    pub_el = item.find("{http://www.w3.org/2005/Atom}updated")

                dt = parse_date(pub_el.text if pub_el is not None else "")
                if dt and dt < cutoff:
                    continue
                if dt is None:
                    dt = datetime.now(timezone.utc)

                desc_el = item.find("description")
                if desc_el is None:
                    desc_el = item.find("{http://www.w3.org/2005/Atom}summary")
                desc = clean_html(desc_el.text if desc_el is not None else "")[:700]

                source_el = item.find("source")
                src_name = clean_html(source_el.text) if (source_el is not None and source_el.text) else feed_name

                img = ""
                enc = item.find("enclosure")
                if enc is not None and "image" in enc.attrib.get("type", ""):
                    cand = enc.attrib.get("url", "")
                    if is_valid_image(cand):
                        img = cand
                if not img:
                    for media_tag in ("{http://search.yahoo.com/mrss/}content", "{http://search.yahoo.com/mrss/}thumbnail"):
                        m_el = item.find(media_tag)
                        if m_el is not None:
                            cand = m_el.attrib.get("url", "")
                            if is_valid_image(cand):
                                img = cand
                                break

                seen_links.add(link)
                articles.append({
                    "title": title,
                    "url": link,
                    "source": src_name,
                    "description": desc,
                    "date_str": dt.strftime("%d.%m.%Y"),
                    "timestamp": dt.isoformat(),
                    "image": img,
                })
        except Exception as e:
            print(f"   [!] Ошибка ленты {feed_name}: {e}")

    print(f"   Собрано сырых RSS-записей: {len(articles)}")
    return articles


def matches_allowed_company(text: str) -> bool:
    low = text.lower()
    for comp in ALLOWED_COMPANIES:
        c_low = comp.lower()
        if len(c_low) <= 3:
            if re.search(rf"\b{re.escape(c_low)}\b", low):
                return True
        else:
            if c_low in low:
                return True
    return False


def call_gemini(prompt: str) -> str:
    if not GEMINI_API_KEY:
        print("   [!] GEMINI_API_KEY не задан.")
        return ""

    models = [
        "gemini-3.1-flash-lite",
        "gemini-2.5-flash-lite",
        "gemini-2.5-flash",
    ]
    payload = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.25,
            "responseMimeType": "application/json"
        }
    }).encode("utf-8")

    for model in models:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_API_KEY}"
        req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
            if parts and parts[0].get("text"):
                print(f"   Успешный ответ от модели: {model}")
                return parts[0]["text"]
        except Exception as e:
            print(f"   [!] Модель {model} недоступна ({e}), пробую следующую...")
            time.sleep(1)
    return ""


def process_with_gemini(articles):
    print("2. Фильтрация и аналитика через Gemini...")
    if not articles:
        return []

    filtered_input = [a for a in articles if matches_allowed_company(f"{a['title']} {a['description']}")]
    print(f"   После первичного фильтра по списку компаний: {len(filtered_input)}")
    if not filtered_input:
        return []

    items_text = []
    for idx, art in enumerate(filtered_input[:110]):
        items_text.append(
            f"[{idx}] Дата: {art['date_str']} | Источник: {art['source']} | URL: {art['url']} | "
            f"Заголовок: {art['title']} | Описание: {art['description']}"
        )

    companies_str = ", ".join([
        "Яндекс", "Сбер (SberDevices, GigaChat, Kandinsky)", "VK", "Т-Банк (Т-Технологии)",
        "Лаборатория Касперского", "Аквариус", "Yadro", "Fplus",
        "Google (Gemini, Gemma, Android)", "Apple", "Microsoft", "OpenAI", "Meta (Llama)",
        "Anthropic (Claude)", "Amazon", "NVIDIA", "xAI (Grok)", "HP", "Dell",
        "Epic Games / Unreal Engine (UE5, MetaHuman)",
        "Huawei", "Xiaomi (Redmi, POCO)", "Alibaba (Qwen)", "Baidu (Ernie)",
        "ByteDance (Doubao, TikTok)", "Tencent (Hunyuan)", "DeepSeek", "Lenovo",
        "Honor", "Oppo", "Vivo", "Zhipu AI (GLM)", "Moonshot AI (Kimi)"
    ])

    prompt = f"""Ты — технический редактор новостей. Проанализируй список публикаций и отбери ТОЛЬКО значимые технологические релизы, обновления софта, выход новых моделей ИИ, инструментов 3D/Unreal Engine и новых устройств/гаджетов, относящиеся СТРОГО к этим компаниям:
{companies_str}.

ЖЕСТКИЕ ПРАВИЛА ОТБОРА:
1. Если новость про другую компанию (не из списка выше) — СТРОГО ИГНОРИРУЙ её.
2. Игнорируй финансы, акции, суды, кадровые перестановки, слухи и рекламные акции.
3. Если несколько источников пишут об одном и том же событии — ОБЪЕДИНИ их в одну подробную карточку.
4. Весь текст пиши на русском языке.
5. ОБЪЕМ ТЕКСТА (ВАЖНО): Сделай карточки максимально информативными и подробными (+2-3 строчки текста в каждом блоке):
   - Вводный абзац ("intro"): 2-3 содержательных предложения с точным описанием релиза, версией продукта и контекстом (без упоминания источника внутри текста intro, источник передаётся отдельными полями).
   - Тематические пункты ("bullets"): 3-4 подробных пункта. Каждый пункт должен состоять из 2-3 насыщенных предложений с конкретными цифрами, характеристиками, архитектурой, возможностями или примерами применения.
6. ЗАГОЛОВКИ ПУНКТОВ ("heading"): СТРОГО ЗАПРЕЩЕНО использовать шаблонные слова вроде "Детали", "Основное", "Суть", "Подробности", "Информация", "Главное". Придумывай точные тематические подзаголовки под суть факта (например: "Техническая начинка и нейропроцессор", "Новые инструменты рендеринга и физики", "Производительность и бенчмарки", "Интеграция и доступность API", "Цена и старт продаж").

Верни JSON-массив объектов строго такого формата:
[
  {{
    "title": "Краткий точный заголовок релиза на русском",
    "date": "ДД.ММ.ГГГГ",
    "source_index": 0,
    "intro": "Подробный вводный абзац на 2-3 предложения.",
    "main_source_name": "Название главного источника",
    "main_source_url": "https://...",
    "bullets": [
      {{
        "heading": "Содержательный тематический подзаголовок",
        "text": "Подробное описание на 2-3 предложения с цифрами и техническими деталями.",
        "source_name": "Название источника",
        "source_url": "https://..."
      }}
    ]
  }}
]

Список публикаций:
{chr(10).join(items_text)}
"""

    raw_response = call_gemini(prompt)
    if not raw_response:
        return []

    try:
        parsed = json.loads(raw_response)
        if isinstance(parsed, dict) and "items" in parsed:
            parsed = parsed["items"]
        if not isinstance(parsed, list):
            return []
    except Exception as e:
        print(f"   [!] Ошибка разбора JSON от Gemini: {e}")
        return []

    fallback_headings = [
        "Технические особенности и возможности",
        "Архитектура и производительность",
        "Интеграция и практическое применение",
        "Доступность и условия запуска"
    ]

    final_news = []
    for item in parsed:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title", "")).strip()
        intro = str(item.get("intro", "")).strip()
        bullets = item.get("bullets", [])

        full_check = f"{title} {intro} " + " ".join(str(b.get("text", "")) for b in bullets if isinstance(b, dict))
        if not matches_allowed_company(full_check):
            continue

        src_idx = item.get("source_index", 0)
        orig = filtered_input[src_idx] if isinstance(src_idx, int) and 0 <= src_idx < len(filtered_input) else {}

        date_str = str(item.get("date", "")).strip()
        if not re.match(r"^\d{2}\.\d{2}\.\d{4}$", date_str):
            date_str = orig.get("date_str", datetime.now(timezone.utc).strftime("%d.%m.%Y"))

        main_url = str(item.get("main_source_url") or orig.get("url") or "").strip()
        main_name = str(item.get("main_source_name") or orig.get("source") or "Источник").strip()

        clean_bullets = []
        for b_i, b in enumerate(bullets):
            if not isinstance(b, dict):
                continue
            h = str(b.get("heading", "")).strip().rstrip(":")
            if not h or h.lower() in BANNED_HEADINGS:
                h = fallback_headings[b_i % len(fallback_headings)]
            t = str(b.get("text", "")).strip()
            t = re.sub(r"\s*\(источник:[^)]+\)\.?\s*$", "", t, flags=re.I).strip()
            s_name = str(b.get("source_name") or main_name).strip()
            s_url = str(b.get("source_url") or main_url).strip()
            if t:
                clean_bullets.append({
                    "heading": h,
                    "text": t,
                    "source_name": s_name,
                    "source_url": s_url
                })

        if not title or not intro:
            continue

        img = orig.get("image", "")
        if not is_valid_image(img) and main_url:
            img = extract_og_image(main_url)
        if not is_valid_image(img):
            img = ""

        final_news.append({
            "id": f"ai_{abs(hash(title + date_str))}",
            "type": "ai",
            "title": title,
            "date": date_str,
            "timestamp": orig.get("timestamp", datetime.now(timezone.utc).isoformat()),
            "intro": intro,
            "source_name": main_name,
            "source_url": main_url,
            "bullets": clean_bullets,
            "image": img
        })

    print(f"   Сформировано развёрнутых ИИ-карточек: {len(final_news)}")
    return final_news


def resolve_youtube_channel_id(channel_obj) -> str:
    cid = str(channel_obj.get("channel_id", "")).strip()
    if cid.startswith("UC"):
        return cid
    if not YOUTUBE_API_KEY:
        return ""
    query = str(channel_obj.get("handle") or channel_obj.get("name") or "").strip()
    if not query:
        return ""
    try:
        q_enc = urllib.parse.quote(query)
        url = f"https://www.googleapis.com/youtube/v3/search?part=snippet&type=channel&maxResults=1&q={q_enc}&key={YOUTUBE_API_KEY}"
        raw = fetch_url(url, timeout=10)
        data = json.loads(raw.decode("utf-8"))
        items = data.get("items", [])
        if items:
            return items[0].get("snippet", {}).get("channelId", "")
    except Exception:
        pass
    return ""


def collect_youtube(yt_list, days_back: int = 5):
    print("3. Сбор роликов YouTube...")
    cutoff = datetime.now(timezone.utc) - timedelta(days=days_back)
    videos = []
    seen_ids = set()

    for ch in yt_list:
        cid = resolve_youtube_channel_id(ch)
        if not cid:
            continue
        feed_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}"
        try:
            xml_bytes = fetch_url(feed_url, timeout=12)
            root = ET.fromstring(xml_bytes)
            ns = {
                "atom": "http://www.w3.org/2005/Atom",
                "yt": "http://www.youtube.com/xml/schemas/2015",
                "media": "http://search.yahoo.com/mrss/"
            }
            author_el = root.find("atom:author/atom:name", ns)
            channel_name = author_el.text.strip() if (author_el is not None and author_el.text) else ch.get("name", "YouTube")

            for entry in root.findall("atom:entry", ns)[:5]:
                vid_el = entry.find("yt:videoId", ns)
                title_el = entry.find("atom:title", ns)
                pub_el = entry.find("atom:published", ns)
                link_el = entry.find("atom:link", ns)

                vid = vid_el.text.strip() if (vid_el is not None and vid_el.text) else ""
                if not vid or vid in seen_ids:
                    continue

                href = link_el.attrib.get("href", "") if link_el is not None else ""
                if "/shorts/" in href:
                    continue

                dt = parse_date(pub_el.text if pub_el is not None else "")
                if dt and dt < cutoff:
                    continue
                if dt is None:
                    dt = datetime.now(timezone.utc)

                title = clean_html(title_el.text if title_el is not None else "")
                seen_ids.add(vid)
                videos.append({
                    "id": f"yt_{vid}",
                    "type": "youtube",
                    "video_id": vid,
                    "title": title,
                    "channel": channel_name,
                    "date": dt.strftime("%d.%m.%Y"),
                    "timestamp": dt.isoformat(),
                    "url": f"https://www.youtube.com/watch?v={vid}",
                    "thumbnail": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
                })
        except Exception as e:
            print(f"   [!] Ошибка YouTube-канала {ch.get('name', cid)}: {e}")

    print(f"   Собрано видео YouTube: {len(videos)}")
    return videos


def main():
    rss_list, yt_list = load_sources()
    articles = collect_rss(rss_list, days_back=5)
    ai_news = process_with_gemini(articles)
    yt_videos = collect_youtube(yt_list, days_back=5)

    all_items = ai_news + yt_videos
    all_items.sort(key=lambda x: x.get("timestamp", ""), reverse=True)

    output = {
        "updated_at": datetime.now(timezone.utc).strftime("%d.%m.%Y %H:%M UTC"),
        "items": all_items
    }

    with open("news2.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

    print(f"Готово! Всего записей в news2.json: {len(all_items)}")


if __name__ == "__main__":
    main()

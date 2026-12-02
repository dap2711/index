import os
import re
import json
import html
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
YOUTUBE_API_KEY = os.environ.get("YOUTUBE_API_KEY", "").strip()

SOURCES_FILE = "sources2.json"
OUTPUT_FILE = "news2.json"

ALLOWED_COMPANIES = [
    "яндекс", "yandex", "алиса", "сбер", "sber", "gigachat", "kandinsky",
    "vk", "вк", "вконтакте", "маруся", "т-банк", "t-bank", "т-технологии", "gen-t",
    "касперский", "kaspersky", "аквариус", "aquarius", "yadro", "ядро", "fplus",
    "google", "gemini", "gemma", "android", "pixel", "veo", "imagen",
    "apple", "iphone", "ios", "macos", "ipad", "vision pro",
    "microsoft", "copilot", "phi", "windows", "azure", "surface", "xbox",
    "openai", "gpt", "chatgpt", "sora", "o1", "o3",
    "meta", "llama", "quest", "ray-ban meta",
    "anthropic", "claude", "mcp",
    "amazon", "nova", "alexa", "aws",
    "nvidia", "nemotron", "cuda", "dgx", "geforce", "rtx",
    "xai", "grok", "hp", "dell",
    "huawei", "pangu", "harmonyos", "xiaomi", "redmi", "poco", "hyperos", "milm",
    "alibaba", "qwen", "baidu", "ernie", "bytedance", "doubao", "seedance", "tiktok", "capcut",
    "tencent", "hunyuan", "deepseek", "lenovo", "motorola",
    "honor", "magiclm", "oppo", "vivo", "zhipu", "glm", "moonshot", "kimi",
    "epic games", "unreal engine", "unreal", "ue5", "metahuman",
    "comfyui", "flux", "minimax", "ltx", "wan"
]

BAD_IMAGE_PATTERNS = [
    "lh3.googleusercontent.com",
    "news.google.com",
    "gstatic.com",
    "google.com/images",
    "favicon",
    "logo",
    "avatar",
    "icon",
    "pixel.gif",
    "1x1",
    "blank",
    "placeholder",
    "default",
    "vk.com/rtrg",
    "counter.rambler.ru",
    "top-fwz1.mail.ru"
]

BANNED_BULLET_TITLES = {
    "детали", "основное", "суть", "подробности", "информация", "описание", "главное", "факты"
}


def encode_url(url: str) -> str:
    parsed = urllib.parse.urlsplit(url.strip())
    path = urllib.parse.quote(urllib.parse.unquote(parsed.path), safe="/:@!$&'()*+,;=-._~")
    query = urllib.parse.quote(urllib.parse.unquote(parsed.query), safe="=&?:@!$'()*+,;/-._~")
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, path, query, parsed.fragment))


def http_get(url: str, timeout: int = 8) -> str:
    safe_url = encode_url(url)
    req = urllib.request.Request(
        safe_url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7"
        }
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        charset = resp.headers.get_content_charset() or "utf-8"
        try:
            return raw.decode(charset, errors="replace")
        except Exception:
            return raw.decode("utf-8", errors="replace")


def clean_html_text(raw_html: str) -> str:
    text = re.sub(r"<script[^>]*>.*?</script>", " ", raw_html, flags=re.S | re.I)
    text = re.sub(r"<style[^>]*>.*?</style>", " ", text, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def format_date_ru(date_str: str) -> str:
    if not date_str:
        return datetime.now(timezone.utc).strftime("%d.%m.%Y")
    s = date_str.strip()
    if re.match(r"^\d{2}\.\d{2}\.\d{4}$", s):
        return s
    try:
        from email.utils import parsedate_to_datetime
        dt = parsedate_to_datetime(s)
        return dt.strftime("%d.%m.%Y")
    except Exception:
        pass
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        return f"{m.group(3)}.{m.group(2)}.{m.group(1)}"
    return datetime.now(timezone.utc).strftime("%d.%m.%Y")


def is_valid_image(img_url: str) -> bool:
    if not img_url or not img_url.startswith("http"):
        return False
    low = img_url.lower()
    if low.endswith(".svg") or low.endswith(".ico") or low.endswith(".gif"):
        return False
    for pat in BAD_IMAGE_PATTERNS:
        if pat in low:
            return False
    return True


def load_sources():
    if os.path.exists(SOURCES_FILE):
        with open(SOURCES_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    else:
        data = {}

    rss_list = []
    for key in ("rss", "rss_feeds", "feeds", "sources"):
        if isinstance(data.get(key), list):
            for item in data[key]:
                if isinstance(item, str):
                    rss_list.append({"name": "RSS", "url": item, "category": "ai"})
                elif isinstance(item, dict) and item.get("url"):
                    rss_list.append({
                        "name": item.get("name", "Источник"),
                        "url": item["url"],
                        "category": item.get("category", "ai")
                    })

    extra_feeds = [
        {"name": "Google News (ИИ и модели)", "url": "https://news.google.com/rss/search?q=OpenAI+OR+Gemini+OR+Qwen+OR+DeepSeek+OR+Anthropic+OR+YandexGPT+OR+GigaChat&hl=ru&gl=RU&ceid=RU:ru", "category": "ai"},
        {"name": "Google News (Устройства и ОС)", "url": "https://news.google.com/rss/search?q=Apple+OR+Xiaomi+OR+Huawei+OR+NVIDIA+OR+Microsoft+релиз+OR+анонс&hl=ru&gl=RU&ceid=RU:ru", "category": "ai"},
        {"name": "Google News (Unreal Engine)", "url": "https://news.google.com/rss/search?q=%22Unreal+Engine%22+OR+MetaHuman+release+OR+update&hl=en-US&gl=US&ceid=US:en", "category": "ai"},
        {"name": "Habr (ИИ и разработка)", "url": "https://habr.com/ru/rss/hubs/artificial_intelligence/articles/?fl=ru", "category": "ai"},
        {"name": "3DNews (Софт и железо)", "url": "https://3dnews.ru/news/rss/", "category": "ai"},
        {"name": "Google News (Мурманск)", "url": "https://news.google.com/rss/search?q=Мурманск&hl=ru&gl=RU&ceid=RU:ru", "category": "misc"},
        {"name": "Google News (Цифровой рубль)", "url": "https://news.google.com/rss/search?q=%22цифровой+рубль%22&hl=ru&gl=RU&ceid=RU:ru", "category": "misc"}
    ]
    existing_urls = {x["url"] for x in rss_list}
    for ef in extra_feeds:
        if ef["url"] not in existing_urls:
            rss_list.append(ef)

    yt_list = []
    for key in ("youtube", "youtube_channels", "channels"):
        if isinstance(data.get(key), list):
            yt_list.extend(data[key])

    has_ue = any(
        (isinstance(x, str) and "unreal" in x.lower()) or
        (isinstance(x, dict) and "unreal" in str(x).lower())
        for x in yt_list
    )
    if not has_ue:
        yt_list.append({"name": "Unreal Engine", "channel_id": "UCBobmJyzsJ6Ll7UbfhI4iwQ"})

    return rss_list, yt_list


def parse_rss_feed(feed: dict) -> list:
    items = []
    try:
        xml_text = http_get(feed["url"], timeout=8)
        root = ET.fromstring(xml_text)
        cutoff = datetime.now(timezone.utc) - timedelta(days=4)

        for entry in root.findall(".//item")[:20]:
            title = (entry.findtext("title") or "").strip()
            link = (entry.findtext("link") or "").strip()
            desc = clean_html_text(entry.findtext("description") or "")
            pub = (entry.findtext("pubDate") or "").strip()
            source_el = entry.find("source")
            src_name = source_el.text.strip() if (source_el is not None and source_el.text) else feed["name"]

            if pub:
                try:
                    from email.utils import parsedate_to_datetime
                    dt = parsedate_to_datetime(pub)
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                    if dt < cutoff:
                        continue
                except Exception:
                    pass

            if title and link:
                items.append({
                    "title": title,
                    "url": link,
                    "snippet": desc[:700],
                    "date": format_date_ru(pub),
                    "source": src_name,
                    "category": feed.get("category", "ai"),
                    "image": ""
                })
    except Exception as e:
        print(f"RSS skip ({feed.get('name')}): {e}")
    return items


def fetch_comfyui_wiki() -> list:
    results = []
    url = "https://comfyui-wiki.com/ru/news"
    try:
        page = http_get(url, timeout=8)
        blocks = re.findall(r'<a[^>]+href=["\'](/ru/news/[^"\']+)["\'][^>]*>(.*?)</a>', page, flags=re.S | re.I)
        seen = set()
        for href, inner in blocks:
            full_url = "https://comfyui-wiki.com" + href
            if full_url in seen or href.rstrip("/") == "/ru/news":
                continue
            seen.add(full_url)
            img_m = re.search(r'<img[^>]+src=["\']([^"\']+)["\']', inner, flags=re.I)
            img_url = img_m.group(1) if img_m else ""
            if img_url.startswith("/"):
                img_url = "https://comfyui-wiki.com" + img_url
            txt = clean_html_text(inner)
            if len(txt) < 15:
                continue
            results.append({
                "title": txt[:140],
                "url": full_url,
                "snippet": txt[:600],
                "date": datetime.now(timezone.utc).strftime("%d.%m.%Y"),
                "source": "ComfyUI Wiki",
                "category": "ai",
                "image": img_url if is_valid_image(img_url) else ""
            })
            if len(results) >= 10:
                break
    except Exception as e:
        print(f"ComfyUI Wiki skip: {e}")
    return results


def fetch_bankinform() -> list:
    results = []
    try:
        rss_items = parse_rss_feed({
            "name": "БанкИнформСервис",
            "url": "https://bankinform.ru/rss/news.rss",
            "category": "misc"
        })
        if rss_items:
            return rss_items[:12]
    except Exception:
        pass

    try:
        page = http_get("https://bankinform.ru/news", timeout=8)
        links = re.findall(r'<a[^>]+href=["\'](/news/\d+)["\'][^>]*>(.*?)</a>', page, flags=re.S | re.I)
        seen = set()
        for href, inner in links:
            full_url = "https://bankinform.ru" + href
            if full_url in seen:
                continue
            seen.add(full_url)
            title = clean_html_text(inner)
            if len(title) < 15:
                continue
            results.append({
                "title": title,
                "url": full_url,
                "snippet": title,
                "date": datetime.now(timezone.utc).strftime("%d.%m.%Y"),
                "source": "БанкИнформСервис",
                "category": "misc",
                "image": ""
            })
            if len(results) >= 12:
                break
    except Exception as e:
        print(f"Bankinform skip: {e}")
    return results


def enrich_article_content(item: dict) -> dict:
    url = item["url"]
    try:
        page_html = http_get(url, timeout=6)
        if not item.get("image"):
            m = re.search(r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']', page_html, flags=re.I)
            if not m:
                m = re.search(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']', page_html, flags=re.I)
            if m and is_valid_image(m.group(1)):
                item["image"] = m.group(1)

        paragraphs = re.findall(r"<p[^>]*>(.*?)</p>", page_html, flags=re.S | re.I)
        clean_ps = [clean_html_text(p) for p in paragraphs]
        clean_ps = [p for p in clean_ps if len(p) > 45]
        full_text = " ".join(clean_ps)[:3500]
        if len(full_text) > len(item.get("snippet", "")):
            item["full_text"] = full_text
        else:
            item["full_text"] = item.get("snippet", "")
    except Exception:
        item["full_text"] = item.get("snippet", "")
    return item


def call_gemini(prompt: str, models: list) -> str:
    if not GEMINI_API_KEY:
        return ""
    for model in models:
        endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_API_KEY}"
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "responseMimeType": "application/json"
            }
        }
        req = urllib.request.Request(
            endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST"
        )
        try:
            with urllib.request.urlopen(req, timeout=45) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                text = data["candidates"][0]["content"]["parts"][0]["text"]
                print(f"Gemini OK: {model}")
                return text
        except Exception as e:
            print(f"Gemini fallback ({model}): {e}")
    return ""


def parse_json_safe(raw: str):
    if not raw:
        return None
    cleaned = re.sub(r"^```json\s*|\s*```$", "", raw.strip(), flags=re.I)
    try:
        return json.loads(cleaned)
    except Exception:
        m = re.search(r"(\[.*\]|\{.*\})", cleaned, flags=re.S)
        if m:
            try:
                return json.loads(m.group(1))
            except Exception:
                return None
    return None


def company_allowed(text_blob: str) -> bool:
    low = text_blob.lower()
    return any(c in low for c in ALLOWED_COMPANIES)


def process_news_with_gemini(raw_items: list) -> list:
    if not raw_items:
        return []

    indexed_lines = []
    for idx, it in enumerate(raw_items[:140]):
        indexed_lines.append(
            f"[{idx}] ({it['category']}) [{it['source']}] {it['title']} — {it['snippet'][:220]}"
        )

    filter_prompt = (
        "Ты технический редактор. Из списка ниже выбери ТОЛЬКО значимые события:\n"
        "1) Для категории (ai): ТОЛЬКО фактические релизы ИИ-моделей, софта, ОС, 3D-движков (Unreal Engine, ComfyUI) и устройств от крупных компаний России (Яндекс, Сбер, VK, Т-Банк, Касперский, Аквариус, Yadro, Fplus), США (Google, Apple, Microsoft, OpenAI, Meta, Anthropic, Amazon, NVIDIA, xAI, HP, Dell, Epic Games) и Китая (Huawei, Xiaomi, Alibaba/Qwen, Baidu, ByteDance, Tencent, DeepSeek, Lenovo, Honor, Oppo, Vivo, Zhipu, Moonshot). Никаких посторонних компаний, биржевых сводок, слухов и судов.\n"
        "2) Для категории (misc): значимые новости про Мурманск, цифровой рубль или важные банковские/финансовые изменения с БанкИнформСервис.\n"
        "Объедини дубли об одном событии в одну группу.\n"
        "Верни JSON-массив объектов вида: [{\"indices\": [0, 4], \"category\": \"ai\"}]. Максимум 14 групп.\n\n"
        + "\n".join(indexed_lines)
    )

    selected_raw = call_gemini(filter_prompt, ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"])
    groups = parse_json_safe(selected_raw)
    if not isinstance(groups, list) or not groups:
        return []

    needed_indices = set()
    valid_groups = []
    for g in groups[:14]:
        idxs = [i for i in g.get("indices", []) if isinstance(i, int) and 0 <= i < len(raw_items)]
        if idxs:
            valid_groups.append({"indices": idxs, "category": g.get("category", raw_items[idxs[0]]["category"])})
            needed_indices.update(idxs)

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = {pool.submit(enrich_article_content, raw_items[i]): i for i in needed_indices}
        for fut in as_completed(futures):
            try:
                fut.result()
            except Exception:
                pass

    articles_payload = []
    for g_idx, g in enumerate(valid_groups):
        block = [f"=== СОБЫТИЕ #{g_idx} (category: {g['category']}) ==="]
        for idx in g["indices"]:
            it = raw_items[idx]
            block.append(
                f"Источник index={idx} | Название={it['source']} | Дата={it['date']} | Заголовок={it['title']}\n"
                f"Текст: {it.get('full_text', it['snippet'])[:2200]}"
            )
        articles_payload.append("\n".join(block))

    report_prompt = (
        "Напиши развёрнутые, сухие инженерные карточки на русском языке по каждому СОБЫТИЮ из списка ниже.\n"
        "Требования к стилю:\n"
        "- Никакой маркетинг-воды, оценок и общих фраз. Только конкретные факты, цифры, версии, параметры, цены и даты из текста.\n"
        "- Каждая карточка содержит:\n"
        "  * title: точный заголовок события на русском\n"
        "  * date: дата в формате ДД.ММ.ГГГГ\n"
        "  * category: \"ai\" или \"misc\"\n"
        "  * intro: 2-3 конкретных предложения с главной сутью события\n"
        "  * intro_source_idx: числовой index главного источника\n"
        "  * bullets: массив из 2-4 тематических пунктов. У каждого пункта:\n"
        "    - heading: содержательный тематический подзаголовок (например: \"Техническая начинка и функции\", \"Производительность и тесты\", \"Интеграция и API\", \"Цена и доступность\"). ЗАПРЕЩЕНО использовать шаблонные слова: Детали, Основное, Суть, Подробности, Информация.\n"
        "    - text: 2-3 плотных предложения с точными фактами и цифрами\n"
        "    - source_idx: числовой index источника, откуда взят факт\n"
        "Верни строго JSON-массив карточек.\n\n"
        + "\n\n".join(articles_payload)
    )

    final_raw = call_gemini(report_prompt, ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3-flash-preview", "gemini-3.5-flash-lite"])
    cards = parse_json_safe(final_raw)
    if not isinstance(cards, list):
        return []

    fallback_headings = [
        "Технические характеристики и архитектура",
        "Ключевые функции и возможности",
        "Производительность и параметры работы",
        "Доступность, условия и интеграция"
    ]

    final_items = []
    for c_idx, card in enumerate(cards):
        cat = card.get("category", "ai")
        if cat not in ("ai", "misc"):
            cat = "ai"

        intro_idx = card.get("intro_source_idx")
        if not isinstance(intro_idx, int) or not (0 <= intro_idx < len(raw_items)):
            intro_idx = valid_groups[c_idx]["indices"][0] if c_idx < len(valid_groups) else 0
        main_src = raw_items[intro_idx]

        bullets_out = []
        for b_i, b in enumerate(card.get("bullets", [])):
            h = str(b.get("heading", "")).strip().rstrip(":")
            if not h or h.lower() in BANNED_BULLET_TITLES:
                h = fallback_headings[b_i % len(fallback_headings)]
            b_idx = b.get("source_idx")
            if not isinstance(b_idx, int) or not (0 <= b_idx < len(raw_items)):
                b_idx = intro_idx
            b_src = raw_items[b_idx]
            bullets_out.append({
                "heading": h,
                "text": str(b.get("text", "")).strip(),
                "source_name": b_src["source"],
                "source_url": b_src["url"]
            })

        title = str(card.get("title", main_src["title"])).strip()
        intro = str(card.get("intro", "")).strip()
        full_check_text = title + " " + intro + " " + " ".join(x["text"] for x in bullets_out)

        if cat == "ai" and not company_allowed(full_check_text):
            continue

        best_img = main_src.get("image", "")
        if not best_img and c_idx < len(valid_groups):
            for idx in valid_groups[c_idx]["indices"]:
                if raw_items[idx].get("image"):
                    best_img = raw_items[idx]["image"]
                    break

        final_items.append({
            "id": f"news_{abs(hash(title + main_src['url']))}",
            "type": "ai" if cat == "ai" else "misc",
            "category": cat,
            "title": title,
            "date": format_date_ru(card.get("date", main_src["date"])),
            "intro": intro,
            "source_name": main_src["source"],
            "source_url": main_src["url"],
            "image": best_img if is_valid_image(best_img) else "",
            "bullets": bullets_out
        })

    return final_items


def resolve_youtube_channel_id(entry) -> tuple:
    if isinstance(entry, dict):
        name = entry.get("name", "YouTube")
        cid = entry.get("channel_id", "").strip()
        if cid.startswith("UC"):
            return name, cid
        query = entry.get("handle") or name
    else:
        name = str(entry).strip()
        if name.startswith("UC"):
            return name, name
        query = name

    if not YOUTUBE_API_KEY:
        return name, ""

    try:
        q = urllib.parse.quote(query)
        api_url = f"https://www.googleapis.com/youtube/v3/search?part=snippet&type=channel&maxResults=1&q={q}&key={YOUTUBE_API_KEY}"
        data = json.loads(http_get(api_url, timeout=6))
        items = data.get("items", [])
        if items:
            cid = items[0]["snippet"]["channelId"]
            real_name = items[0]["snippet"]["title"]
            return real_name, cid
    except Exception:
        pass
    return name, ""


def fetch_youtube_videos(yt_list: list) -> list:
    videos = []
    cutoff = datetime.now(timezone.utc) - timedelta(days=4)

    def fetch_one(entry):
        ch_name, cid = resolve_youtube_channel_id(entry)
        if not cid:
            return []
        rss_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}"
        found = []
        try:
            xml_text = http_get(rss_url, timeout=6)
            root = ET.fromstring(xml_text)
            ns = {"atom": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015", "media": "http://search.yahoo.com/mrss/"}
            for ent in root.findall("atom:entry", ns)[:3]:
                vid = ent.findtext("yt:videoId", default="", namespaces=ns).strip()
                title = ent.findtext("atom:title", default="", namespaces=ns).strip()
                pub = ent.findtext("atom:published", default="", namespaces=ns).strip()
                desc = ent.findtext("media:group/media:description", default="", namespaces=ns).strip()
                if pub:
                    try:
                        dt = datetime.fromisoformat(pub.replace("Z", "+00:00"))
                        if dt < cutoff:
                            continue
                    except Exception:
                        pass
                if vid and title:
                    found.append({
                        "id": f"yt_{vid}",
                        "type": "youtube",
                        "category": "youtube",
                        "video_id": vid,
                        "title": title,
                        "channel": ch_name,
                        "date": format_date_ru(pub),
                        "url": f"https://www.youtube.com/watch?v={vid}",
                        "thumbnail": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
                        "raw_desc": desc[:1500],
                        "summary": "",
                        "bullets": []
                    })
        except Exception:
            pass
        return found

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(fetch_one, e) for e in yt_list]
        for fut in as_completed(futures):
            videos.extend(fut.result())

    if videos and GEMINI_API_KEY:
        yt_blocks = []
        for idx, v in enumerate(videos[:25]):
            yt_blocks.append(
                f"[{idx}] Канал: {v['channel']} | Ролик: {v['title']}\nОписание/таймкоды: {v['raw_desc'][:900]}"
            )
        yt_prompt = (
            "Для каждого YouTube-ролика ниже составь короткий, сухой технический обзор на русском языке (без воды).\n"
            "Верни JSON-массив: [{\"idx\": 0, \"summary\": \"1-2 предложения о главной теме ролика\", \"bullets\": [\"конкретный пункт 1\", \"конкретный пункт 2\"]}].\n\n"
            + "\n\n".join(yt_blocks)
        )
        yt_res = parse_json_safe(call_gemini(yt_prompt, ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite"]))
        if isinstance(yt_res, list):
            for item in yt_res:
                i = item.get("idx")
                if isinstance(i, int) and 0 <= i < len(videos):
                    videos[i]["summary"] = str(item.get("summary", "")).strip()
                    videos[i]["bullets"] = [str(b).strip() for b in item.get("bullets", []) if str(b).strip()]

    for v in videos:
        v.pop("raw_desc", None)

    return videos


def main():
    print("1. Сбор RSS и веб-источников...")
    rss_feeds, yt_channels = load_sources()
    raw_items = []

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(parse_rss_feed, f) for f in rss_feeds]
        for fut in as_completed(futures):
            raw_items.extend(fut.result())

    raw_items.extend(fetch_comfyui_wiki())
    raw_items.extend(fetch_bankinform())
    print(f"RSS raw items: {len(raw_items)}")

    news_cards = process_news_with_gemini(raw_items)
    print(f"Processed news cards: {len(news_cards)}")

    print("2. Сбор роликов YouTube...")
    yt_cards = fetch_youtube_videos(yt_channels)
    print(f"YouTube videos fetched: {len(yt_cards)}")

    combined = []
    max_len = max(len(news_cards), len(yt_cards))
    for i in range(max_len):
        if i < len(news_cards):
            combined.append(news_cards[i])
        if i < len(yt_cards):
            combined.append(yt_cards[i])

    output = {
        "updated_at": datetime.now(timezone.utc).strftime("%d.%m.%Y %H:%M UTC"),
        "items": combined
    }

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

    print(f"Done! Saved {len(combined)} items to {OUTPUT_FILE}")


if __name__ == "__main__":
    main()

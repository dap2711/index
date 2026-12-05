import os
import re
import json
import html
import hashlib
import time
import subprocess
import urllib.request
import urllib.parse
import urllib.error
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo
from datetime import datetime, timezone, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
YOUTUBE_API_KEY = os.environ.get("YOUTUBE_API_KEY", "").strip()
YANDEX_DISK_TOKEN = os.environ.get("YANDEX_DISK_TOKEN", "").strip()

NEWS_FILE = "news2.json"
ARCHIVE_FILE = "archive.json"
SOURCES_FILE = "sources2.json"
SYNC_URL = os.environ.get("SYNC_URL", "").strip()  # Apps Script /exec из Google Таблицы
DELETE_YADISK_ON_HIDE = True  # при ✓ удалять ролик и с Яндекс Диска
DELETED_IDS = set()   # id скрытых/удалённых записей (из таблицы)
DELETED_URLS = set()  # source_url скрытых новостей (чтобы не собрать их заново)
YANDEX_FOLDER = "/news2_video"
MIN_FREE_BYTES = 250 * 1024 * 1024  # 250 МБ резерв свободного места на Яндекс Диске

BANNED_BULLET_TITLES = {
    "детали", "основное", "суть", "подробности", "информация", "описание", "главное", "характеристики"
}

DEFAULT_RSS_FEEDS = [
    {"name": "Google News (ИИ и нейросети)", "url": "https://news.google.com/rss/search?q=нейросети+OR+ИИ+релиз+модель&hl=ru&gl=RU&ceid=RU:ru", "category": "ai"},
    {"name": "Google News (Tech & AI)", "url": "https://news.google.com/rss/search?q=AI+model+release+OR+LLM+OR+GPU&hl=en-US&gl=US&ceid=US:en", "category": "ai"},
    {"name": "Google News (Unreal Engine)", "url": "https://news.google.com/rss/search?q=Unreal+Engine+5+release+OR+update&hl=en-US&gl=US&ceid=US:en", "category": "ai"},
    {"name": "Habr (ИИ и разработка)", "url": "https://habr.com/ru/rss/flows/develop/articles/?fl=ru", "category": "ai"},
    {"name": "3DNews", "url": "https://3dnews.ru/news/rss/", "category": "ai"},
    {"name": "Google News (Мурманск)", "url": "https://news.google.com/rss/search?q=Мурманск&hl=ru&gl=RU&ceid=RU:ru", "category": "misc"},
    {"name": "Google News (Цифровой рубль)", "url": "https://news.google.com/rss/search?q=цифровой+рубль&hl=ru&gl=RU&ceid=RU:ru", "category": "misc"}
]


def encode_url(url):
    parts = urllib.parse.urlsplit(url)
    path = urllib.parse.quote(parts.path, safe="/:@!$&'()*+,;=")
    query = urllib.parse.quote(parts.query, safe="=&?/:@!$'()*+,;+")
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, query, parts.fragment))


def http_get(url, timeout=12, headers=None):
    req_headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    }
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(encode_url(url), headers=req_headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def http_get_bytes(url, timeout=12):
    req = urllib.request.Request(encode_url(url), headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def load_sync_state():
    empty = {"deleted_ids": set(), "deleted_urls": set(), "fav_ids": set(), "archive_models": []}
    if not SYNC_URL:
        print("SYNC_URL не задан: синхронизация с Google Таблицей пропущена")
        return empty
    try:
        sep = "&" if "?" in SYNC_URL else "?"
        data = json.loads(http_get(SYNC_URL + sep + "action=list", timeout=20))
        deleted = [d for d in data.get("deleted", []) if isinstance(d, dict)]
        favs = [f for f in data.get("favs", []) if isinstance(f, dict)]
        state = {
            "deleted_ids": {d.get("id", "") for d in deleted if d.get("id")},
            "deleted_urls": {d.get("source_url", "") for d in deleted if d.get("source_url")},
            "fav_ids": {f.get("id", "") for f in favs if f.get("id")},
            "archive_models": [m for m in data.get("models", []) if isinstance(m, dict) and m.get("id")],
        }
        print(f"Sync: скрыто {len(state['deleted_ids'])}, избранное {len(state['fav_ids'])}")
        return state
    except Exception as e:
        print(f"Sync read error: {e}")
        return empty


def load_existing_news():
    if os.path.exists(NEWS_FILE):
        try:
            with open(NEWS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict) and "items" in data:
                    return data["items"]
                if isinstance(data, list):
                    return data
        except Exception as e:
            print(f"Warning reading {NEWS_FILE}: {e}")
    return []


def load_sources():
    rss_feeds = list(DEFAULT_RSS_FEEDS)
    yt_channels = []
    if os.path.exists(SOURCES_FILE):
        try:
            with open(SOURCES_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            raw_rss = data.get("rss") or data.get("rss_feeds") or data.get("feeds") or []
            for item in raw_rss:
                if isinstance(item, dict) and item.get("url"):
                    rss_feeds.append({
                        "name": item.get("name", "RSS"),
                        "url": item["url"],
                        "category": item.get("category", "ai")
                    })
                elif isinstance(item, str) and item.startswith("http"):
                    rss_feeds.append({"name": "RSS", "url": item, "category": "ai"})

            raw_yt = data.get("youtube") or data.get("youtube_channels") or data.get("channels") or []
            for ch in raw_yt:
                if isinstance(ch, dict):
                    yt_channels.append(ch)
                elif isinstance(ch, str):
                    yt_channels.append({"name": ch, "handle": ch})
        except Exception as e:
            print(f"Warning reading {SOURCES_FILE}: {e}")
    return rss_feeds, yt_channels


def parse_date_ddmmyyyy(date_str):
    if not date_str:
        return datetime.now(timezone(timedelta(hours=3))).strftime("%d.%m.%Y")
    clean = date_str.strip()
    if re.match(r"^\d{2}\.\d{2}\.\d{4}$", clean):
        return clean
    m_iso = re.search(r"(\d{4})-(\d{2})-(\d{2})", clean)
    if m_iso:
        return f"{m_iso.group(3)}.{m_iso.group(2)}.{m_iso.group(1)}"
    months = {
        "jan": "01", "feb": "02", "mar": "03", "apr": "04", "may": "05", "jun": "06",
        "jul": "07", "aug": "08", "sep": "09", "oct": "10", "nov": "11", "dec": "12",
        "янв": "01", "фев": "02", "мар": "03", "апр": "04", "май": "05", "мая": "05",
        "июн": "06", "июл": "07", "авг": "08", "сен": "09", "окт": "10", "ноя": "11", "дек": "12"
    }
    m_rfc = re.search(r"(\d{1,2})\s+([A-Za-zА-Яа-я]{3,})\.?\s+(\d{4})", clean)
    if m_rfc:
        day = m_rfc.group(1).zfill(2)
        mon_key = m_rfc.group(2)[:3].lower()
        mon = months.get(mon_key, "01")
        return f"{day}.{mon}.{m_rfc.group(3)}"
    return datetime.now(timezone(timedelta(hours=3))).strftime("%d.%m.%Y")


def parse_pub_dt(pub_date):
    try:
        dt = parsedate_to_datetime(pub_date)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


def is_recent_date(date_str, days):
    try:
        d = datetime.strptime(date_str, "%d.%m.%Y").replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc).date() - d.date()).days <= days
    except Exception:
        return False


def fetch_rss_items(rss_feeds):
    items = []
    seen_urls = set()
    for feed in rss_feeds:
        before = len(items)
        try:
            feed_url = feed["url"]
            # Для Google News просим только публикации за последние 3 дня
            if "news.google.com/rss/search" in feed_url and "when:" not in feed_url:
                feed_url = re.sub(r"(\?q=[^&]*)", r"\1+when:30d", feed_url, count=1)
            xml_text = http_get(feed_url, timeout=10)
            root = ET.fromstring(xml_text)
            for entry in root.findall(".//item")[:15]:
                title = html.unescape((entry.findtext("title") or "").strip())
                link = (entry.findtext("link") or "").strip()
                desc = re.sub(r"<[^>]+>", " ", html.unescape(entry.findtext("description") or "")).strip()
                pub_date = (entry.findtext("pubDate") or "").strip()
                source_el = entry.find("source")
                source_name = source_el.text.strip() if (source_el is not None and source_el.text) else feed["name"]
                if not title or not link or link in seen_urls:
                    continue
                seen_urls.add(link)
                items.append({
                    "pub_dt": parse_pub_dt(pub_date),
                    "title": title,
                    "url": link,
                    "snippet": desc[:400],
                    "date": parse_date_ddmmyyyy(pub_date),
                    "source": source_name,
                    "category": feed.get("category", "ai")
                })
            stat_src(feed["name"], "rss", "ok", got=len(items) - before)
        except Exception as e:
            stat_src(feed["name"], "rss", "error", err=str(e)[:150])
            print(f"RSS error ({feed['name']}): {e}")
    return items


def fetch_comfyui_wiki():
    results = []
    try:
        page = http_get("https://comfyui-wiki.com/ru/news", timeout=12)
        blocks = re.findall(r'<a[^>]+href=["\'](/ru/news/[^"\']+|/news/[^"\']+)["\'][^>]*>(.*?)</a>', page, re.S | re.I)
        seen = set()
        for href, inner in blocks:
            full_url = "https://comfyui-wiki.com" + href
            if full_url in seen:
                continue
            text_clean = re.sub(r"<[^>]+>", " ", html.unescape(inner))
            text_clean = re.sub(r"\s+", " ", text_clean).strip()
            if len(text_clean) < 20:
                continue
            seen.add(full_url)
            results.append({
                "title": text_clean[:140],
                "url": full_url,
                "snippet": text_clean[:400],
                "date": parse_date_ddmmyyyy(text_clean),
                "source": "ComfyUI Wiki",
                "category": "ai"
            })
            if len(results) >= 10:
                break
    except Exception as e:
        print(f"ComfyUI Wiki error: {e}")
    return results


def fetch_bankinform():
    results = []
    try:
        page = http_get("https://bankinform.ru/news", timeout=12)
        links = re.findall(r'<a[^>]+href=["\'](/news/\d+[^"\']*)["\'][^>]*>(.*?)</a>', page, re.S | re.I)
        seen = set()
        for href, inner in links:
            full_url = "https://bankinform.ru" + href
            if full_url in seen:
                continue
            title = re.sub(r"<[^>]+>", " ", html.unescape(inner))
            title = re.sub(r"\s+", " ", title).strip()
            if len(title) < 18:
                continue
            seen.add(full_url)
            results.append({
                "title": title[:160],
                "url": full_url,
                "snippet": title,
                "date": datetime.now(timezone(timedelta(hours=3))).strftime("%d.%m.%Y"),
                "pub_dt": datetime.now(timezone.utc),
                "source": "БанкИнформСервис",
                "category": "misc"
            })
            if len(results) >= 12:
                break
    except Exception as e:
        print(f"BankInform error: {e}")
    return results


def is_valid_image(img_url):
    if not img_url or not img_url.startswith("http"):
        return False
    low = img_url.lower()
    bad_tokens = [
        "lh3.googleusercontent.com", "news.google.com", "gstatic.com", "favicon",
        "logo", "icon", "avatar", "sprite", "banner", "1x1", "pixel", "svg", "share/publication", "habr.com/share"
    ]
    return not any(b in low for b in bad_tokens)


def resolve_google_news(url):
    """Пытается получить реальный адрес статьи из страницы Google News."""
    try:
        req = urllib.request.Request(encode_url(url), headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        })
        with urllib.request.urlopen(req, timeout=8) as resp:
            if "news.google.com" not in urllib.parse.urlsplit(resp.geturl()).netloc:
                return resp.geturl()
            body = resp.read().decode("utf-8", errors="replace")
        m = re.search(r'data-n-au="(https?://[^"]+)"', body)
        if m:
            return html.unescape(m.group(1))
    except Exception:
        pass
    return ""


def download_article_content(item):
    url = item["url"]
    if "news.google.com" in url:
        real = resolve_google_news(url)
        if real:
            url = real
            item["url"] = real
    full_text = item.get("snippet", "")
    image_url = ""
    try:
        page_html = http_get(url, timeout=8)
        m_img = re.search(r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']', page_html, re.I)
        if not m_img:
            m_img = re.search(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']', page_html, re.I)
        if m_img and is_valid_image(m_img.group(1)):
            image_url = m_img.group(1).strip()

        paragraphs = re.findall(r"<p[^>]*>(.*?)</p>", page_html, re.S | re.I)
        clean_p = []
        for p in paragraphs:
            txt = re.sub(r"<[^>]+>", " ", html.unescape(p))
            txt = re.sub(r"\s+", " ", txt).strip()
            if len(txt) > 50:
                clean_p.append(txt)
        if len(clean_p) >= 2:
            full_text = "\n".join(clean_p)[:8000]
    except Exception:
        pass

    if len(full_text) < 250:
        try:
            jina_txt = http_get("https://r.jina.ai/" + url, timeout=8)
            if len(jina_txt) > 250:
                full_text = jina_txt[:8000]
        except Exception:
            pass

    item["full_text"] = full_text
    item["image"] = image_url
    return item


def call_gemini(prompt, models):
    if not GEMINI_API_KEY:
        print("GEMINI_API_KEY is missing!")
        return None
    for model in models:
        endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_API_KEY}"
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json", "maxOutputTokens": 8192}
        }
        data = json.dumps(payload).encode("utf-8")
        for attempt in range(2):
            if not model_budget_ok(model):
                print(f"Daily limit reached for {model}, trying next model")
                break
            spend_model(model)
            gem_stat(model, "calls")
            req = urllib.request.Request(endpoint, data=data, headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=75) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                    text = body["candidates"][0]["content"]["parts"][0]["text"]
                    gem_stat(model, "ok")
                    print(f"Gemini OK: {model}")
                    return json.loads(text)
            except Exception as e:
                gem_stat(model, "err", str(e))
                print(f"Gemini fallback from {model} (try {attempt + 1}): {e}")
                if attempt == 0 and ("503" in str(e) or "timed out" in str(e).lower() or "Unterminated" in str(e) or "Expecting" in str(e) or "Extra data" in str(e)):
                    time.sleep(3)
                else:
                    break
    return None


def filter_and_summarize_news(raw_items):
    if not raw_items:
        return []

    indexed_lines = []
    for idx, it in enumerate(raw_items):
        indexed_lines.append(f"[{idx}] ({it['category']}) [{it['source']}] {it['title']} — {it['snippet'][:180]}")

    prompt_stage1 = (
        "Ты технический редактор. Из списка заголовков ниже отбери только значимые новости:\n"
        "1) Для категории 'ai': реальные технологические релизы (модели ИИ, софт, железо, Unreal Engine, ComfyUI) ТОЛЬКО от компаний: "
        "Яндекс, Сбер, VK, Т-Банк, Лаборатория Касперского, Аквариус, Yadro, Fplus, Google, Apple, Microsoft, OpenAI, Meta, Anthropic, "
        "Amazon, NVIDIA, xAI, HP, Dell, Huawei, Xiaomi, Alibaba (Qwen), Baidu, ByteDance, Tencent, DeepSeek, Lenovo, Honor, Oppo, Vivo, "
        "Zhipu AI (GLM), Moonshot AI (Kimi), Epic Games (Unreal Engine), ComfyUI.\n"
        "2) Для категории 'misc': важные новости про Мурманск и Мурманскую область, цифровой рубль и новости банков с БанкИнформСервис.\n"
        "Объедини дубли об одном событии в группы. Верни JSON-объект вида:\n"
        '{"groups": [{"indices": [0, 4], "category": "ai"}]}\n'
        "Не более 16 самых важных групп.\n\n" + "\n".join(indexed_lines)
    )

    stage1 = call_gemini(prompt_stage1, ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"])
    if not stage1 or not isinstance(stage1.get("groups"), list):
        return []

    selected_indices = set()
    groups = stage1["groups"][:16]
    for g in groups:
        if not isinstance(g, dict):
            continue
        for i in g.get("indices", []):
            if isinstance(i, int) and 0 <= i < len(raw_items):
                selected_indices.add(i)

    print(f"Selected release groups: {len(groups)}")

    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = {pool.submit(download_article_content, raw_items[i]): i for i in selected_indices}
        for fut in as_completed(futures):
            try:
                fut.result()
            except Exception:
                pass

    articles_block = []
    for g_idx, g in enumerate(groups):
        if not isinstance(g, dict):
            continue
        idxs = [i for i in g.get("indices", []) if isinstance(i, int) and 0 <= i < len(raw_items)]
        if not idxs:
            continue
        cat = g.get("category", raw_items[idxs[0]]["category"])
        articles_block.append(f"=== СОБЫТИЕ #{g_idx} (category: {cat}) ===")
        for i in idxs:
            it = raw_items[i]
            articles_block.append(
                f"СТАТЬЯ source_idx={i} | Источник: {it['source']} | Дата: {it['date']}\n"
                f"Заголовок: {it['title']}\nТекст: {it.get('full_text', it['snippet'])[:6000]}"
            )

    prompt_stage2 = (
        "Ты инженерный аналитик. На основе полных текстов статей составь по каждой группе событий сухую, конкретную карточку на русском языке без маркетинговой воды.\n"
        "Требования:\n"
        "- Никаких пустых оценок ('революционный', 'открывает новые возможности'). Только факты, цифры, параметры, цены, версии и сроки.\n"
        "- Заголовок: точная суть события.\n"
        "- date: строго в формате ДД.ММ.ГГГГ.\n"
        "- intro: 4-5 плотных предложений: главная суть события, контекст, почему это важно, ключевые цифры и даты.\n"
        "- bullets: от 3 до 5 тематических пунктов. Каждый пункт в массиве bullets ДОЛЖЕН быть JSON-объектом вида {\"title\": \"...\", \"text\": \"...\", \"source_idx\": 0}. Пункты рассказывают о применении, а не о спецификациях: как получить доступ и запустить, какие задачи решает, как выглядит работа (пример запроса или сценария), какие ограничения и условия использования. Текст каждого пункта — 2-4 предложения. Сухие цифры (параметры, токены, скорость, версии) упоминай только тогда, когда без них нельзя объяснить применение. Заголовки, например: 'Как запустить', 'Что можно поручить', 'Пример запроса', 'Ограничения и лицензия'. ЗАПРЕЩЕНО использовать слова 'Детали', 'Основное', 'Суть', 'Подробности'.\n"
        "- Для intro и каждого пункта укажи точный номер source_idx статьи, откуда взят факт.\n"
        "- model_name: если событие — выпуск или анонс конкретной ИИ-модели, укажи её название как в статье (например, Ergo 1.1T), иначе пустая строка.\n"
        "Верни строго JSON:\n"
        '{"cards": [{"title": "...", "date": "02.12.2026", "category": "ai", "model_name": "...", "intro": "...", "intro_source_idx": 0, "bullets": [{"title": "...", "text": "...", "source_idx": 0}]}]}\n\n'
        + "\n\n".join(articles_block)
    )

    stage2 = call_gemini(prompt_stage2, ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"])
    if not stage2 or not isinstance(stage2.get("cards"), list):
        return []

    final_cards = []
    for card in stage2["cards"]:
        if not isinstance(card, dict):
            continue
        intro_idx = card.get("intro_source_idx", 0)
        if not isinstance(intro_idx, int) or intro_idx < 0 or intro_idx >= len(raw_items):
            intro_idx = 0
        main_src = raw_items[intro_idx]

        bullets_clean = []
        card_img = main_src.get("image", "")
        raw_bullets = card.get("bullets", [])
        if not isinstance(raw_bullets, list):
            raw_bullets = []

        for b in raw_bullets:
            if isinstance(b, dict):
                b_idx = b.get("source_idx", intro_idx)
                if not isinstance(b_idx, int) or b_idx < 0 or b_idx >= len(raw_items):
                    b_idx = intro_idx
                b_src = raw_items[b_idx]
                if not card_img and b_src.get("image"):
                    card_img = b_src["image"]

                b_title = str(b.get("title", "Технический обзор")).strip().rstrip(":")
                if b_title.lower() in BANNED_BULLET_TITLES or not b_title:
                    b_title = "Как использовать"
                b_text = str(b.get("text", "")).strip()
            elif isinstance(b, str) and b.strip():
                b_src = main_src
                raw_s = b.strip()
                if ":" in raw_s and len(raw_s.split(":", 1)[0]) <= 45:
                    t_part, txt_part = raw_s.split(":", 1)
                    b_title = t_part.strip().lstrip("-•* ")
                    b_text = txt_part.strip()
                else:
                    b_title = "Как использовать"
                    b_text = raw_s.lstrip("-•* ")
                if b_title.lower() in BANNED_BULLET_TITLES or not b_title:
                    b_title = "Как использовать"
            else:
                continue

            if not b_text:
                continue

            bullets_clean.append({
                "title": b_title,
                "text": b_text,
                "source_name": b_src["source"],
                "source_url": b_src["url"]
            })

        card_id = "news_" + re.sub(r"[^a-zA-Z0-9]", "", main_src["url"])[-24:]
        final_cards.append({
            "id": card_id,
            "type": "news",
            "category": card.get("category", main_src["category"]),
            "title": str(card.get("title", main_src["title"])).strip(),
            "date": main_src["date"],
            "intro": str(card.get("intro", "")).strip(),
            "source_name": main_src["source"],
            "source_url": main_src["url"],
            "image": card_img,
            "bullets": bullets_clean,
            "model_name": str(card.get("model_name", "") or "").strip()
        })

    return final_cards


# --- БЛОК YOUTUBE И ЯНДЕКС ДИСК (БЕЗ АВТОУДАЛЕНИЯ, С ПОДДЕРЖКОЙ ПАПКИ ПРИЛОЖЕНИЯ app:) ---

def extract_video_id(item):
    if not isinstance(item, dict):
        return ""
    for key in ("videoId", "video_id", "vid"):
        val = item.get(key)
        if isinstance(val, str) and len(val.strip()) == 11:
            return val.strip()
    raw_id = str(item.get("id", ""))
    if raw_id.startswith("yt_") and len(raw_id) == 14:
        return raw_id[3:]
    url = str(item.get("url", ""))
    m = re.search(r"(?:v=|youtu\.be/)([a-zA-Z0-9_-]{11})", url)
    return m.group(1) if m else ""


def yadisk_request(method, endpoint, params=None, body_bytes=None, content_type=None):
    url = "https://cloud-api.yandex.net/v1/disk" + endpoint
    if params:
        url += "?" + urllib.parse.urlencode(params)
    headers = {"Authorization": f"OAuth {YANDEX_DISK_TOKEN}"}
    if content_type:
        headers["Content-Type"] = content_type
    req = urllib.request.Request(url, data=body_bytes, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=60) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return json.loads(raw) if raw else {}


def get_yadisk_free_bytes():
    if not YANDEX_DISK_TOKEN:
        return 0
    try:
        info = yadisk_request("GET", "/")
        total = int(info.get("total_space", 0))
        used = int(info.get("used_space", 0))
        free = max(0, total - used)
        print(f"Yandex Disk free space: {free / (1024*1024):.1f} MB")
        return free
    except urllib.error.HTTPError as e:
        if e.code == 403:
            return None
        print(f"Yandex Disk quota check error: {e}")
        return 0
    except Exception as e:
        print(f"Yandex Disk quota check error: {e}")
        return 0


def ensure_yadisk_folder():
    global YANDEX_FOLDER
    try:
        yadisk_request("PUT", "/resources", params={"path": YANDEX_FOLDER})
    except urllib.error.HTTPError as e:
        if e.code == 409:
            return
        if e.code == 403:
            print("Root access 403 Forbidden -> switching to app: folder")
            YANDEX_FOLDER = "app:"
            try:
                yadisk_request("GET", "/resources", params={"path": YANDEX_FOLDER})
            except Exception as e2:
                print(f"Yandex app: folder error: {e2}")
        else:
            print(f"Yandex folder error: {e}")


def delete_yadisk_video(video_id):
    if not YANDEX_DISK_TOKEN or not video_id:
        return
    try:
        yadisk_request("DELETE", "/resources", params={"path": f"{YANDEX_FOLDER}/{video_id}.mp4", "permanently": "true"})
        print(f"Deleted from Yandex Disk: {video_id}.mp4")
    except Exception as e:
        print(f"Yandex delete error for {video_id}: {e}")


def list_existing_yadisk_videos():
    existing = {}
    try:
        data = yadisk_request("GET", "/resources", params={"path": YANDEX_FOLDER, "limit": 500})
        items = data.get("_embedded", {}).get("items", [])
        for it in items:
            name = it.get("name", "")
            pub_url = it.get("public_url", "")
            m = re.match(r"^([a-zA-Z0-9_-]{11})\.mp4$", name)
            if m and pub_url:
                existing[m.group(1)] = pub_url
    except Exception as e:
        print(f"List Yandex Disk error: {e}")
    return existing


def download_and_upload_to_yadisk(video_id):
    free_bytes = get_yadisk_free_bytes()
    if free_bytes is not None and free_bytes < MIN_FREE_BYTES:
        print(f"Yandex Disk full ({free_bytes / (1024*1024):.1f} MB free). Skipping {video_id} until manual cleanup.")
        return None, True

    os.makedirs("temp_vid", exist_ok=True)
    local_path = os.path.join("temp_vid", f"{video_id}.mp4")
    yt_url = f"https://www.youtube.com/watch?v={video_id}"

    cmd = [
        "yt-dlp",
        "-f", "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/best[height<=720][ext=mp4]/best[height<=720]",
        "--merge-output-format", "mp4",
        "--no-playlist",
        "--socket-timeout", "15",
        "-o", local_path,
        yt_url
    ]
    try:
        subprocess.run(cmd, check=True, timeout=240, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as e:
        print(f"yt-dlp failed for {video_id}: {e}")
        if os.path.exists(local_path):
            os.remove(local_path)
        return None, False

    if not os.path.exists(local_path):
        return None, False

    file_size = os.path.getsize(local_path)
    free_bytes = get_yadisk_free_bytes()
    if free_bytes is not None and (file_size + (50 * 1024 * 1024) > free_bytes):
        print(f"Not enough space on Yandex Disk for {video_id} ({file_size / (1024*1024):.1f} MB). Pausing upload.")
        os.remove(local_path)
        return None, True

    remote_path = f"{YANDEX_FOLDER}/{video_id}.mp4"
    try:
        up_info = yadisk_request("GET", "/resources/upload", params={"path": remote_path, "overwrite": "true"})
        href = up_info.get("href")
        if not href:
            return None, False
        with open(local_path, "rb") as f:
            file_bytes = f.read()
        req = urllib.request.Request(href, data=file_bytes, method="PUT")
        with urllib.request.urlopen(req, timeout=180):
            pass

        yadisk_request("PUT", "/resources/publish", params={"path": remote_path})
        meta = yadisk_request("GET", "/resources", params={"path": remote_path})
        public_url = meta.get("public_url")
        print(f"Uploaded {video_id}.mp4 to Yandex Disk ({remote_path}) -> {public_url}")
        return public_url, False
    except urllib.error.HTTPError as e:
        if e.code == 507:
            print("Yandex Disk returned 507 Insufficient Storage. Pausing downloads until manual cleanup.")
            return None, True
        print(f"Yandex upload HTTP error for {video_id}: {e}")
        return None, False
    except Exception as e:
        print(f"Yandex upload error for {video_id}: {e}")
        return None, False
    finally:
        if os.path.exists(local_path):
            os.remove(local_path)


def resolve_channel_id(ch):
    if ch.get("channel_id"):
        return ch["channel_id"]
    query = ch.get("handle") or ch.get("name") or ""
    if not query or not YOUTUBE_API_KEY:
        return None
    try:
        q = urllib.parse.quote(query)
        url = f"https://www.googleapis.com/youtube/v3/search?part=snippet&type=channel&maxResults=1&q={q}&key={YOUTUBE_API_KEY}"
        data = json.loads(http_get(url, timeout=10))
        items = data.get("items", [])
        if items:
            return items[0]["snippet"]["channelId"]
    except Exception:
        pass
    return None


def fetch_youtube_videos(yt_channels, existing_items):
    if not YOUTUBE_API_KEY:
        print("YOUTUBE_API_KEY is missing!")
        return []

    old_yt_map = {}
    for it in existing_items:
        if it.get("type") == "youtube":
            vid = extract_video_id(it)
            if vid:
                copy_it = dict(it)
                copy_it["videoId"] = vid
                old_yt_map[vid] = copy_it

    yadisk_existing = {}
    if YANDEX_DISK_TOKEN:
        ensure_yadisk_folder()
        yadisk_existing = list_existing_yadisk_videos()

    videos = []
    seen_ids = set()

    for ch in yt_channels[:25]:
        cid = resolve_channel_id(ch)
        if not cid:
            continue
        try:
            rss_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}"
            xml_text = http_get(rss_url, timeout=10)
            root = ET.fromstring(xml_text)
            ns = {
                "atom": "http://www.w3.org/2005/Atom",
                "yt": "http://www.youtube.com/xml/schemas/2015",
                "media": "http://search.yahoo.com/mrss/"
            }
            for entry in root.findall("atom:entry", ns)[:2]:
                vid_el = entry.find("yt:videoId", ns)
                if vid_el is None or not vid_el.text:
                    continue
                vid = vid_el.text.strip()
                if f"yt_{vid}" in DELETED_IDS:
                    continue
                if vid in seen_ids:
                    continue
                seen_ids.add(vid)

                title = (entry.findtext("atom:title", "", ns) or "").strip()
                author = (entry.findtext("atom:author/atom:name", ch.get("name", "YouTube"), ns) or "").strip()
                pub = (entry.findtext("atom:published", "", ns) or "").strip()
                desc_el = entry.find("media:group/media:description", ns)
                desc = (desc_el.text or "").strip() if desc_el is not None else ""

                if vid in old_yt_map:
                    item_obj = dict(old_yt_map[vid])
                else:
                    item_obj = {
                        "id": f"yt_{vid}",
                        "type": "youtube",
                        "category": "youtube",
                        "videoId": vid,
                        "title": title,
                        "channel": author,
                        "date": parse_date_ddmmyyyy(pub),
                        "url": f"https://www.youtube.com/watch?v={vid}",
                        "thumbnail": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
                        "description": desc[:1500],
                        "summary": "",
                        "bullets": [],
                        "yadisk_url": ""
                    }

                if YANDEX_DISK_TOKEN and not item_obj.get("yadisk_url"):
                    if vid in yadisk_existing:
                        item_obj["yadisk_url"] = yadisk_existing[vid]

                videos.append(item_obj)
        except Exception as e:
            print(f"YouTube RSS error ({ch}): {e}")

    pending_old = []
    for it in existing_items:
        if it.get("type") == "youtube" and not it.get("yadisk_url") and it.get("id") not in DELETED_IDS:
            vid = extract_video_id(it)
            if vid and vid not in seen_ids:
                copy_v = dict(it)
                copy_v["videoId"] = vid
                pending_old.append(copy_v)
                seen_ids.add(vid)
                if len(pending_old) >= 15:
                    break

    for old_v in pending_old:
        if YANDEX_DISK_TOKEN and old_v["videoId"] in yadisk_existing:
            old_v["yadisk_url"] = yadisk_existing[old_v["videoId"]]
        videos.append(old_v)

    print(f"YouTube videos tracked: {len(videos)}")

    if YANDEX_DISK_TOKEN:
        uploads_done = 0
        for v in videos:
            if uploads_done >= 8:
                break
            if not v.get("yadisk_url"):
                free_bytes = get_yadisk_free_bytes()
                if free_bytes is not None and free_bytes < MIN_FREE_BYTES:
                    print("Storage limit reached on Yandex Disk. Pausing downloads until manual cleanup.")
                    break
                pub_url, disk_full = download_and_upload_to_yadisk(v["videoId"])
                if pub_url:
                    v["yadisk_url"] = pub_url
                    uploads_done += 1
                if disk_full:
                    break

    need_summary = [v for v in videos if not v.get("summary") and v.get("description")][:12]
    if need_summary and GEMINI_API_KEY:
        blocks = []
        for idx, v in enumerate(need_summary):
            blocks.append(f"[{idx}] Канал: {v['channel']} | Название: {v['title']}\nОписание/таймкоды: {v['description'][:1200]}")
        prompt_yt = (
            "По описанию и таймкодам видеороликов составь краткую конкретную выжимку на русском языке без воды.\n"
            "Для каждого ролика верни summary (1-2 предложения о главной теме) и bullets (2-3 коротких пункта с конкретными фактами).\n"
            'Формат JSON: {"videos": [{"idx": 0, "summary": "...", "bullets": ["...", "..."]}]}\n\n'
            + "\n\n".join(blocks)
        )
        res_yt = call_gemini(prompt_yt, ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"])
        if res_yt and isinstance(res_yt.get("videos"), list):
            for entry in res_yt["videos"]:
                if not isinstance(entry, dict):
                    continue
                i = entry.get("idx")
                if isinstance(i, int) and 0 <= i < len(need_summary):
                    need_summary[i]["summary"] = str(entry.get("summary", "")).strip()
                    need_summary[i]["bullets"] = [str(x).strip() for x in entry.get("bullets", []) if str(x).strip()]

    for v in videos:
        v.pop("description", None)

    return videos


# --- ОТСЛЕЖИВАНИЕ МОДЕЛЕЙ И ПРОВЕРКИ (хранится в news2.json, ключ reviews) ---

TRACK_DAYS = 28
RUN_MODE = os.environ.get("RUN_MODE", "news").strip()  # news | archive
ARCHIVE_NIGHT_CALLS = int(os.environ.get("ARCHIVE_CALLS", "50") or 50)
ARCHIVE_PAUSE_SEC = 5
PT = ZoneInfo("America/Los_Angeles")  # Google сбрасывает суточные квоты в полночь по Тихоокеанскому времени
YOUTUBE_ENABLED = False  # раздел YouTube и загрузка на Яндекс Диск выключены
GEMINI_MODEL_LIMITS = {"gemini-3.8-flash": 20, "gemini-3.6-flash": 20, "gemini-3.5-flash-lite": 500, "gemini-3.1-flash-lite": 500}
DEFAULT_MODEL_LIMIT = 20
FAV_IDS = set()  # избранное из таблицы: не выпадает из ленты по сроку
LITE_CAT_KEY = "lite-categories"  # книги, фильмы, ComfyUI: общий дневной лимит 50 вызовов
GEMINI_MODEL_LIMITS[LITE_CAT_KEY] = 100
LITE_PICK_PER_CAT = 4
ARCHIVE_YEARS = 3
REVIEW_MODELS = ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite"]
ARCHIVE_MODELS = ["gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-3.6-flash"]
NEWS_LOOKBACK_DAYS = 30
_gemini_state = {"date": "", "used": {}, "other": {}}

RUN_STATS = {"sources": [], "gemini": {}, "reviews": [], "lite": {}, "news": {}}


def reset_run_stats():
    RUN_STATS.clear()
    RUN_STATS.update({"sources": [], "gemini": {}, "reviews": [], "lite": {}, "news": {}})


def stat_src(name, kind, status, got=0, err=""):
    RUN_STATS["sources"].append({"name": name, "kind": kind, "status": status, "got": got, "err": err})


def gem_stat(model, key, err=""):
    g = RUN_STATS["gemini"].setdefault(model, {"calls": 0, "ok": 0, "err": 0, "last_err": ""})
    g[key] += 1
    if key == "err":
        g["last_err"] = err[:120]


def lite_stat(cat, key):
    d = RUN_STATS["lite"].setdefault(cat, {"fresh": 0, "short": 0, "rejected": 0, "ok": 0})
    d[key] = d.get(key, 0) + 1


def print_run_table(stats):
    print("=== Сводка запуска ===")
    for s_ in stats.get("sources", []):
        print(f"  [{s_['kind']}] {s_['status']} получено={s_['got']} {s_['name']} {s_.get('err', '')}")
    for m, g in stats.get("gemini", {}).items():
        print(f"  gemini {m}: вызовов={g['calls']} успешно={g['ok']} ошибок={g['err']}")
    for c, d in stats.get("lite", {}).items():
        print(f"  lite {c}: новых={d.get('fresh', 0)} короткий_текст={d.get('short', 0)} отклонено={d.get('rejected', 0)} сохранено={d.get('ok', 0)}")
    n = stats.get("news", {})
    print(f"  news: сырых={n.get('raw')} карточек={n.get('cards')} по_источникам={n.get('new_by_source')}")


def sources_health(history):
    """Итог по каждому источнику за последние 7 дней по истории запусков (новые запуски идут первыми)."""
    cutoff = (datetime.now(MSK) - timedelta(days=7)).replace(hour=0, minute=0, second=0, microsecond=0)
    agg = {}
    for run in history:
        try:
            fin = datetime.strptime(str(run.get("finished", ""))[:10], "%d.%m.%Y").replace(tzinfo=MSK)
        except Exception:
            continue
        if fin < cutoff:
            continue
        for s_ in run.get("sources", []):
            name = s_.get("name", "?")
            a = agg.setdefault(name, {"name": name, "kind": s_.get("kind", ""), "runs": 0, "ok": 0,
                                      "errors": 0, "zero": 0, "got_total": 0, "last_ok": "", "last_error": ""})
            a["runs"] += 1
            if s_.get("status") == "ok":
                a["ok"] += 1
                got = int(s_.get("got", 0) or 0)
                a["got_total"] += got
                if got == 0:
                    a["zero"] += 1
                if not a["last_ok"]:
                    a["last_ok"] = run.get("finished", "")
            else:
                a["errors"] += 1
                if not a["last_error"]:
                    a["last_error"] = str(s_.get("err", ""))[:120]
    rows = list(agg.values())
    for a in rows:
        if a["errors"] == a["runs"]:
            a["verdict"] = "не работает"
        elif a["got_total"] == 0:
            a["verdict"] = "пусто"
        else:
            a["verdict"] = "работает"
    rows.sort(key=lambda a: (a["verdict"] == "работает", a["name"]))
    return rows


def print_health(rows):
    print("=== Здоровье источников за 7 дней ===")
    for a in rows:
        print(f"  {a['verdict']:<12} ок={a['ok']} ошибок={a['errors']} пусто={a['zero']} из {a['runs']} запусков: {a['name']} {a['last_error']}")


def append_run_history(path):
    hist = []
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                prev = json.load(f)
            if isinstance(prev, dict) and isinstance(prev.get("run_history"), list):
                hist = prev["run_history"]
        except Exception as e:
            print(f"Warning reading history: {e}")
    current = dict(RUN_STATS)
    current["finished"] = datetime.now(MSK).strftime("%d.%m.%Y %H:%M МСК")
    current["mode"] = RUN_MODE
    print_run_table(current)
    return ([current] + hist)[:20]

REVIEW_CHECK_INTERVAL_DAYS = 1
MAX_REVIEW_CANDIDATES_PER_RUN = 25
MAX_REVIEW_CALLS_PER_RUN = 15
MSK = timezone(timedelta(hours=3))
HANDS_ON_RE = re.compile(
    r"```|\bdef |\bimport |\bprompt\b|промпт|tokens?/s|токен[а-я]*/с|\d\s?(ms|мс|%|GB|ГБ)\b|error|failed|ошибк|не смог|галлюцин|hallucinat|wrong answer|неправильн",
    re.I,
)


def load_reviews(path=None):
    path = path or NEWS_FILE
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and isinstance(data.get("reviews"), list):
                return data["reviews"]
        except Exception as e:
            print(f"Warning reading reviews from {path}: {e}")
    return []


def review_id(model):
    return "rev_" + hashlib.md5(str(model).lower().encode("utf-8")).hexdigest()[:12]


def load_gemini_budget(own_path, other_path):
    today = datetime.now(PT).strftime("%d.%m.%Y")
    _gemini_state["date"] = today
    for path, key in ((own_path, "used"), (other_path, "other")):
        if not os.path.exists(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            b = data.get("gemini_budget") if isinstance(data, dict) else None
            if isinstance(b, dict) and isinstance(b.get("used"), dict) and str(b.get("date", "")) == today:
                _gemini_state[key] = {k: int(v) for k, v in b["used"].items()}
        except Exception as e:
            print(f"Warning reading budget from {path}: {e}")


def _reset_budget_if_new_day():
    today = datetime.now(PT).strftime("%d.%m.%Y")
    if _gemini_state["date"] != today:
        _gemini_state["date"] = today
        _gemini_state["used"] = {}
        _gemini_state["other"] = {}


def model_budget_ok(model):
    _reset_budget_if_new_day()
    used = _gemini_state["used"].get(model, 0) + _gemini_state["other"].get(model, 0)
    return used < GEMINI_MODEL_LIMITS.get(model, DEFAULT_MODEL_LIMIT)


def spend_model(model):
    _reset_budget_if_new_day()
    _gemini_state["used"][model] = _gemini_state["used"].get(model, 0) + 1


def budget_left(models):
    return any(model_budget_ok(m) for m in models)


def _queue_new(cands, seen, r):
    queue = []
    for c in cands:
        if c["url"] in seen or c["url"] == r.get("announce_url") or any(q["url"] == c["url"] for q in queue):
            continue
        queue.append({k: v for k, v in c.items() if k != "pub_dt"})
    return queue


def add_tracked_models(news_cards, reviews):
    known = {r["model"].lower() for r in reviews}
    for card in news_cards:
        name = str(card.get("model_name") or "").strip()
        if not name or card.get("category") != "ai" or name.lower() in known or review_id(name) in DELETED_IDS:
            continue
        try:
            announce = datetime.strptime(card.get("date", ""), "%d.%m.%Y").replace(tzinfo=MSK)
        except Exception:
            announce = datetime.now(MSK)
        until = announce + timedelta(days=TRACK_DAYS)
        reviews.append({
            "id": review_id(name),
            "model": name,
            "announce_url": card.get("source_url", ""),
            "announce_title": card.get("title", ""),
            "announce_date": card.get("date", ""),
            "observe_until": until.strftime("%d.%m.%Y"),
            "status": "наблюдение",
            "last_checked": None,
            "seen_urls": [],
            "pending": [],
            "checks": [],
        })
        known.add(name.lower())
        print(f"Tracking model: {name} until {until:%d.%m.%Y}")


def search_candidates(model, days=None, after=None):
    queries = [f'"{model}" review OR benchmark OR tutorial', f'"{model}" problems OR limitations OR bug OR fails']
    period = f"after:{after}" if after else f"when:{days}d"
    found = []
    for q in queries:
        url = "https://news.google.com/rss/search?q=" + urllib.parse.quote_plus(f"{q} {period}") + "&hl=en-US&gl=US&ceid=US:en"
        try:
            root = ET.fromstring(http_get(url, timeout=12))
            for it in root.findall(".//item"):
                link = (it.findtext("link") or "").strip()
                pub_dt = parse_pub_dt(it.findtext("pubDate") or "")
                if not link or not pub_dt:
                    continue
                found.append({
                    "url": link,
                    "title": (it.findtext("title") or "").strip(),
                    "snippet": "",
                    "source": (it.findtext("source") or "Google News").strip(),
                    "date": pub_dt.astimezone(MSK).strftime("%d.%m.%Y"),
                    "pub_dt": pub_dt,
                })
        except Exception as e:
            print(f"Review search error (Google News): {e}")
    return found


def review_candidate(model, item, models=None):
    text = item.get("full_text", "")
    prompt = (
        f"Ты аналитик. Ниже полный текст материала о модели ИИ «{model}». "
        "Определи, описан ли в нём реальный запуск или использование модели, а не пересказ анонса. "
        "Верни строго JSON: "
        '{"is_hands_on": true или false, "verdict": "independent" или "user" или "vendor", '
        '"task": "...", "result": "...", "failures": "...", "conditions": "...", "quote": "..."}.\n'
        "Правила:\n"
        "- Ничего не выдумывай. Если в тексте нет сведений для поля, напиши: в источнике не указано.\n"
        "- quote: точная дословная цитата из текста, 8-30 слов, подтверждающая результат. Не перефразируй.\n"
        "- verdict: vendor, если материал написан производителем или пересказывает его анонс; "
        "independent, если автор сам тестировал модель; user, если описан опыт пользователя.\n"
        "- is_hands_on = false, если нет конкретного примера работы модели.\n\n"
        f"Заголовок: {item.get('title', '')}\nТекст:\n{text[:8000]}"
    )
    res = call_gemini(prompt, models or REVIEW_MODELS)
    if not isinstance(res, dict) or not res.get("is_hands_on"):
        return None
    verdict = res.get("verdict")
    if verdict not in ("independent", "user"):
        return None
    quote = " ".join(str(res.get("quote", "")).split())
    if len(quote.split()) < 4 or quote not in " ".join(text.split()):
        print(f"  quote not found in source text, skipped: {item['url']}")
        return None
    return {
        "title": item.get("title", ""),
        "url": item["url"],
        "source_name": item.get("source", ""),
        "date": item.get("date", ""),
        "verdict": verdict,
        "task": str(res.get("task") or "в источнике не указано"),
        "result": str(res.get("result") or "в источнике не указано"),
        "failures": str(res.get("failures") or "в источнике не указано"),
        "conditions": str(res.get("conditions") or "в источнике не указано"),
        "quote": quote,
    }


def update_reviews(reviews, only_archive=False, max_calls=None, max_candidates=None):
    now = datetime.now(MSK)
    calls = 0
    processed_total = 0
    calls_cap = max_calls or MAX_REVIEW_CALLS_PER_RUN
    cand_cap = max_candidates or MAX_REVIEW_CANDIDATES_PER_RUN
    for r in reviews:
        if (r.get("source") == "archive") != only_archive:
            continue
        r["id"] = review_id(r["model"])
        r.setdefault("checks", [])
        r.setdefault("pending", [])
        r.setdefault("seen_urls", [])
        is_archive = r.get("source") == "archive"
        last = datetime.fromisoformat(r["last_checked"]) if r.get("last_checked") else None
        seen = set(r["seen_urls"])
        pending = r["pending"]

        if is_archive:
            r["status"] = "архив"
            if not pending and last is None:
                after = (now - timedelta(days=ARCHIVE_YEARS * 365)).strftime("%Y-%m-%d")
                pending = _queue_new(search_candidates(r.get("search") or r["model"], after=after), seen, r)
                r["last_checked"] = now.isoformat()
                print(f"Archive {r['model']}: candidates {len(pending)}")
        else:
            try:
                announce = datetime.strptime(r["announce_date"], "%d.%m.%Y").replace(tzinfo=MSK)
            except Exception:
                announce = now - timedelta(days=30)
            until = datetime.strptime(r["observe_until"], "%d.%m.%Y").replace(tzinfo=MSK) + timedelta(days=1)
            r["status"] = "наблюдение" if now < until else "наблюдение завершено"
            if not pending:
                if now < until and last and (now - last).days < REVIEW_CHECK_INTERVAL_DAYS:
                    continue
                if now >= until and last is not None:
                    continue
                if last is None:
                    window = min(30, max(1, (min(now, until) - announce).days + 1))
                else:
                    window = min(7, max(1, (now - last).days + 1))
                pending = _queue_new(search_candidates(r["model"], days=window), seen, r)
                r["last_checked"] = now.isoformat()
                print(f"Reviews {r['model']}: window {window} days, candidates {len(pending)}")

        left = []
        for c in pending:
            if processed_total >= cand_cap or calls >= calls_cap or not budget_left(ARCHIVE_MODELS if is_archive else REVIEW_MODELS):
                left.append(c)
                continue
            try:
                c = download_article_content(c)
                seen.add(c["url"])
                processed_total += 1
                text = c.get("full_text", "")
                if len(text) < 800 or not HANDS_ON_RE.search(text):
                    continue
                calls += 1
                if only_archive:
                    time.sleep(ARCHIVE_PAUSE_SEC)
                check = review_candidate(r["model"], c, ARCHIVE_MODELS if is_archive else REVIEW_MODELS)
                if check:
                    r["checks"].insert(0, check)
                    print(f"  + check: {check['url']}")
            except Exception as e:
                print(f"  candidate error {c.get('url')}: {e}")
        r["pending"] = left
        RUN_STATS["reviews"].append({"model": r["model"], "pending_left": len(left), "checks_now": len(r["checks"])})
        r["checks"] = r["checks"][:30]
        r["seen_urls"] = list(seen)[-300:]


def fetch_github_dev(existing_items):
    kept = [it for it in existing_items if it.get("category") == "dev"]
    seen = {it["id"] for it in kept}
    pushed_since = (datetime.now(MSK) - timedelta(days=30)).strftime("%Y-%m-%d")
    url = ("https://api.github.com/search/repositories?q="
           + urllib.parse.quote_plus(f"topic:ai stars:>400 fork:false pushed:>{pushed_since}")
           + "&sort=stars&order=desc&per_page=10")
    try:
        data = json.loads(http_get(url, timeout=15))
    except Exception as e:
        stat_src("GitHub: topic:ai", "dev", "error", err=str(e)[:150])
        print(f"GitHub search error: {e}")
        return kept
    print(f"GitHub repos returned: {len(data.get('items', []))}")
    stat_src("GitHub: topic:ai", "dev", "ok", got=len(data.get("items", [])))
    for repo in data.get("items", []):
        rid = "dev_" + str(repo.get("id"))
        if rid in seen or rid in DELETED_IDS:
            continue
        seen.add(rid)
        try:
            date = datetime.strptime(str(repo.get("created_at", ""))[:10], "%Y-%m-%d").strftime("%d.%m.%Y")
        except Exception:
            date = datetime.now(MSK).strftime("%d.%m.%Y")
        kept.append({
            "id": rid, "type": "dev", "category": "dev",
            "title": repo.get("full_name", ""),
            "date": date,
            "intro": repo.get("description") or "Описание в репозитории не указано.",
            "bullets": [],
            "source_url": repo.get("html_url", ""),
            "source_name": "GitHub",
            "stars": repo.get("stargazers_count", 0),
            "language": repo.get("language") or "",
        })
    print(f"Dev items: {len(kept)}")
    return kept


DEFAULT_LITE_CRITERIA = "Выбери до 4 самых интересных для читателя. Пропусти политику, рекламу и материалы не по теме. "
LAWS_CRITERIA = (
    "Ты отбираешь законы и изменения законодательства, важные для граждан (физических лиц). Выбери до 4 самых важных. "
    "Берём: основные федеральные законы и кодексы (Трудовой, Уголовный, КоАП, Налоговый в части физлиц, Семейный, Жилищный, ГК о правах граждан, "
    "ОСАГО и водительские права) и изменения к ним, которые касаются людей: труд и зарплата, пенсии и пособия, налоги и вычеты для граждан, "
    "уголовная и административная ответственность, жильё и ЖКХ для граждан, права потребителей, семья и дети, здравоохранение, образование, "
    "миграция для граждан. "
    "Не берём: тарифы и цены для организаций, бюджеты, отчётность и требования к юрлицам, региональные акты без влияния на граждан, "
    "упразднение населённых пунктов, регламенты госуслуг для организаций, ведомственные приказы без влияния на людей, политику. "
)
BOOK_CRITERIA = (
    "Ты отбираешь только материалы о новых книгах: рецензии, обзоры, описания новинок и премьер книг. Выбери до 4 самых интересных. "
    "Не берём: предзаказы, продажи и скидки, дайджесты и подборки «что почитать», топы продаж, премии и списки номинаций без описания книги, "
    "новости о писателях без новой книги, интервью без новой книги, политику, рекламу. "
)
FILM_CRITERIA = (
    "Ты отбираешь только материалы о новых фильмах и сериалах: рецензии, обзоры и описания премьер. Выбери до 4 самых интересных. "
    "Не берём: продажи билетов и предварительные продажи, кассовые сборы и прокатные итоги, дайджесты и подборки, топы, "
    "трейлеры без описания фильма, новости о звёздах без нового фильма, премии и номинации, политику, рекламу. "
)
LITE_CATEGORIES = {
    "books": {"label": "Книги", "criteria": BOOK_CRITERIA, "feeds": [
        "https://lithub.com/feed/",
        "https://fantlab.ru/rss/news",
    ], "queries": [
        ("новые книги OR новинки книг", "ru", "RU", "RU:ru"),
        ("new book release novel", "en-US", "US", "US:en"),
    ]},
    "films_world": {"label": "Фильмы (мир)", "criteria": FILM_CRITERIA, "wiki": [("ru", "новый иностранный фильм")], "feeds": [
        "https://www.rogerebert.com/feed",
        "https://collider.com/feed/",
        "https://screenrant.com/feed/",
    ], "queries": [
        ("new movie release OR new film premiere", "en-US", "US", "US:en"),
    ]},
    "films_ru": {"label": "Фильмы (Россия)", "criteria": "Фильмы российского производства. " + FILM_CRITERIA, "wiki": [("ru", "новые российские фильмы")], "feeds": [
        "https://www.kinopoisk.ru/news.rss",
        "https://www.kinometro.ru/index/rss",
        "https://kg-portal.ru/rss/news.rss",
    ], "queries": [
        ("российский фильм премьера", "ru", "RU", "RU:ru"),
    ]},
    "laws": {"label": "Законы России", "criteria": LAWS_CRITERIA, "feeds": [
        "http://publication.pravo.gov.ru/api/rss?pageSize=200",
        "https://www.consultant.ru/rss/nw.xml",
        "https://rss.garant.ru/hotlaw/federal/",
    ], "queries": []},
    "space": {"label": "Космос", "feeds": [
        "https://www.nasa.gov/news-release/feed/",
        "https://www.esa.int/rssfeed/TopNews",
    ], "queries": []},
    "comfy": {"label": "Воркфлоу ComfyUI", "feeds": [
        "https://blog.comfy.org/feed",
    ], "queries": []},
}
LITE_MODELS = ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]
LITE_MAX_PER_RUN = 8


# Фильмы из RSS-лент и поиска отключены. Фильмы идут только из Википедии (2026 и 2027).
# Чтобы вернуть, очистите этот блок или восстановите списки feeds/queries/wiki.
for _k in ("films_world", "films_ru"):
    LITE_CATEGORIES[_k].update(feeds=[], queries=[], wiki=[])


def lite_describe(item):
    text = item.get("full_text", "")
    label = LITE_CATEGORIES[item["category"]]["label"]
    prompt = (
        f"Ты пишешь карточку для раздела «{label}» на русском языке. Ниже текст статьи. "
        "Если материал про политику, верни строго JSON {\"skip\": true}. "
        "Иначе верни строго JSON: {\"skip\": false, \"title\": \"название\", "
        "\"description\": \"5-10 коротких предложений о том, что это, о чём и чем интересно\"}.\n"
        "Правила:\n"
        "- Пересказывай своими словами. Не копируй фразы из текста и не цитируй.\n"
        "- Не выдумывай факты: если чего-то нет в тексте, не пиши об этом.\n"
        "- Названия фильмов и книг оставляй как в источнике.\n\n"
        f"Заголовок: {item.get('title', '')}\nТекст:\n{text[:6000]}"
    )
    res = call_gemini(prompt, LITE_MODELS)
    if not isinstance(res, dict) or res.get("skip"):
        return None
    desc = str(res.get("description") or "").strip()
    if len(desc) < 150:
        return None
    return {
        "id": "lite_" + hashlib.md5(item["url"].encode("utf-8")).hexdigest()[:12],
        "type": "lite", "category": item["category"],
        "title": str(res.get("title") or item.get("title", "")).strip(),
        "date": item["date"], "intro": desc, "bullets": [],
        "source_url": item["url"], "source_name": item.get("source", ""),
        "image": item.get("image", ""),
    }


def wiki_search_items(lang, query, limit=15):
    """Поиск по статьям Википедии через официальный API MediaWiki."""
    params = urllib.parse.urlencode({
        "action": "query", "list": "search", "srsearch": query,
        "srlimit": limit, "format": "json", "srprop": "snippet",
    })
    req = urllib.request.Request(f"https://{lang}.wikipedia.org/w/api.php?{params}", headers={
        "User-Agent": "news2-personal-aggregator/1.0 (personal project)"
    })
    with urllib.request.urlopen(req, timeout=12) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    now = datetime.now(timezone.utc)
    items = []
    for h in data.get("query", {}).get("search", []):
        title = h.get("title", "")
        page = f"https://{lang}.wikipedia.org/wiki/" + urllib.parse.quote(title.replace(" ", "_"))
        snip = re.sub(r"<[^>]+>", " ", html.unescape(h.get("snippet", "")))
        snip = re.sub(r"\s+", " ", snip).strip()
        items.append({
            "url": page, "title": title, "snippet": snip,
            "source": f"Википедия ({lang})", "date": now.astimezone(MSK).strftime("%d.%m.%Y"),
            "pub_dt": now,
        })
    return items


SPACE_NAMES_FILE = "space_objects.txt"


def load_space_names():
    """Названия объектов из списка: внутри скобок и пункты без скобок. Заголовки категорий со скобками пропускаем."""
    names = set()
    if not os.path.exists(SPACE_NAMES_FILE):
        print(f"WARNING: нет файла {SPACE_NAMES_FILE}, все космические новости будут пропущены")
        return names
    with open(SPACE_NAMES_FILE, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line.startswith("•"):
                continue
            body = line.lstrip("•").strip()
            m = re.search(r"\(([^)]*)\)", body)
            if m:
                for n in m.group(1).split(","):
                    if n.strip():
                        names.add(n.strip())
            else:
                names.add(body)
    return names


def space_match(item, names):
    text = f"{item.get('title', '')} {item.get('full_text', '')}"
    for n in names:
        if re.search(r"(?<!\w)" + re.escape(n) + r"(?!\w)", text, re.I):
            return True
    return False


def fetch_lite_items(existing_items):
    kept = [it for it in existing_items if it.get("category") in LITE_CATEGORIES]
    known = {it.get("source_url") for it in kept}
    cutoff = datetime.now(timezone.utc) - timedelta(days=7)
    fresh = []
    for cat, cfg in LITE_CATEGORIES.items():
        urls = list(cfg.get("feeds", []))
        for q, hl, gl, ceid in cfg.get("queries", []):
            urls.append("https://news.google.com/rss/search?q=" + urllib.parse.quote_plus(f"{q} when:7d")
                        + f"&hl={hl}&gl={gl}&ceid={ceid}")
        for url in urls:
            try:
                root = ET.fromstring(http_get_bytes(url, timeout=12))
            except Exception as e:
                print(f"Lite feed error {cat}: {e}")
                stat_src(f"{cat}: {url[:70]}", "lite", "error", err=str(e)[:150])
                continue
            stat_src(f"{cat}: {url[:70]}", "lite", "ok", got=len(root.findall(".//item")))
            for it in root.findall(".//item"):
                link = (it.findtext("link") or "").strip()
                pub = parse_pub_dt(it.findtext("pubDate") or "")
                if not link or not pub or pub < cutoff or link in known:
                    continue
                known.add(link)
                fresh.append({
                    "url": link, "title": (it.findtext("title") or "").strip(), "snippet": "",
                    "source": (it.findtext("source") or cat).strip(), "category": cat,
                    "date": pub.astimezone(MSK).strftime("%d.%m.%Y"),
                })
    for c_ in fresh:
        lite_stat(c_["category"], "fresh")
    for cat_w, cfg_w in LITE_CATEGORIES.items():
        for lang_w, query_w in cfg_w.get("wiki", []):
            try:
                found = wiki_search_items(lang_w, query_w)
                added = 0
                for w in found:
                    if w["url"] in known:
                        continue
                    known.add(w["url"])
                    w["category"] = cat_w
                    fresh.append(w)
                    added += 1
                stat_src(f"{cat_w}: wiki {lang_w}: {query_w}", "wiki", "ok", got=len(found))
            except Exception as e:
                print(f"Wiki search error {cat_w}: {e}")
                stat_src(f"{cat_w}: wiki {lang_w}: {query_w}", "wiki", "error", err=str(e)[:150])
    print(f"Lite fresh candidates: {len(fresh)}")
    space_names = load_space_names()
    by_cat = {}
    for c_ in fresh:
        by_cat.setdefault(c_["category"], []).append(c_)
    for cat, cands in by_cat.items():
        label = LITE_CATEGORIES[cat]["label"]
        shown = cands[:40]
        if not model_budget_ok(LITE_CAT_KEY):
            print(f"  lite: дневной лимит категорий исчерпан, пропуск: {label}")
            break
        listing = "\n".join(
            f"{n}. {c_['title']} ({c_['source']})" + (f" — {c_['snippet'][:160]}" if c_.get("snippet") else "")
            for n, c_ in enumerate(shown)
        )
        criteria = LITE_CATEGORIES[cat].get("criteria", DEFAULT_LITE_CRITERIA)
        prompt = (
            f"Ты отбираешь материалы для раздела «{label}». Ниже список заголовков. "
            + criteria
            + "Верни строго JSON: {\"pick\": [номера]}. Если подходящих нет, верни {\"pick\": []}.\n\n" + listing
        )
        spend_model(LITE_CAT_KEY)
        res = call_gemini(prompt, LITE_MODELS)
        if isinstance(res, dict):
            picks = []
            for n in res.get("pick", []):
                if isinstance(n, int) and 0 <= n < len(shown) and n not in picks:
                    picks.append(n)
        else:
            picks = list(range(min(LITE_PICK_PER_CAT, len(shown))))
            print(f"  lite: выбор не получен, беру первые по порядку [{label}]")
        print(f"  lite pick [{label}]: найдено {len(cands)}, показано {len(shown)}, выбрано {len(picks)}, не выбрано {len(cands) - len(picks)}")
        LITE_SET = RUN_STATS["lite"].setdefault(cat, {"fresh": 0, "short": 0, "rejected": 0, "ok": 0})
        LITE_SET["total"] = len(cands)
        LITE_SET["shown"] = len(shown)
        LITE_SET["picked"] = len(picks)
        done = 0
        for n in picks:
            if done >= LITE_PICK_PER_CAT:
                break
            c = shown[n]
            try:
                c = download_article_content(c)
            except Exception as e:
                print(f"  lite download error: {e}")
                continue
            text_len = len(c.get("full_text", ""))
            if text_len < 400:
                lite_stat(cat, "short")
                print(f"  lite skip (короткий текст {text_len}): {c.get('url', '')[:90]}")
                continue
            if cat == "space" and not space_match(c, space_names):
                lite_stat(cat, "no_names")
                print(f"  lite skip (нет названий из списка): {c.get('url', '')[:90]}")
                continue
            if not model_budget_ok(LITE_CAT_KEY):
                print(f"  lite: дневной лимит категорий исчерпан, пропуск: {label}")
                break
            spend_model(LITE_CAT_KEY)
            res_c = lite_describe(c)
            if not res_c:
                lite_stat(cat, "rejected")
                print(f"  lite skip (модель: политика или короткое описание): {c.get('url', '')[:90]}")
                continue
            if res_c["id"] in DELETED_IDS:
                print(f"  lite skip (скрыто ✓): {c.get('url', '')[:90]}")
                continue
            lite_stat(cat, "ok")
            print(f"  lite OK [{cat}]: {res_c['title'][:70]}")
            kept.append(res_c)
            done += 1
    print(f"Lite items: {len(kept)}")
    return kept


def load_archive_reviews():
    out, seen = [], set()
    for path in (ARCHIVE_FILE, NEWS_FILE):
        for r in load_reviews(path):
            if r.get("source") != "archive":
                continue
            key = review_id(r.get("model", ""))
            if key in seen:
                continue
            seen.add(key)
            out.append(r)
    return out


WIKI_UA = "news2-personal-aggregator/1.0 (personal project)"
WIKI_LIST_HEADING = "Фильмы, которые вышли"
WIKI_FILM_LIMIT = 40
WIKI_MONTH_SECTIONS = ("Октябрь — декабрь",)
WIKI_PLOT_SHORT = 700  # короче — берём как есть, длиннее — сокращает Gemini Lite


def wiki_api(params):
    params = dict(params, format="json")
    req = urllib.request.Request("https://ru.wikipedia.org/w/api.php?" + urllib.parse.urlencode(params),
                                 headers={"User-Agent": WIKI_UA})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def wiki_sections(text):
    lines = text.split("\n")
    heads = []
    for i, l in enumerate(lines):
        m = re.match(r"^(={2,6})\s*(.*?)\s*\1\s*$", l)
        if m:
            heads.append((i, len(m.group(1)), m.group(2)))
    out = []
    for k, (i, lvl, title) in enumerate(heads):
        j = next((hi for hi, hl, _ in heads[k + 1:] if hl <= lvl), len(lines))
        out.append((lvl, title, "\n".join(lines[i + 1:j])))
    return out


def clean_wikitext(t):
    t = re.sub(r"<ref[^>]*/>|<ref[^>]*>.*?</ref>", "", t, flags=re.S)
    prev = None
    while prev != t:
        prev = t
        t = re.sub(r"\{\{[^{}]*\}\}", "", t)
    t = re.sub(r"\[\[(?:Файл|File|Изображение|Категория|Category):[^\]]*\]\]", "", t)
    t = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", t)
    t = t.replace("'''", "").replace("''", "")
    t = re.sub(r"<[^>]+>", " ", t)
    t = re.sub(r"\s+", " ", t)
    return t.strip()


def infobox_field(wikitext, names):
    for name in names:
        m = re.search(r"\|\s*" + re.escape(name) + r"\s*=\s*([^\n|}]*)", wikitext, re.I)
        if m:
            return clean_wikitext(m.group(1))
    return ""


WIKI_YEAR_PAGES = [
    {"page": "2026 год в кино", "months": ("Октябрь — декабрь",)},
    {"page": "2027 год в кино", "months": None},  # None = все разделы по месяцам 2027 года
]
WIKI_EXCLUDE = ("неподтверждённ", "награды", "примечания", "кассов", "статистик")


def wiki_film_titles():
    titles = []
    for yp in WIKI_YEAR_PAGES:
        try:
            data = wiki_api({"action": "parse", "page": yp["page"], "prop": "wikitext"})
            wt = data.get("parse", {}).get("wikitext", {}).get("*", "")
        except Exception as e:
            print(f"Wiki year page error {yp['page']}: {e}")
            stat_src(f"Википедия: {yp['page']}", "wiki", "error", err=str(e)[:150])
            continue
        found = []
        for lvl, head, body in wiki_sections(wt):
            if WIKI_LIST_HEADING.lower() not in head.lower():
                continue
            subs = [(h, b) for l2, h, b in wiki_sections(body) if l2 >= 3] or [("", body)]
            for sh, sb in subs:
                if any(x in sh.lower() for x in WIKI_EXCLUDE):
                    continue
                if yp["months"] and not any(m.lower() in sh.lower() for m in yp["months"]):
                    continue
                for line in sb.split("\n"):
                    if line.startswith(("|", "*", "!", "#")):
                        m = re.search(r"\[\[([^\]|#]+)", line)
                        if m and ":" not in m.group(1):
                            t = m.group(1).strip()
                            if t not in found:
                                found.append(t)
        stat_src(f"Википедия: {yp['page']}", "wiki", "ok", got=len(found))
        print(f"Wiki {yp['page']}: найдено {len(found)}")
        for t in found:
            if t not in titles:
                titles.append(t)
    return titles


def wiki_film_page(title):
    data = wiki_api({"action": "parse", "page": title, "prop": "wikitext"})
    wt = data.get("parse", {}).get("wikitext", {}).get("*", "")
    if not wt:
        return None
    plot = ""
    for lvl, head, body in wiki_sections(wt):
        if "сюжет" in head.lower():
            plot = clean_wikitext(body)
            break
    if len(plot) > 3000:
        cut = plot[:3000]
        plot = cut[:cut.rfind(". ") + 1] if ". " in cut else cut
    release = infobox_field(wt, ("дата выхода", "премьера"))
    if not release:
        ym = re.search(r"(19|20)\d{2}", wt)
        release = ym.group(0) if ym else ""
    return {"plot": plot, "country": infobox_field(wt, ("страна",)), "release": release}


def wiki_plot_summary(title, plot):
    prompt = (
        f"Ниже сюжет фильма «{title}» из Википедии. Сократи его до 5–7 предложений на русском языке своими словами. "
        "Не добавляй фактов, которых нет в тексте, и не копируй фразы дословно. "
        "Верни строго JSON: {\"summary\": \"текст сюжета\"}.\n\n" + plot
    )
    res = call_gemini(prompt, LITE_MODELS)
    if isinstance(res, dict) and str(res.get("summary") or "").strip():
        return str(res["summary"]).strip()
    return ""


def wiki_thumb(title):
    data = wiki_api({"action": "query", "titles": title, "prop": "pageimages", "pithumbsize": 600})
    for p in data.get("query", {}).get("pages", {}).values():
        return p.get("thumbnail", {}).get("source", "")
    return ""


def fetch_wiki_films_items(existing_items):
    kept = [it for it in existing_items if it.get("type") == "wikifilm"]
    known = {it.get("source_url") for it in kept}
    try:
        titles = wiki_film_titles()
    except Exception as e:
        print(f"Wiki list error: {e}")
        stat_src("Википедия: 2026 год в кино", "wiki", "error", err=str(e)[:150])
        return kept
    stat_src("Википедия: 2026 год в кино", "wiki", "ok", got=len(titles))
    print(f"Wiki films listed: {len(titles)}")
    processed = 0
    for title in titles:
        if processed >= WIKI_FILM_LIMIT:
            break
        url = "https://ru.wikipedia.org/wiki/" + urllib.parse.quote(title.replace(" ", "_"))
        if url in known:
            continue
        known.add(url)
        processed += 1
        try:
            info = wiki_film_page(title)
        except Exception as e:
            print(f"  wiki film error {title}: {e}")
            continue
        if not info or not info["plot"]:
            print(f"  wiki skip (нет раздела Сюжет): {title}")
            continue
        plot_text = info["plot"]
        if len(plot_text) > WIKI_PLOT_SHORT and model_budget_ok(LITE_CAT_KEY):
            spend_model(LITE_CAT_KEY)
            summary = wiki_plot_summary(title, plot_text)
            if summary:
                plot_text = summary
                print(f"  wiki plot summarized: {title}")
        try:
            image = wiki_thumb(title)
        except Exception:
            image = ""
        is_ru = "россия" in info["country"].lower()
        bullets = []
        if info["release"]:
            bullets.append({"title": "Дата выхода", "text": info["release"]})
        bullets.append({"title": "Страна", "text": info["country"] or "не указано"})
        kept.append({
            "id": "wikifilm_" + hashlib.md5(url.encode("utf-8")).hexdigest()[:12],
            "type": "wikifilm", "category": "films_ru" if is_ru else "films_world",
            "title": title, "date": datetime.now(MSK).strftime("%d.%m.%Y"),
            "intro": plot_text, "bullets": bullets,
            "source_url": url, "source_name": "Википедия", "image": image,
        })
        print(f"  wiki OK [{'Россия' if is_ru else 'мир'}]: {title}")
    print(f"Wiki films kept: {len(kept)}")
    return kept


# ID каналов (из их страниц). RSS по ID работает без API и квоты.
TOOL_VIDEO_CHANNELS = {
    "@geekatplay-ru": "UCzUdmVSghI1WXwOKD-vRRaQ",
    "@smartvisionwilliam": "UCwtgtjXNm6zBJxsebrwEiPw",
    "@SmartPoly": "UCp1e34nrTQqVXkNU5ekH9CQ",
    "@AyiTheDeer": "UCo2q87E0HlAweBEnhkAKjRw",
    "@syntxai": "UCmxeYVU2qMS-w5G3QQpQ1tA",
    "@StableDiff": "UCZ27fIfsyzgBtaH0SVFvpEA",
    "@cryptotimurka": "UCUl0hL8LbcRMhnLNaNVMYUg",
    "@neuropros": "UCRdFU98_6_SVmtSfhPaKDKw",
    "@psMasterRu": "UCL9qmgOJwczxpMmtgKwDDeA",
    "@АИшник": "UCFOXt5OtaQkuk0BAF3_JMWA",
    "@ComfyUIworkflows": "UCENpHj4RqKfxaAGbiDp0QAA",
    "@Borodatt": "UC9_2gykq8bgbaPbZxwyXvSA",
    "@KirA-ComfyUI": "UC4N4q2afYPayTthoQdYPQtA",
    "@SeTkaProject": "UC0GJ7Hs4YqH4wk8PPahMdRw",
}


def resolve_handle_id(handle):
    """ID канала по @нику через официальный API YouTube (channels.list, forHandle)."""
    if not YOUTUBE_API_KEY:
        return None
    try:
        q = urllib.parse.quote(handle)
        data = json.loads(http_get(
            f"https://www.googleapis.com/youtube/v3/channels?part=id&forHandle={q}&key={YOUTUBE_API_KEY}",
            timeout=10))
        items = data.get("items", [])
        return items[0]["id"] if items else None
    except Exception as e:
        print(f"YouTube handle error {handle}: {e}")
        return None


def fetch_tool_videos(existing_items):
    """Новые видео каналов по ленте YouTube (Atom). Только название и видео, без пересказа."""
    kept = [it for it in existing_items if it.get("type") == "video"]
    known = {it["id"] for it in kept}
    ns = {"atom": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015"}
    for handle, known_id in TOOL_VIDEO_CHANNELS.items():
        cid = known_id or resolve_handle_id(handle)
        if not cid:
            print(f"  video: канал не найден {handle}")
            stat_src(f"Видео: {handle}", "video", "error", err="канал не найден")
            continue
        try:
            root = ET.fromstring(http_get_bytes(f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}", timeout=12))
        except Exception as e:
            stat_src(f"Видео: {handle}", "video", "error", err=str(e)[:150])
            continue
        entries = root.findall("atom:entry", ns)
        stat_src(f"Видео: {handle}", "video", "ok", got=len(entries))
        for entry in entries:
            vid_el = entry.find("yt:videoId", ns)
            if vid_el is None or not vid_el.text:
                continue
            vid = vid_el.text.strip()
            vid_id = "video_" + vid
            if vid_id in known or vid_id in DELETED_IDS:
                continue
            known.add(vid_id)
            title = (entry.findtext("atom:title", default="", namespaces=ns) or "").strip()
            pub = (entry.findtext("atom:published", default="", namespaces=ns) or "")[:10]
            try:
                date = datetime.strptime(pub, "%Y-%m-%d").strftime("%d.%m.%Y")
            except Exception:
                date = datetime.now(MSK).strftime("%d.%m.%Y")
            author = (entry.findtext("atom:author/atom:name", default="", namespaces=ns) or "").strip()
            kept.append({
                "id": vid_id, "type": "video", "category": "video",
                "title": title, "date": date, "channel": author or handle,
                "video_id": vid, "thumbnail": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
                "url": f"https://www.youtube.com/watch?v={vid}", "intro": "", "bullets": [],
            })
    print(f"Video items: {len(kept)}")
    return kept


def run_archive_only():
    print("Режим: только архив тестов")
    load_gemini_budget(ARCHIVE_FILE, NEWS_FILE)
    sync = load_sync_state()
    DELETED_IDS.update(sync["deleted_ids"])
    DELETED_URLS.update(sync["deleted_urls"])

    reviews = [r for r in load_archive_reviews() if review_id(r.get("model", "")) not in DELETED_IDS]
    archive_models = sync["archive_models"]
    archive_ids = {m["id"] for m in archive_models}
    reviews = [r for r in reviews if r.get("model_id") in archive_ids]
    have = {r.get("model_id") for r in reviews}
    for m in archive_models:
        name = str(m.get("name", "")).strip()
        version = str(m.get("version", "")).strip()
        display = f"{name} {version}".strip()
        if not name or m["id"] in have or review_id(display) in DELETED_IDS:
            continue
        reviews.append({
            "id": review_id(display), "model": display, "search": name, "source": "archive",
            "model_id": m["id"], "announce_url": "", "announce_title": "", "announce_date": "",
            "observe_until": "", "status": "архив", "last_checked": None,
            "seen_urls": [], "pending": [], "checks": [],
        })
        print(f"Archive model added: {display}")

    try:
        update_reviews(reviews, only_archive=True, max_calls=ARCHIVE_NIGHT_CALLS, max_candidates=150)
    except Exception as e:
        print(f"Archive step failed: {e}")
    reviews = [r for r in reviews if review_id(r.get("model", "")) not in DELETED_IDS]

    run_hist = append_run_history(ARCHIVE_FILE)
    output = {
        "updated_at": datetime.now(MSK).strftime("%d.%m.%Y %H:%M МСК"),
        "reviews": reviews,
        "run_history": run_hist,
        "gemini_budget": {"date": _gemini_state["date"], "used": _gemini_state["used"], "limits": GEMINI_MODEL_LIMITS},
    }
    with open(ARCHIVE_FILE, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    print(f"Archive run done, calls spent today: {_gemini_state['used']}")


def main():
    reset_run_stats()
    if RUN_MODE == "archive":
        run_archive_only()
        return
    existing_items = load_existing_news()
    load_gemini_budget(NEWS_FILE, ARCHIVE_FILE)
    rss_feeds, yt_channels = load_sources()
    sync = load_sync_state()
    DELETED_IDS.update(sync["deleted_ids"])
    DELETED_URLS.update(sync["deleted_urls"])
    fav_ids = sync["fav_ids"]
    FAV_IDS.update(fav_ids)

    # Лента ведётся с сегодняшнего дня (03.12.2026). Старые записи отбрасываются,
    # а каждый запуск (07:00 и 15:00 МСК) добавляет только новые новости.
    MSK = timezone(timedelta(hours=3))
    FEED_START_DT = datetime(2026, 11, 3, tzinfo=MSK)
    MAX_NEWS_AGE_DAYS = 3
    cutoff = max(FEED_START_DT, datetime.now(timezone.utc) - timedelta(days=NEWS_LOOKBACK_DAYS))

    def is_from_feed_start(date_str):
        try:
            return datetime.strptime(date_str, "%d.%m.%Y").replace(tzinfo=MSK) >= FEED_START_DT
        except Exception:
            return False

    # Уже собранные новости сохраняем и не пересобираем
    existing_news = [it for it in existing_items if it.get("type") == "news" and it.get("id") not in DELETED_IDS and (it.get("id") in fav_ids or is_from_feed_start(it.get("date", "")))]
    known_urls = set()
    for it in existing_news:
        known_urls.add(it.get("source_url", ""))
        for b in it.get("bullets", []):
            known_urls.add(b.get("source_url", ""))

    raw_news = fetch_rss_items(rss_feeds)
    raw_news.extend(fetch_comfyui_wiki())
    raw_news.extend(fetch_bankinform())
    print(f"RSS raw items: {len(raw_news)}")
    RUN_STATS["news"]["raw"] = len(raw_news)
    raw_news = [it for it in raw_news if it.get("pub_dt") and it["pub_dt"] >= cutoff and it["url"] not in known_urls and it["url"] not in DELETED_URLS]
    print(f"New items to summarize: {len(raw_news)}")
    by_src = {}
    for it_ in raw_news:
        by_src[it_.get("source", "?")] = by_src.get(it_.get("source", "?"), 0) + 1
    RUN_STATS["news"]["new_by_source"] = by_src

    new_cards = filter_and_summarize_news(raw_news) if raw_news else []
    print(f"New cards: {len(new_cards)}")
    RUN_STATS["news"]["cards"] = len(new_cards)

    news_cards = []
    seen_src = set()
    for c in [x for x in existing_news + new_cards if x.get("id") not in DELETED_IDS or x.get("id") in fav_ids]:
        key = c.get("source_url", "")
        if key and key in seen_src:
            continue
        seen_src.add(key)
        news_cards.append(c)
    print(f"News cards total: {len(news_cards)}")

    yt_cards = fetch_youtube_videos(yt_channels, existing_items) if YOUTUBE_ENABLED else []

    fresh_yt_ids = {v["videoId"] for v in yt_cards if v.get("videoId")}
    preserved_yt = []
    seen_preserved = set()
    old_yt = [it for it in existing_items if it.get("type") == "youtube"] if YOUTUBE_ENABLED else []
    # Сначала ролики, уже загруженные на Яндекс Диск, затем остальные
    old_yt.sort(key=lambda it: 0 if it.get("yadisk_url") else 1)
    for it in old_yt:
        vid = extract_video_id(it)
        if not vid or vid in fresh_yt_ids or vid in seen_preserved:
            continue
        copy_it = dict(it)
        copy_it["videoId"] = vid
        preserved_yt.append(copy_it)
        seen_preserved.add(vid)
        if len(preserved_yt) >= 40:
            break

    dev_items = fetch_github_dev(existing_items)
    lite_items = fetch_lite_items(existing_items)
    wiki_items = fetch_wiki_films_items(existing_items)
    video_items = fetch_tool_videos(existing_items)
    all_items = news_cards + yt_cards + preserved_yt + dev_items + lite_items + wiki_items + video_items

    # ✓ удаляет запись полностью; ★ (избранное) сохраняется
    kept = []
    for it in all_items:
        if it.get("id") in DELETED_IDS and it.get("id") not in fav_ids:
            if it.get("type") == "youtube" and it.get("yadisk_url") and DELETE_YADISK_ON_HIDE:
                delete_yadisk_video(extract_video_id(it))
            continue
        kept.append(it)
    all_items = kept

    def date_sort_key(it):
        try:
            return datetime.strptime(it.get("date", ""), "%d.%m.%Y")
        except Exception:
            return datetime.min

    # Хронологический порядок: от сегодняшних записей к более ранним
    all_items.sort(key=date_sort_key, reverse=True)
    updated_at = datetime.now(timezone(timedelta(hours=3))).strftime("%d.%m.%Y %H:%M МСК")

    keep_legacy = not os.path.exists(ARCHIVE_FILE)
    reviews = [r for r in load_reviews(NEWS_FILE) if r.get("source") != "archive" and review_id(r.get("model", "")) not in DELETED_IDS]
    legacy = [r for r in load_reviews(NEWS_FILE) if r.get("source") == "archive"] if keep_legacy else []
    add_tracked_models(news_cards, reviews)

    try:
        update_reviews(reviews)
    except Exception as e:
        print(f"Reviews step failed: {e}")
    reviews = [r for r in reviews if review_id(r.get("model", "")) not in DELETED_IDS]

    run_hist = append_run_history(NEWS_FILE)
    source_health = sources_health(run_hist)
    print_health(source_health)
    output = {
        "updated_at": updated_at,
        "items": all_items,
        "run_history": run_hist,
        "source_health": source_health,
        "reviews": reviews + legacy,
        "gemini_budget": {"date": _gemini_state["date"], "used": _gemini_state["used"], "limits": GEMINI_MODEL_LIMITS}
    }
    with open(NEWS_FILE, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

    print(f"Done! Saved {len(all_items)} items to {NEWS_FILE}")


if __name__ == "__main__":
    main()

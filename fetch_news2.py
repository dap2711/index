import json
import os
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
YOUTUBE_API_KEY = os.environ.get("YOUTUBE_API_KEY", "").strip()

SOURCES_FILE = "sources2.json"
OUTPUT_FILE = "news2.json"

BAD_IMAGE_SUBSTRINGS = [
    "lh3.googleusercontent.com",
    "news.google.com",
    "gstatic.com",
    "google.com/images",
    "favicon",
    "logo",
    "icon",
    "avatar",
    "placeholder",
    "default",
    "1x1",
    "pixel"
]

def encode_url(url):
    if not url or not isinstance(url, str):
        return ""
    url = url.strip()
    parts = urllib.parse.urlsplit(url)
    path = urllib.parse.quote(parts.path, safe="/:@!$&'()*+,;=-._~")
    query = urllib.parse.quote(parts.query, safe="=&?/:@!$'()*+,;-._~")
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, query, parts.fragment))

def fetch_url(url, timeout=15):
    safe_url = encode_url(url)
    req = urllib.request.Request(
        safe_url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36",
            "Accept": "application/rss+xml, application/xml, text/xml, text/html, */*"
        }
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()

def load_sources():
    if not os.path.exists(SOURCES_FILE):
        print(f"Файл {SOURCES_FILE} не найден.")
        return {}, [], [], []
    with open(SOURCES_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)

    rss_list = []
    yt_list = []
    companies = []

    if isinstance(data, dict):
        companies = data.get("companies", []) or data.get("keywords", []) or []
        for k in ["rss", "rss_feeds", "feeds", "sources"]:
            val = data.get(k)
            if isinstance(val, list):
                for item in val:
                    if isinstance(item, str):
                        rss_list.append({"name": item, "url": item})
                    elif isinstance(item, dict) and item.get("url"):
                        rss_list.append({"name": item.get("name", item["url"]), "url": item["url"]})
        for k in ["youtube", "youtube_channels", "channels"]:
            val = data.get(k)
            if isinstance(val, list):
                yt_list.extend(val)
    elif isinstance(data, list):
        for item in data:
            if isinstance(item, str):
                if "youtube.com" in item or item.startswith("@") or item.startswith("UC"):
                    yt_list.append(item)
                else:
                    rss_list.append({"name": item, "url": item})
            elif isinstance(item, dict):
                t = str(item.get("type", "")).lower()
                u = item.get("url", "")
                if t == "youtube" or "youtube.com" in u or item.get("channel_id") or item.get("handle"):
                    yt_list.append(item)
                elif u:
                    rss_list.append({"name": item.get("name", u), "url": u})

    return data, rss_list, yt_list, companies

def is_valid_image(img_url):
    if not img_url or not isinstance(img_url, str):
        return False
    low = img_url.lower().strip()
    if not low.startswith("http"):
        return False
    if low.endswith(".svg") or low.endswith(".ico"):
        return False
    for bad in BAD_IMAGE_SUBSTRINGS:
        if bad in low:
            return False
    return True

def extract_og_image(article_url):
    if not article_url or "news.google.com" in article_url:
        return ""
    try:
        raw = fetch_url(article_url, timeout=8)
        html = raw.decode("utf-8", errors="ignore")[:40000]
        m = re.search(r'<meta[^>]+property=["']og:image["'][^>]+content=["']([^"']+)["']', html, re.I)
        if not m:
            m = re.search(r'<meta[^>]+content=["']([^"']+)["'][^>]+property=["']og:image["']', html, re.I)
        if m:
            candidate = m.group(1).strip()
            if is_valid_image(candidate):
                return candidate
    except Exception:
        pass
    return ""

def parse_rss_feeds(rss_list):
    entries = []
    now_ts = time.time()
    max_age = 5 * 86400

    for feed in rss_list:
        name = feed.get("name", "RSS")
        url = feed.get("url", "")
        if not url:
            continue
        try:
            raw = fetch_url(url, timeout=15)
            root = ET.fromstring(raw)
            items = root.findall(".//item")
            if not items:
                items = root.findall(".//{http://www.w3.org/2005/Atom}entry")

            for item in items[:25]:
                title_el = item.find("title")
                if title_el is None:
                    title_el = item.find("{http://www.w3.org/2005/Atom}title")
                title = (title_el.text or "").strip() if title_el is not None else ""

                link_el = item.find("link")
                link = ""
                if link_el is not None:
                    link = (link_el.text or link_el.attrib.get("href", "")).strip()
                if not link:
                    atom_link = item.find("{http://www.w3.org/2005/Atom}link")
                    if atom_link is not None:
                        link = atom_link.attrib.get("href", "").strip()

                desc_el = item.find("description")
                if desc_el is None:
                    desc_el = item.find("{http://www.w3.org/2005/Atom}summary")
                desc = (desc_el.text or "").strip() if desc_el is not None else ""
                desc = re.sub(r"<[^>]+>", " ", desc)
                desc = re.sub(r"\s+", " ", desc).strip()[:600]

                pub_el = item.find("pubDate")
                if pub_el is None:
                    pub_el = item.find("{http://www.w3.org/2005/Atom}published")
                if pub_el is None:
                    pub_el = item.find("{http://www.w3.org/2005/Atom}updated")
                pub_str = (pub_el.text or "").strip() if pub_el is not None else ""

                ts = now_ts
                date_formatted = datetime.now(timezone.utc).strftime("%d.%m.%Y")
                if pub_str:
                    for fmt in [
                        "%a, %d %b %Y %H:%M:%S %z",
                        "%a, %d %b %Y %H:%M:%S GMT",
                        "%Y-%m-%dT%H:%M:%SZ",
                        "%Y-%m-%dT%H:%M:%S%z"
                    ]:
                        try:
                            dt = datetime.strptime(pub_str, fmt)
                            if dt.tzinfo is None:
                                dt = dt.replace(tzinfo=timezone.utc)
                            ts = dt.timestamp()
                            date_formatted = dt.strftime("%d.%m.%Y")
                            break
                        except Exception:
                            pass

                if (now_ts - ts) > max_age:
                    continue

                img = ""
                for child in item:
                    tag = child.tag.lower()
                    if "thumbnail" in tag or "content" in tag or "enclosure" in tag:
                        cand = child.attrib.get("url", "")
                        if is_valid_image(cand):
                            img = cand
                            break

                src_el = item.find("source")
                real_source = (src_el.text or "").strip() if src_el is not None and src_el.text else name

                if title and link:
                    entries.append({
                        "title": title,
                        "url": link,
                        "description": desc,
                        "source": real_source,
                        "date": date_formatted,
                        "timestamp": int(ts),
                        "image": img
                    })
        except Exception as e:
            print(f"Ошибка RSS ({name}): {e}")

    print(f"Собрано сырых записей: {len(entries)}")
    return entries

def call_gemini(entries, companies):
    if not GEMINI_API_KEY or not entries:
        return []

    compact_items = []
    for idx, e in enumerate(entries[:90]):
        compact_items.append({
            "idx": idx,
            "title": e["title"],
            "source": e["source"],
            "date": e["date"],
            "url": e["url"],
            "desc": e["description"][:350]
        })

    comp_hint = ", ".join([str(c) for c in companies[:40]]) if companies else "Яндекс, Сбер, VK, Google, Apple, Microsoft, OpenAI, Meta, Anthropic, NVIDIA, xAI, Huawei, Xiaomi, Alibaba, Qwen, Baidu, ByteDance, DeepSeek"

    prompt = (
        "Ты технический редактор. Из переданного списка новостей отбери ТОЛЬКО реальные технологические релизы: "
        "выход или обновление ИИ-моделей, нейросетей, нового софта, ОС, API, смартфонов, ПК и гаджетов "
        f"(в приоритете компании: {comp_hint}). "
        "Игнорируй финансы, акции, суды, слухи, скидки и корпоративные сплетни. "
        "Если несколько записей рассказывают об одном событии — объедини их в одну новость. "
        "Верни СТРОГО валидный JSON-массив объектов. Каждый объект должен иметь поля:\n"
        "- title: заголовок на русском языке (без даты в скобках)\n"
        "- date: дата в формате ДД.ММ.ГГГГ\n"
        "- intro: вводный абзац на русском (1-2 предложения о сути события)\n"
        "- source_name: название главного источника\n"
        "- source_url: URL главного источника\n"
        "- bullets: массив из 2-4 объектов с полями: label (жирный подзаголовок пункта, например 'Технические детали'), "
        "text (подробные факты и цифры на русском), source_name (источник пункта), source_url (ссылка на источник пункта)\n"
        "- ref_idx: индекс (idx) главной исходной записи из списка\n\n"
        f"Входные новости:\n{json.dumps(compact_items, ensure_ascii=False)}"
    )

    models = ["gemini-3.1-flash-lite", "gemini-2.5-flash-lite", "gemini-2.5-flash"]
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
            req = urllib.request.Request(
                api_url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST"
            )
            with urllib.request.urlopen(req, timeout=45) as resp:
                res_data = json.loads(resp.read().decode("utf-8"))
            text = res_data["candidates"][0]["content"]["parts"][0]["text"].strip()
            text = re.sub(r"^```json\s*|\s*```$", "", text)
            parsed = json.loads(text)
            if isinstance(parsed, dict) and "items" in parsed:
                parsed = parsed["items"]
            if not isinstance(parsed, list):
                continue

            results = []
            for i, item in enumerate(parsed):
                ref_idx = item.get("ref_idx")
                orig = entries[ref_idx] if isinstance(ref_idx, int) and 0 <= ref_idx < len(entries) else {}
                src_url = item.get("source_url") or orig.get("url", "")
                img = orig.get("image", "")
                if not img and src_url:
                    img = extract_og_image(src_url)
                if not is_valid_image(img):
                    img = ""

                results.append({
                    "id": f"ai_{int(time.time())}_{i}",
                    "type": "ai",
                    "title": item.get("title", orig.get("title", "Без названия")),
                    "date": item.get("date", orig.get("date", datetime.now(timezone.utc).strftime("%d.%m.%Y"))),
                    "timestamp": orig.get("timestamp", int(time.time()) - i * 60),
                    "intro": item.get("intro", ""),
                    "source": item.get("source_name", orig.get("source", "Источник")),
                    "url": src_url,
                    "bullets": item.get("bullets", []),
                    "image": img
                })
            print(f"Успешно обработано моделью {model}: {len(results)} новостей.")
            return results
        except Exception as e:
            print(f"Модель {model} не ответила: {e}")

    return []

def resolve_channel_id(ch_entry):
    if isinstance(ch_entry, dict):
        cid = ch_entry.get("channel_id") or ch_entry.get("id") or ""
        if str(cid).startswith("UC"):
            return str(cid).strip()
        query = ch_entry.get("handle") or ch_entry.get("name") or ch_entry.get("url") or ""
    else:
        s = str(ch_entry).strip()
        if s.startswith("UC") and len(s) >= 20:
            return s
        query = s

    if not query or not YOUTUBE_API_KEY:
        return ""

    q_clean = query.replace("https://www.youtube.com/", "").replace("https://youtube.com/", "").strip("/")
    try:
        search_url = (
            "https://www.googleapis.com/youtube/v3/search"
            f"?part=snippet&type=channel&maxResults=1&q={urllib.parse.quote(q_clean)}&key={YOUTUBE_API_KEY}"
        )
        raw = fetch_url(search_url, timeout=12)
        data = json.loads(raw.decode("utf-8"))
        items = data.get("items", [])
        if items:
            return items[0]["snippet"]["channelId"]
    except Exception:
        pass
    return ""

def fetch_youtube_videos(raw_data, yt_list):
    videos = []
    now_ts = time.time()
    max_age = 5 * 86400
    updated_ids = False

    for ch in yt_list:
        cid = resolve_channel_id(ch)
        if not cid:
            continue
        if isinstance(ch, dict) and not ch.get("channel_id"):
            ch["channel_id"] = cid
            updated_ids = True

        rss_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}"
        try:
            raw = fetch_url(rss_url, timeout=12)
            root = ET.fromstring(raw)
            ns = {
                "atom": "http://www.w3.org/2005/Atom",
                "yt": "http://www.youtube.com/xml/schemas/2015",
                "media": "http://search.yahoo.com/mrss/"
            }
            author_el = root.find("atom:author/atom:name", ns)
            ch_name = author_el.text.strip() if author_el is not None and author_el.text else (
                ch.get("name", "YouTube") if isinstance(ch, dict) else "YouTube"
            )

            for entry in root.findall("atom:entry", ns)[:3]:
                vid_el = entry.find("yt:videoId", ns)
                title_el = entry.find("atom:title", ns)
                pub_el = entry.find("atom:published", ns)
                if vid_el is None or title_el is None:
                    continue
                vid = (vid_el.text or "").strip()
                title = (title_el.text or "").strip()
                pub_str = (pub_el.text or "").strip() if pub_el is not None else ""

                ts = now_ts
                date_fmt = datetime.now(timezone.utc).strftime("%d.%m.%Y")
                if pub_str:
                    try:
                        dt = datetime.fromisoformat(pub_str.replace("Z", "+00:00"))
                        ts = dt.timestamp()
                        date_fmt = dt.strftime("%d.%m.%Y")
                    except Exception:
                        pass

                if (now_ts - ts) > max_age:
                    continue

                videos.append({
                    "id": f"yt_{vid}",
                    "type": "youtube",
                    "videoId": vid,
                    "title": title,
                    "source": ch_name,
                    "date": date_fmt,
                    "timestamp": int(ts),
                    "url": f"https://www.youtube.com/watch?v={vid}",
                    "image": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
                })
        except Exception:
            pass

    if updated_ids and isinstance(raw_data, dict):
        try:
            with open(SOURCES_FILE, "w", encoding="utf-8") as f:
                json.dump(raw_data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    print(f"Собрано видео YouTube: {len(videos)}")
    return videos

def main():
    print("1. Сбор RSS-новостей...")
    raw_data, rss_list, yt_list, companies = load_sources()
    entries = parse_rss_feeds(rss_list)

    print("2. Обработка через Gemini...")
    ai_news = call_gemini(entries, companies)

    print("3. Сбор роликов YouTube...")
    yt_videos = fetch_youtube_videos(raw_data, yt_list)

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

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

OUTPUT_FILE = "news2.json"
SOURCES_FILE = "sources2.json"

ALLOWED_COMPANIES = [
    "яндекс", "yandex", "сбер", "sber", "gigachat", "kandinsky", "vk", "вк", "маруся",
    "т-банк", "t-bank", "тинькофф", "касперск", "kaspersky", "аквариус", "yadro", "fplus",
    "google", "gemini", "gemma", "android", "pixel", "apple", "ios", "macos", "iphone",
    "microsoft", "copilot", "windows", "openai", "gpt", "chatgpt", "sora", "meta", "llama",
    "anthropic", "claude", "amazon", "aws", "nvidia", "cuda", "xai", "grok", "hp", "dell",
    "huawei", "harmonyos", "xiaomi", "redmi", "poco", "hyperos", "alibaba", "qwen",
    "baidu", "ernie", "bytedance", "doubao", "tiktok", "tencent", "hunyuan", "deepseek",
    "lenovo", "motorola", "honor", "oppo", "vivo", "zhipu", "glm", "moonshot", "kimi",
    "epic games", "unreal", "ue5", "metahuman"
]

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
    "1x1",
    "pixel"
]

GENERIC_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
}

def encode_url(url):
    parts = urllib.parse.urlsplit(url)
    path = urllib.parse.quote(parts.path, safe="/%")
    query = urllib.parse.quote(parts.query, safe="=&+%")
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, query, parts.fragment))

def http_get(url, timeout=15):
    req = urllib.request.Request(encode_url(url), headers=GENERIC_HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        final_url = resp.geturl()
        raw = resp.read()
        charset = resp.headers.get_content_charset() or "utf-8"
        try:
            text = raw.decode(charset, errors="replace")
        except Exception:
            text = raw.decode("utf-8", errors="replace")
        return text, final_url

def is_valid_image(img_url):
    if not img_url or not img_url.startswith("http"):
        return False
    low = img_url.lower()
    for bad in BAD_IMAGE_PATTERNS:
        if bad in low:
            return False
    return True

def extract_article_content(url):
    text_body = ""
    image_url = ""
    final_url = url
    try:
        html, final_url = http_get(url, timeout=12)
        m_img = re.search(r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']', html, re.I)
        if not m_img:
            m_img = re.search(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']', html, re.I)
        if m_img:
            cand = m_img.group(1).strip()
            if is_valid_image(cand):
                image_url = cand

        clean = re.sub(r'<(script|style|nav|header|footer|aside|noscript)[^>]*>.*?</\1>', ' ', html, flags=re.I | re.S)
        paragraphs = re.findall(r'<p[^>]*>(.*?)</p>', clean, flags=re.I | re.S)
        cleaned_p = []
        for p in paragraphs:
            t = re.sub(r'<[^>]+>', ' ', p)
            t = re.sub(r'\s+', ' ', t).strip()
            if len(t) > 40:
                cleaned_p.append(t)
        text_body = "\n".join(cleaned_p)[:5500]
    except Exception:
        pass

    if len(text_body) < 350:
        try:
            jina_url = "https://r.jina.ai/" + final_url
            jina_text, _ = http_get(jina_url, timeout=14)
            lines = [ln.strip() for ln in jina_text.splitlines() if len(ln.strip()) > 35 and not ln.strip().startswith(("![", "[!", "http"))]
            joined = "\n".join(lines)[:5500]
            if len(joined) > len(text_body):
                text_body = joined
        except Exception:
            pass

    return text_body, image_url, final_url

def parse_date_ddmmyyyy(date_str):
    if not date_str:
        return datetime.now(timezone.utc).strftime("%d.%m.%Y"), datetime.now(timezone.utc)
    try:
        dt = parsedate_to_datetime(date_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.strftime("%d.%m.%Y"), dt
    except Exception:
        pass
    try:
        clean_s = date_str.replace("Z", "+00:00")
        dt = datetime.fromisoformat(clean_s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.strftime("%d.%m.%Y"), dt
    except Exception:
        now = datetime.now(timezone.utc)
        return now.strftime("%d.%m.%Y"), now

def load_sources():
    default_rss = [
        {"name": "Google News AI", "url": "https://news.google.com/rss/search?q=OpenAI+OR+Gemini+OR+Claude+OR+DeepSeek+OR+Qwen+OR+NVIDIA+AI+release&hl=en-US&gl=US&ceid=US:en"},
        {"name": "Google News Tech RU", "url": "https://news.google.com/rss/search?q=Яндекс+ИИ+OR+GigaChat+OR+нейросеть+OR+релиз&hl=ru&gl=RU&ceid=RU:ru"},
        {"name": "Google News Unreal", "url": "https://news.google.com/rss/search?q=Unreal+Engine+5+OR+MetaHuman+release&hl=en-US&gl=US&ceid=US:en"},
        {"name": "Habr AI", "url": "https://habr.com/ru/rss/hub/artificial_intelligence/articles/?fl=ru"},
        {"name": "3DNews Software", "url": "https://3dnews.ru/software/rss/"}
    ]
    default_yt = [
        {"name": "Unreal Engine", "handle": "@UnrealEngine"},
        {"name": "ComfyUI Workflow Blog", "handle": "@ComfyUIworkflows"},
        {"name": "Droider", "handle": "@DroiderRu"},
        {"name": "Wylsacom", "handle": "@Wylsacom"},
        {"name": "808", "handle": "@808media"},
        {"name": "Яндекс", "handle": "@yandex"},
        {"name": "Smart Poly", "handle": "@SmartPoly"},
        {"name": "QWERTY", "handle": "@QWERTYchannel"}
    ]
    if not os.path.exists(SOURCES_FILE):
        return default_rss, default_yt
    try:
        with open(SOURCES_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        rss = data.get("rss") or data.get("rss_feeds") or data.get("feeds") or data.get("sources") or default_rss
        yt = data.get("youtube") or data.get("youtube_channels") or data.get("channels") or default_yt
        has_ue = any("unreal" in str(x).lower() for x in yt)
        if not has_ue:
            yt.append({"name": "Unreal Engine", "handle": "@UnrealEngine"})
        return rss, yt
    except Exception:
        return default_rss, default_yt

def fetch_rss_items(rss_list):
    items = []
    cutoff = datetime.now(timezone.utc) - timedelta(days=5)
    for feed in rss_list:
        url = feed["url"] if isinstance(feed, dict) else str(feed)
        feed_name = feed.get("name", "RSS") if isinstance(feed, dict) else "RSS"
        try:
            xml_text, _ = http_get(url, timeout=14)
            root = ET.fromstring(xml_text)
            for item in root.findall(".//item"):
                title = (item.findtext("title") or "").strip()
                link = (item.findtext("link") or "").strip()
                pub = (item.findtext("pubDate") or "").strip()
                desc = re.sub(r'<[^>]+>', ' ', item.findtext("description") or "")
                desc = re.sub(r'\s+', ' ', desc).strip()
                src_el = item.find("source")
                source_title = (src_el.text.strip() if src_el is not None and src_el.text else feed_name)
                if " - " in title and feed_name.startswith("Google News"):
                    parts = title.rsplit(" - ", 1)
                    title = parts[0].strip()
                    if not source_title or source_title == feed_name:
                        source_title = parts[1].strip()
                ddmmyyyy, dt = parse_date_ddmmyyyy(pub)
                if dt < cutoff:
                    continue
                items.append({
                    "idx": len(items),
                    "title": title,
                    "url": link,
                    "source": source_title,
                    "date": ddmmyyyy,
                    "timestamp": dt.timestamp(),
                    "snippet": desc[:600]
                })
        except Exception as e:
            print(f"RSS skip ({feed_name}): {e}")
    return items

def call_gemini(prompt, models):
    if not GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY not set")
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json"}
    }
    body = json.dumps(payload).encode("utf-8")
    last_err = None
    for model in models:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_API_KEY}"
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                res = json.loads(resp.read().decode("utf-8"))
                txt = res["candidates"][0]["content"]["parts"][0]["text"]
                print(f"Gemini OK: {model}")
                return json.loads(txt)
        except Exception as e:
            print(f"Gemini fallback ({model}): {e}")
            last_err = e
            time.sleep(1)
    raise RuntimeError(f"All Gemini models failed: {last_err}")

def clean_bullet_header(h):
    bad = {"детали", "основное", "суть", "подробности", "информация", "характеристики"}
    s = (h or "").strip().rstrip(":")
    if not s or s.lower() in bad:
        return "Технические параметры и возможности"
    return s

def resolve_yt_channel_id(entry):
    if isinstance(entry, dict) and entry.get("channel_id"):
        return entry["channel_id"], entry.get("name", "YouTube")
    q = entry.get("handle") or entry.get("name") if isinstance(entry, dict) else str(entry)
    name = entry.get("name", q) if isinstance(entry, dict) else q
    if q.startswith("UC") and len(q) >= 20:
        return q, name
    if not YOUTUBE_API_KEY:
        return "", name
    try:
        api_url = f"https://www.googleapis.com/youtube/v3/search?part=snippet&type=channel&maxResults=1&q={urllib.parse.quote(q)}&key={YOUTUBE_API_KEY}"
        txt, _ = http_get(api_url, timeout=10)
        data = json.loads(txt)
        items = data.get("items", [])
        if items:
            cid = items[0]["snippet"]["channelId"]
            ctitle = items[0]["snippet"]["title"]
            return cid, name or ctitle
    except Exception:
        pass
    return "", name

def fetch_youtube_transcript(video_id):
    try:
        watch_html, _ = http_get(f"https://www.youtube.com/watch?v={video_id}", timeout=10)
        m = re.search(r'"captionTracks":(\[.*?\])', watch_html)
        if not m:
            return ""
        tracks = json.loads(m.group(1))
        chosen = None
        for lang in ("ru", "en"):
            for tr in tracks:
                if tr.get("languageCode", "").startswith(lang):
                    chosen = tr.get("baseUrl")
                    break
            if chosen:
                break
        if not chosen and tracks:
            chosen = tracks[0].get("baseUrl")
        if not chosen:
            return ""
        xml_sub, _ = http_get(chosen, timeout=10)
        root = ET.fromstring(xml_sub)
        lines = []
        for el in root.findall(".//text"):
            t = re.sub(r'<[^>]+>', ' ', el.text or "")
            t = re.sub(r'\s+', ' ', t).strip()
            if t:
                lines.append(t)
        return " ".join(lines)[:5000]
    except Exception:
        return ""

def fetch_youtube_videos(yt_list):
    videos = []
    cutoff = datetime.now(timezone.utc) - timedelta(days=5)
    seen_ids = set()
    for ch in yt_list:
        cid, cname = resolve_yt_channel_id(ch)
        if not cid:
            continue
        rss_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}"
        try:
            xml_text, _ = http_get(rss_url, timeout=12)
            root = ET.fromstring(xml_text)
            ns = {"atom": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015", "media": "http://search.yahoo.com/mrss/"}
            for entry in root.findall("atom:entry", ns)[:3]:
                vid = entry.findtext("yt:videoId", default="", namespaces=ns).strip()
                if not vid or vid in seen_ids:
                    continue
                pub = entry.findtext("atom:published", default="", namespaces=ns).strip()
                ddmmyyyy, dt = parse_date_ddmmyyyy(pub)
                if dt < cutoff:
                    continue
                seen_ids.add(vid)
                title = entry.findtext("atom:title", default="", namespaces=ns).strip()
                desc = entry.findtext("media:group/media:description", default="", namespaces=ns).strip()
                transcript = fetch_youtube_transcript(vid)
                raw_text = transcript if len(transcript) > 150 else desc[:3000]
                videos.append({
                    "id": f"yt_{vid}",
                    "type": "youtube",
                    "video_id": vid,
                    "title": title,
                    "channel": cname,
                    "date": ddmmyyyy,
                    "timestamp": dt.timestamp(),
                    "url": f"https://www.youtube.com/watch?v={vid}",
                    "thumbnail": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
                    "raw_text": raw_text,
                    "intro": "",
                    "bullets": []
                })
        except Exception as e:
            print(f"YT skip ({cname}): {e}")
    return videos

def main():
    rss_list, yt_list = load_sources()
    rss_items = fetch_rss_items(rss_list)
    print(f"RSS raw items: {len(rss_items)}")

    ai_cards = []
    if rss_items:
        compact_list = [
            {"idx": it["idx"], "title": it["title"], "source": it["source"], "date": it["date"], "snippet": it["snippet"][:260]}
            for it in rss_items[:90]
        ]
        stage1_prompt = f"""Ты технический редактор. Отбери ТОЛЬКО реальные технологические релизы (новые ИИ-модели, обновления софта, выход устройств, обновления Unreal Engine / 3D) ТОЛЬКО по этим компаниям:
{", ".join(ALLOWED_COMPANIES)}.
Игнорируй акции, суды, слухи и посторонние фирмы. Объедини дубли об одном событии в одну группу.
Верни JSON-объект вида:
{{"groups": [{{"topic": "краткое название релиза", "indices": [0, 4]}}]}}
Список заголовков:
{json.dumps(compact_list, ensure_ascii=False)}"""

        stage1_res = call_gemini(stage1_prompt, ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"])
        groups = stage1_res.get("groups", [])[:12]
        print(f"Selected release groups: {len(groups)}")

        enriched_groups = []
        for g_idx, grp in enumerate(groups):
            idxs = [i for i in grp.get("indices", []) if isinstance(i, int) and 0 <= i < len(rss_items)][:3]
            if not idxs:
                continue
            articles_data = []
            best_image = ""
            newest_ts = 0
            newest_date = ""
            for i in idxs:
                art = rss_items[i]
                full_text, img_url, final_url = extract_article_content(art["url"])
                if not best_image and img_url:
                    best_image = img_url
                if art["timestamp"] >= newest_ts:
                    newest_ts = art["timestamp"]
                    newest_date = art["date"]
                articles_data.append({
                    "source_idx": i,
                    "source_name": art["source"],
                    "url": final_url,
                    "date": art["date"],
                    "text": full_text if len(full_text) > 120 else art["snippet"]
                })
            enriched_groups.append({
                "group_id": g_idx,
                "date": newest_date,
                "timestamp": newest_ts,
                "image": best_image,
                "articles": articles_data
            })

        if enriched_groups:
            stage2_prompt = f"""На основе скачанных полных текстов статей составь сухой инженерный разбор каждого релиза на русском языке.
ПРАВИЛА:
1. Никакой маркетинговой воды, оценочных прилагательных и фраз "по заявлению разработчиков". Только конкретные цифры, версии, параметры, цены и технические факты.
2. Заголовок новости (title) пиши без даты в конце.
3. Вводный абзац (intro) — 2-3 плотных предложения о сути релиза с указанием source_idx главного источника.
4. От 2 до 4 тематических пунктов (bullets). ЗАПРЕЩЕНО называть пункты словами "Детали", "Суть", "Основное", "Подробности". Придумывай конкретные подзаголовки ("Технические характеристики", "Архитектура и производительность", "Интеграция и API", "Цена и доступность"). Каждый пункт — 2-3 предложения с цифрами и source_idx.
5. Не пиши "(источник: ...)" внутри текста — ссылки подставит программа по source_idx.

Верни строго JSON:
{{"news": [{{
  "group_id": 0,
  "title": "Заголовок релиза",
  "intro": "Вводный текст без упоминания источника в скобках",
  "intro_source_idx": 0,
  "bullets": [
    {{"header": "Тематический подзаголовок", "text": "2-3 предложения с точными фактами", "source_idx": 0}}
  ]
}}]}}

Данные статей:
{json.dumps(enriched_groups, ensure_ascii=False)}"""

            stage2_res = call_gemini(stage2_prompt, ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3-flash-preview", "gemini-3.5-flash-lite"])
            grp_map = {g["group_id"]: g for g in enriched_groups}
            for n_item in stage2_res.get("news", []):
                gid = n_item.get("group_id")
                g_info = grp_map.get(gid)
                if not g_info:
                    continue
                s_idx = n_item.get("intro_source_idx")
                src_obj = rss_items[s_idx] if isinstance(s_idx, int) and 0 <= s_idx < len(rss_items) else rss_items[g_info["articles"][0]["source_idx"]]
                clean_bullets = []
                for b in n_item.get("bullets", []):
                    b_idx = b.get("source_idx")
                    b_src = rss_items[b_idx] if isinstance(b_idx, int) and 0 <= b_idx < len(rss_items) else src_obj
                    b_text = re.sub(r'\(источник:.*?\)', '', b.get("text", ""), flags=re.I).strip()
                    clean_bullets.append({
                        "header": clean_bullet_header(b.get("header")),
                        "text": b_text,
                        "source_name": b_src["source"],
                        "source_url": b_src["url"]
                    })
                intro_clean = re.sub(r'\(источник:.*?\)', '', n_item.get("intro", ""), flags=re.I).strip()
                ai_cards.append({
                    "id": f"ai_{gid}_{int(g_info['timestamp'])}",
                    "type": "ai",
                    "title": n_item.get("title", "").strip(),
                    "date": g_info["date"],
                    "timestamp": g_info["timestamp"],
                    "image": g_info["image"],
                    "intro": intro_clean,
                    "source_name": src_obj["source"],
                    "source_url": src_obj["url"],
                    "bullets": clean_bullets
                })

    yt_videos = fetch_youtube_videos(yt_list)
    print(f"YouTube videos fetched: {len(yt_videos)}")

    if yt_videos:
        yt_payload = [
            {"id": v["id"], "title": v["title"], "channel": v["channel"], "text": v["raw_text"][:2200]}
            for v in yt_videos[:15]
        ]
        yt_prompt = f"""На основе субтитров или описания каждого YouTube-ролика сделай краткий технический обзор на русском языке (без воды, только конкретные факты, инструменты, настройки и выводы из видео).
Для каждого ролика верни вводную строку (intro — 1-2 предложения о чём ролик) и 2-3 конкретных пункта (bullets) с тематическими заголовками (без слова "Детали"). Если текста в ролике мало, сделай 1-2 точных пункта по теме.
Верни строго JSON:
{{"videos": [{{"id": "yt_...", "intro": "Краткая суть видео", "bullets": [{{"header": "Ключевая тема", "text": "Конкретные факты из ролика"}}]}}]}}

Ролики:
{json.dumps(yt_payload, ensure_ascii=False)}"""
        try:
            yt_res = call_gemini(yt_prompt, ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite"])
            yt_map = {item["id"]: item for item in yt_res.get("videos", [])}
            for v in yt_videos:
                parsed = yt_map.get(v["id"])
                if parsed:
                    v["intro"] = parsed.get("intro", "").strip()
                    v["bullets"] = [
                        {"header": clean_bullet_header(b.get("header")), "text": b.get("text", "").strip()}
                        for b in parsed.get("bullets", []) if b.get("text")
                    ]
                v.pop("raw_text", None)
        except Exception as e:
            print(f"YT summary fallback: {e}")
            for v in yt_videos:
                v.pop("raw_text", None)

    all_items = ai_cards + yt_videos
    all_items.sort(key=lambda x: x.get("timestamp", 0), reverse=True)

    output = {
        "updated_at": datetime.now(timezone.utc).strftime("%d.%m.%Y %H:%M UTC"),
        "items": all_items
    }
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    print(f"Done! Saved {len(all_items)} items to {OUTPUT_FILE}")

if __name__ == "__main__":
    main()

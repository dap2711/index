import os
import json
import re
import time
from datetime import datetime, timedelta, timezone
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
YOUTUBE_API_KEY = os.environ.get("YOUTUBE_API_KEY", "")
SOURCES_FILE = "sources2.json"
OUTPUT_FILE = "news2.json"

def http_get(url, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="ignore")

def extract_og_image(article_url):
    try:
        html = http_get(article_url, timeout=8)
        m = re.search(r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']', html, re.I)
        if not m:
            m = re.search(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']', html, re.I)
        if m:
            return m.group(1)
    except Exception:
        pass
    return ""

def fetch_rss_items(rss_feeds, hours=28):
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    items = []
    for feed in rss_feeds:
        try:
            xml_text = http_get(feed["url"])
            root = ET.fromstring(xml_text)
            for item in root.findall(".//item")[:25]:
                title = (item.findtext("title") or "").strip()
                link = (item.findtext("link") or "").strip()
                desc = re.sub(r"<[^>]+>", " ", (item.findtext("description") or "")).strip()
                pub = (item.findtext("pubDate") or "").strip()
                img = ""
                enc = item.find("enclosure")
                if enc is not None and "image" in (enc.attrib.get("type") or ""):
                    img = enc.attrib.get("url", "")
                if title and link:
                    items.append({
                        "source": feed["name"],
                        "title": title,
                        "link": link,
                        "description": desc[:500],
                        "pubDate": pub,
                        "image": img
                    })
        except Exception as e:
            print(f"RSS error {feed['name']}: {e}")
    return items

def filter_and_summarize_with_gemini(raw_items, companies):
    if not GEMINI_API_KEY or not raw_items:
        return []
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-3.1-flash-lite-preview:generateContent?key={GEMINI_API_KEY}"
    prompt = f"""Ты — строгий технологический редактор. Проанализируй список сырых новостей.
Оставь ТОЛЬКО реальные, значимые технологические релизы: новые ИИ-модели, обновления софта/ОС, анонсы и выход смартфонов, компьютеров, гаджетов и робототехники (особенно от компаний: {', '.join(companies)}).
Удали: финансовые отчёты, акции, суды, штрафы, слухи, скидки, общие рассуждения, дубликаты одной и той же новости.
Если подходящих новостей 0 — верни пустой массив [].

Для каждой отобранной новости верни JSON-объект в массиве со следующими полями:
- "title": чёткий заголовок на русском языке
- "summary": развёрнутая выжимка на русском языке (3–4 предложения: суть релиза, ключевые характеристики/цифры, почему это важно)
- "source": название источника
- "url": оригинальная ссылка из входных данных
- "image": ссылка на картинку из входных данных (если пустая — оставь "")
- "date": текущая дата в формате YYYY-MM-DD

Входные новости:
{json.dumps(raw_items[:120], ensure_ascii=False)}
"""
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2}
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            text = data["candidates"][0]["content"]["parts"][0]["text"]
            parsed = json.loads(text)
            for art in parsed:
                art["type"] = "article"
                if not art.get("image") and art.get("url"):
                    art["image"] = extract_og_image(art["url"])
                art["timestamp"] = datetime.now(timezone.utc).isoformat()
            return parsed
    except Exception as e:
        print(f"Gemini error: {e}")
        return []

def resolve_youtube_channel_ids(sources):
    if not YOUTUBE_API_KEY:
        return sources.get("youtube_channel_ids", [])
    ids = list(sources.get("youtube_channel_ids", []))
    known_names = {c.get("name") for c in ids if isinstance(c, dict)}
    updated = False
    for name in sources.get("youtube_channels", []):
        if name in known_names:
            continue
        q = urllib.parse.quote(name)
        url = f"https://www.googleapis.com/youtube/v3/search?part=snippet&type=channel&maxResults=1&q={q}&key={YOUTUBE_API_KEY}"
        try:
            res = json.loads(http_get(url))
            items = res.get("items", [])
            if items:
                cid = items[0]["snippet"]["channelId"]
                ids.append({"name": name, "id": cid})
                updated = True
        except Exception as e:
            print(f"YT resolve error {name}: {e}")
    if updated:
        sources["youtube_channel_ids"] = ids
        with open(SOURCES_FILE, "w", encoding="utf-8") as f:
            json.dump(sources, f, ensure_ascii=False, indent=2)
    return ids

def fetch_youtube_videos(channel_objs, hours=28):
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    videos = []
    for ch in channel_objs:
        cid = ch["id"] if isinstance(ch, dict) else ch
        rss_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}"
        try:
            xml_text = http_get(rss_url)
            root = ET.fromstring(xml_text)
            ns = {"atom": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015", "media": "http://search.yahoo.com/mrss/"}
            author = root.findtext("atom:title", default="", namespaces=ns)
            for entry in root.findall("atom:entry", ns)[:5]:
                pub_str = entry.findtext("atom:published", default="", namespaces=ns)
                if pub_str:
                    pub_dt = datetime.fromisoformat(pub_str.replace("Z", "+00:00"))
                    if pub_dt < cutoff:
                        continue
                vid = entry.findtext("yt:videoId", default="", namespaces=ns)
                title = entry.findtext("atom:title", default="", namespaces=ns)
                if vid and title:
                    videos.append({
                        "type": "youtube",
                        "title": title,
                        "source": author or (ch.get("name") if isinstance(ch, dict) else "YouTube"),
                        "videoId": vid,
                        "url": f"https://www.youtube.com/watch?v={vid}",
                        "image": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
                        "timestamp": pub_str or datetime.now(timezone.utc).isoformat()
                    })
        except Exception as e:
            print(f"YT RSS error {cid}: {e}")
    return videos

def main():
    with open(SOURCES_FILE, "r", encoding="utf-8") as f:
        sources = json.load(f)

    existing = []
    if os.path.exists(OUTPUT_FILE):
        try:
            with open(OUTPUT_FILE, "r", encoding="utf-8") as f:
                existing = json.load(f)
        except Exception:
            existing = []

    raw_rss = fetch_rss_items(sources.get("rss_feeds", []))
    new_articles = filter_and_summarize_with_gemini(raw_rss, sources.get("companies", []))

    channel_objs = resolve_youtube_channel_ids(sources)
    new_videos = fetch_youtube_videos(channel_objs)

    seen_urls = {item.get("url") for item in existing}
    merged = []
    for item in new_articles + new_videos:
        if item.get("url") not in seen_urls:
            merged.append(item)
            seen_urls.add(item.get("url"))

    final_list = (merged + existing)[:150]
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(final_list, f, ensure_ascii=False, indent=2)
    print(f"Saved {len(final_list)} items ({len(merged)} new).")

if __name__ == "__main__":
    main()

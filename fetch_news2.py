import os
import re
import json
import html
import urllib.request
import urllib.parse
import urllib.error
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
from concurrent.futures import ThreadPoolExecutor, as_completed

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
YOUTUBE_API_KEY = os.environ.get("YOUTUBE_API_KEY", "").strip()

ALLOWED_COMPANIES = [
    "яндекс", "yandex", "сбер", "sber", "gigachat", "kandinsky",
    "vk", "вконтакте", "маруся", "т-банк", "т-технологии", "gen-t",
    "касперск", "kaspersky", "аквариус", "yadro", "fplus",
    "google", "alphabet", "gemini", "gemma", "android", "pixel",
    "apple", "ios", "macos", "iphone", "macbook", "vision pro",
    "microsoft", "copilot", "windows", "azure", "github", "surface",
    "openai", "chatgpt", "gpt", "sora",
    "meta", "llama", "quest", "ray-ban",
    "anthropic", "claude", "mcp",
    "amazon", "aws", "alexa",
    "nvidia", "nemotron", "cuda", "omniverse",
    "xai", "grok", "hp", "dell",
    "epic games", "unreal", "ue5", "metahuman",
    "huawei", "pangu", "harmonyos",
    "xiaomi", "redmi", "poco", "hyperos", "milm",
    "alibaba", "qwen",
    "baidu", "ernie",
    "bytedance", "doubao", "tiktok", "capcut", "seedance",
    "tencent", "hunyuan", "wechat",
    "deepseek",
    "lenovo", "motorola",
    "honor", "magicos", "oppo", "coloros", "vivo", "originos",
    "zhipu", "glm", "moonshot", "kimi",
    "comfyui", "flux", "minimax", "ltx", "wan"
]

BAD_IMAGE_PATTERNS = [
    "lh3.googleusercontent.com", "news.google.com", "gstatic.com",
    "favicon", "logo", "icon", "avatar", "banner", "default", "placeholder", "1x1", ".svg"
]

BANNED_BULLET_TITLES = {
    "детали", "основное", "суть", "подробности", "информация", "описание", "главное"
}


def encode_url(url):
    parts = urllib.parse.urlsplit(url)
    path = urllib.parse.quote(parts.path, safe="/:@!$&'()*+,;=-._~")
    query = urllib.parse.quote(parts.query, safe="=&?:@!$'()*+,;-._~")
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, query, parts.fragment))


def http_get(url, timeout=8):
    req = urllib.request.Request(
        encode_url(url),
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/128.0 Safari/537.36",
            "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7"
        }
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        final_url = resp.geturl()
        raw = resp.read()
        charset = resp.headers.get_content_charset() or "utf-8"
        return raw.decode(charset, errors="replace"), final_url


def clean_html(text):
    if not text:
        return ""
    text = re.sub(r"<script[^>]*>.*?</script>", " ", text, flags=re.S | re.I)
    text = re.sub(r"<style[^>]*>.*?</style>", " ", text, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def is_valid_image(img_url):
    if not img_url or not img_url.startswith("http"):
        return False
    low = img_url.lower()
    return not any(p in low for p in BAD_IMAGE_PATTERNS)


def parse_rss_feed(feed_cfg, cutoff_dt):
    items = []
    url = feed_cfg.get("url", "")
    source_name = feed_cfg.get("name", "RSS")
    category = feed_cfg.get("category", "ai")
    if not url:
        return items
    try:
        xml_text, _ = http_get(url, timeout=8)
        root = ET.fromstring(xml_text)
        for entry in root.findall(".//item"):
            title = clean_html(entry.findtext("title", ""))
            link = (entry.findtext("link") or "").strip()
            desc = clean_html(entry.findtext("description", ""))
            pub_raw = (entry.findtext("pubDate") or "").strip()
            src_el = entry.find("source")
            actual_source = clean_html(src_el.text) if (src_el is not None and src_el.text) else source_name

            if " - " in title and actual_source == source_name:
                parts = title.rsplit(" - ", 1)
                if len(parts[1]) < 40:
                    title, actual_source = parts[0].strip(), parts[1].strip()

            dt = datetime.now(timezone.utc)
            if pub_raw:
                try:
                    dt = parsedate_to_datetime(pub_raw)
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                except Exception:
                    pass
            if dt < cutoff_dt:
                continue

            img_url = ""
            for child in entry:
                tag = child.tag.lower()
                if "content" in tag or "thumbnail" in tag or "enclosure" in tag:
                    cand = child.attrib.get("url", "")
                    if is_valid_image(cand):
                        img_url = cand
                        break

            if title and link:
                items.append({
                    "title": title,
                    "url": link,
                    "snippet": desc[:800],
                    "source": actual_source,
                    "date_str": dt.strftime("%d.%m.%Y"),
                    "ts": dt.timestamp(),
                    "image": img_url,
                    "category": category
                })
    except Exception as e:
        print(f"RSS skip ({source_name}): {e}")
    return items


def parse_comfyui_wiki():
    items = []
    base = "https://comfyui-wiki.com/ru/news"
    try:
        page_html, _ = http_get(base, timeout=10)
        links = re.findall(r'href="(/ru/news/[^"?#]+)"', page_html)
        seen = set()
        now = datetime.now(timezone.utc)
        for rel in links:
            if rel in seen or rel.rstrip("/") == "/ru/news":
                continue
            seen.add(rel)
            full_url = "https://comfyui-wiki.com" + rel
            items.append({
                "title": rel.split("/")[-1].replace("-", " ").title(),
                "url": full_url,
                "snippet": "Релиз открытого ИИ и экосистемы ComfyUI на ComfyUI Wiki",
                "source": "ComfyUI Wiki",
                "date_str": now.strftime("%d.%m.%Y"),
                "ts": now.timestamp(),
                "image": "",
                "category": "ai"
            })
            if len(items) >= 12:
                break
    except Exception as e:
        print(f"ComfyUI Wiki skip: {e}")
    return items


def parse_bankinform():
    items = []
    cutoff = datetime.now(timezone.utc) - timedelta(days=4)
    rss_items = parse_rss_feed(
        {"name": "БанкИнформСервис", "url": "https://bankinform.ru/rss/news.rss", "category": "misc"},
        cutoff
    )
    if rss_items:
        return rss_items[:15]
    try:
        page_html, _ = http_get("https://bankinform.ru/news", timeout=10)
        matches = re.findall(r'<a[^>]+href="(/news/\d+)"[^>]*>(.*?)</a>', page_html, flags=re.S | re.I)
        seen = set()
        now = datetime.now(timezone.utc)
        for rel, raw_t in matches:
            if rel in seen:
                continue
            title = clean_html(raw_t)
            if len(title) < 15:
                continue
            seen.add(rel)
            items.append({
                "title": title,
                "url": "https://bankinform.ru" + rel,
                "snippet": title,
                "source": "БанкИнформСервис",
                "date_str": now.strftime("%d.%m.%Y"),
                "ts": now.timestamp(),
                "image": "",
                "category": "misc"
            })
            if len(items) >= 12:
                break
    except Exception as e:
        print(f"Bankinform skip: {e}")
    return items


def fetch_full_article(item):
    url = item["url"]
    try:
        if "news.google.com" in url:
            try:
                jina_text, _ = http_get("https://r.jina.ai/" + url, timeout=8)
                if len(jina_text) > 300:
                    item["full_text"] = jina_text[:4500]
                    return item
            except Exception:
                pass
        page_html, final_url = http_get(url, timeout=7)
        item["url"] = final_url
        if not item.get("image"):
            m = re.search(r'<meta[^>]+property=["']og:image["'][^>]+content=["']([^"']+)["']', page_html, re.I)
            if not m:
                m = re.search(r'<meta[^>]+content=["']([^"']+)["'][^>]+property=["']og:image["']', page_html, re.I)
            if m and is_valid_image(m.group(1)):
                item["image"] = m.group(1)

        paragraphs = re.findall(r"<p[^>]*>(.*?)</p>", page_html, flags=re.S | re.I)
        clean_p = [clean_html(p) for p in paragraphs if len(clean_html(p)) > 45]
        body = " ".join(clean_p)
        if len(body) > 250:
            item["full_text"] = body[:4500]
        else:
            item["full_text"] = item["snippet"]
    except Exception:
        item["full_text"] = item["snippet"]
    return item


def call_gemini(prompt, models):
    if not GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY is missing")
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "responseMimeType": "application/json"
        }
    }
    data = json.dumps(payload).encode("utf-8")
    last_err = None
    for model in models:
        endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_API_KEY}"
        req = urllib.request.Request(endpoint, data=data, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=45) as resp:
                res = json.loads(resp.read().decode("utf-8"))
                txt = res["candidates"][0]["content"]["parts"][0]["text"]
                txt = re.sub(r"^```json\s*|\s*```$", "", txt.strip())
                print(f"Gemini OK: {model}")
                return json.loads(txt)
        except Exception as e:
            last_err = e
            print(f"Gemini fallback from {model}: {e}")
    raise RuntimeError(f"All Gemini models failed: {last_err}")


def resolve_youtube_channel_id(ch):
    if ch.get("channel_id"):
        return ch["channel_id"]
    if not YOUTUBE_API_KEY:
        return ""
    query = ch.get("handle") or ch.get("name") or ""
    if not query:
        return ""
    try:
        q = urllib.parse.quote(query)
        url = f"https://www.googleapis.com/youtube/v3/search?part=snippet&type=channel&maxResults=1&q={q}&key={YOUTUBE_API_KEY}"
        raw, _ = http_get(url, timeout=6)
        data = json.loads(raw)
        items = data.get("items", [])
        if items:
            return items[0]["snippet"]["channelId"]
    except Exception:
        pass
    return ""


def fetch_youtube_videos(channels, cutoff_dt):
    videos = []
    for ch in channels:
        cid = resolve_youtube_channel_id(ch)
        if not cid:
            continue
        rss_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}"
        try:
            xml_text, _ = http_get(rss_url, timeout=6)
            root = ET.fromstring(xml_text)
            ns = {"atom": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015", "media": "http://search.yahoo.com/mrss/"}
            for entry in root.findall("atom:entry", ns)[:3]:
                vid_el = entry.find("yt:videoId", ns)
                title_el = entry.find("atom:title", ns)
                pub_el = entry.find("atom:published", ns)
                desc_el = entry.find("media:group/media:description", ns)
                if vid_el is None or title_el is None:
                    continue
                vid = vid_el.text.strip()
                title = title_el.text.strip()
                pub_str = pub_el.text.strip() if pub_el is not None else ""
                desc = (desc_el.text or "").strip() if desc_el is not None else ""
                dt = datetime.now(timezone.utc)
                if pub_str:
                    try:
                        dt = datetime.fromisoformat(pub_str.replace("Z", "+00:00"))
                    except Exception:
                        pass
                if dt < cutoff_dt:
                    continue
                videos.append({
                    "id": f"yt_{vid}",
                    "type": "youtube",
                    "category": "youtube",
                    "video_id": vid,
                    "title": title,
                    "channel": ch.get("name", "YouTube"),
                    "url": f"https://www.youtube.com/watch?v={vid}",
                    "image": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
                    "date": dt.strftime("%d.%m.%Y"),
                    "ts": dt.timestamp(),
                    "raw_desc": desc[:2500]
                })
        except Exception:
            pass
    videos.sort(key=lambda x: x["ts"], reverse=True)
    return videos[:25]


def enrich_youtube_with_gemini(videos):
    if not videos or not GEMINI_API_KEY:
        return videos
    blocks = []
    for idx, v in enumerate(videos):
        blocks.append(f"=== ВИДЕО #{idx} | Канал: {v['channel']} | Название: {v['title']} ===\nОписание: {v.get('raw_desc', '')}\n=== КОНЕЦ #{idx} ===")
    prompt = (
        "Ты технический редактор. По названию и описанию каждого YouTube-ролика составь краткий сухой обзор на русском языке (без воды и вводных слов). "
        "Верни JSON-массив объектов: [{"idx": 0, "summary": "1-2 предложения сути ролика", "points": ["факт 1", "факт 2"]}]. "
        "Если описания мало, кратко сформулируй тему ролика по его заголовку.\n\n" + "\n".join(blocks)
    )
    try:
        res = call_gemini(prompt, ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite"])
        by_idx = {int(x["idx"]): x for x in res if isinstance(x, dict) and "idx" in x}
        for idx, v in enumerate(videos):
            if idx in by_idx:
                v["intro"] = by_idx[idx].get("summary", "")
                v["bullets"] = [{"heading": "Ключевое в выпуске", "text": p} for p in by_idx[idx].get("points", []) if p]
            v.pop("raw_desc", None)
    except Exception as e:
        print(f"YouTube Gemini enrich skip: {e}")
        for v in videos:
            v.pop("raw_desc", None)
    return videos


def main():
    with open("sources2.json", "r", encoding="utf-8") as f:
        cfg = json.load(f)

    cutoff_dt = datetime.now(timezone.utc) - timedelta(days=5)
    raw_items = []
    for feed in cfg.get("rss_feeds", []):
        raw_items.extend(parse_rss_feed(feed, cutoff_dt))
    raw_items.extend(parse_comfyui_wiki())
    raw_items.extend(parse_bankinform())

    seen_urls = set()
    unique_raw = []
    for it in raw_items:
        if it["url"] not in seen_urls:
            seen_urls.add(it["url"])
            unique_raw.append(it)

    print(f"RSS raw items: {len(unique_raw)}")
    final_news = []

    if unique_raw and GEMINI_API_KEY:
        listing = []
        for idx, it in enumerate(unique_raw[:140]):
            listing.append(f"[{idx}] ({it['category']}) [{it['source']}] ({it['date_str']}) {it['title']} — {it['snippet'][:220]}")

        filter_prompt = (
            "Отбери из списка ТОЛЬКО значимые события по двум направлениям:\n"
            "1) Категория 'ai': реальные технологические релизы (выход ИИ-моделей, обновлений софта/ОС, гаджетов, релизы ComfyUI, Unreal Engine / Epic Games) ТОЛЬКО от компаний: "
            "Яндекс, Сбер, VK, Т-Банк, Касперский, Аквариус, Yadro, Fplus, Google, Apple, Microsoft, OpenAI, Meta, Anthropic, Amazon, NVIDIA, xAI, HP, Dell, Epic Games (Unreal Engine), "
            "Huawei, Xiaomi, Alibaba (Qwen), Baidu, ByteDance, Tencent, DeepSeek, Lenovo, Honor, Oppo, Vivo, Zhipu AI (GLM), Moonshot AI (Kimi), ComfyUI / открытые ИИ-модели.\n"
            "2) Категория 'misc': важные новости про Мурманск/Мурманскую область, цифровой рубль и новости с БанкИнформСервис.\n"
            "Объедини дубли об одном событии в одну группу. Отбрось акции, суды, слухи и посторонние фирмы.\n"
            "Верни JSON-массив групп (максимум 18): [{"category": "ai" или "misc", "indices": [0, 3]}].\n\n"
            + "\n".join(listing)
        )
        groups = call_gemini(filter_prompt, ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"])
        selected_indices = set()
        for g in groups:
            for i in g.get("indices", []):
                if isinstance(i, int) and 0 <= i < len(unique_raw):
                    selected_indices.add(i)

        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = {pool.submit(fetch_full_article, unique_raw[i]): i for i in selected_indices}
            for fut in as_completed(futures):
                idx = futures[fut]
                unique_raw[idx] = fut.result()

        articles_block = []
        for g_idx, g in enumerate(groups):
            idxs = [i for i in g.get("indices", []) if isinstance(i, int) and 0 <= i < len(unique_raw)]
            if not idxs:
                continue
            parts = [f"=== ГРУППА #{g_idx} (category: {g.get('category', 'ai')}) ==="]
            for i in idxs:
                art = unique_raw[i]
                parts.append(f"[SOURCE_ID={i}] Издание: {art['source']} | Дата: {art['date_str']} | Заголовок: {art['title']}\nТекст: {art.get('full_text', art['snippet'])}")
            parts.append(f"=== КОНЕЦ ГРУППЫ #{g_idx} ===")
            articles_block.append("\n".join(parts))

        if articles_block:
            write_prompt = (
                "Ты строгий инженер-редактор. На основе ПОЛНЫХ текстов каждой группы составь развёрнутый, но сухой аналитический отчёт на русском языке БЕЗ маркетинг-воды и общих фраз.\n"
                "Правила:\n"
                "- Используй ТОЛЬКО точные факты, цифры, характеристики, версии, цены и даты из текста.\n"
                "- Запрещены шаблонные заголовки пунктов: 'Детали', 'Основное', 'Суть', 'Подробности', 'Информация'. Подбирай точные тематические подзаголовки (например: 'Технические характеристики', 'Архитектура и производительность', 'Цена и старт продаж', 'Условия и ставки').\n"
                "- В каждом пункте должно быть 2-3 плотных предложения с конкретикой.\n"
                "- Указывай точный SOURCE_ID для вводного абзаца и для каждого пункта.\n"
                "Верни JSON-массив: [{"group_idx": 0, "category": "ai", "title": "Заголовок", "date": "ДД.ММ.ГГГГ", "intro": "2-3 предложения вводной сути", "intro_source_id": 0, "bullets": [{"heading": "Тематический заголовок", "text": "2-3 предложения с цифрами", "source_id": 0}]}].\n\n"
                + "\n\n".join(articles_block)
            )
            generated = call_gemini(write_prompt, ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3-flash-preview", "gemini-3.5-flash-lite"])

            fallback_headings = ["Технические характеристики", "Функциональность и архитектура", "Доступность и условия", "Ключевые показатели"]
            for card in generated:
                g_idx = card.get("group_idx", 0)
                cat = card.get("category", "ai")
                title = (card.get("title") or "").strip()
                intro_sid = card.get("intro_source_id")
                base_art = unique_raw[intro_sid] if isinstance(intro_sid, int) and 0 <= intro_sid < len(unique_raw) else None
                if not base_art and 0 <= g_idx < len(groups) and groups[g_idx].get("indices"):
                    first_i = groups[g_idx]["indices"][0]
                    if 0 <= first_i < len(unique_raw):
                        base_art = unique_raw[first_i]
                if not base_art or not title:
                    continue

                if cat == "ai":
                    check_blob = (title + " " + card.get("intro", "") + " " + base_art["title"]).lower()
                    if not any(comp in check_blob for comp in ALLOWED_COMPANIES):
                        continue

                clean_bullets = []
                for b_i, b in enumerate(card.get("bullets", [])):
                    h = (b.get("heading") or "").strip().rstrip(":")
                    if not h or h.lower() in BANNED_BULLET_TITLES:
                        h = fallback_headings[b_i % len(fallback_headings)]
                    b_sid = b.get("source_id")
                    b_art = unique_raw[b_sid] if isinstance(b_sid, int) and 0 <= b_sid < len(unique_raw) else base_art
                    clean_bullets.append({
                        "heading": h,
                        "text": (b.get("text") or "").strip(),
                        "source_name": b_art["source"],
                        "source_url": b_art["url"]
                    })

                img = base_art.get("image", "")
                if not img and 0 <= g_idx < len(groups):
                    for cand_i in groups[g_idx].get("indices", []):
                        if 0 <= cand_i < len(unique_raw) and is_valid_image(unique_raw[cand_i].get("image", "")):
                            img = unique_raw[cand_i]["image"]
                            break

                final_news.append({
                    "id": f"news_{abs(hash(title + base_art['date_str']))}",
                    "type": "news",
                    "category": cat,
                    "title": title,
                    "date": card.get("date") or base_art["date_str"],
                    "ts": base_art["ts"],
                    "image": img if is_valid_image(img) else "",
                    "intro": (card.get("intro") or "").strip(),
                    "source_name": base_art["source"],
                    "source_url": base_art["url"],
                    "bullets": clean_bullets
                })

    yt_videos = fetch_youtube_videos(cfg.get("youtube_channels", []), cutoff_dt)
    print(f"YouTube videos fetched: {len(yt_videos)}")
    yt_videos = enrich_youtube_with_gemini(yt_videos)

    all_items = final_news + yt_videos
    all_items.sort(key=lambda x: x.get("ts", 0), reverse=True)

    out = {
        "updated_at": datetime.now(timezone.utc).strftime("%d.%m.%Y %H:%M UTC"),
        "items": all_items
    }
    with open("news2.json", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(f"Done! Saved {len(all_items)} items to news2.json")


if __name__ == "__main__":
    main()

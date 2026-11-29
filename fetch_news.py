import os
import re
import json
import time
import calendar
from datetime import datetime, timezone, timedelta
from urllib.parse import urlparse, parse_qs, unquote
import requests
import feedparser

SOURCES_FILE = "sources.json"
NEWS_FILE = "news.json"
YT_CACHE_FILE = "yt_cache.json"

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
PRIMARY_MODEL = "gemma-4-26b-a4b-it"
FALLBACK_MODELS = ["gemini-3.1-flash-lite", "gemini-2.5-flash"]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9,ru;q=0.8"
}


def load_json(path, default):
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return default
    return default


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def clean_url(url):
    if not url:
        return ""
    parsed = urlparse(url)
    if "google.com" in parsed.netloc and parsed.path == "/url":
        qs = parse_qs(parsed.query)
        target = qs.get("url") or qs.get("q")
        if target:
            url = unquote(target[0])
            parsed = urlparse(url)
    clean_query = "&".join(
        p for p in parsed.query.split("&")
        if p and not p.lower().startswith(("utm_", "fbclid", "gclid", "yclid", "ref="))
    )
    return parsed._replace(query=clean_query, fragment="").geturl()


def resolve_youtube_rss(url, yt_cache):
    if "feeds/videos.xml" in url:
        return url
    if url in yt_cache and yt_cache[url]:
        return yt_cache[url]
    try:
        resp = requests.get(url, headers=HEADERS, timeout=12)
        if resp.status_code == 200:
            html = resp.text
            for pattern in [
                r'"channelId":"(UC[a-zA-Z0-9_-]{22})"',
                r'channel_id=(UC[a-zA-Z0-9_-]{22})',
                r'"externalId":"(UC[a-zA-Z0-9_-]{22})"'
            ]:
                m = re.search(pattern, html)
                if m:
                    rss_link = f"https://www.youtube.com/feeds/videos.xml?channel_id={m.group(1)}"
                    yt_cache[url] = rss_link
                    return rss_link
    except Exception as e:
        print(f"  [YT Resolve error] {url}: {e}")
    return url


def fetch_telegram_fallback(channel_url):
    # Extract channel username from rsshub.app/telegram/channel/<name> or t.me/<name>
    m = re.search(r'(?:telegram/channel/|t\.me/(?:s/)?)([a-zA-Z0-9_]+)', channel_url)
    if not m:
        return []
    username = m.group(1)
    web_url = f"https://t.me/s/{username}"
    entries = []
    try:
        resp = requests.get(web_url, headers=HEADERS, timeout=12)
        if resp.status_code != 200:
            return []
        blocks = re.findall(
            r'data-post="([^"]+)"[\s\S]*?class="tgme_widget_message_text[^"]*"[^>]*>([\s\S]*?)</div>[\s\S]*?datetime="([^"]+)"',
            resp.text
        )
        for post_id, raw_html, dt_str in blocks[-3:]:
            clean_txt = re.sub(r'<[^>]+>', ' ', raw_html)
            clean_txt = re.sub(r'\s+', ' ', clean_txt).strip()
            if not clean_txt:
                continue
            entries.append({
                "title": clean_txt[:90] + ("..." if len(clean_txt) > 90 else ""),
                "link": f"https://t.me/{post_id}",
                "summary": clean_txt,
                "published_iso": dt_str
            })
    except Exception:
        pass
    return entries


def fetch_article_text(url, fallback_text):
    try:
        jina_url = f"https://r.jina.ai/{url}"
        resp = requests.get(jina_url, headers={"User-Agent": HEADERS["User-Agent"]}, timeout=10)
        if resp.status_code == 200 and len(resp.text.strip()) > 200:
            text = resp.text.strip()
            return text[:3500]
    except Exception:
        pass
    return fallback_text[:2500]


def tokenize(text):
    words = re.findall(r'[a-zA-Zа-яА-ЯёЁ0-9]{4,}', text.lower())
    return set(words)


def is_similar(title, existing_titles, threshold=0.6):
    t_words = tokenize(title)
    if not t_words:
        return False
    for old in existing_titles:
        o_words = tokenize(old)
        if not o_words:
            continue
        inter = len(t_words & o_words)
        union = len(t_words | o_words)
        if union > 0 and (inter / union) >= threshold:
            return True
    return False


def parse_entry_time(entry):
    st = entry.get("published_parsed") or entry.get("updated_parsed")
    if st:
        try:
            ts = calendar.timegm(st)
            return datetime.fromtimestamp(ts, tz=timezone.utc)
        except Exception:
            pass
    iso_str = entry.get("published_iso") or entry.get("published") or entry.get("updated")
    if iso_str:
        try:
            return datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        except Exception:
            pass
    return None


def call_google_ai(prompt_text):
    if not GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY is not set")

    models_to_try = [PRIMARY_MODEL] + FALLBACK_MODELS
    last_err = ""
    for model_name in models_to_try:
        endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={GEMINI_API_KEY}"
        payload = {
            "contents": [{"parts": [{"text": prompt_text}]}],
            "generationConfig": {
                "temperature": 0.2,
                "maxOutputTokens": 450
            }
        }
        try:
            resp = requests.post(endpoint, json=payload, timeout=25)
            if resp.status_code == 200:
                data = resp.json()
                candidates = data.get("candidates", [])
                if candidates:
                    parts = candidates[0].get("content", {}).get("parts", [])
                    if parts and "text" in parts[0]:
                        return parts[0]["text"].strip()
            else:
                last_err = f"{model_name} HTTP {resp.status_code}: {resp.text[:160]}"
                if resp.status_code in (429, 503, 404):
                    time.sleep(2)
                    continue
        except Exception as e:
            last_err = f"{model_name} exception: {e}"
            continue
    raise RuntimeError(last_err or "All AI models failed")


def analyze_with_ai(source_name, raw_title, raw_text, topics, recent_titles, use_spam_filter=True):
    topics_str = "; ".join(topics) if topics else "Технологии, ИИ, разработка, новости"
    recent_block = "\n".join(f"- {t}" for t in recent_titles[:15]) if recent_titles else "Нет"

    spam_rule = (
        f"1. Если текст является скрытой рекламой, продажей курсов, гороскопом, поздравлением, "
        f"анонсом стрима без сути, пустым кликбейтом без фактов или не относится к темам [{topics_str}] "
        f"— верни ТОЛЬКО одно слово: SPAM\n"
        if use_spam_filter else ""
    )

    prompt = (
        f"Ты строгий новостной редактор. Проанализируй материал из источника «{source_name}».\n\n"
        f"Правила:\n"
        f"{spam_rule}"
        f"2. Если новость описывает то же самое событие, что уже есть в списке недавних заголовков:\n"
        f"{recent_block}\n"
        f"— верни ТОЛЬКО одно слово: DUPLICATE\n"
        f"3. Иначе переведи суть на русский язык и переформулируй своими словами (не копируй первые фразы!). "
        f"Верни ответ СТРОГО в формате JSON без маркдауна (без ```json) и без пояснений:\n"
        f'{{"title": "Короткий точный заголовок на русском (до 75 символов)", '
        f'"summary": "Первый тезис: главный факт.\nВторой тезис: детали или цифры.\nТретий тезис: практический вывод."}}\n\n'
        f"Исходный заголовок: {raw_title}\n"
        f"Текст материала:\n{raw_text}"
    )

    reply = call_google_ai(prompt)
    cleaned = reply.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r'^```(?:json)?\s*', '', cleaned)
        cleaned = re.sub(r'\s*```$', '', cleaned).strip()

    if cleaned.upper() in ("SPAM", "DUPLICATE"):
        return cleaned.upper()

    json_match = re.search(r'\{[\s\S]*\}', cleaned)
    if json_match:
        cleaned = json_match.group(0)

    obj = json.loads(cleaned)
    title = str(obj.get("title", "")).strip()
    summary = str(obj.get("summary", "")).strip()
    if not title or not summary:
        return "SPAM"
    return {"title": title, "summary": summary}


def main():
    config = load_json(SOURCES_FILE, {})
    feeds = config.get("feeds", [])
    blocked_domains = [d.lower() for d in config.get("blocked_domains", [])]
    stop_words = [w.lower() for w in config.get("stop_words", [])]
    topics = config.get("topics", [])
    settings = config.get("settings", {})

    max_items = int(settings.get("max_items", 80))
    max_age_hours = int(settings.get("max_age_hours", 36))
    max_entries_per_feed = int(settings.get("max_entries_per_feed", 2))
    max_ai_calls = int(settings.get("max_ai_calls_per_run", 45))
    sim_threshold = float(settings.get("similarity_threshold", 0.6))
    use_spam_filter = bool(settings.get("ai_spam_filter", True))

    existing_news = load_json(NEWS_FILE, [])
    yt_cache = load_json(YT_CACHE_FILE, {})
    yt_cache_updated = False

    existing_urls = {item.get("url", "") for item in existing_news}
    existing_titles = [item.get("title", "") for item in existing_news]

    now_utc = datetime.now(timezone.utc)
    cutoff_time = now_utc - timedelta(hours=max_age_hours)

    new_items = []
    ai_calls_made = 0

    for feed in feeds:
        if ai_calls_made >= max_ai_calls:
            print(f"Reached max AI calls limit ({max_ai_calls}) for this run.")
            break

        name = feed.get("name") or feed.get("title") or "Источник"
        raw_feed_url = feed.get("url") or feed.get("rss_url") or ""
        ftype = feed.get("type", "rss")
        category = feed.get("category", "Общее")

        if not raw_feed_url:
            continue

        feed_url = raw_feed_url
        if ftype == "youtube" or "youtube.com/" in raw_feed_url:
            before = yt_cache.get(raw_feed_url)
            feed_url = resolve_youtube_rss(raw_feed_url, yt_cache)
            if yt_cache.get(raw_feed_url) != before:
                yt_cache_updated = True

        entries = []
        try:
            parsed = feedparser.parse(feed_url, request_headers=HEADERS)
            entries = parsed.entries[:max_entries_per_feed]
        except Exception as e:
            print(f"Feed parse error ({name}): {e}")

        if not entries and (ftype == "telegram" or "telegram/channel/" in raw_feed_url):
            entries = fetch_telegram_fallback(raw_feed_url)[:max_entries_per_feed]

        for entry in entries:
            if ai_calls_made >= max_ai_calls:
                break

            link = clean_url(entry.get("link", ""))
            if not link or link in existing_urls:
                continue

            if any(dom in link.lower() for dom in blocked_domains):
                continue

            pub_dt = parse_entry_time(entry)
            if pub_dt and pub_dt < cutoff_time:
                continue

            raw_title = re.sub(r'<[^>]+>', '', entry.get("title", "")).strip()
            raw_desc = re.sub(r'<[^>]+>', ' ', entry.get("summary") or entry.get("description") or "").strip()
            raw_desc = re.sub(r'\s+', ' ', raw_desc)

            combined_lower = f"{raw_title} {raw_desc}".lower()
            if any(sw in combined_lower for sw in stop_words):
                continue

            if is_similar(raw_title, existing_titles, sim_threshold):
                continue

            article_text = raw_desc
            if ftype == "google_alert" or (ftype in ("rss", "atom") and len(raw_desc) < 300):
                article_text = fetch_article_text(link, raw_desc)

            if not article_text:
                article_text = raw_title

            try:
                ai_calls_made += 1
                result = analyze_with_ai(
                    source_name=name,
                    raw_title=raw_title,
                    raw_text=article_text,
                    topics=topics,
                    recent_titles=existing_titles,
                    use_spam_filter=use_spam_filter
                )
                # Respect Gemma 4 26B 10 RPM rate limit cleanly
                time.sleep(6.2)

                if result in ("SPAM", "DUPLICATE"):
                    print(f"[{result}] {name}: {raw_title[:60]}")
                    existing_urls.add(link)
                    continue

                card = {
                    "title": result["title"],
                    "summary": result["summary"],
                    "url": link,
                    "source": name,
                    "category": category,
                    "published": (pub_dt or now_utc).strftime("%Y-%m-%d %H:%M")
                }
                new_items.append(card)
                existing_urls.add(link)
                existing_titles.insert(0, result["title"])
                print(f"[ADDED] {name}: {result['title']}")

            except Exception as e:
                print(f"AI error for '{raw_title[:50]}': {e}")
                time.sleep(3)

    if yt_cache_updated:
        save_json(YT_CACHE_FILE, yt_cache)

    if new_items:
        merged = (new_items + existing_news)[:max_items]
        save_json(NEWS_FILE, merged)
        print(f"Saved {len(new_items)} new items. Total in news.json: {len(merged)}.")
    else:
        print("No new items added.")


if __name__ == "__main__":
    main()

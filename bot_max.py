
#!/usr/bin/env python3

from flask import Flask, request, jsonify
import requests
import json
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
import re
import logging
import random
import os
import sys
import subprocess
import time as time_module
from threading import Thread, Lock

if getattr(sys, 'frozen', False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

TOKEN = os.environ.get("MAX_BOT_TOKEN", "")
BASE_URL = "https://platform-api.max.ru"
WEBHOOK_PATH = "/webhook/max-news-bot"
PORT = 8080

DEFAULT_KEYWORDS = [
    'земля', 'земли', 'землю', 'землёй', 'земле', 'земель',
    'земельный', 'земельного', 'земельному', 'земельным', 'земельном',
    'земельная', 'земельной', 'земельную',
    'земельные', 'земельных', 'земельным',
    'землепользование', 'землепользования', 'землеустройство',
    'имущество', 'имущества', 'имуществу', 'имуществом',
    'имущественный', 'имущественного', 'имущественному', 'имущественным',
    'имущественная', 'имущественной', 'имущественную',
    'имущественные', 'имущественных', 'имущественным',
    'недвижимость', 'недвижимости', 'недвижимостью',
    'аренда', 'аренды', 'аренду', 'аренде', 'арендный', 'арендная',
    'жильё', 'жилья', 'жилищный', 'жилищного', 'жилищное',
    'кадастр', 'кадастра', 'кадастровый',
    'участок', 'участка', 'участку',
    'строительство', 'строительства', 'строительный',
    'собственность', 'собственности', 'собственник', 'собственника',
    'сделка', 'сделки', 'сделку',
    'ипотека', 'ипотеки', 'ипотечный',
    'приватизация', 'приватизации',
    'договор', 'договора', 'договору',
    'Росреестр', 'Росреестра',
    'ЕГРН',
    'БТИ',
    'Росимущество', 'Росимущества', 'Росимуществу',
    'Россети', 'Россетей', 'Россетям',
    'НСПД',
]

RSS_SOURCES = {
    "Kommersant": "https://www.kommersant.ru/RSS/news.xml",
    "RIA Realty": "https://realty.ria.ru/export/rss2/index.xml",
    "Vedomosti": "https://www.vedomosti.ru/rss/rubric/realty",
    "TASS": "https://tass.ru/rss/v2.xml",
    "RBC": "https://rssexport.rbc.ru/rbcnews/news/30/full.rss"
}

log_formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')

file_handler = logging.FileHandler(os.path.join(BASE_DIR, 'bot.log'), encoding='utf-8')
file_handler.setFormatter(log_formatter)
file_handler.setLevel(logging.INFO)

console_handler = logging.StreamHandler()
console_handler.setFormatter(log_formatter)
console_handler.setLevel(logging.INFO)

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)
logger.addHandler(file_handler)
logger.addHandler(console_handler)

app = Flask(__name__)

BOT_USER_ID = None
USER_SETTINGS = {}
SETTINGS_FILE = os.path.join(BASE_DIR, "user_settings.json")
SETTINGS_LOCK = Lock()

RATE_LIMIT = {}
RATE_LIMIT_LOCK = Lock()
COOLDOWN = 2

SEEN_WEBHOOKS = {}
SEEN_WEBHOOKS_LOCK = Lock()
DEDUP_WINDOW = 10

def load_settings():
    global USER_SETTINGS
    try:
        with open(SETTINGS_FILE, 'r', encoding='utf-8') as f:
            USER_SETTINGS = json.load(f)
        for uid, s in USER_SETTINGS.items():
            s.pop("keywords", None)
            if "delivery_time" in s and s["delivery_time"]:
                s.setdefault("delivery_times", []).append(s["delivery_time"])
                s["delivery_times"] = list(set(s["delivery_times"]))
                del s["delivery_time"]
            if "last_delivery_date" in s:
                del s["last_delivery_date"]
            if "delivery_times" not in s:
                s["delivery_times"] = []
            if "last_delivery_datetime" in s:
                del s["last_delivery_datetime"]
            if "delivery_times" not in s:
                s["delivery_times"] = []
            if "delivery_sent" not in s:
                s["delivery_sent"] = {}
            if not s.get("delivery_times"):
                s["delivery_times"] = ["09:00", "16:00"]
        save_settings()
    except:
        USER_SETTINGS = {}

def save_settings():
    with SETTINGS_LOCK:
        with open(SETTINGS_FILE, 'w', encoding='utf-8') as f:
            json.dump(USER_SETTINGS, f, ensure_ascii=False, indent=2)

def get_user(user_id, first_name="", last_name=""):
    uid = str(user_id)
    is_new = False
    with SETTINGS_LOCK:
        if uid not in USER_SETTINGS:
            USER_SETTINGS[uid] = {"delivery_times": [], "state": "idle", "name": "", "first_name": first_name, "last_name": last_name, "delivery_sent": {}}
            is_new = True
        else:
            old = USER_SETTINGS.get(uid, {})
    save_settings()
    return uid, is_new

def set_state(user_id, state):
    uid, _ = get_user(user_id)
    with SETTINGS_LOCK:
        USER_SETTINGS[uid]["state"] = state
    save_settings()

def get_user_settings(user_id):
    uid = str(user_id)
    with SETTINGS_LOCK:
        return dict(USER_SETTINGS.get(uid, {}))

def get_all_users():
    with SETTINGS_LOCK:
        return dict(USER_SETTINGS)

load_settings()

def send_message(chat_id, text, format="markdown", retries=3):
    url = f"{BASE_URL}/messages?user_id={chat_id}"
    headers = {
        "Authorization": TOKEN,
        "Content-Type": "application/json"
    }
    data = {
        "text": text,
        "format": format
    }
    
    for attempt in range(retries):
        try:
            response = requests.post(url, headers=headers, json=data, timeout=30)
            if response.status_code == 200:
                logger.info(f"✅ Сообщение отправлено пользователю {chat_id}")
                return True
            else:
                logger.error(f"❌ Ошибка отправки (попытка {attempt+1}/{retries}): {response.text}")
                if "dialog.suspended" in response.text or "chat.denied" in response.text:
                    uid = str(chat_id)
                    with SETTINGS_LOCK:
                        if uid in USER_SETTINGS:
                            USER_SETTINGS[uid]["suspended"] = True
                    save_settings()
                    logger.warning(f"⛔ Пользователь {chat_id} помечен как suspended")
                    return False
        except Exception as e:
            logger.error(f"❌ Ошибка сети (попытка {attempt+1}/{retries}): {e}")
        if attempt < retries - 1:
            time_module.sleep(5 * (attempt + 1))
    return False

def fetch_rss(url):
    try:
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
        response = requests.get(url, headers=headers, timeout=30)
        response.raise_for_status()
        return response.content
    except Exception as e:
        logger.error(f"❌ Ошибка загрузки RSS {url}: {e}")
        return None

def parse_rss(xml_content, source_name):
    if not xml_content:
        return []
    
    news_items = []
    try:
        root = ET.fromstring(xml_content)
        items = root.findall(".//item")
        
        for item in items:
            title = item.find("title")
            title_text = title.text if title is not None else ""
            
            link = item.find("link")
            link_text = link.text if link is not None else ""
            
            pub_date = item.find("pubDate")
            date_text = pub_date.text if pub_date is not None else ""
            
            description = item.find("description")
            desc_text = description.text if description is not None else ""
            
            if desc_text:
                desc_text = re.sub(r'<[^>]+>', '', desc_text)
                if not desc_text.strip():
                    desc_text = ""
            
            if title_text:
                news_items.append({
                    "title": title_text,
                    "link": link_text,
                    "pubDate": date_text,
                    "description": desc_text,
                    "source": source_name
                })
    except Exception as e:
        logger.error(f"❌ Ошибка парсинга {source_name}: {e}")
    
    return news_items

def filter_news(news_items, keywords=None):
    if keywords is None:
        keywords = DEFAULT_KEYWORDS
    filtered = []
    pattern = r'(?:^|\s|[,;.!?()"«»])(' + '|'.join(re.escape(kw) for kw in keywords) + r')(?:\s|[,;.!?()"«»]|$)'
    regex = re.compile(pattern, re.IGNORECASE)
    for item in news_items:
        text = item.get("title", "") + " " + item.get("description", "")
        if regex.search(text):
            filtered.append(item)
    return filtered

def deduplicate_news(news_items):
    seen = set()
    unique = []
    for item in news_items:
        key = (item.get("title", ""), item.get("link", ""))
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique

def is_today_item(item, cutoff=None):
    d = parse_date(item.get("pubDate", ""))
    if d is None:
        return True
    now = datetime.now().astimezone()
    if cutoff:
        return d >= cutoff
    return d.date() == now.date()

def collect_news(keywords=None, days_back=None):
    logger.info("🚀 Начинаю сбор новостей...")
    
    today_start = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
    if days_back is not None:
        cutoff = today_start - timedelta(days=days_back)
    else:
        cutoff = None
    per_source = {}
    for source_name, rss_url in RSS_SOURCES.items():
        logger.info(f"  📡 {source_name}...")
        try:
            xml_content = fetch_rss(rss_url)
            if xml_content:
                items = parse_rss(xml_content, source_name)
                items = deduplicate_news(items)
                items = filter_news(items, keywords)
                if cutoff:
                    items = [it for it in items if is_today_item(it, cutoff)]
                else:
                    items = [it for it in items if is_today_item(it)]
                per_source[source_name] = items
                logger.info(f"    ✅ {len(items)} после фильтрации")
        except Exception as e:
            logger.error(f"    ❌ {source_name}: {e}")
    
    all_news = []
    max_per = 3
    for src in ["TASS", "RIA Realty", "Kommersant"]:
        items = per_source.get(src, [])
        all_news.extend(items[:max_per])
        logger.info(f"  📰 {src}: взято {min(len(items), max_per)}/{len(items)}")
    
    for src, items in per_source.items():
        if src not in ["TASS", "RIA Realty", "Kommersant"]:
            all_news.extend(items[:max_per])
            logger.info(f"  📰 {src}: взято {min(len(items), max_per)}/{len(items)}")
    
    all_news = deduplicate_news(all_news)
    logger.info(f"✅ Всего новостей: {len(all_news)}")
    
    return all_news

DATE_FORMATS = [
    "%a, %d %b %Y %H:%M:%S %z",
    "%a, %d %b %Y %H:%M:%S %Z",
    "%Y-%m-%dT%H:%M:%S%z",
    "%Y-%m-%dT%H:%M:%S%Z",
    "%d %b %Y %H:%M:%S %z",
]

def parse_date(date_str):
    if not date_str:
        return None
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(date_str, fmt)
        except:
            pass
    return None

def format_news_message(news_items, topic_label="Земля и имущество", hours_back=None, randomize=False):
    if not news_items:
        return "📭 За последнее время новостей по вашей теме не найдено."
    
    items = list(news_items)
    if hours_back:
        cutoff = datetime.now().astimezone() - timedelta(hours=hours_back)
        items = [it for it in items if is_today_item(it, cutoff)]
    if not items:
        return "📭 За последнее время новостей по вашей теме не найдено."
    if randomize:
        random.shuffle(items)
    else:
        def sort_key(item):
            d = parse_date(item.get("pubDate", ""))
            return d if d else datetime(1970, 1, 1, tzinfo=timezone.utc)
        items.sort(key=sort_key, reverse=True)
    
    latest = items[:10]
    
    message = "🔍 **ПОДБОРКА НОВОСТЕЙ**\n"
    message += f"📅 {datetime.now().strftime('%d.%m.%Y')}\n"
    message += f"📰 *{topic_label}*\n"
    message += "➖➖➖➖➖➖➖➖➖➖\n\n"
    
    for i, item in enumerate(latest, 1):
        title = item.get("title", "Без заголовка")
        description = item.get("description", "")
        link = item.get("link", "#")
        source = item.get("source", "Источник")
        
        message += f"{i}. **{title}**\n"
        
        if description:
            if len(description) > 100:
                description = description[:100] + "…"
            message += f"   _{description}_\n"
        
        message += f"   🔗 {link}\n"
        message += f"   📍 {source}\n\n"
    
    message += "➖➖➖➖➖➖➖➖➖➖\n"
    message += "🤖 Бот подготовил дайджест по запросу"
    
    return message

@app.route(WEBHOOK_PATH, methods=['POST'])
def webhook():
    global SEEN_WEBHOOKS
    try:
        data = request.json
        logger.info(f"📨 Получен запрос: {json.dumps(data, ensure_ascii=False, indent=2)}")

        sender = data.get('message', {}).get('sender', {})
        recipient = data.get('message', {}).get('recipient', {})
        body = data.get('message', {}).get('body', {})

        user_id = sender.get('user_id') or recipient.get('user_id')
        text = body.get('text', '')

        if not user_id:
            logger.warning("Не удалось определить user_id")
            return jsonify({"status": "ok"}), 200

        key = f"{user_id}:{text}"
        now_ts = time_module.time()
        with SEEN_WEBHOOKS_LOCK:
            if key in SEEN_WEBHOOKS and now_ts - SEEN_WEBHOOKS[key] < DEDUP_WINDOW:
                logger.info(f"⏭ Дубликат webhook от {user_id}: {text}")
                return jsonify({"status": "ok"}), 200
            SEEN_WEBHOOKS[key] = now_ts
        if len(SEEN_WEBHOOKS) > 1000:
            cutoff = now_ts - DEDUP_WINDOW
            with SEEN_WEBHOOKS_LOCK:
                SEEN_WEBHOOKS = {k: v for k, v in SEEN_WEBHOOKS.items() if v > cutoff}

        logger.info(f"📩 Запрос от {user_id}: {text}")
        Thread(target=process_command, args=(user_id, text, sender), daemon=True).start()
        return jsonify({"status": "ok"}), 200

    except Exception as e:
        logger.error(f"❌ Ошибка в вебхуке: {e}")
        return jsonify({"status": "error", "message": str(e)}), 200


def process_command(user_id, text, sender):
    try:
        is_own = sender.get('is_bot') or False
        sender_id = sender.get('user_id') or None
        if is_own or (sender_id and BOT_USER_ID and str(sender_id) == str(BOT_USER_ID)):
            return

        with RATE_LIMIT_LOCK:
            last = RATE_LIMIT.get(user_id, 0)
            now_ts = time_module.time()
            if now_ts - last < COOLDOWN:
                remain = int(COOLDOWN - (now_ts - last))
                send_message(user_id, f"⏳ Подожди {remain} сек. перед следующим запросом.")
                return
            RATE_LIMIT[user_id] = now_ts

        if text and text.startswith('/назад'):
            set_state(user_id, "idle")
            send_message(user_id, "🏠 Вернулся в главное меню. Используй /новости чтобы посмотреть свежие новости.")
            return

        uid, is_new = get_user(user_id, sender.get('first_name', ''), sender.get('last_name', ''))

        if get_user_settings(user_id).get("suspended"):
            logger.warning(f"⛔ Пользователь {user_id} в чёрном списке, команда проигнорирована")
            return

        if text and text.startswith('/новости'):
            uset = get_user_settings(user_id)
            if not uset.get("delivery_times"):
                send_message(user_id, "❌ Сначала напиши /старт чтобы активировать бота.")
            else:
                logger.info(f"🚀 Пользователь {user_id} запросил новости")
                send_message(user_id, "⏳ Собираю свежие новости, подождите секунду...")
                Thread(target=lambda: send_message(user_id, format_news_message(collect_news(DEFAULT_KEYWORDS), "Недвижимость, земля, закон", randomize=True, hours_back=24)), daemon=True).start()
            return

        if not text or (text and (text.startswith('/start') or text.startswith('/старт') or text.strip().lower() in ('старт', 'начать'))):
            first = sender.get('first_name', '')
            last = sender.get('last_name', '')
            with SETTINGS_LOCK:
                USER_SETTINGS[uid].update({
                    "first_name": first,
                    "last_name": last,
                    "name": f"{first} {last}".strip(),
                    "delivery_times": ["09:00", "16:00"],
                    "state": "idle",
                    "suspended": False
                })
            save_settings()
            welcome = (
                f"👋  Привет, {first}! Добро пожаловать!\n\n"
                "Я каждый день собираю для тебя свежие новости о недвижимости, земле и законах — "
                "чтобы у тебя всегда была актуальная информация!\n\n"
                "📬 Каждый день в **09:00** и **16:00** я присылаю подборку самых свежих новостей!\n\n"
                "📋 ХОЧЕШЬ ПОЛУЧИТЬ НОВОСТИ ПРЯМО СЕЙЧАС?\n\n"
                "🔍  Отправь команду \"/новости\", и я соберу актуальные новости в любое время"
            )
            send_message(user_id, welcome)
            logger.info(f"✅ Обработка завершена: user_id={user_id}")
            return

        if is_new:
            first = sender.get('first_name', '')
            last = sender.get('last_name', '')
            with SETTINGS_LOCK:
                USER_SETTINGS[uid].update({
                    "first_name": first,
                    "last_name": last,
                    "name": f"{first} {last}".strip(),
                    "delivery_times": ["09:00", "16:00"],
                    "state": "idle",
                    "suspended": False
                })
            save_settings()
            welcome = (
                f"👋  Привет, {first}! Добро пожаловать!\n\n"
                "Я каждый день собираю для тебя свежие новости о недвижимости, земле и законах — "
                "чтобы у тебя всегда была актуальная информация!\n\n"
                "📬 Каждый день в **09:00** и **16:00** я присылаю подборку самых свежих новостей!\n\n"
                "📋 ХОЧЕШЬ ПОЛУЧИТЬ НОВОСТИ ПРЯМО СЕЙЧАС?\n\n"
                "🔍  Отправь команду \"/новости\", и я соберу актуальные новости в любое время"
            )
            send_message(user_id, welcome)
            logger.info(f"✅ Обработка завершена: user_id={user_id}")
            return

        if text:
            send_message(user_id, "Неизвестная команда, введи команду /новости, чтобы посмотреть свежие новости")

        logger.info(f"✅ Обработка завершена: user_id={user_id}")

    except Exception as e:
        logger.error(f"❌ Ошибка в process_command({user_id}): {e}")

@app.route('/health', methods=['GET'])
def health():
    return jsonify({"status": "alive"}), 200

def register_webhook(public_url):
    url = f"{BASE_URL}/subscriptions"
    headers = {
        "Authorization": TOKEN,
        "Content-Type": "application/json"
    }
    data = {
        "url": f"{public_url}{WEBHOOK_PATH}",
        "update_types": ["message_created"],
        "secret": "webhook_secret_123"
    }
    
    try:
        try:
            subs = requests.get(url, headers=headers, timeout=10).json().get("subscriptions", [])
            for sub in subs:
                su = sub.get("url", "")
                if WEBHOOK_PATH in su:
                    requests.delete(f"{BASE_URL}/subscriptions?url={su}", headers=headers, timeout=10)
        except:
            pass
        
        response = requests.post(url, headers=headers, json=data, timeout=30)
        if response.status_code == 200:
            logger.info(f"✅ Вебхук зарегистрирован: {public_url}{WEBHOOK_PATH}")
            return True
        else:
            logger.error(f"❌ Ошибка регистрации: {response.text}")
            return False
    except Exception as e:
        logger.error(f"❌ Ошибка: {e}")
        return False

NEWS_CACHE = {"time": None, "items": None, "lock": Lock()}

def get_cached_news():
    with NEWS_CACHE["lock"]:
        cache = NEWS_CACHE
        if cache["items"] is None or cache["time"] is None or (datetime.now() - cache["time"]).total_seconds() > 3600:
            logger.info("📰 Обновление кеша новостей")
            items = collect_news(DEFAULT_KEYWORDS)
            cache["items"] = items
            cache["time"] = datetime.now()
        return cache["items"]

def scheduler_loop():
    last_minute = ""
    while True:
        try:
            now = datetime.now()
            current = f"{now.hour:02d}:{now.minute:02d}"
            today_str = now.strftime("%Y-%m-%d")
            
            if current == last_minute:
                time_module.sleep(30)
                continue
            last_minute = current
            
            all_users = get_all_users()
            targets = []
            for uid, s in all_users.items():
                if s.get("suspended"):
                    continue
                sent = s.get("delivery_sent", {})
                for dt in s.get("delivery_times", []):
                    if dt == current and not sent.get(dt, "").startswith(today_str):
                        targets.append((uid, s, dt))
                        break
            
            if not targets:
                time_module.sleep(30)
                continue
            
            is_monday = now.weekday() == 0
            has_morning = any(dt == "09:00" for _, _, dt in targets)
            if has_morning:
                if is_monday:
                    morning_news = collect_news(DEFAULT_KEYWORDS, days_back=2)
                else:
                    morning_news = collect_news(DEFAULT_KEYWORDS, days_back=1)
            else:
                cached_news = get_cached_news()
            
            for uid, settings, dt in targets:
                try:
                    logger.info(f"⏰ Плановая рассылка для {uid} (время {dt})")
                    name = settings.get("name", "")
                    greeting = f"👋 {name}!\n\n" if name else ""
                    if dt == "09:00":
                        msg = format_news_message(morning_news, "Недвижимость, земля, закон")
                        prefix = "📬 **УТРЕННЯЯ РАССЫЛКА**"
                    else:
                        if is_monday:
                            msg = format_news_message(collect_news(DEFAULT_KEYWORDS, days_back=1), "Недвижимость, земля, закон")
                        else:
                            msg = format_news_message(get_cached_news(), "Недвижимость, земля, закон", hours_back=7)
                        prefix = "📬 **ДНЕВНАЯ РАССЫЛКА**"
                    send_message(uid, f"{prefix}\n\n{greeting}{msg}")
                    with SETTINGS_LOCK:
                        USER_SETTINGS[uid].setdefault("delivery_sent", {})[dt] = datetime.now().isoformat()
                    save_settings()
                except Exception as e:
                    logger.error(f"Ошибка рассылки для {uid}: {e}")
        except:
            pass
        time_module.sleep(30)

TUNNEL_PROCESS = None

def find_tunnel_url():
    global TUNNEL_PROCESS
    if TUNNEL_PROCESS and TUNNEL_PROCESS.poll() is None:
        TUNNEL_PROCESS.kill()
        try:
            TUNNEL_PROCESS.wait(timeout=5)
        except:
            pass
        TUNNEL_PROCESS = None
    import tempfile, os
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix='_tunnel.log')
    tmp_path = tmp.name
    tmp.close()
    TUNNEL_PROCESS = subprocess.Popen(
        ["ssh", "-o", "StrictHostKeyChecking=no", "-o", "ServerAliveInterval=15",
         "-o", "ServerAliveCountMax=6", "-o", "TCPKeepAlive=yes",
         "-o", "ExitOnForwardFailure=yes",
         "-R", "80:127.0.0.1:8080", "nokey@localhost.run"],
        stdout=open(tmp_path, 'wb', buffering=0),
        stderr=subprocess.STDOUT
    )
    if TUNNEL_PROCESS.poll() is not None:
        logger.error(f"SSH процесс сразу завершился с кодом {TUNNEL_PROCESS.poll()}")
        try: os.unlink(tmp_path)
        except: pass
        return None
    deadline = time_module.time() + 60
    last_size = 0
    while time_module.time() < deadline:
        if TUNNEL_PROCESS.poll() is not None:
            code = TUNNEL_PROCESS.poll()
            logger.error(f"SSH процесс умер (код {code})")
            try: os.unlink(tmp_path)
            except: pass
            return None
        with open(tmp_path, 'rb') as f:
            data = f.read()
        new_size = len(data)
        if new_size > last_size:
            text = data[last_size:].decode('utf-8', errors='replace')
            for line in text.split('\n'):
                line = line.strip()
                m = re.search(r'https://\S+', line)
                if m and ("tunneled" in line or "Forwarding HTTP traffic" in line):
                    url = m.group()
                    try: os.unlink(tmp_path)
                    except: pass
                    return url
            last_size = new_size
        time_module.sleep(0.5)
    logger.error("Таймаут ожидания URL туннеля (60с)")
    TUNNEL_PROCESS.kill()
    try: os.unlink(tmp_path)
    except: pass
    return None

if __name__ == "__main__":
    
    print("=" * 60)
    print("🤖 MAX News Bot")
    print("=" * 60)
    
    print("\n🔑 Проверка токена...")
    bot_info = None
    for attempt in range(3):
        try:
            response = requests.get(f"{BASE_URL}/me", headers={"Authorization": TOKEN}, timeout=15)
            if response.status_code == 200:
                bot_info = response.json()
                print("✅ Токен работает!")
                print(f"📝 Бот: {bot_info.get('name', 'Unknown')}")
                break
            else:
                print(f"❌ Ошибка {response.status_code}: {response.text}")
        except Exception as e:
            print(f"⏳ Попытка {attempt+1}/3 не удалась: {e}")
        if attempt < 2:
            time_module.sleep(3)
    if not bot_info:
        print("❌ Не удалось проверить токен после 3 попыток")
        sys.exit(1)
    BOT_USER_ID = bot_info.get('user_id') or bot_info.get('id')
    
    if len(sys.argv) > 1:
        public_url = sys.argv[1]
    else:
        print("\n🔗 Запуск SSH-туннеля...")
        public_url = find_tunnel_url()
        if not public_url:
            print("❌ Не удалось получить URL туннеля")
            sys.exit(1)
        print(f"✅ Туннель: {public_url}")
    
    print(f"\n🌐 Регистрация вебхука: {public_url}{WEBHOOK_PATH}")
    register_webhook(public_url)
    
    Thread(target=scheduler_loop, daemon=True).start()
    
    WEBHOOK_URL = [public_url]
    
    def tunnel_watchdog():
        last_webhook_reg = 0
        while True:
            time_module.sleep(30)
            try:
                tunnel_dead = TUNNEL_PROCESS and TUNNEL_PROCESS.poll() is not None
                health_ok = False
                try:
                    r = requests.get(f"{WEBHOOK_URL[0]}/health", timeout=10)
                    health_ok = r.status_code == 200
                except:
                    pass
                if tunnel_dead or not health_ok:
                    if tunnel_dead:
                        logger.warning('SSH-туннель умер, перезапуск...')
                    else:
                        logger.warning('Туннель не отвечает на health check, перезапуск...')
                    if TUNNEL_PROCESS and TUNNEL_PROCESS.poll() is None:
                        TUNNEL_PROCESS.kill()
                        try: TUNNEL_PROCESS.wait(timeout=5)
                        except: pass
                    new_url = find_tunnel_url()
                    if new_url:
                        WEBHOOK_URL[0] = new_url
                        register_webhook(new_url)
                        logger.info(f'Туннель перезапущен: {new_url}')
                    else:
                        logger.error('Не удалось перезапустить туннель')
                elif time_module.time() - last_webhook_reg > 21600:
                    register_webhook(WEBHOOK_URL[0])
                    last_webhook_reg = time_module.time()
                    logger.info('Вебхук перерегистрирован (6 часов)')
            except Exception as e:
                logger.error(f'Ошибка watchdog туннеля: {e}')
                import traceback
                logger.error(traceback.format_exc())
    Thread(target=tunnel_watchdog, daemon=True).start()
    
    print(f"\n🚀 Запуск сервера на порту {PORT}")
    print(f"📍 Вебхук путь: {WEBHOOK_PATH}")
    print(f"📍 Health check: /health")
    print("\n" + "=" * 60)
    print("Бот готов к работе!")
    print("=" * 60)
    
    from waitress import serve
    serve(app, host='0.0.0.0', port=PORT, channel_timeout=30, connection_limit=50, threads=16)

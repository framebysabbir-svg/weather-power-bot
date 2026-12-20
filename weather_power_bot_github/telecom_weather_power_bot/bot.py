#!/usr/bin/env python3
"""
সমন্বিত আবহাওয়া, আসন্ন বিদ্যুৎ নোটিশ এবং টেলিকম ফিল্ড সেফটি টেলিগ্রাম বট
-----------------------------------------------------------------------
৪টি অটোমেটিক মোড (Asia/Dhaka সময় অনুযায়ী):
  1) --mode morning         (সকাল ৭:৩০): ৬ এলাকার আবহাওয়া + ৫ এলাকার আসন্ন বিদ্যুৎ নোটিশ
  2) --mode telecom_morning (সকাল ৮:০০): টেলিকম সাইটে বের হওয়া ও PG সেফটি ফটোকার্ড
  3) --mode telecom_evening (বিকাল ৬:০০): টেলিকম সাইট ক্লোজিং ও তালা/ছবি চেকলিস্ট ফটোকার্ড
  4) --mode night           (রাত ৮:৩০) : আসন্ন বিদ্যুৎ নোটিশ + আগামীকালের ঝড়-বৃষ্টি আপডেট
"""

import argparse
import base64
import datetime
import html
import os
import re
import sys
import urllib.parse
from pathlib import Path
from zoneinfo import ZoneInfo

import feedparser
import requests
import urllib3
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

# বাংলাদেশের সরকারি .gov.bd পোর্টালে SSL চেইন ওয়ার্নিং এড়াতে
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

TZ = ZoneInfo("Asia/Dhaka")
BASE_DIR = Path(__file__).resolve().parent
FONTS_DIR = BASE_DIR / "fonts"
ASSETS_DIR = BASE_DIR / "assets"

TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()

UPCOMING_MAX_DAYS = 14

LOCATIONS = [
    {"name": "টাঙ্গাইল", "sub": "টাঙ্গাইল জেলা", "lat": 24.2513, "lon": 89.9167, "accent": "#38BDF8", "bg1": "#172554", "bg2": "#1E3A8A"},
    {"name": "জামালপুর", "sub": "জামালপুর জেলা", "lat": 24.9375, "lon": 89.9378, "accent": "#34D399", "bg1": "#064E3B", "bg2": "#065F46"},
    {"name": "শেরপুর", "sub": "শেরপুর জেলা", "lat": 25.0205, "lon": 90.0153, "accent": "#FBBF24", "bg1": "#451A03", "bg2": "#78350F"},
    {"name": "চর রাজিবপুর", "sub": "কুড়িগ্রাম", "lat": 25.4083, "lon": 89.7083, "accent": "#C084FC", "bg1": "#3B0764", "bg2": "#581C87"},
    {"name": "রৌমারী", "sub": "কুড়িগ্রাম", "lat": 25.5667, "lon": 89.8500, "accent": "#FB7185", "bg1": "#4C0519", "bg2": "#881337"},
    {"name": "ফুলছড়ি", "sub": "গাইবান্ধা", "lat": 25.1972, "lon": 89.6222, "accent": "#2DD4BF", "bg1": "#134E4A", "bg2": "#115E59"},
]

ALLOWED_POWER_AREAS = [
    "টাঙ্গাইল", "tangail",
    "জামালপুর", "jamalpur",
    "শেরপুর", "sherpur",
    "রৌমারী", "রোমারী", "রোমারি", "রৌমারি", "rowmari", "roumari",
    "চর রাজিবপুর", "রাজিবপুর", "চরা রাজিবপুর", "rajibpur",
]

POWER_PORTALS = [
    {"name": "টাঙ্গাইল পবিস", "url": "https://pbs.tangail.gov.bd/pages/notices", "base": "https://pbs.tangail.gov.bd", "required_keywords": None},
    {"name": "জামালপুর পবিস", "url": "https://pbs.jamalpur.gov.bd/pages/notices", "base": "https://pbs.jamalpur.gov.bd", "required_keywords": None},
    {"name": "শেরপুর পবিস", "url": "https://pbs.sherpur.gov.bd/pages/notices", "base": "https://pbs.sherpur.gov.bd", "required_keywords": None},
    {
        "name": "কুড়িগ্রাম-লালমনিরহাট পবিস (রৌমারী/রাজিবপুর)",
        "url": "https://pbs.kurigram.gov.bd/pages/notices",
        "base": "https://pbs.kurigram.gov.bd",
        "required_keywords": [
            "রৌমারী", "রোমারী", "রোমারি", "রৌমারি", "rowmari", "roumari",
            "চর রাজিবপুর", "রাজিবপুর", "চরা রাজিবপুর", "rajibpur",
        ],
    },
]

FACEBOOK_RSS_FEEDS = [
    # {"name": "টাঙ্গাইল পবিস ফেসবুক", "url": "https://rss.app/feeds/xxxxxxx.xml"},
]

SHUTDOWN_KEYWORDS = [
    "বিদ্যুৎ বন্ধ", "বিদ্যুৎ সরবরাহ বন্ধ", "সরবরাহ বন্ধ", "বিদ্যুৎ থাকবে না",
    "শাটডাউন", "shutdown", "load shedding", "লোডশেডিং",
    "জরুরি রক্ষণাবেক্ষণ", "রক্ষণাবেক্ষণ কাজ", "বিদ্যুৎ বিচ্ছিন্ন",
    "ফিডার বন্ধ", "সাবস্টেশন বন্ধ", "মেরামত কাজের জন্য বিদ্যুৎ",
]

UPCOMING_HINT_KEYWORDS = [
    "আগামীকাল", "আগামী", "পরশু", "আসন্ন", "tomorrow", "upcoming", "next week",
]

BN_DIGITS = str.maketrans("0123456789", "০১২৩৪৫৬৭৮৯")
EN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
BN_MONTHS = [
    "জানুয়ারি", "ফেব্রুয়ারি", "মার্চ", "এপ্রিল", "মে", "জুন",
    "জুলাই", "আগস্ট", "সেপ্টেম্বর", "অক্টোবর", "নভেম্বর", "ডিসেম্বর",
]
BN_DAYS = ["সোমবার", "মঙ্গলবার", "বুধবার", "বৃহস্পতিবার", "শুক্রবার", "শনিবার", "রবিবার"]


def to_bn(val) -> str:
    return str(val).translate(BN_DIGITS)


def to_en(val) -> str:
    return str(val).translate(EN_DIGITS)


def get_bn_datetime(now: datetime.datetime) -> dict:
    day_name = BN_DAYS[now.weekday()]
    month_name = BN_MONTHS[now.month - 1]
    hour = now.hour
    if hour < 12:
        period = "সকাল"
    elif hour < 17:
        period = "দুপুর"
    elif hour < 20:
        period = "বিকাল"
    else:
        period = "রাত"
    h12 = hour % 12 or 12
    return {
        "date_bn": f"{day_name}, {to_bn(now.day)} {month_name} {to_bn(now.year)}",
        "time_bn": f"{period} {to_bn(h12)}:{to_bn(f'{now.minute:02d}')}",
    }


def map_weather_code(code: int) -> tuple[str, str, bool]:
    c = int(code)
    if c == 0:
        return "☀️", "পরিষ্কার আকাশ", False
    if c in (1, 2):
        return "⛅", "আংশিক মেঘলা", False
    if c == 3:
        return "☁️", "মেঘলা আকাশ", False
    if c in (45, 48):
        return "🌫️", "কুয়াশাচ্ছন্ন", False
    if 51 <= c <= 57:
        return "🌦️", "গুঁড়ি বৃষ্টি", True
    if 61 <= c <= 67:
        return "🌧️", "বৃষ্টির সম্ভাবনা", True
    if 80 <= c <= 82:
        return "🌧️", "দমকা বৃষ্টি", True
    if 95 <= c <= 99:
        return "⛈️", "ঝড় ও বজ্রবৃষ্টি", True
    return "🌤️", "স্বাভাবিক আবহাওয়া", False


def fetch_all_weather() -> list[dict]:
    results = []
    for loc in LOCATIONS:
        url = (
            "https://api.open-meteo.com/v1/forecast"
            f"?latitude={loc['lat']}&longitude={loc['lon']}"
            "&current=temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,wind_speed_10m,wind_gusts_10m"
            "&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,precipitation_sum,wind_gusts_10m_max"
            "&timezone=Asia%2FDhaka&forecast_days=2"
        )
        try:
            r = requests.get(url, timeout=20)
            r.raise_for_status()
            data = r.json()
            cur = data.get("current", {})
            daily = data.get("daily", {})

            icon, desc, _ = map_weather_code(cur.get("weather_code", 0))
            tmr_code = daily.get("weather_code", [0, 0])[1] if len(daily.get("weather_code", [])) > 1 else cur.get("weather_code", 0)
            tmr_icon, tmr_desc, tmr_storm = map_weather_code(tmr_code)
            tmr_rain_prob = round(daily.get("precipitation_probability_max", [0, 0])[1]) if len(daily.get("precipitation_probability_max", [])) > 1 else 0
            tmr_rain_mm = round(float(daily.get("precipitation_sum", [0, 0])[1]), 1) if len(daily.get("precipitation_sum", [])) > 1 else 0.0
            tmr_gust = round(float(daily.get("wind_gusts_10m_max", [0, 0])[1])) if len(daily.get("wind_gusts_10m_max", [])) > 1 else 0

            storm_alert = tmr_storm or tmr_rain_prob >= 35 or tmr_rain_mm >= 1.5 or tmr_gust >= 38

            results.append({
                **loc,
                "ok": True,
                "temp": round(cur.get("temperature_2m", 0)),
                "feels_like": round(cur.get("apparent_temperature", 0)),
                "humidity": round(cur.get("relative_humidity_2m", 0)),
                "wind": round(cur.get("wind_speed_10m", 0)),
                "max_temp": round(daily.get("temperature_2m_max", [0])[0]),
                "min_temp": round(daily.get("temperature_2m_min", [0])[0]),
                "rain_prob": round(daily.get("precipitation_probability_max", [0])[0]),
                "icon": icon,
                "desc": desc,
                "tmr_icon": tmr_icon,
                "tmr_desc": tmr_desc,
                "tmr_rain_prob": tmr_rain_prob,
                "tmr_rain_mm": tmr_rain_mm,
                "tmr_gust": tmr_gust,
                "storm_alert": storm_alert,
            })
        except Exception as e:
            print(f"[WARN] Weather fetch failed for {loc['name']}: {e}")
            results.append({
                **loc,
                "ok": False,
                "temp": "--", "feels_like": "--", "humidity": "--", "wind": "--",
                "max_temp": "--", "min_temp": "--", "rain_prob": "--",
                "icon": "ℹ️", "desc": "ডেটা নেই",
                "tmr_icon": "ℹ️", "tmr_desc": "ডেটা নেই", "tmr_rain_prob": 0,
                "tmr_rain_mm": 0.0, "tmr_gust": 0, "storm_alert": False,
            })
    return results


def matches_any(text: str, keywords: list[str]) -> bool:
    low = (text or "").lower()
    return any(kw.lower() in low for kw in keywords)


def extract_dates_from_text(text: str, default_year: int) -> list[datetime.date]:
    found = []
    en = to_en(text or "")
    for m in re.finditer(r"\b(\d{1,2})[-/](\d{1,2})[-/](\d{4})\b", en):
        try:
            found.append(datetime.date(int(m.group(3)), int(m.group(2)), int(m.group(1))))
        except ValueError:
            pass

    month_map = {
        "জানুয়ারি": 1, "জানুয়ারি": 1, "january": 1, "jan": 1,
        "ফেব্রুয়ারি": 2, "ফেব্রুয়ারি": 2, "february": 2, "feb": 2,
        "মার্চ": 3, "march": 3, "mar": 3,
        "এপ্রিল": 4, "april": 4, "apr": 4,
        "মে": 5, "may": 5,
        "জুন": 6, "june": 6, "jun": 6,
        "জুলাই": 7, "july": 7, "jul": 7,
        "আগস্ট": 8, "অগাস্ট": 8, "august": 8, "aug": 8,
        "সেপ্টেম্বর": 9, "september": 9, "sep": 9,
        "অক্টোবর": 10, "october": 10, "oct": 10,
        "নভেম্বর": 11, "november": 11, "nov": 11,
        "ডিসেম্বর": 12, "december": 12, "dec": 12,
    }
    pattern = r"(\d{1,2})\s*(" + "|".join(month_map.keys()) + r")(?:\s*,?\s*(\d{4}))?"
    for m in re.finditer(pattern, en, flags=re.IGNORECASE):
        d = int(m.group(1))
        mon = month_map.get(m.group(2).lower())
        y = int(m.group(3)) if m.group(3) else default_year
        if mon:
            try:
                found.append(datetime.date(y, mon, d))
            except ValueError:
                pass
    return found


def evaluate_upcoming_notice(text: str, pub_date: datetime.date | None, today: datetime.date) -> tuple[bool, str]:
    tomorrow = today + datetime.timedelta(days=1)
    max_future = today + datetime.timedelta(days=UPCOMING_MAX_DAYS)

    dates = extract_dates_from_text(text, today.year)
    if dates:
        future = sorted(d for d in dates if tomorrow <= d <= max_future)
        if future:
            return True, to_bn(future[0].strftime("%d-%m-%Y"))
        return False, ""

    if matches_any(text, UPCOMING_HINT_KEYWORDS) and pub_date and pub_date >= today:
        return True, "আগামীকাল / সামনের দিন"

    return False, ""


def fetch_power_shutdown_notices(today: datetime.date) -> list[dict]:
    notices = []
    seen = set()
    headers = {"User-Agent": "Mozilla/5.0 (compatible; WeatherPowerBot/2.1)"}

    for portal in POWER_PORTALS:
        try:
            # verify=False শুধুমাত্র বাংলাদেশের .gov.bd পোর্টালের অসম্পূর্ণ SSL চেইন সমাধানের জন্য
            r = requests.get(portal["url"], headers=headers, timeout=20, verify=False)
            if r.status_code != 200:
                continue
            soup = BeautifulSoup(r.text, "html.parser")
            for tr in soup.find_all("tr"):
                raw_text = re.sub(r"\s+", " ", tr.get_text(" ", strip=True))
                if len(raw_text) < 10:
                    continue
                if not matches_any(raw_text, SHUTDOWN_KEYWORDS):
                    continue
                if portal["required_keywords"] and not matches_any(raw_text, portal["required_keywords"]):
                    continue

                a = tr.find("a", href=True)
                href = a["href"].strip() if a else portal["url"]
                if not href.startswith("http"):
                    href = portal["base"] + (href if href.startswith("/") else "/" + href)

                dates = extract_dates_from_text(raw_text, today.year)
                pub_date = dates[0] if dates else None
                is_up, disp_date = evaluate_upcoming_notice(raw_text, pub_date, today)
                if not is_up:
                    continue

                title = re.sub(r"^[০-৯0-9]+\s+", "", raw_text)
                title = title.replace("দেখুন", "").replace("ডাউনলোড", "").strip()
                key = title.lower()[:80]
                if key not in seen:
                    seen.add(key)
                    notices.append({
                        "source": portal["name"],
                        "title": title,
                        "date_text": disp_date,
                        "url": href,
                    })
        except Exception as e:
            print(f"[WARN] Portal fetch failed ({portal['name']}): {e}")

    rss_sources = [
        (
            "https://news.google.com/rss/search?q="
            + urllib.parse.quote('(টাঙ্গাইল OR জামালপুর OR শেরপুর) ("বিদ্যুৎ বন্ধ" OR "বিদ্যুৎ সরবরাহ বন্ধ" OR "বিদ্যুৎ থাকবে না" OR "শাটডাউন") when:2d')
            + "&hl=bn&gl=BD&ceid=BD:bn",
            None,
        ),
        (
            "https://news.google.com/rss/search?q="
            + urllib.parse.quote('("চর রাজিবপুর" OR রাজিবপুর OR রৌমারী OR রোমারী) ("বিদ্যুৎ বন্ধ" OR "বিদ্যুৎ সরবরাহ বন্ধ" OR "বিদ্যুৎ থাকবে না" OR "শাটডাউন") when:2d')
            + "&hl=bn&gl=BD&ceid=BD:bn",
            None,
        ),
        (
            "https://news.google.com/rss/search?q="
            + urllib.parse.quote('site:facebook.com (টাঙ্গাইল OR জামালপুর OR শেরপুর OR রৌমারী OR "চর রাজিবপুর") ("বিদ্যুৎ বন্ধ" OR "বিদ্যুৎ সরবরাহ বন্ধ" OR "জরুরি বিজ্ঞপ্তি") when:2d')
            + "&hl=bn&gl=BD&ceid=BD:bn",
            "Facebook (পাবলিক)",
        ),
    ]
    for fb in FACEBOOK_RSS_FEEDS:
        rss_sources.append((fb["url"], fb.get("name", "Facebook পেজ")))

    for rss_url, default_src in rss_sources:
        try:
            feed = feedparser.parse(rss_url)
            for entry in feed.entries[:10]:
                title = re.sub(r"\s+", " ", entry.get("title", "")).strip()
                summary = re.sub(r"<[^>]+>", " ", entry.get("summary", ""))
                combined = f"{title} {summary}"
                if not matches_any(combined, SHUTDOWN_KEYWORDS):
                    continue
                if not matches_any(combined, ALLOWED_POWER_AREAS):
                    continue

                pub_date = None
                if entry.get("published_parsed"):
                    pp = entry.published_parsed
                    pub_date = datetime.date(pp.tm_year, pp.tm_mon, pp.tm_mday)

                is_up, disp_date = evaluate_upcoming_notice(combined, pub_date, today)
                if not is_up:
                    continue

                src_name = default_src or (entry.get("source", {}).get("title") if isinstance(entry.get("source"), dict) else "অনলাইন নিউজ")
                key = title.lower()[:80]
                if key not in seen:
                    seen.add(key)
                    notices.append({
                        "source": src_name,
                        "title": title,
                        "date_text": disp_date,
                        "url": entry.get("link", ""),
                    })
        except Exception as e:
            print(f"[WARN] RSS fetch failed ({rss_url}): {e}")

    return notices


def img_data_uri(filename: str) -> str:
    data = (ASSETS_DIR / filename).read_bytes()
    b64 = base64.b64encode(data).decode("ascii")
    return f"data:image/jpeg;base64,{b64}"


def font_face_css() -> str:
    f_title = (FONTS_DIR / "Li Alinur Ullas Unicode.ttf").resolve().as_uri()
    f_area = (FONTS_DIR / "Li Chayana Teesta Unicode.ttf").resolve().as_uri()
    f_body = (FONTS_DIR / "Li Nahida Bornomala Unicode.ttf").resolve().as_uri()
    f_italic = (FONTS_DIR / "Li Nahida Bornomala Unicode Italic.ttf").resolve().as_uri()
    f_clean_b = (FONTS_DIR / "NotoSansBengali-Bold.ttf").resolve().as_uri()
    f_clean_r = (FONTS_DIR / "NotoSansBengali-Regular.ttf").resolve().as_uri()
    return f"""
    @font-face {{ font-family: 'BnTitle'; src: url('{f_title}') format('truetype'); font-weight: 700; }}
    @font-face {{ font-family: 'BnArea';  src: url('{f_area}') format('truetype'); font-weight: 700; }}
    @font-face {{ font-family: 'BnBody';  src: url('{f_body}') format('truetype'); font-weight: 400; }}
    @font-face {{ font-family: 'BnItalic';src: url('{f_italic}') format('truetype'); font-style: italic; }}
    @font-face {{ font-family: 'CleanBn'; src: url('{f_clean_r}') format('truetype'); font-weight: 400; }}
    @font-face {{ font-family: 'CleanBn'; src: url('{f_clean_b}') format('truetype'); font-weight: 700; }}
    """


def build_morning_html(weather_list: list[dict], notices: list[dict], dt_info: dict) -> str:
    cards_html = ""
    for w in weather_list:
        cards_html += f"""
        <div class="card" style="background: linear-gradient(145deg, {w['bg1']}, {w['bg2']}); border-color: {w['accent']};">
          <div class="top-bar" style="background: {w['accent']};"></div>
          <div class="card-head">
            <div class="area-name">{w['icon']} {html.escape(w['name'])}</div>
            <div class="area-sub">{html.escape(w['sub'])}</div>
          </div>
          <div class="temp-row">
            <div class="temp-big" style="color: {w['accent']};">{to_bn(w['temp'])}°সে</div>
            <div class="cond-text">{html.escape(w['desc'])}</div>
          </div>
          <div class="range-row">সর্বোচ্চ {to_bn(w['max_temp'])}°সে &nbsp;•&nbsp; সর্বনিম্ন {to_bn(w['min_temp'])}°সে</div>
          <div class="stat-pill">বৃষ্টি: {to_bn(w['rain_prob'])}% &nbsp;|&nbsp; আর্দ্রতা: {to_bn(w['humidity'])}% &nbsp;|&nbsp; বাতাস: {to_bn(w['wind'])} কি.মি.</div>
        </div>
        """

    has_notice = len(notices) > 0
    banner_cls = "banner alert" if has_notice else "banner ok"
    banner_txt = (
        f"⚡ আসন্ন বিদ্যুৎ নোটিশ: আগামী দিনগুলোতে {to_bn(len(notices))}টি বিদ্যুৎ বন্ধের নোটিশ পাওয়া গেছে — বিস্তারিত নিচে দেখুন"
        if has_notice
        else "⚡ আসন্ন বিদ্যুৎ আপডেট (টাঙ্গাইল, শেরপুর, জামালপুর, রৌমারী ও রাজিবপুর): কোনো নোটিশ নাই"
    )

    return f"""<!DOCTYPE html>
<html lang="bn">
<head><meta charset="UTF-8"><style>
{font_face_css()}
* {{ box-sizing: border-box; margin: 0; padding: 0; }}
body {{ width: 1200px; height: 900px; overflow: hidden; background: radial-gradient(circle at top right, #1E3A8A 0%, #0F172A 55%, #090D16 100%); color: #F8FAFC; font-family: 'BnBody', sans-serif; display: flex; flex-direction: column; }}
.header {{ background: linear-gradient(90deg, #1E3A8A 0%, #2563EB 55%, #0EA5E9 100%); padding: 24px 36px; display: flex; justify-content: space-between; align-items: center; border-bottom: 6px solid #F59E0B; }}
.title {{ font-family: 'BnTitle', sans-serif; font-size: 40px; color: #FFFFFF; text-shadow: 0 3px 10px rgba(0,0,0,0.35); }}
.subtitle {{ font-size: 19px; color: #FEF08A; margin-top: 6px; }}
.date-box {{ background: rgba(15, 23, 42, 0.85); border: 2px solid #F59E0B; border-radius: 16px; padding: 12px 22px; text-align: center; min-width: 280px; }}
.date-main {{ font-family: 'BnArea', sans-serif; font-size: 20px; color: #FFFFFF; }}
.date-time {{ font-size: 17px; color: #FDE68A; margin-top: 4px; }}
.grid {{ flex: 1; display: grid; grid-template-columns: repeat(3, 1fr); gap: 22px; padding: 26px 36px 20px 36px; }}
.card {{ border-radius: 20px; border: 2px solid; padding: 18px 20px 16px 20px; position: relative; display: flex; flex-direction: column; justify-content: space-between; box-shadow: 0 12px 26px rgba(0,0,0,0.38); }}
.top-bar {{ position: absolute; top: 0; left: 22px; right: 22px; height: 5px; border-radius: 0 0 6px 6px; }}
.card-head {{ display: flex; justify-content: space-between; align-items: baseline; }}
.area-name {{ font-family: 'BnArea', sans-serif; font-size: 26px; color: #FFFFFF; }}
.area-sub {{ font-size: 15px; color: #E2E8F0; opacity: 0.9; }}
.temp-row {{ display: flex; justify-content: space-between; align-items: center; margin: 10px 0 6px 0; }}
.temp-big {{ font-family: 'BnTitle', sans-serif; font-size: 46px; line-height: 1; }}
.cond-text {{ font-family: 'BnArea', sans-serif; font-size: 20px; color: #F8FAFC; text-align: right; }}
.range-row {{ font-size: 17px; color: #FDE68A; margin-bottom: 10px; }}
.stat-pill {{ background: rgba(15, 23, 42, 0.78); border-radius: 10px; padding: 8px 12px; font-size: 15.5px; color: #E2E8F0; text-align: center; }}
.footer {{ padding: 0 36px 26px 36px; }}
.banner {{ border-radius: 16px; padding: 16px 24px; text-align: center; font-family: 'BnArea', sans-serif; font-size: 21px; color: #FFFFFF; box-shadow: 0 8px 20px rgba(0,0,0,0.35); }}
.banner.ok {{ background: linear-gradient(90deg, #047857, #10B981); border: 2px solid #A7F3D0; }}
.banner.alert {{ background: linear-gradient(90deg, #B91C1C, #EA580C); border: 2px solid #FDE047; }}
</style></head>
<body>
  <div class="header">
    <div><div class="title">🌅 সকালের আবহাওয়া ও বিদ্যুৎ আপডেট</div><div class="subtitle">টাঙ্গাইল • জামালপুর • শেরপুর • চর রাজিবপুর • রৌমারী • ফুলছড়ি</div></div>
    <div class="date-box"><div class="date-main">{dt_info['date_bn']}</div><div class="date-time">⏰ {dt_info['time_bn']}</div></div>
  </div>
  <div class="grid">{cards_html}</div>
  <div class="footer"><div class="{banner_cls}">{banner_txt}</div></div>
</body></html>"""


def build_night_html(weather_list: list[dict], notices: list[dict], dt_info: dict) -> str:
    storm_cards = ""
    for w in weather_list:
        is_risk = w["storm_alert"]
        badge_bg = "#DC2626" if is_risk else "#059669"
        badge_txt = "⚠️ ঝড়-বৃষ্টির শঙ্কা" if is_risk else "✅ স্বাভাবিক"
        border_col = "#F97316" if is_risk else "#38BDF8"
        storm_cards += f"""
        <div class="ncard" style="border-color: {border_col};">
          <div class="ncard-top"><span class="narea">{w['tmr_icon']} {html.escape(w['name'])}</span><span class="nbadge" style="background: {badge_bg};">{badge_txt}</span></div>
          <div class="ndesc">আগামীকাল: {html.escape(w['tmr_desc'])}</div>
          <div class="nmeta">বৃষ্টির সম্ভাবনা: {to_bn(w['tmr_rain_prob'])}% &nbsp;|&nbsp; দমকা হাওয়া: {to_bn(w['tmr_gust'])} কি.মি./ঘণ্টা</div>
        </div>"""

    if notices:
        notice_items = ""
        for i, n in enumerate(notices[:4], 1):
            notice_items += f"""
            <div class="notice-row"><span class="n-num">{to_bn(i)}</span>
              <div class="n-body"><div class="n-src">[{html.escape(n['source'])}] • তারিখ: {html.escape(n['date_text'])}</div><div class="n-title">{html.escape(n['title'][:110])}</div></div>
            </div>"""
        power_panel = f"""<div class="power-box has-notice"><div class="phead">⚡ আগামীকাল ও সামনের দিনের বিদ্যুৎ বন্ধের নোটিশ ({to_bn(len(notices))}টি)</div>{notice_items}</div>"""
    else:
        power_panel = """<div class="power-box no-notice"><div class="phead">⚡ বিদ্যুৎ বন্ধের নোটিশ (টাঙ্গাইল, শেরপুর, জামালপুর, রৌমারী ও চর রাজিবপুর)</div><div class="none-msg">✅ নাই — আগামীকাল ও সামনের দিনগুলোতে কোনো বিদ্যুৎ বন্ধের নোটিশ পাওয়া যায়নি।</div></div>"""

    return f"""<!DOCTYPE html>
<html lang="bn"><head><meta charset="UTF-8"><style>
{font_face_css()}
* {{ box-sizing: border-box; margin: 0; padding: 0; }}
body {{ width: 1200px; height: 900px; overflow: hidden; background: radial-gradient(circle at top left, #312E81 0%, #0F172A 55%, #050814 100%); color: #F8FAFC; font-family: 'BnBody', sans-serif; display: flex; flex-direction: column; }}
.header {{ background: linear-gradient(90deg, #1E1B4B 0%, #4338CA 55%, #7C3AED 100%); padding: 22px 36px; display: flex; justify-content: space-between; align-items: center; border-bottom: 6px solid #FBBF24; }}
.title {{ font-family: 'BnTitle', sans-serif; font-size: 38px; color: #FFFFFF; }}
.subtitle {{ font-size: 18px; color: #DDD6FE; margin-top: 5px; }}
.date-box {{ background: rgba(15, 23, 42, 0.85); border: 2px solid #FBBF24; border-radius: 16px; padding: 10px 20px; text-align: center; min-width: 270px; }}
.date-main {{ font-family: 'BnArea', sans-serif; font-size: 19px; color: #FFFFFF; }}
.date-time {{ font-size: 16px; color: #FDE68A; margin-top: 4px; }}
.content {{ flex: 1; padding: 22px 36px; display: flex; flex-direction: column; gap: 20px; }}
.power-box {{ border-radius: 18px; padding: 18px 24px; border: 2px solid; }}
.power-box.no-notice {{ background: linear-gradient(90deg, #064E3B, #047857); border-color: #6EE7B7; }}
.power-box.has-notice {{ background: linear-gradient(135deg, #7C2D12, #991B1B); border-color: #FDE047; }}
.phead {{ font-family: 'BnArea', sans-serif; font-size: 23px; color: #FEF08A; margin-bottom: 10px; }}
.none-msg {{ font-family: 'BnArea', sans-serif; font-size: 21px; color: #FFFFFF; }}
.notice-row {{ display: flex; align-items: flex-start; gap: 12px; margin-top: 8px; background: rgba(0,0,0,0.28); padding: 10px 14px; border-radius: 12px; }}
.n-num {{ background: #FBBF24; color: #0F172A; font-family: 'BnTitle', sans-serif; width: 28px; height: 28px; border-radius: 50%; display: flex; align-items: center; justify-content: center; flex-shrink: 0; font-size: 17px; }}
.n-src {{ font-size: 14px; color: #FDE68A; }}
.n-title {{ font-size: 17px; color: #FFFFFF; margin-top: 2px; }}
.sec-title {{ font-family: 'BnArea', sans-serif; font-size: 23px; color: #93C5FD; margin-bottom: 10px; }}
.ngrid {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 16px; }}
.ncard {{ background: rgba(30, 41, 59, 0.88); border: 2px solid; border-radius: 16px; padding: 14px 16px; display: flex; flex-direction: column; gap: 8px; }}
.ncard-top {{ display: flex; justify-content: space-between; align-items: center; }}
.narea {{ font-family: 'BnArea', sans-serif; font-size: 22px; color: #FFFFFF; }}
.nbadge {{ font-size: 13.5px; color: #FFFFFF; padding: 4px 10px; border-radius: 999px; font-family: 'BnArea', sans-serif; }}
.ndesc {{ font-size: 17px; color: #FDE68A; }}
.nmeta {{ font-size: 15px; color: #CBD5E1; background: rgba(15,23,42,0.75); padding: 6px 10px; border-radius: 8px; }}
</style></head>
<body>
  <div class="header">
    <div><div class="title">🌙 রাতের বিদ্যুৎ ও ঝড়-বৃষ্টি আপডেট</div><div class="subtitle">আগামীকাল ও সামনের দিনগুলোর জরুরি নোটিশ ও আবহাওয়া সতর্কতা</div></div>
    <div class="date-box"><div class="date-main">{dt_info['date_bn']}</div><div class="date-time">⏰ {dt_info['time_bn']}</div></div>
  </div>
  <div class="content">{power_panel}<div><div class="sec-title">⛈️ আগামীকালের ঝড়-বৃষ্টি পূর্বাভাস (৬টি এলাকা)</div><div class="ngrid">{storm_cards}</div></div></div>
</body></html>"""


def build_telecom_morning_html(dt_info: dict) -> str:
    tower_uri = img_data_uri("telecom_tower.jpg")
    pg_uri = img_data_uri("pg_generator.jpg")
    vest_uri = img_data_uri("safety_vest.jpg")

    rules = [
        ("ধাপ ১", "PG প্রস্তুতি ও জরুরি মালামাল", "পোর্টেবল জেনারেটর (PG) পরিষ্কার ও চেক করে গাড়িতে উঠান; চাবি, কেবল এবং পর্যাপ্ত তেল (Fuel) অবশ্যই সাথে নিন।", "#F59E0B", "#FBBF24", False),
        ("ধাপ ২", "সেফটি জুতা, ভেস্ট ও টুলস", "সাইটে বের হওয়ার আগে অবশ্যই সেফটি জুতা, রিফ্লেক্টিভ ভেস্ট এবং কাজের জন্য যথাযথ সব টুলস সাথে রাখুন।", "#38BDF8", "#7DD3FC", False),
        ("ধাপ ৩", "সতর্ক ও নিরাপদ ড্রাইভিং", "রাস্তায় চলাচলের সময় ড্রাইভারকে সর্বদা সাবধানে ও নিয়ন্ত্রিত গতিতে গাড়ি চালানোর নির্দেশ দিন।", "#34D399", "#6EE7B7", False),
        ("ধাপ ৪", "টেস্টার দিয়ে চেক (অত্যন্ত জরুরি)", "সাইটে ঢোকার সময় গ্রিল, গেট ও MDB-সহ প্রতিটি ধাতব জিনিস অবশ্যই টেস্টার দিয়ে চেক করে তবেই হাত দিন।", "#FB7185", "#FDA4AF", False),
        ("ধাপ ৫", "মেইন ব্রেকার OFF করে PG কানেকশন", "PG নামিয়ে স্টার্ট দেওয়ার আগে অবশ্যই মেইন ব্রেকার বন্ধ (OFF) করে নিরাপদভাবে কানেকশন দিন।", "#F97316", "#FDBA74", False),
        ("ধাপ ৬", "অন-কল স্ক্রিনশট ও ফেক PG রান নিষেধাজ্ঞা", "পিজি চালানোর আগে অবশ্যই অন কলের কাছ থেকে গ্রুপে স্ক্রিনশট নিয়ে পিজি স্টার্ট করুন। কেউ কখনো ফেক বা ভুয়া পিজি রান দেবেন না। ফেক ব্রেকার অফ করে পিজি চালানো সম্পূর্ণ নিষিদ্ধ।", "#EF4444", "#FDE047", True),
    ]
    items_html = ""
    for idx, (step_lbl, head, body, col, head_col, is_warn) in enumerate(rules):
        extra_cls = " step-warn" if is_warn else ""
        connector = '<div class="step-line"></div>' if idx < len(rules) - 1 else ""
        items_html += f"""
        <div class="step-row">
          <div class="step-rail">
            <div class="step-badge" style="background: {col};">{step_lbl}</div>
            {connector}
          </div>
          <div class="step-card{extra_cls}" style="border-left: 8px solid {col};">
            <div class="s-head" style="color: {head_col};">{head}</div>
            <div class="s-body">{body}</div>
          </div>
        </div>"""

    return f"""<!DOCTYPE html>
<html lang="bn"><head><meta charset="UTF-8"><style>
{font_face_css()}
* {{ box-sizing: border-box; margin: 0; padding: 0; }}
body {{
  width: 1080px; height: 1580px; overflow: hidden; position: relative;
  font-family: 'CleanBn', 'BnBody', sans-serif; color: #F8FAFC;
  background: #090F1E;
}}
.bg-tower {{
  position: absolute; inset: 0;
  background-image: url('{tower_uri}');
  background-size: cover; background-position: center;
  opacity: 0.16; filter: saturate(1.15) contrast(1.08);
}}
.bg-overlay {{
  position: absolute; inset: 0;
  background: linear-gradient(160deg, rgba(9,15,30,0.95) 0%, rgba(15,23,42,0.89) 55%, rgba(30,41,59,0.93) 100%);
}}
.wrap {{ position: relative; z-index: 2; height: 100%; display: flex; flex-direction: column; }}
.header {{
  background: linear-gradient(90deg, #B45309 0%, #D97706 50%, #F59E0B 100%);
  padding: 20px 28px; display: flex; justify-content: space-between; align-items: center;
  border-bottom: 5px solid #FEF08A; box-shadow: 0 8px 24px rgba(0,0,0,0.45);
}}
.h-title {{ font-family: 'BnArea', 'CleanBn', sans-serif; font-size: 35px; font-weight: 700; color: #FFFFFF; text-shadow: 0 2px 8px rgba(0,0,0,0.35); }}
.h-sub {{ font-family: 'CleanBn', sans-serif; font-size: 19px; font-weight: 700; color: #FEF9C3; margin-top: 4px; }}
.date-pill {{
  background: rgba(9,15,30,0.92); border: 2px solid #FEF08A; border-radius: 14px;
  padding: 10px 16px; text-align: center; min-width: 245px; flex-shrink: 0;
}}
.d-main {{ font-family: 'CleanBn', sans-serif; font-size: 17.5px; font-weight: 700; color: #FFFFFF; }}
.d-time {{ font-family: 'CleanBn', sans-serif; font-size: 17px; color: #FDE047; margin-top: 3px; font-weight: 700; }}

.photo-strip {{
  display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 16px;
  padding: 18px 28px 10px 28px;
}}
.p-card {{
  background: #020617; border-radius: 18px; overflow: hidden;
  border: 2.5px solid rgba(251,191,36,0.8); box-shadow: 0 10px 24px rgba(0,0,0,0.45);
  display: flex; flex-direction: column;
}}
.p-card.vest-card {{ border-color: #38BDF8; }}
.p-card.tower-card {{ border-color: #34D399; }}
.p-img-box {{ height: 215px; width: 100%; overflow: hidden; background: #020617; }}
.p-img-box img {{ width: 100%; height: 100%; display: block; }}
.img-pg {{ object-fit: contain; padding: 6px; }}
.img-vest {{ object-fit: cover; object-position: center 15%; }}
.img-tower {{ object-fit: cover; object-position: center 35%; }}
.p-cap {{
  background: rgba(15,23,42,0.96); padding: 9px 10px; text-align: center;
  font-family: 'CleanBn', sans-serif; font-size: 18.5px; font-weight: 700; color: #FEF08A;
  border-top: 1px solid rgba(255,255,255,0.12);
}}
.vest-card .p-cap {{ color: #7DD3FC; }}
.tower-card .p-cap {{ color: #6EE7B7; }}

.sec-bar {{
  margin: 4px 28px 8px 28px; display: flex; align-items: center; gap: 12px;
}}
.sec-pill {{
  background: linear-gradient(90deg, #F59E0B, #FBBF24); color: #0F172A;
  font-family: 'CleanBn', sans-serif; font-size: 20px; font-weight: 700;
  padding: 6px 18px; border-radius: 999px; white-space: nowrap;
}}
.sec-line {{ flex: 1; height: 2px; background: linear-gradient(90deg, rgba(251,191,36,0.75), rgba(251,191,36,0.05)); }}

.steps-wrap {{
  flex: 1; padding: 4px 28px 12px 28px;
  display: flex; flex-direction: column; justify-content: space-between; gap: 11px;
}}
.step-row {{ display: flex; align-items: stretch; gap: 14px; flex: 1; }}
.step-rail {{
  width: 92px; flex-shrink: 0; display: flex; flex-direction: column; align-items: center;
}}
.step-badge {{
  width: 92px; padding: 11px 6px; border-radius: 14px; text-align: center;
  color: #0F172A; font-family: 'CleanBn', sans-serif; font-size: 22px; font-weight: 700;
  box-shadow: 0 4px 14px rgba(0,0,0,0.4);
}}
.step-line {{
  flex: 1; width: 4px; margin-top: 6px; border-radius: 2px;
  background: linear-gradient(180deg, rgba(251,191,36,0.8), rgba(148,163,184,0.25));
}}
.step-card {{
  flex: 1; background: rgba(15, 23, 42, 0.92); border-radius: 16px;
  padding: 13px 20px; border: 1px solid rgba(255,255,255,0.14);
  box-shadow: 0 8px 20px rgba(0,0,0,0.38); display: flex; flex-direction: column; justify-content: center;
}}
.step-card.step-warn {{
  background: linear-gradient(135deg, rgba(153,27,27,0.72), rgba(15,23,42,0.95));
  border: 2px solid rgba(248,113,113,0.85);
}}
.s-head {{ font-family: 'CleanBn', sans-serif; font-size: 26px; font-weight: 700; margin-bottom: 5px; line-height: 1.25; }}
.s-body {{ font-family: 'CleanBn', sans-serif; font-size: 22.5px; font-weight: 400; color: #FFFFFF; line-height: 1.42; }}

.alert-strip {{
  margin: 0 28px 12px 28px;
  background: linear-gradient(90deg, #991B1B 0%, #DC2626 50%, #991B1B 100%);
  border: 2px solid #FCA5A5; border-radius: 14px; padding: 13px 18px;
  text-align: center; font-family: 'CleanBn', sans-serif; font-size: 22px; font-weight: 700; color: #FFFFFF;
  box-shadow: 0 6px 18px rgba(220,38,38,0.4);
}}
.footer {{
  background: rgba(2, 6, 23, 0.95); border-top: 3px solid #F59E0B;
  padding: 13px 28px; text-align: center; font-family: 'CleanBn', sans-serif;
  font-size: 20.5px; font-weight: 700; color: #FEF08A;
}}
</style></head>
<body>
  <div class="bg-tower"></div><div class="bg-overlay"></div>
  <div class="wrap">
    <div class="header">
      <div>
        <div class="h-title">⚡ টেলিকম সাইট ও PG অপারেশন — সকালের নির্দেশনা</div>
        <div class="h-sub">সাইটে বের হওয়ার আগে ও PG চালানোর পূর্বে ধাপে ধাপে সেফটি চেকলিস্ট</div>
      </div>
      <div class="date-pill"><div class="d-main">{dt_info['date_bn']}</div><div class="d-time">⏰ {dt_info['time_bn']}</div></div>
    </div>

    <div class="photo-strip">
      <div class="p-card">
        <div class="p-img-box"><img class="img-pg" src="{pg_uri}" alt="PG Generator"/></div>
        <div class="p-cap">🔧 পোর্টেবল জেনারেটর (PG)</div>
      </div>
      <div class="p-card vest-card">
        <div class="p-img-box"><img class="img-vest" src="{vest_uri}" alt="Full Safety Vest"/></div>
        <div class="p-cap">🦺 ফুল সেফটি (ভেস্ট ও PPE)</div>
      </div>
      <div class="p-card tower-card">
        <div class="p-img-box"><img class="img-tower" src="{tower_uri}" alt="Telecom Tower"/></div>
        <div class="p-cap">📡 টেলিকম টাওয়ার সাইট</div>
      </div>
    </div>

    <div class="sec-bar">
      <div class="sec-pill">📋 ধাপে ধাপে করণীয় নির্দেশনা</div>
      <div class="sec-line"></div>
    </div>

    <div class="steps-wrap">{items_html}</div>

    <div class="alert-strip">🚫 ফেক / ভুয়া PG রান এবং ফেক ব্রেকার OFF করে PG চালানো সম্পূর্ণ নিষিদ্ধ!</div>
    <div class="footer">🛡️ আপনার নিরাপত্তাই প্রথম অগ্রাধিকার — প্রতিটি ধাপ মেনে নিরাপদে কাজ করুন</div>
  </div>
</body></html>"""


def build_telecom_evening_html(dt_info: dict) -> str:
    tower_uri = img_data_uri("telecom_tower.jpg")
    pg_uri = img_data_uri("pg_generator.jpg")
    vest_uri = img_data_uri("safety_vest.jpg")

    steps = [
        ("ধাপ ১", "প্রতিটি ব্রেকার ON ও মডিউল বসানো", "সাইট থেকে বের হওয়ার আগে প্রতিটি ব্রেকার সঠিকভাবে উঠিয়ে দিন এবং প্রতিটি মডিউল নিজ জায়গায় ঠিকভাবে লাগিয়ে দিন।", "#34D399", "#6EE7B7"),
        ("ধাপ ২", "কেবল চেক ও ভালোভাবে টাইট দেওয়া", "প্রতিটি পাওয়ার ও PG কেবল ভালোভাবে চেক করুন এবং সব কানেকশন শক্তভাবে টাইট দেওয়া হয়েছে কিনা নিশ্চিত করুন।", "#38BDF8", "#7DD3FC"),
        ("ধাপ ৩", "MDB বক্স ভালোভাবে আটকানো", "কাজ শেষে MDB ও ক্যাবিনেটের দরজা ভালোভাবে বন্ধ করে প্রপারলি লক করে দিন।", "#FBBF24", "#FDE047"),
        ("ধাপ ৪", "প্রতিটি তালা চেক ও ছবি আপডেট", "বের হওয়ার সময় গেট ও গ্রিলের প্রতিটি তালা প্রপারলি লেগেছে কিনা হাত দিয়ে টেনে চেক করুন এবং তালার ছবি গ্রুপে আপডেট দিন।", "#FB7185", "#FDA4AF"),
        ("ধাপ ৫", "পুরো সাইটের ছবি ও নিরাপদে ফেরা", "সবশেষে পুরো সাইটের পরিষ্কার ছবি গ্রুপে আপডেট দিন এবং PG, কেবল ও টুলস গুছিয়ে সাবধানতার সাথে অফিসে ফিরে আসুন।", "#C084FC", "#D8B4FE"),
    ]
    items_html = ""
    for idx, (step_lbl, head, body, col, head_col) in enumerate(steps):
        connector = '<div class="step-line"></div>' if idx < len(steps) - 1 else ""
        items_html += f"""
        <div class="step-row">
          <div class="step-rail">
            <div class="step-badge" style="background: {col};">{step_lbl}</div>
            {connector}
          </div>
          <div class="step-card" style="border-left: 8px solid {col};">
            <div class="s-head" style="color: {head_col};">{head}</div>
            <div class="s-body">{body}</div>
          </div>
        </div>"""

    return f"""<!DOCTYPE html>
<html lang="bn"><head><meta charset="UTF-8"><style>
{font_face_css()}
* {{ box-sizing: border-box; margin: 0; padding: 0; }}
body {{
  width: 1080px; height: 1440px; overflow: hidden; position: relative;
  font-family: 'CleanBn', 'BnBody', sans-serif; color: #F8FAFC;
  background: #07111A;
}}
.bg-tower {{
  position: absolute; inset: 0;
  background-image: url('{tower_uri}');
  background-size: cover; background-position: center;
  opacity: 0.18; filter: contrast(1.1);
}}
.bg-overlay {{
  position: absolute; inset: 0;
  background: linear-gradient(160deg, rgba(7,17,26,0.95) 0%, rgba(15,23,42,0.89) 55%, rgba(6,78,59,0.84) 100%);
}}
.wrap {{ position: relative; z-index: 2; height: 100%; display: flex; flex-direction: column; }}
.header {{
  background: linear-gradient(90deg, #065F46 0%, #059669 50%, #10B981 100%);
  padding: 20px 28px; display: flex; justify-content: space-between; align-items: center;
  border-bottom: 5px solid #6EE7B7; box-shadow: 0 8px 24px rgba(0,0,0,0.45);
}}
.h-title {{ font-family: 'BnArea', 'CleanBn', sans-serif; font-size: 35px; font-weight: 700; color: #FFFFFF; text-shadow: 0 2px 8px rgba(0,0,0,0.35); }}
.h-sub {{ font-family: 'CleanBn', sans-serif; font-size: 19px; font-weight: 700; color: #D1FAE5; margin-top: 4px; }}
.date-pill {{
  background: rgba(9,15,30,0.92); border: 2px solid #6EE7B7; border-radius: 14px;
  padding: 10px 16px; text-align: center; min-width: 245px; flex-shrink: 0;
}}
.d-main {{ font-family: 'CleanBn', sans-serif; font-size: 17.5px; font-weight: 700; color: #FFFFFF; }}
.d-time {{ font-family: 'CleanBn', sans-serif; font-size: 17px; color: #6EE7B7; margin-top: 3px; font-weight: 700; }}

.photo-strip {{
  display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 16px;
  padding: 18px 28px 10px 28px;
}}
.p-card {{
  background: #020617; border-radius: 18px; overflow: hidden;
  border: 2.5px solid #34D399; box-shadow: 0 10px 24px rgba(0,0,0,0.45);
  display: flex; flex-direction: column;
}}
.p-card.vest-card {{ border-color: #38BDF8; }}
.p-card.pg-card {{ border-color: #F59E0B; }}
.p-img-box {{ height: 215px; width: 100%; overflow: hidden; background: #020617; }}
.p-img-box img {{ width: 100%; height: 100%; display: block; }}
.img-tower {{ object-fit: cover; object-position: center 35%; }}
.img-vest {{ object-fit: cover; object-position: center 15%; }}
.img-pg {{ object-fit: contain; padding: 6px; }}
.p-cap {{
  background: rgba(15,23,42,0.96); padding: 9px 10px; text-align: center;
  font-family: 'CleanBn', sans-serif; font-size: 18.5px; font-weight: 700; color: #6EE7B7;
  border-top: 1px solid rgba(255,255,255,0.12);
}}
.vest-card .p-cap {{ color: #7DD3FC; }}
.pg-card .p-cap {{ color: #FEF08A; }}

.sec-bar {{
  margin: 4px 28px 8px 28px; display: flex; align-items: center; gap: 12px;
}}
.sec-pill {{
  background: linear-gradient(90deg, #10B981, #34D399); color: #0F172A;
  font-family: 'CleanBn', sans-serif; font-size: 20px; font-weight: 700;
  padding: 6px 18px; border-radius: 999px; white-space: nowrap;
}}
.sec-line {{ flex: 1; height: 2px; background: linear-gradient(90deg, rgba(52,211,153,0.75), rgba(52,211,153,0.05)); }}

.steps-wrap {{
  flex: 1; padding: 4px 28px 12px 28px;
  display: flex; flex-direction: column; justify-content: space-between; gap: 12px;
}}
.step-row {{ display: flex; align-items: stretch; gap: 14px; flex: 1; }}
.step-rail {{
  width: 92px; flex-shrink: 0; display: flex; flex-direction: column; align-items: center;
}}
.step-badge {{
  width: 92px; padding: 11px 6px; border-radius: 14px; text-align: center;
  color: #0F172A; font-family: 'CleanBn', sans-serif; font-size: 22px; font-weight: 700;
  box-shadow: 0 4px 14px rgba(0,0,0,0.4);
}}
.step-line {{
  flex: 1; width: 4px; margin-top: 6px; border-radius: 2px;
  background: linear-gradient(180deg, rgba(52,211,153,0.8), rgba(148,163,184,0.25));
}}
.step-card {{
  flex: 1; background: rgba(15, 23, 42, 0.92); border-radius: 16px;
  padding: 15px 20px; border: 1px solid rgba(255,255,255,0.14);
  box-shadow: 0 8px 20px rgba(0,0,0,0.38); display: flex; flex-direction: column; justify-content: center;
}}
.s-head {{ font-family: 'CleanBn', sans-serif; font-size: 27px; font-weight: 700; margin-bottom: 5px; line-height: 1.25; }}
.s-body {{ font-family: 'CleanBn', sans-serif; font-size: 23.5px; font-weight: 400; color: #FFFFFF; line-height: 1.42; }}

.ok-strip {{
  margin: 0 28px 12px 28px;
  background: linear-gradient(90deg, #047857 0%, #0D9488 50%, #047857 100%);
  border: 2px solid #A7F3D0; border-radius: 14px; padding: 13px 18px;
  text-align: center; font-family: 'CleanBn', sans-serif; font-size: 21.5px; font-weight: 700; color: #FFFFFF;
  box-shadow: 0 6px 18px rgba(16,185,129,0.35);
}}
.footer {{
  background: rgba(2, 6, 23, 0.95); border-top: 3px solid #34D399;
  padding: 13px 28px; text-align: center; font-family: 'CleanBn', sans-serif;
  font-size: 20.5px; font-weight: 700; color: #A7F3D0;
}}
</style></head>
<body>
  <div class="bg-tower"></div><div class="bg-overlay"></div>
  <div class="wrap">
    <div class="header">
      <div>
        <div class="h-title">🔒 টেলিকম সাইট ক্লোজিং — বিকালের চেকলিস্ট</div>
        <div class="h-sub">সাইট থেকে বের হওয়ার আগে ও অফিসে ফেরার পূর্বে ধাপে ধাপে নির্দেশনা</div>
      </div>
      <div class="date-pill"><div class="d-main">{dt_info['date_bn']}</div><div class="d-time">⏰ {dt_info['time_bn']}</div></div>
    </div>

    <div class="photo-strip">
      <div class="p-card">
        <div class="p-img-box"><img class="img-tower" src="{tower_uri}" alt="Telecom Site"/></div>
        <div class="p-cap">📸 তালা ও পুরো সাইটের ছবি</div>
      </div>
      <div class="p-card vest-card">
        <div class="p-img-box"><img class="img-vest" src="{vest_uri}" alt="Safety Vest"/></div>
        <div class="p-cap">🦺 সেফটি মেনে নিরাপদে ফেরা</div>
      </div>
      <div class="p-card pg-card">
        <div class="p-img-box"><img class="img-pg" src="{pg_uri}" alt="PG Generator"/></div>
        <div class="p-cap">🔧 PG ও টুলস গুছিয়ে নেওয়া</div>
      </div>
    </div>

    <div class="sec-bar">
      <div class="sec-pill">📋 ধাপে ধাপে সাইট ক্লোজিং চেকলিস্ট</div>
      <div class="sec-line"></div>
    </div>

    <div class="steps-wrap">{items_html}</div>

    <div class="ok-strip">✅ ব্রেকার ON • মডিউল ঠিক • কেবল টাইট • MDB লক • তালা ও সাইটের ছবি আপডেট</div>
    <div class="footer">🚐 সাবধানতার সাথে নিরাপদে অফিসে ফিরে আসুন — সবার জন্য শুভকামনা</div>
  </div>
</body></html>"""


def render_html_to_png(html_content: str, out_path: Path, width: int = 1200, height: int = 900) -> None:
    tmp_html = out_path.with_suffix(".html")
    tmp_html.write_text(html_content, encoding="utf-8")
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": width, "height": height}, device_scale_factor=2)
        page.goto(tmp_html.resolve().as_uri(), wait_until="networkidle")
        page.evaluate("document.fonts.ready")
        page.screenshot(path=str(out_path))
        browser.close()
    tmp_html.unlink(missing_ok=True)


def get_target_chat_ids() -> list[str]:
    raw = TELEGRAM_CHAT_ID or ""
    return [cid.strip() for cid in re.split(r"[,;\n]+", raw) if cid.strip()]


def send_telegram_photo(png_path: Path, caption: str) -> None:
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendPhoto"
    chat_ids = get_target_chat_ids()
    errors = []
    for cid in chat_ids:
        with open(png_path, "rb") as f:
            r = requests.post(
                url,
                data={"chat_id": cid, "caption": caption, "parse_mode": "HTML"},
                files={"photo": (png_path.name, f, "image/png")},
                timeout=30,
            )
        if r.status_code != 200:
            errors.append(f"chat_id={cid}: {r.text}")
        else:
            print(f"[OK] Photo sent to {cid}")
    if errors:
        raise RuntimeError("Telegram sendPhoto error(s): " + " | ".join(errors))


def send_telegram_message(text: str) -> None:
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    chat_ids = get_target_chat_ids()
    errors = []
    for cid in chat_ids:
        r = requests.post(
            url,
            json={"chat_id": cid, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True},
            timeout=30,
        )
        if r.status_code != 200:
            errors.append(f"chat_id={cid}: {r.text}")
        else:
            print(f"[OK] Message sent to {cid}")
    if errors:
        raise RuntimeError("Telegram sendMessage error(s): " + " | ".join(errors))


def format_morning_report(weather_list: list[dict], notices: list[dict], dt_info: dict) -> tuple[str, str]:
    status = (
        f"⚠️ <b>আসন্ন বিদ্যুৎ নোটিশ:</b> {to_bn(len(notices))}টি পাওয়া গেছে (নিচের মেসেজে বিস্তারিত)"
        if notices
        else "✅ <b>আসন্ন বিদ্যুৎ নোটিশ:</b> নাই"
    )
    caption = f"🌅 <b>সকালের আবহাওয়া ও বিদ্যুৎ আপডেট</b>\n📅 {dt_info['date_bn']} | ⏰ {dt_info['time_bn']}\n{status}"

    lines = [f"<b>🌤️ বিস্তারিত সকালের আবহাওয়া আপডেট</b>\n📅 {dt_info['date_bn']}\n"]
    for w in weather_list:
        lines.append(
            f"{w['icon']} <b>{html.escape(w['name'])}</b> ({html.escape(w['sub'])})\n"
            f"• তাপমাত্রা: <b>{to_bn(w['temp'])}°সে</b> (অনুভূত {to_bn(w['feels_like'])}°সে) | সর্বোচ্চ {to_bn(w['max_temp'])}° / সর্বনিম্ন {to_bn(w['min_temp'])}°\n"
            f"• অবস্থা: {html.escape(w['desc'])} | বৃষ্টি: {to_bn(w['rain_prob'])}% | আর্দ্রতা: {to_bn(w['humidity'])}% | বাতাস: {to_bn(w['wind'])} কি.মি./ঘণ্টা\n"
        )
    lines.append("<b>⚡ আসন্ন বিদ্যুৎ বন্ধের নোটিশ (টাঙ্গাইল, শেরপুর, জামালপুর, রৌমারী ও চর রাজিবপুর)</b>")
    if not notices:
        lines.append("✅ <b>নাই</b> — আগামীকাল ও সামনের দিনগুলোতে এই ৫ এলাকায় কোনো বিদ্যুৎ বন্ধের নোটিশ পাওয়া যায়নি।")
    else:
        for i, n in enumerate(notices, 1):
            lines.append(
                f"{to_bn(i)}. <b>[{html.escape(n['source'])}]</b> {html.escape(n['title'])} (তারিখ: {html.escape(n['date_text'])})\n"
                f"🔗 <a href=\"{html.escape(n['url'])}\">বিস্তারিত নোটিশ দেখুন</a>"
            )
    return caption, "\n".join(lines)


def format_night_report(weather_list: list[dict], notices: list[dict], dt_info: dict) -> tuple[str, str]:
    risky = [w for w in weather_list if w["storm_alert"]]
    p_line = f"⚠️ বিদ্যুৎ নোটিশ: {to_bn(len(notices))}টি" if notices else "✅ বিদ্যুৎ নোটিশ: নাই"
    s_line = f"⛈️ ঝড়-বৃষ্টি সতর্কতা: {', '.join(w['name'] for w in risky)}" if risky else "✅ ঝড়-বৃষ্টি: কোনো শঙ্কা নেই"
    caption = f"🌙 <b>রাতের বিদ্যুৎ ও ঝড়-বৃষ্টি আপডেট</b>\n📅 {dt_info['date_bn']} | ⏰ {dt_info['time_bn']}\n{p_line}\n{s_line}"

    lines = [
        f"<b>🌙 রাতের জরুরি আপডেট (আগামীকাল ও সামনের দিনের জন্য)</b>\n📅 {dt_info['date_bn']}\n",
        "<b>⚡ আসন্ন বিদ্যুৎ বন্ধের নোটিশ (টাঙ্গাইল, শেরপুর, জামালপুর, রৌমারী ও চর রাজিবপুর)</b>",
    ]
    if not notices:
        lines.append("✅ <b>নাই</b> — আগামীকাল ও সামনের দিনগুলোতে কোনো বিদ্যুৎ বন্ধের নোটিশ পাওয়া যায়নি।\n")
    else:
        for i, n in enumerate(notices, 1):
            lines.append(
                f"{to_bn(i)}. <b>[{html.escape(n['source'])}]</b> {html.escape(n['title'])} (তারিখ: {html.escape(n['date_text'])})\n"
                f"🔗 <a href=\"{html.escape(n['url'])}\">বিস্তারিত নোটিশ দেখুন</a>\n"
            )

    lines.append("<b>⛈️ আগামীকালের ঝড়-বৃষ্টি আপডেট</b>")
    if not risky:
        lines.append("✅ টাঙ্গাইল, জামালপুর, শেরপুর, চর রাজিবপুর, রৌমারী ও ফুলছড়িতে আগামীকাল ঝড়-বৃষ্টির কোনো শঙ্কা নেই।")
    else:
        for w in risky:
            lines.append(
                f"• <b>{html.escape(w['name'])}</b>: {w['tmr_icon']} {html.escape(w['tmr_desc'])} "
                f"(বৃষ্টি {to_bn(w['tmr_rain_prob'])}%, দমকা হাওয়া {to_bn(w['tmr_gust'])} কি.মি./ঘণ্টা)"
            )
    return caption, "\n".join(lines)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--mode",
        choices=["morning", "telecom_morning", "telecom_evening", "night"],
        default="morning",
    )
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    if not args.dry_run and (not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID):
        print("ERROR: TELEGRAM_BOT_TOKEN এবং TELEGRAM_CHAT_ID সেট করা নেই।")
        sys.exit(1)

    now = datetime.datetime.now(TZ)
    dt_info = get_bn_datetime(now)
    out_png = BASE_DIR / f"photocard_{args.mode}.png"

    if args.mode in ("morning", "night"):
        weather_list = fetch_all_weather()
        notices = fetch_power_shutdown_notices(now.date())
        if args.mode == "morning":
            html_doc = build_morning_html(weather_list, notices, dt_info)
            caption, full_msg = format_morning_report(weather_list, notices, dt_info)
        else:
            html_doc = build_night_html(weather_list, notices, dt_info)
            caption, full_msg = format_night_report(weather_list, notices, dt_info)
        render_html_to_png(html_doc, out_png, width=1200, height=900)
        if not args.dry_run:
            send_telegram_photo(out_png, caption)
            send_telegram_message(full_msg)

    elif args.mode == "telecom_morning":
        html_doc = build_telecom_morning_html(dt_info)
        render_html_to_png(html_doc, out_png, width=1080, height=1580)
        caption = (
            f"⚡ <b>টেলিকম সাইট ও PG অপারেশন — সকালের জরুরি সতর্কতা</b>\n"
            f"📅 {dt_info['date_bn']} | ⏰ {dt_info['time_bn']}\n\n"
            "• PG পরিষ্কার/চেক, চাবি, কেবল, তেল, জুতা, ভেস্ট ও টুলস নিন\n"
            "• সাইটে গ্রিল ও MDB অবশ্যই <b>টেস্টার দিয়ে চেক</b> করে হাত দিন\n"
            "• <b>মেইন ব্রেকার OFF</b> করে PG কানেকশন দিন\n"
            "• পিজি চালানোর আগে অবশ্যই <b>অন কলের কাছ থেকে গ্রুপে স্ক্রিনশট</b> নিয়ে পিজি স্টার্ট করুন\n"
            "• কেউ কখনো ফেক/ভুয়া পিজি রান দেবেন না বা <b>ফেক ব্রেকার অফ করে পিজি চালাবেন না</b>"
        )
        if not args.dry_run:
            send_telegram_photo(out_png, caption)

    elif args.mode == "telecom_evening":
        html_doc = build_telecom_evening_html(dt_info)
        render_html_to_png(html_doc, out_png, width=1080, height=1440)
        caption = (
            f"🔒 <b>টেলিকম সাইট ক্লোজিং — বিকালের জরুরি নির্দেশনা</b>\n"
            f"📅 {dt_info['date_bn']} | ⏰ {dt_info['time_bn']}\n\n"
            "• প্রতিটি ব্রেকার ON, মডিউল ঠিক জায়গায় বসানো ও কেবল ভালোভাবে টাইট দিন\n"
            "• MDB বক্স ভালোভাবে আটকান এবং প্রতিটি তালা প্রপারলি লেগেছে কিনা চেক করুন\n"
            "• <b>তালা ও পুরো সাইটের ছবি</b> গ্রুপে আপডেট দিয়ে সাবধানতার সাথে অফিসে ফিরুন"
        )
        if not args.dry_run:
            send_telegram_photo(out_png, caption)

    print(f"[OK] Completed mode: {args.mode} -> {out_png}")


if __name__ == "__main__":
    main()

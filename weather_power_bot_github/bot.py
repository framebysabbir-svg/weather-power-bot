#!/usr/bin/env python3
"""
সকালের ও রাতের আবহাওয়া, ঝড়-বৃষ্টি এবং আসন্ন বিদ্যুৎ বন্ধের নোটিশ অটোমেশন বট
- এলাকা (আবহাওয়া ও ঝড়-বৃষ্টি): টাঙ্গাইল, জামালপুর, শেরপুর, চর রাজিবপুর, রৌমারী ও ফুলছড়ি
- এলাকা (বিদ্যুৎ বন্ধের নোটিশ): শুধুমাত্র টাঙ্গাইল, শেরপুর, জামালপুর, রৌমারী ও চর রাজিবপুর
- সময়সূচী:
    1) সকাল (--mode morning): সকাল ৭:৩০–৮:০০ BST — পূর্ণাঙ্গ আবহাওয়া ফটোকার্ড + আসন্ন বিদ্যুৎ নোটিশ
    2) রাত  (--mode night)  : রাত ৮:৩০–৯:০০ BST — রাতের বিদ্যুৎ বন্ধের নোটিশ ও ঝড়-বৃষ্টি আপডেট ফটোকার্ড
- কাস্টম বাংলা ফন্ট: Li Alinur Ullas Unicode, Li Chayana Teesta Unicode, Li Nahida Bornomala Unicode
"""

import argparse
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
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

TZ = ZoneInfo("Asia/Dhaka")
BASE_DIR = Path(__file__).resolve().parent
FONTS_DIR = BASE_DIR / "fonts"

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
    {
        "name": "টাঙ্গাইল পবিস",
        "url": "https://pbs.tangail.gov.bd/pages/notices",
        "base": "https://pbs.tangail.gov.bd",
        "required_keywords": None,
    },
    {
        "name": "জামালপুর পবিস",
        "url": "https://pbs.jamalpur.gov.bd/pages/notices",
        "base": "https://pbs.jamalpur.gov.bd",
        "required_keywords": None,
    },
    {
        "name": "শেরপুর পবিস",
        "url": "https://pbs.sherpur.gov.bd/pages/notices",
        "base": "https://pbs.sherpur.gov.bd",
        "required_keywords": None,
    },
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

# ঐচ্ছিক: নির্দিষ্ট Facebook পেজের RSS লিংক (RSS.app / FetchRSS) থাকলে এখানে বসান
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
        period = "সন্ধ্যা"
    else:
        period = "রাত"
    h12 = hour % 12 or 12
    return {
        "date_bn": f"{day_name}, {to_bn(now.day)} {month_name} {to_bn(now.year)}",
        "time_bn": f"{period} {to_bn(h12)}:{to_bn(f'{now.minute:02d}')}",
    }


def map_weather_code(code: int) -> tuple[str, str, bool]:
    """Returns (emoji, bengali_desc, is_storm_or_rain)."""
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

            icon, desc, is_rain_now = map_weather_code(cur.get("weather_code", 0))
            # Index 0 = today, Index 1 = tomorrow (used for night storm/rain forecast)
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
    """Strictly keeps ONLY tomorrow+ (today+1 .. today+14). Drops all past & today-only notices."""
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
    headers = {"User-Agent": "Mozilla/5.0 (compatible; WeatherPowerBot/2.0)"}

    # 1. Official PBS portals (Tangail, Jamalpur, Sherpur, Kurigram filtered for Rowmari/Rajibpur)
    for portal in POWER_PORTALS:
        try:
            r = requests.get(portal["url"], headers=headers, timeout=20)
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

    # 2. Google News RSS + Facebook public search RSS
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


def font_face_css() -> str:
    f_title = (FONTS_DIR / "Li Alinur Ullas Unicode.ttf").resolve().as_uri()
    f_area = (FONTS_DIR / "Li Chayana Teesta Unicode.ttf").resolve().as_uri()
    f_body = (FONTS_DIR / "Li Nahida Bornomala Unicode.ttf").resolve().as_uri()
    f_italic = (FONTS_DIR / "Li Nahida Bornomala Unicode Italic.ttf").resolve().as_uri()
    return f"""
    @font-face {{ font-family: 'BnTitle'; src: url('{f_title}') format('truetype'); font-weight: 700; }}
    @font-face {{ font-family: 'BnArea';  src: url('{f_area}') format('truetype'); font-weight: 700; }}
    @font-face {{ font-family: 'BnBody';  src: url('{f_body}') format('truetype'); font-weight: 400; }}
    @font-face {{ font-family: 'BnItalic';src: url('{f_italic}') format('truetype'); font-style: italic; }}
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
<head>
<meta charset="UTF-8">
<style>
{font_face_css()}
* {{ box-sizing: border-box; margin: 0; padding: 0; }}
body {{
  width: 1200px; height: 900px; overflow: hidden;
  background: radial-gradient(circle at top right, #1E3A8A 0%, #0F172A 55%, #090D16 100%);
  color: #F8FAFC; font-family: 'BnBody', sans-serif;
  display: flex; flex-direction: column;
}}
.header {{
  background: linear-gradient(90deg, #1E3A8A 0%, #2563EB 55%, #0EA5E9 100%);
  padding: 24px 36px; display: flex; justify-content: space-between; align-items: center;
  border-bottom: 6px solid #F59E0B;
}}
.title {{ font-family: 'BnTitle', sans-serif; font-size: 40px; color: #FFFFFF; letter-spacing: 0.5px; text-shadow: 0 3px 10px rgba(0,0,0,0.35); }}
.subtitle {{ font-family: 'BnBody', sans-serif; font-size: 19px; color: #FEF08A; margin-top: 6px; }}
.date-box {{
  background: rgba(15, 23, 42, 0.85); border: 2px solid #F59E0B; border-radius: 16px;
  padding: 12px 22px; text-align: center; min-width: 280px;
}}
.date-main {{ font-family: 'BnArea', sans-serif; font-size: 20px; color: #FFFFFF; }}
.date-time {{ font-family: 'BnBody', sans-serif; font-size: 17px; color: #FDE68A; margin-top: 4px; }}
.grid {{
  flex: 1; display: grid; grid-template-columns: repeat(3, 1fr); gap: 22px;
  padding: 26px 36px 20px 36px;
}}
.card {{
  border-radius: 20px; border: 2px solid; padding: 18px 20px 16px 20px;
  position: relative; display: flex; flex-direction: column; justify-content: space-between;
  box-shadow: 0 12px 26px rgba(0,0,0,0.38);
}}
.top-bar {{ position: absolute; top: 0; left: 22px; right: 22px; height: 5px; border-radius: 0 0 6px 6px; }}
.card-head {{ display: flex; justify-content: space-between; align-items: baseline; }}
.area-name {{ font-family: 'BnArea', sans-serif; font-size: 26px; color: #FFFFFF; }}
.area-sub {{ font-family: 'BnBody', sans-serif; font-size: 15px; color: #E2E8F0; opacity: 0.9; }}
.temp-row {{ display: flex; justify-content: space-between; align-items: center; margin: 10px 0 6px 0; }}
.temp-big {{ font-family: 'BnTitle', sans-serif; font-size: 46px; line-height: 1; }}
.cond-text {{ font-family: 'BnArea', sans-serif; font-size: 20px; color: #F8FAFC; text-align: right; }}
.range-row {{ font-family: 'BnBody', sans-serif; font-size: 17px; color: #FDE68A; margin-bottom: 10px; }}
.stat-pill {{
  background: rgba(15, 23, 42, 0.78); border-radius: 10px; padding: 8px 12px;
  font-size: 15.5px; color: #E2E8F0; text-align: center;
}}
.footer {{ padding: 0 36px 26px 36px; }}
.banner {{
  border-radius: 16px; padding: 16px 24px; text-align: center;
  font-family: 'BnArea', sans-serif; font-size: 21px; color: #FFFFFF;
  box-shadow: 0 8px 20px rgba(0,0,0,0.35);
}}
.banner.ok {{ background: linear-gradient(90deg, #047857, #10B981); border: 2px solid #A7F3D0; }}
.banner.alert {{ background: linear-gradient(90deg, #B91C1C, #EA580C); border: 2px solid #FDE047; }}
</style>
</head>
<body>
  <div class="header">
    <div>
      <div class="title">🌅 সকালের আবহাওয়া ও বিদ্যুৎ আপডেট</div>
      <div class="subtitle">টাঙ্গাইল • জামালপুর • শেরপুর • চর রাজিবপুর • রৌমারী • ফুলছড়ি</div>
    </div>
    <div class="date-box">
      <div class="date-main">{dt_info['date_bn']}</div>
      <div class="date-time">⏰ {dt_info['time_bn']}</div>
    </div>
  </div>
  <div class="grid">{cards_html}</div>
  <div class="footer">
    <div class="{banner_cls}">{banner_txt}</div>
  </div>
</body>
</html>"""


def build_night_html(weather_list: list[dict], notices: list[dict], dt_info: dict) -> str:
    storm_cards = ""
    for w in weather_list:
        is_risk = w["storm_alert"]
        badge_bg = "#DC2626" if is_risk else "#059669"
        badge_txt = "⚠️ ঝড়-বৃষ্টির শঙ্কা" if is_risk else "✅ স্বাভাবিক"
        border_col = "#F97316" if is_risk else "#38BDF8"
        storm_cards += f"""
        <div class="ncard" style="border-color: {border_col};">
          <div class="ncard-top">
            <span class="narea">{w['tmr_icon']} {html.escape(w['name'])}</span>
            <span class="nbadge" style="background: {badge_bg};">{badge_txt}</span>
          </div>
          <div class="ndesc">আগামীকাল: {html.escape(w['tmr_desc'])}</div>
          <div class="nmeta">বৃষ্টির সম্ভাবনা: {to_bn(w['tmr_rain_prob'])}% &nbsp;|&nbsp; দমকা হাওয়া: {to_bn(w['tmr_gust'])} কি.মি./ঘণ্টা</div>
        </div>
        """

    if notices:
        notice_items = ""
        for i, n in enumerate(notices[:4], 1):
            notice_items += f"""
            <div class="notice-row">
              <span class="n-num">{to_bn(i)}</span>
              <div class="n-body">
                <div class="n-src">[{html.escape(n['source'])}] • তারিখ: {html.escape(n['date_text'])}</div>
                <div class="n-title">{html.escape(n['title'][:110])}</div>
              </div>
            </div>
            """
        power_panel = f"""
        <div class="power-box has-notice">
          <div class="phead">⚡ আগামীকাল ও সামনের দিনের বিদ্যুৎ বন্ধের নোটিশ ({to_bn(len(notices))}টি)</div>
          {notice_items}
        </div>
        """
    else:
        power_panel = """
        <div class="power-box no-notice">
          <div class="phead">⚡ বিদ্যুৎ বন্ধের নোটিশ (টাঙ্গাইল, শেরপুর, জামালপুর, রৌমারী ও চর রাজিবপুর)</div>
          <div class="none-msg">✅ নাই — আগামীকাল ও সামনের দিনগুলোতে কোনো বিদ্যুৎ বন্ধের নোটিশ পাওয়া যায়নি।</div>
        </div>
        """

    return f"""<!DOCTYPE html>
<html lang="bn">
<head>
<meta charset="UTF-8">
<style>
{font_face_css()}
* {{ box-sizing: border-box; margin: 0; padding: 0; }}
body {{
  width: 1200px; height: 900px; overflow: hidden;
  background: radial-gradient(circle at top left, #312E81 0%, #0F172A 55%, #050814 100%);
  color: #F8FAFC; font-family: 'BnBody', sans-serif;
  display: flex; flex-direction: column;
}}
.header {{
  background: linear-gradient(90deg, #1E1B4B 0%, #4338CA 55%, #7C3AED 100%);
  padding: 22px 36px; display: flex; justify-content: space-between; align-items: center;
  border-bottom: 6px solid #FBBF24;
}}
.title {{ font-family: 'BnTitle', sans-serif; font-size: 38px; color: #FFFFFF; }}
.subtitle {{ font-size: 18px; color: #DDD6FE; margin-top: 5px; }}
.date-box {{
  background: rgba(15, 23, 42, 0.85); border: 2px solid #FBBF24; border-radius: 16px;
  padding: 10px 20px; text-align: center; min-width: 270px;
}}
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
.ncard {{
  background: rgba(30, 41, 59, 0.88); border: 2px solid; border-radius: 16px;
  padding: 14px 16px; display: flex; flex-direction: column; gap: 8px;
}}
.ncard-top {{ display: flex; justify-content: space-between; align-items: center; }}
.narea {{ font-family: 'BnArea', sans-serif; font-size: 22px; color: #FFFFFF; }}
.nbadge {{ font-size: 13.5px; color: #FFFFFF; padding: 4px 10px; border-radius: 999px; font-family: 'BnArea', sans-serif; }}
.ndesc {{ font-size: 17px; color: #FDE68A; }}
.nmeta {{ font-size: 15px; color: #CBD5E1; background: rgba(15,23,42,0.75); padding: 6px 10px; border-radius: 8px; }}
</style>
</head>
<body>
  <div class="header">
    <div>
      <div class="title">🌙 রাতের বিদ্যুৎ ও ঝড়-বৃষ্টি আপডেট</div>
      <div class="subtitle">আগামীকাল ও সামনের দিনগুলোর জরুরি নোটিশ ও আবহাওয়া সতর্কতা</div>
    </div>
    <div class="date-box">
      <div class="date-main">{dt_info['date_bn']}</div>
      <div class="date-time">⏰ {dt_info['time_bn']}</div>
    </div>
  </div>
  <div class="content">
    {power_panel}
    <div>
      <div class="sec-title">⛈️ আগামীকালের ঝড়-বৃষ্টি পূর্বাভাস (৬টি এলাকা)</div>
      <div class="ngrid">{storm_cards}</div>
    </div>
  </div>
</body>
</html>"""


def render_html_to_png(html_content: str, out_path: Path) -> None:
    tmp_html = out_path.with_suffix(".html")
    tmp_html.write_text(html_content, encoding="utf-8")
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1200, "height": 900}, device_scale_factor=2)
        page.goto(tmp_html.resolve().as_uri(), wait_until="networkidle")
        page.evaluate("document.fonts.ready")
        page.screenshot(path=str(out_path))
        browser.close()
    tmp_html.unlink(missing_ok=True)


def send_telegram_photo(png_path: Path, caption: str) -> None:
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendPhoto"
    with open(png_path, "rb") as f:
        r = requests.post(
            url,
            data={"chat_id": TELEGRAM_CHAT_ID, "caption": caption, "parse_mode": "HTML"},
            files={"photo": (png_path.name, f, "image/png")},
            timeout=30,
        )
    if r.status_code != 200:
        raise RuntimeError(f"Telegram sendPhoto error: {r.text}")


def send_telegram_message(text: str) -> None:
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    r = requests.post(
        url,
        json={
            "chat_id": TELEGRAM_CHAT_ID,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        },
        timeout=30,
    )
    if r.status_code != 200:
        raise RuntimeError(f"Telegram sendMessage error: {r.text}")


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
    parser.add_argument("--mode", choices=["morning", "night"], default="morning")
    parser.add_argument("--dry-run", action="store_true", help="Only render PNG without sending to Telegram")
    args = parser.parse_args()

    if not args.dry_run and (not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID):
        print("ERROR: TELEGRAM_BOT_TOKEN এবং TELEGRAM_CHAT_ID এনভায়রনমেন্ট ভেরিয়েবল সেট করা নেই।")
        sys.exit(1)

    now = datetime.datetime.now(TZ)
    dt_info = get_bn_datetime(now)
    weather_list = fetch_all_weather()
    notices = fetch_power_shutdown_notices(now.date())

    out_png = BASE_DIR / f"photocard_{args.mode}.png"
    if args.mode == "morning":
        html_doc = build_morning_html(weather_list, notices, dt_info)
        caption, full_msg = format_morning_report(weather_list, notices, dt_info)
    else:
        html_doc = build_night_html(weather_list, notices, dt_info)
        caption, full_msg = format_night_report(weather_list, notices, dt_info)

    render_html_to_png(html_doc, out_png)
    print(f"[OK] Rendered {out_png}")

    if not args.dry_run:
        send_telegram_photo(out_png, caption)
        send_telegram_message(full_msg)
        print(f"[OK] Sent {args.mode} update to Telegram ({TELEGRAM_CHAT_ID})")


if __name__ == "__main__":
    main()

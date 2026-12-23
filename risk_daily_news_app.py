# -*- coding: utf-8 -*-
"""Risk Daily News - single-file Streamlit risk-intelligence dashboard.

Focus: India Microfinance, JLG/SHG, NBFC and Climate Risk.
Bank-only news is excluded; mixed bank/NBFC stories are retained.
News about other countries (with no India link) is excluded; every India story is kept.
Extra tab: village / local news from regional-language media (Hindi, Marathi, Tamil,
Telugu, Kannada, Bengali, Odia, Gujarati, Malayalam, Punjabi) - India-only.
Extra tab: Live TV & Headlines from India's big news channels (India news only).
Extra tab: RBI Regulations Library - legacy and current microfinance / NBFC rulebook (management view).
Extra tab: MFIN Industry Data - microfinance industry performance from open sources (with source links).

Install:
    pip install streamlit pandas openpyxl reportlab

Run:
    python -m streamlit run risk_daily_news.py --server.port 8501 --server.address 0.0.0.0
""" 
from __future__ import annotations

import hashlib
import html
import io
import json
import re
import sqlite3
import ssl
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Iterable

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components
from rdnfk_chatbot import install_chatbot
# -----------------------------------------------------------------------------
# App configuration
# -----------------------------------------------------------------------------
IST = timezone(timedelta(hours=5, minutes=30))
LOOKBACK_HOURS = 48
LOCAL_LOOKBACK_HOURS = 72
LIVE_LOOKBACK_HOURS = 24
ARCHIVE_DAYS = 30
TIMEOUT = 18
MAX_WORKERS = 12
REFRESH_SECONDS = 300
DB_PATH = Path(__file__).with_name("risk_daily_news.db")
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 Chrome/124 Safari/537.36"
)

STREAM_MF = "Microfinance / JLG / NBFC"
STREAM_CLIMATE = "Climate Risk"
SEVERITY_ORDER = ["Critical", "High", "Watch", "Information"]

st.set_page_config(
    page_title="Risk Daily News",
    page_icon="📰",
    layout="wide",
    initial_sidebar_state="expanded",
)
st.markdown(
    f'<meta http-equiv="refresh" content="{REFRESH_SECONDS}">',
    unsafe_allow_html=True,
)

# -----------------------------------------------------------------------------
# Search coverage
# -----------------------------------------------------------------------------
MF_QUERIES = [
    "microfinance India",
    "microfinance institutions MFI India",
    "NBFC-MFI India",
    "MFIN microfinance",
    "Sa-Dhan microfinance",
    "RBI microfinance",
    "JLG loans India",
    '"joint liability group" loans India',
    '"self help group" microfinance India',
    "microfinance stress delinquency NPA default",
    "microfinance collection efficiency India",
    "microfinance guardrails India",
    "microfinance ordinance India",
    "CGFMU microfinance",
    "CreditAccess Grameen",
    "Spandana Sphoorty",
    "Fusion Finance microfinance",
    "Satin Creditcare",
    "Muthoot Microfin",
    "Asirvad Microfinance",
    "Arman Financial",
    "Annapurna Finance microfinance",
    "Svatantra Microfin",
    "Belstar Microfinance",
    "NBFC India RBI regulation",
    "NBFC asset quality NPA stress India",
    "NBFC funding NCD borrowing India",
    "NBFC rating downgrade India",
    "NBFC unsecured loans India",
    "gold loan NBFC India",
    "RBI model risk management guidance",
    "RBI risk management guidelines NBFC",
    "NBFC risk management framework India",
]

CLIMATE_QUERIES = [
    "climate risk India",
    "IMD red alert India",
    "IMD orange alert India",
    "flood India district",
    "cyclone India landfall",
    "heatwave India",
    "drought India",
    "monsoon deficit India",
    "excess rainfall India",
    "unseasonal rain crop damage India",
    "crop loss farmers rainfall India",
    "cloudburst landslide India",
    "climate risk microfinance NBFC India",
    "RBI climate risk NBFC",
    "kharif rabi sowing weather India",
]

MONEYCONTROL_QUERIES = [
    "site:moneycontrol.com microfinance India",
    "site:moneycontrol.com MFI India",
    "site:moneycontrol.com NBFC India",
    "site:moneycontrol.com NBFC-MFI",
    "site:moneycontrol.com JLG microfinance",
    "site:moneycontrol.com microfinance NPA stress",
    "site:moneycontrol.com NBFC NPA asset quality",
    "site:moneycontrol.com NBFC RBI regulation",
    "site:moneycontrol.com NBFC funding NCD borrowing",
    "site:moneycontrol.com NBFC rating downgrade upgrade",
    "site:moneycontrol.com unsecured lending NBFC",
    "site:moneycontrol.com gold loan NBFC",
    'site:moneycontrol.com "CreditAccess Grameen"',
    'site:moneycontrol.com "Spandana Sphoorty"',
    'site:moneycontrol.com "Fusion Finance"',
    'site:moneycontrol.com "Satin Creditcare"',
    'site:moneycontrol.com "Muthoot Microfin"',
    'site:moneycontrol.com "Asirvad Microfinance"',
    'site:moneycontrol.com "Arman Financial"',
    'site:moneycontrol.com "Annapurna Finance"',
    'site:moneycontrol.com "Svatantra Microfin"',
    "site:moneycontrol.com Manappuram NBFC",
    'site:moneycontrol.com "Bajaj Finance" NBFC',
    'site:moneycontrol.com "Shriram Finance" NBFC',
    "site:moneycontrol.com Cholamandalam NBFC",
    'site:moneycontrol.com "Muthoot Finance" NBFC',
    'site:moneycontrol.com "Mahindra Finance" NBFC',
    'site:moneycontrol.com "L&T Finance" NBFC',
    'site:moneycontrol.com "IIFL Finance" NBFC',
]

DIRECT_FEEDS = {
    "Economic Times": "https://economictimes.indiatimes.com/industry/banking/finance/rssfeeds/13358259.cms",
    "Business Standard": "https://www.business-standard.com/rss/finance-103.rss",
    "Moneycontrol": "https://www.moneycontrol.com/rss/business.xml",
    "Financial Express": "https://www.financialexpress.com/money/banking-finance/feed/",
    "RBI": "https://www.rbi.org.in/pressreleases_rss.xml",
}

# Village / local news in regional languages (Google News India edition per language)
# language code: (English label, native name, [(theme, query), ...])
LOCAL_THEMES = ["Microfinance / SHG", "Loan recovery & harassment", "Village flood / rain", "Farmers & crop loss"]
LOCAL_QUERIES: dict[str, tuple[str, str, list[tuple[str, str]]]] = {
    "hi": ("Hindi", "हिन्दी", [
        ("Microfinance / SHG", "माइक्रोफाइनेंस गांव"),
        ("Microfinance / SHG", "स्वयं सहायता समूह कर्ज"),
        ("Loan recovery & harassment", "कर्ज वसूली एजेंट परेशान"),
        ("Village flood / rain", "गांव बाढ़ बारिश"),
        ("Farmers & crop loss", "किसान फसल नुकसान बारिश"),
    ]),
    "mr": ("Marathi", "मराठी", [
        ("Microfinance / SHG", "मायक्रो फायनान्स"),
        ("Microfinance / SHG", "बचत गट कर्ज"),
        ("Loan recovery & harassment", "कर्ज वसुली त्रास"),
        ("Village flood / rain", "गावात पूर पाऊस"),
        ("Farmers & crop loss", "शेतकरी पीक नुकसान"),
    ]),
    "ta": ("Tamil", "தமிழ்", [
        ("Microfinance / SHG", "நுண்கடன்"),
        ("Microfinance / SHG", "மகளிர் சுய உதவிக் குழு கடன்"),
        ("Loan recovery & harassment", "கடன் வசூல் தொல்லை"),
        ("Village flood / rain", "கிராமம் வெள்ளம் மழை"),
        ("Farmers & crop loss", "விவசாயிகள் பயிர் சேதம்"),
    ]),
    "te": ("Telugu", "తెలుగు", [
        ("Microfinance / SHG", "మైక్రో ఫైనాన్స్"),
        ("Microfinance / SHG", "డ్వాక్రా సంఘాలు రుణాలు"),
        ("Loan recovery & harassment", "రుణ వసూళ్ల వేధింపులు"),
        ("Village flood / rain", "గ్రామం వరద వర్షం"),
        ("Farmers & crop loss", "రైతులు పంట నష్టం"),
    ]),
    "kn": ("Kannada", "ಕನ್ನಡ", [
        ("Microfinance / SHG", "ಮೈಕ್ರೋ ಫೈನಾನ್ಸ್"),
        ("Microfinance / SHG", "ಸ್ವಸಹಾಯ ಸಂಘ ಸಾಲ"),
        ("Loan recovery & harassment", "ಸಾಲ ವಸೂಲಿ ಕಿರುಕುಳ"),
        ("Village flood / rain", "ಗ್ರಾಮ ಪ್ರವಾಹ ಮಳೆ"),
        ("Farmers & crop loss", "ರೈತರು ಬೆಳೆ ಹಾನಿ"),
    ]),
    "bn": ("Bengali", "বাংলা", [
        ("Microfinance / SHG", "মাইক্রোফাইন্যান্স"),
        ("Microfinance / SHG", "স্বনির্ভর গোষ্ঠী ঋণ"),
        ("Loan recovery & harassment", "ঋণ আদায় হয়রানি"),
        ("Village flood / rain", "গ্রাম বন্যা বৃষ্টি"),
        ("Farmers & crop loss", "কৃষক ফসল ক্ষতি"),
    ]),
    "or": ("Odia", "ଓଡ଼ିଆ", [
        ("Microfinance / SHG", "ମାଇକ୍ରୋ ଫାଇନାନ୍ସ"),
        ("Microfinance / SHG", "ମିଶନ ଶକ୍ତି ଋଣ"),
        ("Loan recovery & harassment", "ଋଣ ଆଦାୟ ହଇରାଣ"),
        ("Village flood / rain", "ଗାଁ ବନ୍ୟା ବର୍ଷା"),
        ("Farmers & crop loss", "ଚାଷୀ ଫସଲ କ୍ଷତି"),
    ]),
    "gu": ("Gujarati", "ગુજરાતી", [
        ("Microfinance / SHG", "માઇક્રો ફાઇનાન્સ"),
        ("Microfinance / SHG", "સખી મંડળ લોન"),
        ("Loan recovery & harassment", "લોન વસૂલાત હેરાનગતિ"),
        ("Village flood / rain", "ગામ પૂર વરસાદ"),
        ("Farmers & crop loss", "ખેડૂત પાક નુકસાન"),
    ]),
    "ml": ("Malayalam", "മലയാളം", [
        ("Microfinance / SHG", "മൈക്രോ ഫിനാൻസ്"),
        ("Microfinance / SHG", "കുടുംബശ്രീ വായ്പ"),
        ("Loan recovery & harassment", "വായ്പ തിരിച്ചടവ് ഭീഷണി"),
        ("Village flood / rain", "ഗ്രാമം വെള്ളപ്പൊക്കം മഴ"),
        ("Farmers & crop loss", "കർഷകർ കൃഷിനാശം"),
    ]),
    "pa": ("Punjabi", "ਪੰਜਾਬੀ", [
        ("Microfinance / SHG", "ਮਾਈਕ੍ਰੋ ਫਾਈਨਾਂਸ"),
        ("Loan recovery & harassment", "ਕਰਜ਼ਾ ਵਸੂਲੀ ਪਰੇਸ਼ਾਨ"),
        ("Village flood / rain", "ਪਿੰਡ ਹੜ੍ਹ ਮੀਂਹ"),
        ("Farmers & crop loss", "ਕਿਸਾਨ ਫਸਲ ਨੁਕਸਾਨ"),
    ]),
}

# Live TV - official YouTube channel IDs (edit here if a channel changes its ID)
LIVE_TV_CHANNELS = {
    "Aaj Tak": "UCt4t-jeY85JegMlZ-E5UWtA",
    "India Today": "UCYPvAwZP8pZhSMW8qs7cVCw",
    "NDTV 24x7": "UCZFMm1mMw0F81Z37aaEzTUA",
    "NDTV India": "UC9CYT9gSNLevX5ey2_6CK0Q",
    "ABP News": "UCRWFSbif-RFENbBrSiez1DA",
    "Zee News": "UCIvaYmXn910QMdemBG3v1pQ",
    "Republic World": "UCwqusr8YDwM-3mEYTDeJHzw",
    "Republic Bharat": "UC7wXt18f2iA3EDXeqAVuKng",
    "Times Now": "UC6RJ7-PaXg6TIH2BzZfTV7w",
    "DD News": "UCKwucPzHZ7zCUIf7If-Wo1g",
    "WION": "UC_gUM8rL-Lrg6O3adPW9K1g",
    "CNBC-TV18": "UCmRbHAgG2k2vDUvb3xsEunQ",
}

# Headlines from big Indian channels / papers: (name, domain, direct RSS or None)
# If the direct RSS fails, Google News "site:<domain>" is used automatically.
LIVE_HEADLINE_SOURCES = [
    ("NDTV", "ndtv.com", "https://feeds.feedburner.com/ndtvnews-india-news"),
    ("India Today", "indiatoday.in", "https://www.indiatoday.in/rss/1206514"),
    ("Aaj Tak", "aajtak.in", "https://www.aajtak.in/rssfeeds/?id=home"),
    ("Times of India", "timesofindia.indiatimes.com", "https://timesofindia.indiatimes.com/rssfeeds/-2128936835.cms"),
    ("Hindustan Times", "hindustantimes.com", "https://www.hindustantimes.com/feeds/rss/india-news/rssfeed.xml"),
    ("The Hindu", "thehindu.com", "https://www.thehindu.com/news/national/feeder/default.rss"),
    ("Indian Express", "indianexpress.com", "https://indianexpress.com/section/india/feed/"),
    ("News18", "news18.com", "https://www.news18.com/commonfeeds/v1/eng/rss/india.xml"),
    ("ABP Live", "abplive.com", "https://news.abplive.com/news/india/feed"),
    ("Zee News", "zeenews.india.com", "https://zeenews.india.com/rss/india-national-news.xml"),
    ("Economic Times", "economictimes.indiatimes.com", "https://economictimes.indiatimes.com/news/india/rssfeeds/81582957.cms"),
    ("Republic World", "republicworld.com", None),
    ("Times Now", "timesnownews.com", None),
    ("DD News", "ddnews.gov.in", None),
    ("WION", "wionews.com", None),
    ("CNBC-TV18", "cnbctv18.com", None),
]

MARKET_SYMBOLS = {
    "NIFTY 50": "^NSEI",
    "CreditAccess Grameen": "CREDITACC.NS",
    "Spandana Sphoorty": "SPANDANA.NS",
    "Fusion Finance": "FUSION.NS",
    "Satin Creditcare": "SATIN.NS",
    "Muthoot Microfin": "MUTHOOTMF.NS",
    "Arman Financial": "ARMANFIN.NS",
    "Manappuram": "MANAPPURAM.NS",
    "Bajaj Finance": "BAJFINANCE.NS",
    "Shriram Finance": "SHRIRAMFIN.NS",
    "Cholamandalam Finance": "CHOLAFIN.NS",
    "Muthoot Finance": "MUTHOOTFIN.NS",
    "M&M Financial": "M&MFIN.NS",
    "L&T Finance": "LTF.NS",
    "IIFL Finance": "IIFL.NS",
}

COMPANY_PATTERNS = {
    "CreditAccess Grameen": r"creditaccess(?: grameen)?",
    "Svatantra Microfin Limited": "SVATANTRA.NS",
    "Spandana Sphoorty": r"spandana(?: sphoorty)?",
    "Fusion Finance": r"fusion finance|fusion micro",
    "Satin Creditcare": r"satin creditcare|satin credit",
    "Muthoot Microfin": r"muthoot microfin",
    "Asirvad Microfinance": r"asirvad",
    "Arman Financial": r"arman financial",
    "Annapurna Finance": r"annapurna finance",
    "Svatantra Microfin": r"svatantra",
    "Belstar Microfinance": r"belstar",
    "Manappuram": r"manappuram",
    "Bajaj Finance": r"bajaj finance",
    "Shriram Finance": r"shriram finance",
    "Cholamandalam Finance": r"cholamandalam|chola(?:mandalam)? finance",
    "Muthoot Finance": r"muthoot finance",
    "Mahindra Finance": r"mahindra finance|m&m financial",
    "L&T Finance": r"l&t finance|larsen.{0,8}toubro finance",
    "IIFL Finance": r"iifl finance",
}

STATES = [
    "Andhra Pradesh", "Arunachal Pradesh", "Assam", "Bihar", "Chhattisgarh",
    "Goa", "Gujarat", "Haryana", "Himachal Pradesh", "Jharkhand", "Karnataka",
    "Kerala", "Madhya Pradesh", "Maharashtra", "Manipur", "Meghalaya", "Mizoram",
    "Nagaland", "Odisha", "Punjab", "Rajasthan", "Sikkim", "Tamil Nadu",
    "Telangana", "Tripura", "Uttar Pradesh", "Uttarakhand", "West Bengal", "Delhi",
    "Jammu and Kashmir", "Ladakh", "Puducherry",
]
STATE_ALIASES = {
    "Orissa": "Odisha",
    "NCT Delhi": "Delhi",
    "J&K": "Jammu and Kashmir",
    "Tamilnadu": "Tamil Nadu",
    "Uttaranchal": "Uttarakhand",
}

MF_RE = re.compile(
    r"micro\s?-?financ|\bmfis?\b|nbfc|micro\s?-?lend|\bjlg\b|joint liability|"
    r"\bshgs?\b|self[- ]help group|\bmfin\b|sa-?dhan|creditaccess|spandana|"
    r"fusion finance|satin creditcare|muthoot microfin|asirvad|arman financial|"
    r"annapurna finance|svatantra|belstar|cgfmu|microcredit|gold loan|"
    r"non-?banking financ|bajaj finance|shriram finance|cholamandalam|"
    r"muthoot finance|manappuram|mahindra finance|l&t finance|iifl",
    re.I,
)
CLIMATE_RE = re.compile(
    r"climate|flood|cyclone|heat ?wave|drought|monsoon|rainfall|heavy rain|"
    r"unseasonal|cloudburst|landslide|\bimd\b|red alert|orange alert|weather|"
    r"hailstorm|crop (?:loss|damage|failure)|kharif|rabi|sowing|extreme weather|temperature",
    re.I,
)
BANK_HARD_RE = re.compile(
    r"\bsbi\b|state bank|hdfc bank|icici bank|axis bank|kotak|yes bank|indusind|"
    r"idfc first|bandhan bank|ujjivan|equitas|suryoday|utkarsh|esaf|small finance bank|"
    r"\bsfbs?\b|bank of baroda|punjab national|\bpnb\b|canara bank|union bank|"
    r"bank of india|indian bank|federal bank|rbl bank|idbi|payments bank|"
    r"co-?operative bank|regional rural bank|\brrbs?\b",
    re.I,
)
BANK_SOFT_RE = re.compile(r"\bbanks?\b|\bbanking\b|\bbanker", re.I)
BANK_KEEP_RE = re.compile(r"reserve bank(?: of india)?|world bank", re.I)

# -----------------------------------------------------------------------------
# India-only filter: a story is dropped only when it is about another country
# AND has no India link. Any story with an India signal is always kept.
# -----------------------------------------------------------------------------
INDIA_CITIES = [
    "Mumbai", "Kolkata", "Chennai", "Bengaluru", "Bangalore", "Hyderabad", "Pune", "Ahmedabad",
    "Jaipur", "Lucknow", "Kanpur", "Patna", "Bhopal", "Indore", "Bhubaneswar", "Guwahati", "Kochi",
    "Nagpur", "Surat", "Varanasi", "Ranchi", "Raipur", "Dehradun", "Shimla", "Srinagar", "Jammu",
    "Chandigarh", "Amritsar", "Ludhiana", "Jalandhar", "Bathinda", "Patiala", "Thiruvananthapuram",
    "Visakhapatnam", "Vijayawada", "Coimbatore", "Madurai", "Mysuru", "Mysore", "Nashik", "Noida",
    "Gurugram", "Gurgaon", "Agra", "Gorakhpur", "Prayagraj", "Gaya", "Cuttack", "Siliguri",
    "Darjeeling", "Agartala", "Imphal", "Shillong", "Aizawl", "Kohima", "Itanagar", "Gangtok",
    "Vadodara", "Rajkot", "Udaipur", "Jodhpur", "Gwalior", "Jabalpur", "Mangaluru", "Hubballi",
    "Belagavi", "Kalaburagi", "Warangal", "Tirupati", "Guntur", "Nellore", "Puri", "Sambalpur",
]
# Punjab is shared with Pakistan, so it is not used as a "strong" India signal on its own.
INDIA_RE = re.compile(
    r"\bindia\b|\bindian\b|\bindia's\b|bharat|\brbi\b|reserve bank of india|\bsebi\b|nabard|sidbi|"
    r"\bmfin\b|sa-?dhan|\bimd\b|niti aayog|lok sabha|rajya sabha|\bpm modi\b|\bmodi\b|"
    r"rupee|₹|\brs\.?\s?\d|\bcrore|\blakh|nifty|sensex|\bbse\b|\bnse\b|panchayat|tehsil|taluk|"
    r"lakhpati didi|mission shakti|kudumbashree|jeevika|umeed|pmjdy|mudra|"
    + "|".join(re.escape(s) for s in STATES if s != "Punjab")
    + "|" + "|".join(re.escape(a) for a in STATE_ALIASES)
    + "|" + "|".join(r"\b" + re.escape(c) + r"\b" for c in INDIA_CITIES)
    + "|" + "|".join(COMPANY_PATTERNS.values()),
    re.I,
)
INDIA_LOCAL_RE = re.compile(
    "भारत|भारतीय|ভারত|இந்தியா|భారత|ಭಾರತ|ભારત|ഇന്ത്യ|ਭਾਰਤ|ଭାରତ|"
    "उत्तर प्रदेश|यूपी|बिहार|राजस्थान|मध्य प्रदेश|महाराष्ट्र|झारखंड|छत्तीसगढ़|हरियाणा|उत्तराखंड|हिमाचल|"
    "गुजरात|ओडिशा|असम(?![\u0900-\u097F])|दिल्ली|मुंबई|पुणे|नागपुर|लखनऊ|पटना|जयपुर|भोपाल|रांची|"
    "পশ্চিমবঙ্গ|কলকাতা|বিহার|অসম(?![\u0980-\u09FF])|ত্রিপুরা|ওড়িশা|শিলিগুড়ি|দার্জিলিং|"
    "தமிழ்நாடு|தமிழகம்|சென்னை|மதுரை|கோவை|"
    "ఆంధ్ర|తెలంగాణ|హైదరాబాద్|విజయవాడ|"
    "ಕರ್ನಾಟಕ|ಬೆಂಗಳೂರು|ಮೈಸೂರು|"
    "ગુજરાત|અમદાવાદ|સુરત|રાજકોટ|"
    "കേരള|തിരുവനന്തപുരം|കൊച്ചി|"
    "ଓଡ଼ିଶା|ଓଡିଶା|ଭୁବନେଶ୍ୱର|କଟକ|"
    "ਪੰਜਾਬ ਸਰਕਾਰ|ਚੰਡੀਗੜ੍ਹ|ਅੰਮ੍ਰਿਤਸਰ|ਲੁਧਿਆਣਾ"
)
FOREIGN_RE = re.compile(
    r"pakistan|bangladesh|sri lanka|lanka|nepal|bhutan|myanmar|afghanistan|maldives|"
    r"china|chinese|japan|philippines|indonesia|vietnam|thailand|malaysia|cambodia|laos|"
    r"singapore|hong kong|taiwan|korea|mongolia|kazakhstan|uzbekistan|"
    r"africa|kenya|nigeria|uganda|ghana|tanzania|ethiopia|egypt|rwanda|zambia|malawi|morocco|"
    r"mexico|brazil|peru|colombia|bolivia|ecuador|argentina|chile|guatemala|honduras|latin america|"
    r"europe|european|britain|british|england|london|germany|france|spain|italy|netherlands|"
    r"united states|america|american|washington|new york|wall street|canada|australia|new zealand|"
    r"dubai|saudi|qatar|kuwait|oman|bahrain|iran|iraq|israel|gaza|russia|ukraine|turkey|"
    r"karachi|lahore|islamabad|rawalpindi|peshawar|dhaka|chittagong|colombo|kathmandu|"
    r"beijing|shanghai|tokyo|manila|jakarta|nairobi|lagos",
    re.I,
)
FOREIGN_CS_RE = re.compile(r"\b(?:US|USA|UK|EU|UAE)\b")  # case-sensitive, so "us" (pronoun) is not matched
FOREIGN_LOCAL_RE = re.compile(
    "पाकिस्तान|बांग्लादेश|बांगलादेश|नेपाल|श्रीलंका|चीन|अमेरिका|"
    "পাকিস্তান|বাংলাদেশ|ঢাকা|ঢাকায়|ইউনূস|উপজেলা|সিলেট|কুমিল্লা|চট্টগ্রাম|রাজশাহী|খুলনা|বরিশাল|রংপুর|ময়মনসিংহ|নোয়াখালী|"
    "பாகிஸ்தான்|வங்கதேசம்|இலங்கை|"
    "పాకిస్తాన్|బంగ్లాదేశ్|శ్రీలంక|"
    "ಪಾಕಿಸ್ತಾನ|ಬಾಂಗ್ಲಾದೇಶ|"
    "પાકિસ્તાન|બાંગ્લાદેશ|"
    "പാകിസ്ഥാൻ|ബംഗ്ലാദേശ്|"
    "ਪਾਕਿਸਤਾਨ|ਲਾਹੌਰ|"
    "ବାଂଲାଦେଶ|ପାକିସ୍ତାନ"
)
FOREIGN_SOURCE_RE = re.compile(
    r"\bdawn\b|geo news|geo tv|express tribune|the news international|\bary news|samaa|business recorder|"
    r"daily jang|nawaiwaqt|pakistan|"
    r"prothom alo|daily star|dhaka|bdnews|jugantor|kaler kantho|samakal|ittefaq|bangla tribune|"
    r"jago news|somoy|banglanews24|desh rupantor|manab zamin|inqilab|bonik barta|naya diganta|"
    r"jamuna|channel i|ekattor|^the business standard$|tbs news|bangladesh|"
    r"kathmandu|himalayan times|onlinekhabar|setopati|kantipur|myrepublica|republica|"
    r"ada derana|economynext|daily ft|daily mirror lk|newsfirst|lanka|"
    r"vietnam|sunamkantha|sunamganj|sylhet|\bbd\b",
    re.I,
)


def is_india_story(text: str, source: str = "") -> bool:
    """True for any India story. False only for foreign stories with no India link."""
    if INDIA_RE.search(text) or INDIA_LOCAL_RE.search(text):
        return True
    if FOREIGN_SOURCE_RE.search((source or "").strip()):
        return False
    if FOREIGN_RE.search(text) or FOREIGN_CS_RE.search(text) or FOREIGN_LOCAL_RE.search(text):
        return False
    return True


# -----------------------------------------------------------------------------
# Strict India filter for the Village & Local News tab.
# Local-language feeds also carry Bangladesh, Vietnam, US ... stories, so a local
# story is kept ONLY when it is clearly Indian (Indian publisher or India signal)
# and is not about another country.
# -----------------------------------------------------------------------------
def _script_words(low: str, high: str, words: list[str]) -> str:
    """Match whole words of one Indic script (not inside a longer word)."""
    return f"(?<![{low}-{high}])(?:" + "|".join(words) + ")"


FOREIGN_LOCAL_EXTRA_RE = re.compile(
    "|".join([
        r"\b(?:trump|florida|texas|california|vietnam|hanoi|ho chi minh)\b",
        _script_words("\u0900", "\u097F", ["वियतनाम", "व्हिएतनाम", "अमेरिका", "अमेरिकी", "अमेरिकन", "ट्रंप", "ट्रम्प",
                                         "फ्लोरिडा", "टेक्सास", "कैलिफोर्निया", "चीन", "नेपाल", "श्रीलंका", "बांग्लादेश",
                                         "पाकिस्तान", "जापान", "रूस", "यूक्रेन", "इजरायल", "इस्राइल", "गाजा", "ईरान",
                                         "दुबई", "ब्रिटेन", "लंदन", "इंडोनेशिया", "फिलीपींस", "थाईलैंड", "म्यांमार",
                                         "अफगानिस्तान", "ढाका", "काठमांडू", "कनाडा", "ऑस्ट्रेलिया"]),
        _script_words("\u0980", "\u09FF", ["ভিয়েতনাম", "আমেরিকা", "মার্কিন", "ট্রাম্প", "ফ্লোরিডা", "চীন", "নেপাল",
                                         "শ্রীলঙ্কা", "জাপান", "রাশিয়া", "ইউক্রেন", "ইসরায়েল", "গাজা", "ইরান", "দুবাই",
                                         "লন্ডন", "মিয়ানমার", "আফগানিস্তান", "সুনামগঞ্জ", "জামালগঞ্জ", "গাইবান্ধা",
                                         "কুড়িগ্রাম", "নেত্রকোনা", "হবিগঞ্জ", "মৌলভীবাজার", "ফেনী", "লালমনিরহাট"]),
        _script_words("\u0B80", "\u0BFF", ["வியட்நாம்", "அமெரிக்கா", "அமெரிக்க", "டிரம்ப்", "புளோரிடா", "சீனா",
                                         "நேபாளம்", "ஜப்பான்", "ரஷ்யா", "உக்ரைன்", "இஸ்ரேல்", "காசா", "ஈரான்", "துபாய்",
                                         "லண்டன்", "மியான்மர்"]),
        _script_words("\u0C00", "\u0C7F", ["వియత్నాం", "అమెరికా", "ట్రంప్", "ఫ్లోరిడా", "చైనా", "నేపాల్", "జపాన్",
                                         "రష్యా", "ఉక్రెయిన్", "ఇజ్రాయెల్", "గాజా", "ఇరాన్", "దుబాయ్", "లండన్"]),
        _script_words("\u0C80", "\u0CFF", ["ವಿಯೆಟ್ನಾಂ", "ಅಮೆರಿಕ", "ಟ್ರಂಪ್", "ಫ್ಲೋರಿಡಾ", "ಚೀನಾ", "ನೇಪಾಳ", "ಶ್ರೀಲಂಕಾ",
                                         "ಜಪಾನ್", "ರಷ್ಯಾ", "ಉಕ್ರೇನ್", "ಇಸ್ರೇಲ್", "ಇರಾನ್", "ದುಬೈ", "ಲಂಡನ್"]),
        _script_words("\u0A80", "\u0AFF", ["વિયેતનામ", "અમેરિકા", "ટ્રમ્પ", "ફ્લોરિડા", "ચીન", "નેપાળ", "શ્રીલંકા",
                                         "જાપાન", "રશિયા", "યુક્રેન", "ઇઝરાયેલ", "ઈરાન", "દુબઈ", "લંડન", "કેનેડા"]),
        _script_words("\u0D00", "\u0D7F", ["വിയറ്റ്നാം", "അമേരിക്ക", "ട്രംപ്", "ഫ്ലോറിഡ", "ചൈന", "നേപ്പാൾ", "ശ്രീലങ്ക",
                                         "ജപ്പാൻ", "റഷ്യ", "യുക്രെയ്ൻ", "ഇസ്രായേൽ", "ഗാസ", "ഇറാൻ", "ദുബായ്", "ലണ്ടൻ"]),
        _script_words("\u0B00", "\u0B7F", ["ଭିଏତନାମ", "ଆମେରିକା", "ଟ୍ରମ୍ପ", "ଚୀନ", "ନେପାଳ", "ଶ୍ରୀଲଙ୍କା", "ଜାପାନ",
                                         "ରୁଷ", "ୟୁକ୍ରେନ", "ଇସ୍ରାଏଲ", "ଇରାନ", "ଦୁବାଇ"]),
        _script_words("\u0A00", "\u0A7F", ["ਵੀਅਤਨਾਮ", "ਅਮਰੀਕਾ", "ਟਰੰਪ", "ਚੀਨ", "ਨੇਪਾਲ", "ਕੈਨੇਡਾ", "ਜਪਾਨ", "ਰੂਸ",
                                         "ਯੂਕਰੇਨ", "ਇਜ਼ਰਾਈਲ", "ਇਰਾਨ", "ਦੁਬਈ", "ਲੰਡਨ", "ਆਸਟ੍ਰੇਲੀਆ"]),
    ]),
    re.I,
)

# Words used only in Indian local administration / schemes (strong India signal)
INDIA_ADMIN_LOCAL_RE = re.compile(
    "पंचायत|तहसील|जिलाधिकारी|कलेक्टर|थाना|थाने|प्रखंड|बीडीओ|सरपंच|मुखिया|विधायक|लखपति दीदी|जीविका|"
    "ग्रामपंचायत|जिल्हाधिकारी|तालुका|आमदार|बचत गट|"
    "পঞ্চায়েত|বিডিও|বিধায়ক|তৃণমূল|লক্ষ্মীর ভাণ্ডার|"
    "ஊராட்சி|தாலுகா|வட்டாட்சியர்|எம்எல்ஏ|தமிழக|"
    "మండల|పంచాయతీ|కలెక్టర్|ఎమ్మెల్యే|తహసీల్దార్|డ్వాక్రా|"
    "ತಾಲ್ಲೂಕು|ತಾಲೂಕು|ಗ್ರಾಮ ಪಂಚಾಯಿತಿ|ಜಿಲ್ಲಾಧಿಕಾರಿ|ಶಾಸಕ|"
    "તાલુકા|તાલુકો|ગ્રામ પંચાયત|કલેક્ટર|ધારાસભ્ય|"
    "പഞ്ചായത്ത്|താലൂക്ക്|കലക്ടർ|എംഎൽഎ|കുടുംബശ്രീ|"
    "ପଞ୍ଚାୟତ|ଜିଲ୍ଲାପାଳ|ବିଧାୟକ|ତହସିଲ|ମିଶନ ଶକ୍ତି|"
    "ਪੰਚਾਇਤ|ਸਰਪੰਚ|ਡਿਪਟੀ ਕਮਿਸ਼ਨਰ|ਵਿਧਾਇਕ|ਤਹਿਸੀਲ"
)

# Indian news publishers (domains). Any *.in domain is also treated as Indian.
INDIAN_NEWS_DOMAINS = [
    "indiatimes.com", "ndtv.com", "indiatoday.in", "hindustantimes.com", "livehindustan.com", "thehindu.com",
    "indianexpress.com", "news18.com", "abplive.com", "zeenews.india.com", "india.com", "republicworld.com",
    "timesnownews.com", "wionews.com", "cnbctv18.com", "moneycontrol.com", "business-standard.com",
    "financialexpress.com", "livemint.com", "deccanherald.com", "deccanchronicle.com", "tribuneindia.com",
    "thequint.com", "theprint.in", "scroll.in", "firstpost.com", "oneindia.com", "outlookindia.com",
    "jagran.com", "bhaskar.com", "amarujala.com", "patrika.com", "naidunia.com", "prabhatkhabar.com",
    "jansatta.com", "tv9hindi.com", "tv9bangla.com", "tv9marathi.com", "tv9telugu.com", "tv9kannada.com",
    "tv9gujarati.com", "punjabkesari.com", "jantaserishta.com", "haribhoomi.com", "etvbharat.com",
    "lokmat.com", "loksatta.com", "maharashtratimes.com", "esakal.com", "saamana.com", "pudhari.news",
    "lokshahi.com", "dinamalar.com", "dailythanthi.com", "dinamani.com", "maalaimalar.com", "vikatan.com",
    "puthiyathalaimurai.com", "news7tamil.live", "polimernews.com", "eenadu.net", "sakshi.com",
    "andhrajyothy.com", "ntnews.com", "prajavani.net", "vijaykarnataka.com", "udayavani.com",
    "kannadaprabha.com", "vijayavani.net", "anandabazar.com", "bartamanpatrika.com", "sangbadpratidin.in",
    "eisamay.com", "sambad.in", "dharitri.com", "odishatv.in", "prameyanews.com", "sambadenglish.com",
    "sandesh.com", "gujaratsamachar.com", "divyabhaskar.co.in", "iamgujarat.com", "manoramaonline.com",
    "mathrubhumi.com", "madhyamam.com", "deshabhimani.com", "asianetnews.com", "keralakaumudi.com",
    "ajitjalandhar.com", "punjabitribuneonline.com", "jagbani.com", "ptcnews.tv", "dnaindia.com",
    "freepressjournal.in", "newindianexpress.com", "telegraphindia.com", "thestatesman.com", "aajtak.in",
    "ddnews.gov.in", "pib.gov.in", "rbi.org.in", "newsonair.gov.in", "navbharattimes.com", "khabarlahariya.org",
    "gaonconnection.com", "downtoearth.org.in", "mongabay.com",
]
FOREIGN_TLDS = (
    ".bd", ".pk", ".np", ".lk", ".vn", ".cn", ".ae", ".uk", ".us", ".au", ".ca", ".sg", ".my", ".id",
    ".ph", ".th", ".jp", ".kr", ".ru", ".de", ".fr", ".mm", ".af", ".mv", ".bt", ".ng", ".ke", ".za",
    ".qa", ".sa", ".ir", ".tw", ".hk", ".nz", ".eu",
)


def url_domain(url: str) -> str:
    try:
        netloc = urllib.parse.urlparse(url or "").netloc.lower()
    except Exception:
        return ""
    return netloc[4:] if netloc.startswith("www.") else netloc


def is_indian_domain(domain: str) -> bool:
    if not domain:
        return False
    if domain.endswith(".in"):
        return True
    return any(domain == d or domain.endswith("." + d) for d in INDIAN_NEWS_DOMAINS)


def is_local_india_story(title: str, source: str, source_url: str) -> bool:
    """Strict check for local-language stories: keep only clearly Indian news."""
    domain = url_domain(source_url)
    indian_domain = is_indian_domain(domain)
    if domain and not indian_domain and domain.endswith(FOREIGN_TLDS):
        return False
    if not indian_domain and FOREIGN_SOURCE_RE.search(source or ""):
        return False
    india_signal = bool(INDIA_RE.search(title) or INDIA_LOCAL_RE.search(title) or INDIA_ADMIN_LOCAL_RE.search(title))
    foreign_signal = bool(
        FOREIGN_RE.search(title) or FOREIGN_CS_RE.search(title)
        or FOREIGN_LOCAL_RE.search(title) or FOREIGN_LOCAL_EXTRA_RE.search(title)
    )
    if foreign_signal and not india_signal:
        return False
    return india_signal or indian_domain


CATEGORIES = {
    "Regulatory & Policy": r"\brbi\b|reserve bank|regulat|guideline|circular|ordinance|policy|framework|directive|norms?|penalt|government",
    "Asset Quality & Stress": r"\bnpa|gnpa|delinquen|\bpar\s?\d|default|write-?off|stress|overdue|slippage|credit cost|provision|collection efficiency|asset quality|over-?indebted|\bdpd\b|loss",
    "Fraud & Conduct": r"fraud|coercive|harass|suicide|recovery agent|\bfir\b|arrest|scam|mis-?sell|complaint|protest|raid|cheat",
    "Funding & Ratings": r"fund ?rais|\bncds?\b|\bdebt\b|equity|securiti|borrowing|rating|downgrade|upgrade|icra|crisil|liquidity|capital|sidbi|nabard",
    "Business & Results": r"disburs|\baum\b|loan book|growth|branch|customer|results?|profit|quarter|revenue|margin|share price|stock|merger",
}
CLIMATE_CATEGORIES = {
    "Climate - Flood & Rain": r"flood|heavy rain|rainfall|cloudburst|landslide|inundat|waterlog|unseasonal",
    "Climate - Cyclone & Storm": r"cyclone|storm|hailstorm|landfall|depression",
    "Climate - Heat & Drought": r"heat ?wave|drought|dry spell|temperature|water crisis|deficit",
    "Climate - Agri & Crop": r"crop|kharif|rabi|sowing|farmer|harvest|agri",
    "Climate - Policy & Finance": r"\brbi\b|disclosure|\besg\b|green financ|carbon|emission|policy|framework",
}
HIGH_RE = re.compile(
    r"default|fraud|downgrade|stress|\bnpa|gnpa|delinquen|write-?off|crisis|"
    r"waiver|protest|penalt|raid|arrest|slippage|scam",
    re.I,
)
MED_RE = re.compile(
    r"\brbi\b|regulat|rating|provision|caution|warn|slowdown|declin|fall|drop|"
    r"guardrail|concern|pressure",
    re.I,
)
CLIM_HIGH_RE = re.compile(
    r"red alert|flood|cyclone|cloudburst|landslide|severe|extreme|drought|"
    r"heat ?wave|crop (?:loss|damage|failure)|death|evacuat|disaster",
    re.I,
)
CLIM_MED_RE = re.compile(
    r"orange alert|yellow alert|warning|deficit|unseasonal|heavy rain|dry spell|forecast|risk",
    re.I,
)
REGULATORY_RE = re.compile(
    r"\brbi\b|reserve bank|master direction|circular|guideline|regulat|framework|"
    r"supervisory|penalt|mfin|sa-?dhan|sidbi|nabard|ministry of finance|sebi|"
    r"risk management|model risk|\bmrm\b|risk framework|risk governance",
    re.I,

)
NUMBER_RE = re.compile(
    r"(?:₹|rs\.?|inr)\s?[\d,]+(?:\.\d+)?\s?(?:lakh crore|crore|cr\b|lakh|billion|million)?|"
    r"\d+(?:\.\d+)?\s?(?:%|bps|basis points|mm\b|cm\b|°c)",
    re.I,
)
MATERIAL_NUMBER_RULES = [
    ("GNPA / NPA", re.compile(r"(?:gnpa|npa|asset quality).{0,35}(\d+(?:\.\d+)?\s?%)", re.I)),
    ("Credit cost", re.compile(r"credit cost.{0,35}(\d+(?:\.\d+)?\s?(?:%|bps|basis points))", re.I)),
    ("Collection efficiency", re.compile(r"collection efficiency.{0,35}(\d+(?:\.\d+)?\s?%)", re.I)),
    ("Fund raise / borrowing", re.compile(r"(?:fund ?rais|borrowing|ncd|debt).{0,45}((?:₹|rs\.?|inr)\s?[\d,]+(?:\.\d+)?\s?(?:crore|cr|lakh|billion|million)?)", re.I)),
    ("Profit / loss", re.compile(r"(?:profit|loss).{0,35}((?:₹|rs\.?|inr)\s?[\d,]+(?:\.\d+)?\s?(?:crore|cr|lakh|billion|million)?)", re.I)),
]
THEME_PATTERNS = {
    "Delinquency / NPA": r"delinquen|\bnpa|gnpa|overdue|slippage|\bpar\s?\d",
    "Collections": r"collection efficiency|collection|recovery",
    "Fraud / Conduct": r"fraud|coercive|harass|scam|mis-?sell|complaint",
    "Funding / Liquidity": r"fund ?rais|liquidity|borrowing|\bncd|debt|capital",
    "Regulation": r"\brbi\b|regulat|guideline|circular|framework|policy",
    "Flood / Rain": r"flood|heavy rain|rainfall|cloudburst|landslide",
    "Heat / Drought": r"heat ?wave|drought|dry spell|temperature|deficit",
}

# Alert words in local-language headlines (suicide, harassment, threat, flood, death)
LOCAL_ALERT_RE = re.compile(
    "आत्महत्या|खुदकुशी|उत्पीड़न|प्रताड़ना|धमकी|मौत|बाढ़|डूब|छळ|"
    "தற்கொலை|தொல்லை|மிரட்டல்|வெள்ளம்|உயிரிழப்பு|"
    "ఆత్మహత్య|వేధింపు|బెదిరింపు|వరద|మృతి|"
    "ಆತ್ಮಹತ್ಯೆ|ಕಿರುಕುಳ|ಬೆದರಿಕೆ|ಪ್ರವಾಹ|ಸಾವು|"
    "আত্মহত্যা|হয়রানি|হুমকি|বন্যা|মৃত্যু|"
    "ଆତ୍ମହତ୍ୟା|ହଇରାଣ|ଧମକ|ବନ୍ୟା|ମୃତ୍ୟୁ|"
    "આત્મહત્યા|હેરાનગતિ|ધમકી|મોત|"
    "ആത്മഹത്യ|ഭീഷണി|വെള്ളപ്പൊക്കം|മരണം|"
    "ਖੁਦਕੁਸ਼ੀ|ਧਮਕੀ|ਹੜ੍ਹ|ਮੌਤ|"
    r"suicide|harass|flood|death",
    re.I,
)

SOURCE_TIERS = {
    "RBI": (1, "Very high"),
    "IMD": (1, "Very high"),
    "Economic Times": (2, "High"),
    "Business Standard": (2, "High"),
    "Moneycontrol": (2, "High"),
    "Financial Express": (2, "High"),
    "Reuters": (2, "High"),
}

opener = urllib.request.build_opener(
    urllib.request.HTTPSHandler(context=ssl.create_default_context())
)


# -----------------------------------------------------------------------------
# Data helpers
# -----------------------------------------------------------------------------
def fetch_url(url: str, retries: int = 2) -> bytes:
    error: Exception | None = None
    for attempt in range(retries + 1):
        try:
            request = urllib.request.Request(
                url,
                headers={"User-Agent": UA, "Accept": "*/*"},
            )
            with opener.open(request, timeout=TIMEOUT) as response:
                return response.read()
        except Exception as exc:  # network behavior differs by feed
            error = exc
            if attempt < retries:
                time.sleep(2)
    if error:
        raise error
    raise RuntimeError("Unknown network error")


def google_rss(query: str) -> str:
    encoded = urllib.parse.quote(query + " when:2d")
    return f"https://news.google.com/rss/search?q={encoded}&hl=en-IN&gl=IN&ceid=IN:en"


def google_rss_local(query: str, lang: str) -> str:
    encoded = urllib.parse.quote(query + " when:3d")
    return f"https://news.google.com/rss/search?q={encoded}&hl={lang}&gl=IN&ceid=IN:{lang}"


def google_rss_site(domain: str) -> str:
    encoded = urllib.parse.quote(f"site:{domain} when:1d")
    return f"https://news.google.com/rss/search?q={encoded}&hl=en-IN&gl=IN&ceid=IN:en"


def clean_text(value: str | None) -> str:
    no_tags = re.sub(r"<[^>]+>", " ", value or "")
    return re.sub(r"\s+", " ", html.unescape(no_tags)).strip()


def parse_datetime(value: str | None) -> datetime:
    if not value:
        return datetime.now(IST)
    try:
        parsed = parsedate_to_datetime(value)
    except Exception:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except Exception:
            return datetime.now(IST)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=IST)
    return parsed.astimezone(IST)


def child_text(element: ET.Element, tag: str) -> str:
    child = element.find(tag)
    return (child.text or "").strip() if child is not None and child.text else ""


def parse_feed(
    raw: bytes,
    name: str,
    hint: str | None,
    is_google: bool,
    force_source: str | None = None,
) -> list[dict[str, Any]]:
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        start = raw.find(b"<")
        root = ET.fromstring(raw[start:])

    atom = "{http://www.w3.org/2005/Atom}"
    entries = list(root.iter("item")) or list(root.iter(atom + "entry"))
    output: list[dict[str, Any]] = []

    for entry in entries:
        if entry.tag == "item":
            title = clean_text(child_text(entry, "title"))
            link = child_text(entry, "link")
            published = child_text(entry, "pubDate")
            description = clean_text(child_text(entry, "description"))
            source_node = entry.find("source")
            source = (
                (source_node.text or "").strip()
                if source_node is not None and source_node.text
                else name
            )
            source_url = source_node.get("url", "") if source_node is not None else ""
        else:
            title = clean_text(child_text(entry, atom + "title"))
            link_node = entry.find(atom + "link")
            link = link_node.get("href", "") if link_node is not None else ""
            published = child_text(entry, atom + "updated") or child_text(entry, atom + "published")
            description = clean_text(child_text(entry, atom + "summary"))
            source = name
            source_url = ""

        if not title or not link:
            continue

        if is_google:
            if source and title.endswith(" - " + source):
                title = title[: -(len(source) + 3)].strip()
            elif " - " in title:
                title, source = title.rsplit(" - ", 1)
            description = ""

        if force_source:
            source = force_source

        output.append(
            {
                "title": title,
                "link": link,
                "source": source,
                "source_url": source_url or link,
                "published": parse_datetime(published),
                "summary": description[:500],
                "hint": hint,
            }
        )
    return output


def bank_context(text: str) -> str:
    protected = BANK_KEEP_RE.sub(" ", text)
    has_bank = bool(BANK_HARD_RE.search(protected) or BANK_SOFT_RE.search(protected))
    has_nbfc = bool(MF_RE.search(text))
    if has_bank and has_nbfc:
        return "MIXED_BANK_NBFC"
    if has_bank:
        return "BANK_ONLY"
    return "NBFC_OR_OTHER"


def best_category(patterns: dict[str, str], text: str, default: str) -> str:
    scored = [(len(re.findall(pattern, text, re.I)), category) for category, pattern in patterns.items()]
    count, category = max(scored)
    return category if count else default


def extract_states(text: str) -> list[str]:
    found = [state for state in STATES if re.search(r"\b" + re.escape(state) + r"\b", text, re.I)]
    for alias, canonical in STATE_ALIASES.items():
        if re.search(r"\b" + re.escape(alias) + r"\b", text, re.I) and canonical not in found:
            found.append(canonical)
    return found


def extract_companies(text: str) -> list[str]:
    return [name for name, pattern in COMPANY_PATTERNS.items() if re.search(pattern, text, re.I)]


def extract_material_numbers(text: str) -> tuple[list[str], list[dict[str, str]]]:
    numbers = list(dict.fromkeys(match.group(0).strip() for match in NUMBER_RE.finditer(text)))[:6]
    labelled: list[dict[str, str]] = []
    for label, pattern in MATERIAL_NUMBER_RULES:
        match = pattern.search(text)
        if match:
            labelled.append({"label": label, "value": match.group(1).strip()})
    return numbers, labelled[:4]


def source_rank(source: str) -> tuple[int, str]:
    for known, result in SOURCE_TIERS.items():
        if known.lower() in source.lower():
            return result
    return 3, "Standard"


def risk_score(article: dict[str, Any], text: str) -> int:
    points = 10
    if HIGH_RE.search(text) or CLIM_HIGH_RE.search(text):
        points += 25
    elif MED_RE.search(text) or CLIM_MED_RE.search(text):
        points += 12
    if REGULATORY_RE.search(text):
        points += 15
    if re.search(r"\bnpa|gnpa|delinquen|default|fraud|downgrade|write-?off", text, re.I):
        points += 15
    if article.get("companies"):
        points += 10
    if article.get("states"):
        points += 8
    if article.get("numbers"):
        points += 5
    tier, _ = source_rank(article.get("source", ""))
    points += {1: 10, 2: 6, 3: 2}.get(tier, 0)
    age_hours = max(0.0, (datetime.now(IST) - article["published"]).total_seconds() / 3600)
    if age_hours <= 6:
        points += 7
    elif age_hours <= 12:
        points += 4
    if article.get("bank_context") == "MIXED_BANK_NBFC":
        points += 2
    return min(100, points)


def score_band(score: int) -> str:
    if score >= 75:
        return "Critical"
    if score >= 50:
        return "High"
    if score >= 25:
        return "Watch"
    return "Information"


def enrich_article(article: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    combined = f"{article['title']} {article['summary']}"
    if not is_india_story(combined, article.get("source", "")):
        return None, "foreign"
    context = bank_context(combined)
    if context == "BANK_ONLY":
        return None, "bank"

    is_mf = bool(MF_RE.search(combined))
    is_climate = bool(CLIMATE_RE.search(combined))
    if article.get("hint") == STREAM_MF and is_mf:
        stream = STREAM_MF
    elif article.get("hint") == STREAM_CLIMATE and is_climate:
        stream = STREAM_CLIMATE
    elif is_mf:
        stream = STREAM_MF
    elif is_climate:
        stream = STREAM_CLIMATE
    else:
        return None, "irrelevant"

    if stream == STREAM_CLIMATE:
        category = best_category(CLIMATE_CATEGORIES, combined, "Climate - General")
    else:
        category = best_category(CATEGORIES, combined, "General / Sector")

    numbers, labelled_numbers = extract_material_numbers(combined)
    tier, confidence = source_rank(article["source"])
    article.update(
        stream=stream,
        category=category,
        bank_context=context,
        regulatory=bool(REGULATORY_RE.search(combined)),
        companies=extract_companies(combined),
        states=extract_states(combined),
        numbers=numbers,
        labelled_numbers=labelled_numbers,
        source_tier=tier,
        source_confidence=confidence,
    )
    article["risk_score"] = risk_score(article, combined)
    article["severity"] = score_band(article["risk_score"])
    article.pop("hint", None)
    return article, None


def normalized_title(title: str) -> str:
    words = re.findall(r"[a-z0-9]+", title.lower())
    stop = {"the", "a", "an", "to", "of", "in", "on", "for", "and", "with", "as", "at", "from"}
    return " ".join(word for word in words if word not in stop)[:180]


def stable_id(*parts: str) -> str:
    return hashlib.sha1("|".join(parts).encode("utf-8", "ignore")).hexdigest()[:18]


def cluster_articles(articles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    clusters: list[dict[str, Any]] = []
    for article in sorted(articles, key=lambda row: row["published"], reverse=True):
        key = normalized_title(article["title"])
        match: dict[str, Any] | None = None
        for cluster in clusters:
            same_category = article["category"] == cluster["category"]
            similarity = SequenceMatcher(None, key, cluster["norm_title"]).ratio()
            shared_company = bool(set(article["companies"]) & set(cluster["companies"]))
            shared_state = bool(set(article["states"]) & set(cluster["states"]))
            if similarity >= 0.76 or (same_category and similarity >= 0.60 and (shared_company or shared_state)):
                match = cluster
                break

        if match is None:
            article["event_id"] = stable_id(key, article["published"].strftime("%Y-%m-%d"))
            article["source_count"] = 1
            article["event_sources"] = [article["source"]]
            article["norm_title"] = key
            clusters.append(article)
        else:
            sources = list(dict.fromkeys(match["event_sources"] + [article["source"]]))
            match["event_sources"] = sources
            match["source_count"] = len(sources)
            match["risk_score"] = min(100, max(match["risk_score"], article["risk_score"]) + min(10, (len(sources) - 1) * 3))
            match["severity"] = score_band(match["risk_score"])
            match["companies"] = list(dict.fromkeys(match["companies"] + article["companies"]))
            match["states"] = list(dict.fromkeys(match["states"] + article["states"]))
            match["numbers"] = list(dict.fromkeys(match["numbers"] + article["numbers"]))[:6]
            if article["published"] > match["published"]:
                for field in ("title", "link", "source", "published", "summary", "source_tier", "source_confidence"):
                    match[field] = article[field]
    for cluster in clusters:
        cluster.pop("norm_title", None)
    return sorted(clusters, key=lambda row: (row["risk_score"], row["published"]), reverse=True)


@st.cache_data(ttl=1800, show_spinner=False)
def fetch_news() -> tuple[list[dict[str, Any]], dict[str, int]]:
    jobs = [(f"Google: {q}", google_rss(q), STREAM_MF, True, None) for q in MF_QUERIES]
    jobs += [(f"Moneycontrol: {q}", google_rss(q), STREAM_MF, True, "Moneycontrol") for q in MONEYCONTROL_QUERIES]
    jobs += [(f"Google: {q}", google_rss(q), STREAM_CLIMATE, True, None) for q in CLIMATE_QUERIES]
    jobs += [(name, url, None, False, None) for name, url in DIRECT_FEEDS.items()]

    raw_articles: list[dict[str, Any]] = []
    ok = failed = 0

    def worker(job: tuple[str, str, str | None, bool, str | None]) -> list[dict[str, Any]]:
        return parse_feed(fetch_url(job[1]), job[0], job[2], job[3], job[4])

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = [executor.submit(worker, job) for job in jobs]
        for future in as_completed(futures):
            try:
                raw_articles.extend(future.result())
                ok += 1
            except Exception:
                failed += 1

    now = datetime.now(IST)
    cutoff = now - timedelta(hours=LOOKBACK_HOURS)
    exact_seen: set[str] = set()
    relevant: list[dict[str, Any]] = []
    bank_dropped = irrelevant_dropped = foreign_dropped = 0

    for article in raw_articles:
        if not cutoff <= article["published"] <= now + timedelta(hours=2):
            continue
        enriched, reason = enrich_article(article)
        if reason == "bank":
            bank_dropped += 1
        elif reason == "foreign":
            foreign_dropped += 1
        elif reason == "irrelevant":
            irrelevant_dropped += 1
        if not enriched:
            continue
        exact_key = normalized_title(enriched["title"])
        if exact_key in exact_seen:
            continue
        exact_seen.add(exact_key)
        relevant.append(enriched)

    events = cluster_articles(relevant)
    status = {
        "ok": ok,
        "failed": failed,
        "raw": len(raw_articles),
        "events": len(events),
        "bank_dropped": bank_dropped,
        "foreign_dropped": foreign_dropped,
        "irrelevant_dropped": irrelevant_dropped,
        "moneycontrol": sum(1 for item in events if item["source"].lower() == "moneycontrol"),
    }
    return events, status


# -----------------------------------------------------------------------------
# Village / local-language news
# -----------------------------------------------------------------------------
def local_key(title: str) -> str:
    """Unicode-aware duplicate key (works for Hindi, Tamil, Bengali ... scripts)."""
    return " ".join(re.findall(r"\w+", title.lower()))[:160]


@st.cache_data(ttl=1800, show_spinner=False)
def fetch_local_news() -> tuple[list[dict[str, Any]], dict[str, int]]:
    jobs = []
    for code, (label, native, queries) in LOCAL_QUERIES.items():
        for theme, query in queries:
            jobs.append((code, label, native, theme, google_rss_local(query, code)))

    raw: list[dict[str, Any]] = []
    ok = failed = 0

    def worker(job: tuple[str, str, str, str, str]) -> list[dict[str, Any]]:
        code, label, native, theme, url = job
        items = parse_feed(fetch_url(url, 1), f"Local {label}", None, True, None)
        for item in items:
            item.update(lang_code=code, language=label, native=native, theme=theme)
        return items

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = [executor.submit(worker, job) for job in jobs]
        for future in as_completed(futures):
            try:
                raw.extend(future.result())
                ok += 1
            except Exception:
                failed += 1

    now = datetime.now(IST)
    cutoff = now - timedelta(hours=LOCAL_LOOKBACK_HOURS)
    seen: set[str] = set()
    stories: list[dict[str, Any]] = []
    foreign_dropped = 0
    for item in sorted(raw, key=lambda row: row["published"], reverse=True):
        if not cutoff <= item["published"] <= now + timedelta(hours=2):
            continue
        if not is_local_india_story(item["title"], item["source"], item.get("source_url", "")):
            foreign_dropped += 1
            continue
        key = local_key(item["title"])
        if not key or key in seen:
            continue
        seen.add(key)
        item["alert"] = bool(LOCAL_ALERT_RE.search(item["title"]))
        item["states"] = extract_states(item["title"])
        item.pop("hint", None)
        stories.append(item)

    status = {"ok": ok, "failed": failed, "raw": len(raw), "stories": len(stories), "foreign_dropped": foreign_dropped}
    return stories, status


# -----------------------------------------------------------------------------
# Live headlines from big Indian news channels (India news only)
# -----------------------------------------------------------------------------
@st.cache_data(ttl=300, show_spinner=False)
def fetch_live_headlines() -> tuple[list[dict[str, Any]], dict[str, int]]:
    raw: list[dict[str, Any]] = []
    ok = failed = 0

    def worker(item: tuple[str, str, str | None]) -> list[dict[str, Any]]:
        name, domain, direct = item
        if direct:
            try:
                return parse_feed(fetch_url(direct, 1), name, None, False, name)
            except Exception:
                pass
        return parse_feed(fetch_url(google_rss_site(domain), 1), name, None, True, name)

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = [executor.submit(worker, item) for item in LIVE_HEADLINE_SOURCES]
        for future in as_completed(futures):
            try:
                raw.extend(future.result())
                ok += 1
            except Exception:
                failed += 1

    now = datetime.now(IST)
    cutoff = now - timedelta(hours=LIVE_LOOKBACK_HOURS)
    seen: set[str] = set()
    stories: list[dict[str, Any]] = []
    foreign_dropped = 0
    for item in sorted(raw, key=lambda row: row["published"], reverse=True):
        if not cutoff <= item["published"] <= now + timedelta(hours=2):
            continue
        suffix = " - " + item["source"]
        if item["title"].endswith(suffix):
            item["title"] = item["title"][: -len(suffix)].strip()
        text = f"{item['title']} {item['summary']}"
        if not is_india_story(text, "") or (
            FOREIGN_LOCAL_EXTRA_RE.search(text) and not (INDIA_RE.search(text) or INDIA_LOCAL_RE.search(text))
        ):
            foreign_dropped += 1
            continue
        key = local_key(item["title"])
        if not key or key in seen:
            continue
        seen.add(key)
        item["states"] = extract_states(text)
        item.pop("hint", None)
        stories.append(item)

    status = {"ok": ok, "failed": failed, "raw": len(raw), "stories": len(stories), "foreign_dropped": foreign_dropped}
    return stories, status


# -----------------------------------------------------------------------------
# Archive and market data
# -----------------------------------------------------------------------------
def init_database() -> None:
    with sqlite3.connect(DB_PATH) as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS news_archive (
                event_id TEXT PRIMARY KEY,
                collected_at TEXT NOT NULL,
                published TEXT NOT NULL,
                source TEXT,
                title TEXT,
                link TEXT,
                stream TEXT,
                category TEXT,
                severity TEXT,
                risk_score INTEGER,
                companies TEXT,
                states TEXT,
                numbers TEXT,
                source_count INTEGER
            )
            """
        )
        connection.execute("CREATE INDEX IF NOT EXISTS idx_archive_published ON news_archive(published)")
        connection.commit()


def save_archive(articles: Iterable[dict[str, Any]]) -> None:
    init_database()
    collected_at = datetime.now(IST).isoformat()
    rows = []
    for article in articles:
        rows.append(
            (
                article["event_id"], collected_at, article["published"].isoformat(), article["source"],
                article["title"], article["link"], article["stream"], article["category"],
                article["severity"], int(article["risk_score"]), json.dumps(article["companies"]),
                json.dumps(article["states"]), json.dumps(article["numbers"]), int(article["source_count"]),
            )
        )
    with sqlite3.connect(DB_PATH) as connection:
        connection.executemany(
            """
            INSERT INTO news_archive (
                event_id, collected_at, published, source, title, link, stream, category,
                severity, risk_score, companies, states, numbers, source_count
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(event_id) DO UPDATE SET
                collected_at=excluded.collected_at,
                severity=excluded.severity,
                risk_score=MAX(news_archive.risk_score, excluded.risk_score),
                companies=excluded.companies,
                states=excluded.states,
                numbers=excluded.numbers,
                source_count=MAX(news_archive.source_count, excluded.source_count)
            """,
            rows,
        )
        cutoff = (datetime.now(IST) - timedelta(days=ARCHIVE_DAYS)).isoformat()
        connection.execute("DELETE FROM news_archive WHERE published < ?", (cutoff,))
        connection.commit()


def load_archive(days: int = ARCHIVE_DAYS) -> pd.DataFrame:
    init_database()
    cutoff = (datetime.now(IST) - timedelta(days=days)).isoformat()
    with sqlite3.connect(DB_PATH) as connection:
        frame = pd.read_sql_query(
            "SELECT * FROM news_archive WHERE published >= ? ORDER BY published DESC",
            connection,
            params=(cutoff,),
        )
    if not frame.empty:
        frame["published"] = pd.to_datetime(frame["published"], utc=True).dt.tz_convert(IST)
        for column in ("companies", "states", "numbers"):
            frame[column] = frame[column].apply(lambda value: json.loads(value or "[]"))
    return frame


def fetch_quote(item: tuple[str, str]) -> dict[str, Any] | None:
    name, symbol = item
    try:
        url = (
            "https://query1.finance.yahoo.com/v8/finance/chart/"
            f"{urllib.parse.quote(symbol)}?range=1mo&interval=1d"
        )
        payload = json.loads(fetch_url(url, 1))["chart"]["result"][0]
        closes = [value for value in payload["indicators"]["quote"][0]["close"] if value is not None]
        if not closes:
            return None
        price = payload["meta"].get("regularMarketPrice") or closes[-1]
        previous = closes[-2] if len(closes) > 1 else payload["meta"].get("chartPreviousClose")
        five_day_base = closes[-6] if len(closes) >= 6 else closes[0]
        daily_pct = ((price - previous) / previous * 100) if previous else 0.0
        five_day_pct = ((price - five_day_base) / five_day_base * 100) if five_day_base else 0.0
        return {
            "Company / Index": name,
            "LTP": price,
            "Change": price - previous if previous else 0.0,
            "Change %": daily_pct,
            "5D %": five_day_pct,
            "Alert": "High" if abs(daily_pct) >= 5 else "Watch" if abs(daily_pct) >= 3 else "Normal",
        }
    except Exception:
        return None


@st.cache_data(ttl=900, show_spinner=False)
def market_data() -> list[dict[str, Any]]:
    with ThreadPoolExecutor(max_workers=6) as executor:
        return [row for row in executor.map(fetch_quote, MARKET_SYMBOLS.items()) if row]


# -----------------------------------------------------------------------------
# Portfolio support
# -----------------------------------------------------------------------------
def normalise_portfolio(uploaded_file: Any) -> pd.DataFrame:
    suffix = Path(uploaded_file.name).suffix.lower()
    if suffix == ".csv":
        frame = pd.read_csv(uploaded_file)
    elif suffix in {".xlsx", ".xls"}:
        frame = pd.read_excel(uploaded_file)
    else:
        raise ValueError("Upload a CSV, XLSX or XLS file.")

    aliases = {str(column).strip().lower(): column for column in frame.columns}
    rename: dict[Any, str] = {}
    for target in ("State", "District", "Branch", "POS", "PAR30", "Customers"):
        key = target.lower()
        if key in aliases:
            rename[aliases[key]] = target
    frame = frame.rename(columns=rename)
    if "State" not in frame.columns:
        raise ValueError("Portfolio file must contain a State column.")
    for column in ("District", "Branch"):
        if column not in frame.columns:
            frame[column] = ""
    for column in ("POS", "PAR30", "Customers"):
        if column not in frame.columns:
            frame[column] = 0.0
        frame[column] = pd.to_numeric(frame[column], errors="coerce").fillna(0.0)
    frame["State"] = frame["State"].astype(str).str.strip()
    frame["District"] = frame["District"].astype(str).str.strip()
    frame["Branch"] = frame["Branch"].astype(str).str.strip()
    return frame


def district_mentions(text: str, portfolio: pd.DataFrame | None) -> list[str]:
    if portfolio is None or portfolio.empty:
        return []
    districts = [value for value in portfolio["District"].dropna().unique() if str(value).strip()]
    return [district for district in districts if re.search(r"\b" + re.escape(str(district)) + r"\b", text, re.I)]


def portfolio_impact(row: pd.Series, portfolio: pd.DataFrame | None) -> dict[str, Any]:
    if portfolio is None or portfolio.empty:
        return {"level": "Not assessed", "pos": 0.0, "branches": 0, "customers": 0, "par30": 0.0, "districts": []}
    text = f"{row.title} {row.summary}"
    states = row.states if isinstance(row.states, list) else []
    districts = district_mentions(text, portfolio)
    affected = portfolio[portfolio["State"].isin(states)]
    if districts:
        affected = affected[affected["District"].isin(districts)]
    if affected.empty:
        return {"level": "Low", "pos": 0.0, "branches": 0, "customers": 0, "par30": 0.0, "districts": districts}
    total_pos = float(affected["POS"].sum())
    overall_pos = float(portfolio["POS"].sum())
    exposure_share = total_pos / overall_pos if overall_pos else 0.0
    par30 = float((affected["PAR30"] * affected["POS"]).sum() / total_pos) if total_pos else float(affected["PAR30"].mean())
    level = "High" if exposure_share >= 0.15 or par30 >= 5 else "Medium" if exposure_share >= 0.05 or par30 >= 3 else "Low"
    return {
        "level": level,
        "pos": total_pos,
        "branches": int(affected["Branch"].replace("", pd.NA).nunique()),
        "customers": int(affected["Customers"].sum()),
        "par30": par30,
        "districts": districts,
    }


# -----------------------------------------------------------------------------
# Export helpers
# -----------------------------------------------------------------------------
def export_frame(frame: pd.DataFrame) -> pd.DataFrame:
    columns = [
        "published", "stream", "severity", "risk_score", "category", "companies", "states",
        "source", "source_count", "title", "numbers", "link",
    ]
    output = frame.copy()
    output["published"] = output["published"].dt.strftime("%Y-%m-%d %H:%M IST")
    for column in ("companies", "states", "numbers"):
        output[column] = output[column].apply(lambda values: " | ".join(values) if isinstance(values, list) else str(values))
    return output[columns]


def to_excel_bytes(frame: pd.DataFrame) -> bytes | None:
    try:
        buffer = io.BytesIO()
        with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
            frame.to_excel(writer, sheet_name="Risk News", index=False)
        return buffer.getvalue()
    except Exception:
        return None


def to_pdf_bytes(frame: pd.DataFrame, now: datetime) -> bytes | None:
    try:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.lib.units import mm
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

        buffer = io.BytesIO()
        document = SimpleDocTemplate(buffer, pagesize=A4, rightMargin=13 * mm, leftMargin=13 * mm, topMargin=13 * mm, bottomMargin=13 * mm)
        styles = getSampleStyleSheet()
        story: list[Any] = [Paragraph("Risk Daily News", styles["Title"]), Paragraph(now.strftime("%d %B %Y · %I:%M %p IST"), styles["Normal"]), Spacer(1, 8)]
        for row in frame.head(30).itertuples():
            story.append(Paragraph(f"<b>{html.escape(row.severity)} · {int(row.risk_score)}/100</b> — {html.escape(row.title)}", styles["BodyText"]))
            story.append(Paragraph(f"{html.escape(row.source)} · {row.published:%d-%b %I:%M %p} · {html.escape(row.category)}", styles["Italic"]))
            story.append(Spacer(1, 6))
        summary = Table([["Events", len(frame)], ["Critical", int((frame.severity == "Critical").sum())], ["High", int((frame.severity == "High").sum())]], colWidths=[45 * mm, 30 * mm])
        summary.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f3f6fb")), ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cbd5e1")), ("PADDING", (0, 0), (-1, -1), 5)]))
        story.insert(3, summary)
        story.insert(4, Spacer(1, 10))
        document.build(story)
        return buffer.getvalue()
    except Exception:
        return None


# -----------------------------------------------------------------------------
# Visual design and rendering helpers  (full width, responsive)
# -----------------------------------------------------------------------------
CSS = r"""
<style>
/* ================= MIDNIGHT EMERALD (same as .html dashboard) ================= */
:root{
 --navy:#0B1F33;--navy2:#0E3A4A;--em:#0F766E;--em2:#14B8A6;--mint:#E6F6F3;--gold:#F5B942;
 --blue:#2563EB;--cyan:#0E7490;--green:#047857;--amber:#D97706;--orange:#EA580C;--red:#DC2626;--purple:#7C3AED;
 --ink:#0F172A;--ink2:#334155;--muted:#5B6B80;--line:#E2E8F0;--soft:#F3F6F8;--card:#FFFFFF;
 --sh:0 1px 2px rgba(15,23,42,.05),0 6px 18px rgba(15,23,42,.07);
 --sh2:0 14px 30px rgba(15,118,110,.18);
 --grad:linear-gradient(120deg,#0B1F33 0%,#0F766E 100%);
 --font:"Segoe UI Variable Text","Segoe UI",Inter,"Noto Sans","Nirmala UI",Arial,sans-serif;
}
html,body,[class*="css"]{font-family:var(--font);color:var(--ink)}
.stApp{background:var(--soft)}

/* full page width; keep sidebar toggle, hide deploy/menu clutter */
.block-container{max-width:100%!important;padding:3rem 2rem 2rem 2rem!important}
header[data-testid="stHeader"]{background:rgba(243,246,248,.88);backdrop-filter:blur(10px);border-bottom:1px solid var(--line)}
[data-testid="stToolbarActions"],[data-testid="stAppDeployButton"],[data-testid="stMainMenu"],#MainMenu,
[data-testid="stDecoration"],footer{display:none!important}
iframe{border:0!important}

/* ================= SIDEBAR ================= */
[data-testid="stSidebar"]{background:#FFFFFF;border-right:1px solid var(--line)}
[data-testid="stSidebar"] .block-container{padding-top:1.2rem!important}
[data-testid="stSidebar"] h2{font-size:1.05rem;font-weight:800;color:#fff;background:var(--grad);padding:11px 14px;border-radius:12px;
 border-bottom:3px solid var(--gold);box-shadow:var(--sh)}

/* ================= KPI CARDS (clear, readable) ================= */
.metric-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:14px;margin:6px 0 16px}
.metric-card{height:100%;position:relative;border:1px solid var(--line);border-top:4px solid var(--accent,#0F766E);
 border-radius:16px;padding:14px 16px 13px;background:#fff;box-shadow:var(--sh);transition:transform .2s,box-shadow .2s}
.metric-card:hover{transform:translateY(-4px);box-shadow:var(--sh2)}
.metric-label{font-size:.74rem;color:var(--ink2);font-weight:800;text-transform:uppercase;letter-spacing:.05em}
.metric-value{font-family:"Segoe UI Variable Display","Segoe UI",Inter,Arial,sans-serif;font-size:2rem;line-height:1.15;font-weight:800;
 color:var(--accent,var(--ink));margin-top:6px;letter-spacing:-.01em;font-variant-numeric:tabular-nums lining-nums}
.metric-note{font-size:.74rem;color:var(--muted);margin-top:4px;font-weight:600}

/* ================= RISK WIRE - line by line ================= */
.wire{display:flex;align-items:stretch;background:#fff;border:1px solid var(--line);border-radius:14px;overflow:hidden;
 margin:0 0 18px;box-shadow:var(--sh)}
.wire-label{flex:0 0 auto;display:flex;align-items:center;gap:8px;padding:0 18px;font-size:.74rem;font-weight:900;letter-spacing:.14em;
 color:#fff;background:var(--grad);border-right:3px solid var(--gold)}
.wire-dot{width:8px;height:8px;border-radius:50%;background:#F87171;animation:wpulse 1.6s infinite}
@keyframes wpulse{0%{box-shadow:0 0 0 0 rgba(248,113,113,.8)}70%{box-shadow:0 0 0 8px rgba(248,113,113,0)}100%{box-shadow:0 0 0 0 rgba(248,113,113,0)}}
.wire-window{position:relative;flex:1 1 auto;min-width:0;height:46px;overflow:hidden}
.wire-roll{animation-name:wireRoll;animation-timing-function:ease-in-out;animation-iteration-count:infinite;will-change:transform}
.wire:hover .wire-roll,.wire:hover .wire-bar{animation-play-state:paused}
.wire-line{display:flex;align-items:center;gap:12px;height:46px;padding:0 18px;text-decoration:none!important;white-space:nowrap;overflow:hidden}
.wire-n{flex:0 0 auto;font-size:.72rem;font-weight:800;color:var(--em);font-variant-numeric:tabular-nums;background:var(--mint);
 border-radius:6px;padding:2px 7px}
.wire-t{flex:1 1 auto;min-width:0;overflow:hidden;text-overflow:ellipsis;color:var(--navy);font-size:.92rem;font-weight:700}
.wire-line:hover .wire-t{color:var(--em);text-decoration:underline}
.wire-src{flex:0 0 auto;font-size:.74rem;color:var(--muted);font-weight:600}
.wire-bar{position:absolute;left:0;bottom:0;height:3px;background:linear-gradient(90deg,var(--gold),var(--em2));animation:wbar 4s linear infinite}
@keyframes wbar{from{width:0}to{width:100%}}
.tick-sev{flex:0 0 auto;padding:2px 9px;border-radius:999px;font-size:.64rem;font-weight:900;text-transform:uppercase;letter-spacing:.06em}
.tick-sev.Critical{background:#DC2626;color:#fff}.tick-sev.High{background:#FFEDD5;color:#9A3412}
.tick-sev.Watch{background:#FEF3C7;color:#92400E}.tick-sev.Information{background:#D1FAE5;color:#047857}

/* ================= TABS (spaced, works on old + new Streamlit) ================= */
.stTabs [data-baseweb="tab-list"],.stTabs [role="tablist"]{gap:8px!important;background:#fff;border:1px solid var(--line);
 border-radius:14px;padding:8px!important;box-shadow:var(--sh);flex-wrap:wrap;margin-bottom:6px}
.stTabs [data-baseweb="tab"],.stTabs [role="tablist"] > button,.stTabs button[role="tab"]{
 height:auto!important;min-height:40px!important;padding:8px 18px!important;margin:0!important;border-radius:10px!important;
 background:#F6F8FA!important;border:1px solid var(--line)!important;color:var(--navy)!important;
 transition:background .18s,transform .15s,box-shadow .18s}
.stTabs [data-baseweb="tab"]:hover,.stTabs button[role="tab"]:hover{background:var(--mint)!important;border-color:#BCE7DF!important;transform:translateY(-1px)}
.stTabs [data-baseweb="tab"] p,.stTabs button[role="tab"] p{font-size:.86rem!important;font-weight:700!important;margin:0!important;white-space:nowrap}
.stTabs [aria-selected="true"],.stTabs button[role="tab"][aria-selected="true"]{background:var(--grad)!important;border-color:transparent!important;
 box-shadow:0 6px 16px rgba(15,118,110,.30)}
.stTabs [aria-selected="true"] p{color:#fff!important}
.stTabs [data-baseweb="tab-highlight"],.stTabs [data-baseweb="tab-border"]{display:none!important}

/* ================= SECTION HEADERS ================= */
.section-head{display:flex;align-items:flex-end;justify-content:space-between;gap:10px;flex-wrap:wrap;margin:20px 0 12px;
 padding-bottom:8px;border-bottom:1px solid var(--line)}
.section-title{font-size:1.32rem;font-weight:800;color:var(--navy);margin:0;padding-left:10px;border-left:4px solid var(--em2)}
.section-kicker{font-size:.7rem;font-weight:800;text-transform:uppercase;letter-spacing:.14em;color:var(--em);margin:0 0 3px 14px}
.section-note{font-size:.78rem;color:var(--ink2);font-weight:600;background:#fff;border:1px solid var(--line);border-radius:999px;padding:4px 12px}

/* ================= SUMMARY CARDS ================= */
.summary-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:14px;margin:6px 0 12px}
.summary-card{border:1px solid var(--line);border-radius:16px;background:#fff;padding:16px 18px;box-shadow:var(--sh);transition:transform .2s,box-shadow .2s}
.summary-card:hover{transform:translateY(-3px);box-shadow:var(--sh2)}
.summary-card .num{font-family:"Segoe UI Variable Display","Segoe UI",Arial,sans-serif;font-size:2.2rem;font-weight:800;font-variant-numeric:tabular-nums}
.summary-card .label{font-size:.84rem;color:var(--ink2);font-weight:700}
.summary-card.red{border-top:4px solid var(--red)}.summary-card.red .num{color:var(--red)}
.summary-card.orange{border-top:4px solid var(--orange)}.summary-card.orange .num{color:var(--orange)}
.summary-card.blue{border-top:4px solid var(--em)}.summary-card.blue .num{color:var(--em)}

/* ================= NEWS CARDS ================= */
.news-card{background:var(--card);border:1px solid var(--line);border-left:5px solid #94A3B8;border-radius:16px;padding:15px 17px;
 margin:0 0 12px;box-shadow:var(--sh);transition:transform .2s,box-shadow .2s}
.news-card:hover{transform:translateY(-3px);box-shadow:var(--sh2)}
.news-card.Critical{border-left-color:var(--red);background:linear-gradient(90deg,#FFF1F2 0,#fff 32%)}
.news-card.High{border-left-color:var(--orange);background:linear-gradient(90deg,#FFF7ED 0,#fff 32%)}
.news-card.Watch{border-left-color:var(--amber)}
.news-card.Information{border-left-color:var(--em2)}
.news-card.local{border-left-color:var(--purple)}
.news-card.local.alert{border-left-color:var(--red);background:linear-gradient(90deg,#FFF1F2 0,#fff 32%)}
.news-card.live{border-left-color:var(--em)}
.news-card.live.breaking{border-left-color:var(--red);background:linear-gradient(90deg,#FFF1F2 0,#fff 32%)}
.card-top{display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin-bottom:9px}
.pill{display:inline-flex;align-items:center;border-radius:999px;padding:3px 10px;font-size:.68rem;line-height:1.25;font-weight:800;
 background:#F1F5F9;color:#334155;border:1px solid #E2E8F0;font-variant-numeric:tabular-nums}
.pill.score-Critical{background:#FEE2E2;color:#991B1B;border-color:#FECACA}
.pill.score-High{background:#FFEDD5;color:#9A3412;border-color:#FED7AA}
.pill.score-Watch{background:#FEF3C7;color:#92400E;border-color:#FDE68A}
.pill.score-Information{background:#D1FAE5;color:#065F46;border-color:#A7F3D0}
.pill.reg{background:#EDE9FE;color:#5B21B6;border-color:#DDD6FE}
.pill.climate{background:#CCFBF1;color:#115E59;border-color:#99F6E4}
.pill.source{background:#E6F6F3;color:#0B3B36;border-color:#BCE7DF}
.pill.multi,.pill.lang{background:#F3E8FF;color:#6B21A8;border-color:#E9D5FF}
.pill.channel{background:var(--navy);color:#fff;border-color:var(--navy)}
.pill.breaking{background:var(--red);color:#fff;border-color:var(--red)}
.pill.impact-High{background:#FEE2E2;color:#991B1B}.pill.impact-Medium{background:#FFEDD5;color:#9A3412}.pill.impact-Low{background:#D1FAE5;color:#065F46}
.news-title{display:block;color:var(--navy)!important;text-decoration:none!important;font-size:1.02rem;line-height:1.5;font-weight:800;margin-bottom:8px}
.news-title:hover{color:var(--em)!important}
.card-meta{color:var(--muted);font-size:.76rem;line-height:1.45;margin-bottom:8px}
.card-meta strong{color:var(--ink2)}
.card-meta a{color:var(--em)!important;font-weight:700;text-decoration:none}
.card-summary{font-size:.82rem;line-height:1.55;color:#475569;margin:6px 0 9px}
.tag-row{display:flex;gap:6px;flex-wrap:wrap;margin-top:8px}
.tag{display:inline-block;border-radius:7px;padding:3px 8px;font-size:.68rem;font-weight:700;background:#F1F5F9;color:#334155}
.tag.number{background:#E6F6F3;color:#0B3B36}.tag.state{background:#ECFDF5;color:#065F46}
.tag.company{background:#FFF7ED;color:#9A3412}.tag.material{background:#F5F3FF;color:#5B21B6}

/* ================= LIVE TV ================= */
.tv-card{background:var(--grad);border-bottom:3px solid var(--gold);border-radius:14px;padding:9px 12px;margin-bottom:10px;box-shadow:var(--sh)}
.tv-head{display:flex;justify-content:space-between;align-items:center;color:#fff;font-weight:800;font-size:.92rem}
.tv-head .on{background:var(--red);border-radius:6px;padding:2px 8px;font-size:.66rem;letter-spacing:.05em}
.tv-head a{color:#A7F3D0!important;font-size:.74rem;text-decoration:none;font-weight:700}

/* ================= INFO BOXES ================= */
.insight{background:var(--mint);border:1px solid #BCE7DF;border-left:4px solid var(--em);border-radius:14px;padding:14px 16px;margin:8px 0}
.insight strong{color:var(--navy)}.insight p{font-size:.84rem;color:#475569;margin:5px 0 0}
.alert-box{border:1px solid #FED7AA;border-left:4px solid var(--orange);background:#FFF7ED;border-radius:14px;padding:13px 15px;color:#9A3412;font-size:.86rem;margin:8px 0}
.ok-box{border:1px solid #A7F3D0;border-left:4px solid var(--green);background:#ECFDF5;border-radius:14px;padding:13px 15px;color:#065F46;font-size:.86rem;margin:8px 0}

/* ================= COMPANY CARDS ================= */
.company-card{background:#fff;border:1px solid var(--line);border-top:4px solid var(--em);border-radius:16px;padding:14px 15px;margin-bottom:12px;
 box-shadow:var(--sh);transition:transform .2s,box-shadow .2s}
.company-card:hover{transform:translateY(-3px);box-shadow:var(--sh2)}
.company-name{font-weight:800;color:var(--navy);font-size:1.02rem}
.company-stats{display:grid;grid-template-columns:repeat(4,1fr);gap:6px;margin-top:10px}
.mini-stat{background:var(--soft);border-radius:10px;padding:8px;text-align:center}
.mini-stat b{display:block;font-size:1.1rem;color:var(--em);font-variant-numeric:tabular-nums}.mini-stat span{font-size:.66rem;color:var(--muted);font-weight:600}

/* ================= FOOTER ================= */
.footer{margin-top:28px;border-radius:18px;padding:22px 24px;color:#E2E8F0;text-align:center;border-top:4px solid var(--gold);
 background:linear-gradient(115deg,#0B1F33 0%,#0E3A4A 30%,#0F766E 60%,#0E7490 80%,#0B1F33 100%);background-size:300% 300%;
 animation:fshift 14s ease-in-out infinite}
@keyframes fshift{0%{background-position:0% 50%}50%{background-position:100% 50%}100%{background-position:0% 50%}}
.footer b{color:#fff}.footer .small{font-size:.76rem;color:#CDE7E2;margin-top:6px;line-height:1.6}

/* ================= WIDGETS / BUTTONS ================= */
[data-testid="stDataFrame"]{border:1px solid var(--line);border-radius:12px;overflow:hidden;background:#fff}
.stDownloadButton button,.stButton button{border-radius:10px;border:1.5px solid #BCE7DF;min-height:40px;padding:6px 16px;
 background:#fff;transition:all .18s}
.stDownloadButton button p,.stButton button p{font-size:.88rem!important;font-weight:700!important;letter-spacing:.01em}
.stButton button[kind="primary"]{background:var(--grad);border:none;color:#fff;box-shadow:0 6px 14px rgba(15,118,110,.30)}
.stButton button[kind="primary"] p{color:#fff!important}
.stButton button:hover,.stDownloadButton button:hover{border-color:var(--em);color:var(--em);transform:translateY(-1px)}
.stButton button[kind="primary"]:hover{filter:brightness(1.1)}
span[data-baseweb="tag"]{background:var(--em)!important;color:#fff!important;border-radius:7px!important}
[data-baseweb="select"]>div,[data-baseweb="input"]>div{border-radius:10px!important}
.stSelectbox label,.stMultiSelect label,.stTextInput label,.stSlider label,.stFileUploader label{font-size:.74rem!important;font-weight:800!important;
 color:var(--ink2)!important;text-transform:uppercase;letter-spacing:.05em}
[data-testid="stVegaLiteChart"],[data-testid="stArrowVegaLiteChart"]{background:#fff;border:1px solid var(--line);border-radius:14px;padding:8px}
hr{border-color:var(--line)!important}
::-webkit-scrollbar{width:10px;height:10px}
::-webkit-scrollbar-thumb{background:linear-gradient(var(--em),var(--navy));border-radius:10px}
::-webkit-scrollbar-track{background:#E2E8F0}

/* ================= RESPONSIVE / PRINT ================= */
@media(max-width:1100px){.block-container{padding:3rem 1.2rem 1.5rem!important}.wire-src{display:none}}
@media(max-width:950px){.summary-grid{grid-template-columns:1fr}.company-stats{grid-template-columns:repeat(2,1fr)}}
@media(max-width:640px){.block-container{padding:3rem .7rem 1rem!important}.metric-grid{grid-template-columns:repeat(2,1fr)}
 .metric-value{font-size:1.45rem}.news-title{font-size:.94rem}.wire-n{display:none}}
@media print{
 [data-testid="stSidebar"],header[data-testid="stHeader"],[data-testid="collapsedControl"],.stDownloadButton,.stButton{display:none!important}
 .block-container{padding:0 .5rem!important}
 .wire-roll,.wire-bar{animation:none!important}
 .news-card,.metric-card,.summary-card,.company-card{box-shadow:none!important;break-inside:avoid}
 *{-webkit-print-color-adjust:exact!important;print-color-adjust:exact!important}
}
</style>
"""
st.markdown(CSS, unsafe_allow_html=True)


def render_html(markup: str) -> None:
    """Render HTML without Markdown interpreting indented lines as code blocks.

    The entire fragment is compacted to one line. This specifically prevents strings such as
    '<b>Business Standard</b> · 23-Nov 06:51 PM' from appearing as grey code blocks.
    """
    compact = re.sub(r">\s+<", "><", markup.strip())
    compact = compact.replace("\n", " ")
    st.markdown(compact, unsafe_allow_html=True)


def metric_card(label: str, value: Any, note: str = "", color: str = "#1f5fa8") -> str:
    return (
        f'<div class="metric-card" style="--accent:{color}">'
        f'<div class="metric-label">{html.escape(str(label))}</div>'
        f'<div class="metric-value">{html.escape(str(value))}</div>'
        f'<div class="metric-note">{html.escape(str(note))}</div></div>'
    )


def section_header(kicker: str, title: str, note: str = "") -> None:
    render_html(
        f'<div class="section-head"><div><div class="section-kicker">{html.escape(kicker)}</div>'
        f'<div class="section-title">{html.escape(title)}</div></div>'
        f'<div class="section-note">{html.escape(note)}</div></div>'
    )


def safe_url(url: str) -> str:
    return html.escape(url, quote=True) if re.match(r"^https?://", url or "", re.I) else "#"


def article_card(row: Any, portfolio: pd.DataFrame | None = None) -> str:
    impact = portfolio_impact(pd.Series(row._asdict()), portfolio) if portfolio is not None else None
    stream_class = "climate" if row.stream == STREAM_CLIMATE else ""
    badges = [
        f'<span class="pill score-{html.escape(row.severity)}">{int(row.risk_score)}/100 · {html.escape(row.severity)}</span>',
        f'<span class="pill {stream_class}">{html.escape(row.category)}</span>',
        f'<span class="pill source">{html.escape(row.source_confidence)} confidence</span>',
    ]
    if row.regulatory:
        badges.append('<span class="pill reg">Regulatory</span>')
    if int(row.source_count) > 1:
        badges.append(f'<span class="pill multi">{int(row.source_count)} sources</span>')
    if impact:
        badges.append(f'<span class="pill impact-{impact["level"]}">Portfolio: {html.escape(impact["level"])}</span>')

    tags: list[str] = []
    tags += [f'<span class="tag company">{html.escape(value)}</span>' for value in row.companies]
    tags += [f'<span class="tag state">{html.escape(value)}</span>' for value in row.states]
    tags += [f'<span class="tag number">{html.escape(value)}</span>' for value in row.numbers]
    for item in row.labelled_numbers:
        tags.append(f'<span class="tag material">{html.escape(item["label"])}: {html.escape(item["value"])}</span>')

    summary = f'<div class="card-summary">{html.escape(row.summary)}</div>' if row.summary else ""
    impact_text = ""
    if impact and impact["level"] != "Not assessed" and impact["pos"] > 0:
        impact_text = (
            f'<div class="card-summary"><strong>Portfolio exposure:</strong> ₹{impact["pos"]:,.2f} · '
            f'{impact["branches"]} branches · {impact["customers"]:,} customers · PAR30 {impact["par30"]:.2f}%</div>'
        )

    return (
        f'<article class="news-card {html.escape(row.severity)}">'
        f'<div class="card-top">{"".join(badges)}</div>'
        f'<a class="news-title" href="{safe_url(row.link)}" target="_blank" rel="noopener noreferrer">{html.escape(row.title)}</a>'
        f'<div class="card-meta"><strong>{html.escape(row.source)}</strong> &nbsp;·&nbsp; {row.published:%d-%b %I:%M %p} IST'
        f' &nbsp;·&nbsp; {html.escape(row.stream)}</div>'
        f'{summary}{impact_text}<div class="tag-row">{"".join(tags)}</div></article>'
    )


def render_cards(frame: pd.DataFrame, portfolio: pd.DataFrame | None = None, columns: int = 2, limit: int | None = None) -> None:
    if frame.empty:
        st.info("No stories match the current filters.")
        return
    display = frame.head(limit) if limit else frame
    layout = st.columns(columns)
    for index, row in enumerate(display.itertuples(index=False)):
        with layout[index % columns]:
            render_html(article_card(row, portfolio))


def local_card(row: Any) -> str:
    translate = "https://translate.google.com/?sl=auto&tl=en&op=translate&text=" + urllib.parse.quote(row.title)
    badges = [
        f'<span class="pill lang">🗣 {html.escape(row.language)} · {html.escape(row.native)}</span>',
        f'<span class="pill climate">{html.escape(row.theme)}</span>',
    ]
    if row.alert:
        badges.insert(0, '<span class="pill score-Critical">⚠ Alert keyword</span>')
    tags = "".join(f'<span class="tag state">{html.escape(value)}</span>' for value in row.states)
    return (
        f'<article class="news-card local{" alert" if row.alert else ""}">'
        f'<div class="card-top">{"".join(badges)}</div>'
        f'<a class="news-title" href="{safe_url(row.link)}" target="_blank" rel="noopener noreferrer">{html.escape(row.title)}</a>'
        f'<div class="card-meta"><strong>{html.escape(row.source)}</strong> &nbsp;·&nbsp; {row.published:%d-%b %I:%M %p} IST'
        f' &nbsp;·&nbsp; <a href="{html.escape(translate, quote=True)}" target="_blank" rel="noopener noreferrer">🌐 Translate to English</a></div>'
        f'<div class="tag-row">{tags}</div></article>'
    )


def time_ago(published: datetime, now_value: datetime) -> str:
    minutes = max(0, int((now_value - published).total_seconds() // 60))
    if minutes < 60:
        return f"{minutes} min ago"
    return f"{minutes // 60} h {minutes % 60} min ago"


def live_card(row: Any, now_value: datetime) -> str:
    breaking = (now_value - row.published) <= timedelta(minutes=60)
    badges = [f'<span class="pill channel">📺 {html.escape(row.source)}</span>']
    if breaking:
        badges.insert(0, '<span class="pill breaking">● BREAKING</span>')
    tags = "".join(f'<span class="tag state">{html.escape(value)}</span>' for value in row.states)
    summary = f'<div class="card-summary">{html.escape(row.summary[:220])}</div>' if row.summary else ""
    return (
        f'<article class="news-card live{" breaking" if breaking else ""}">'
        f'<div class="card-top">{"".join(badges)}</div>'
        f'<a class="news-title" href="{safe_url(row.link)}" target="_blank" rel="noopener noreferrer">{html.escape(row.title)}</a>'
        f'<div class="card-meta">{row.published:%d-%b %I:%M %p} IST &nbsp;·&nbsp; {time_ago(row.published, now_value)}</div>'
        f'{summary}<div class="tag-row">{tags}</div></article>'
    )


# =============================================================================
# NEW 1/2 : RBI REGULATIONS LIBRARY  (legacy + current rulebook, management view)
# -----------------------------------------------------------------------------
# Curated register. Every row carries an official / public source link.
# To add a new circular later, append one dict to RBI_REGULATIONS - nothing else changes.
# Note: On 28-Nov-2025 RBI consolidated its NBFC instructions into 35 function-wise
# Master Directions. Older circulars below are kept for history / audit trail; always
# confirm the current consolidated reference on rbi.org.in before acting.
# =============================================================================
RBI_MD_INDEX = "https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx"
RBI_NBFC_NOTIFICATIONS = "https://m.rbi.org.in/Scripts/BS_ViewNBFCNotification.aspx"
RBI_NOTIFICATIONS = "https://www.rbi.org.in/Scripts/NotificationUser.aspx"

REG_STATUS_STYLE = {
    "In force": ("inforce", "#047857"),
    "In force (amended)": ("amended", "#0E7490"),
    "Consolidated (Nov-2025)": ("consol", "#7C3AED"),
    "Superseded": ("superseded", "#64748B"),
    "Historic": ("historic", "#92400E"),
    "Enforcement action": ("enforce", "#DC2626"),
}
REG_CATEGORIES = [
    "Microfinance framework", "NBFC structure (SBR)", "Conduct & customer protection",
    "Credit, risk & prudential", "Digital lending & technology", "KYC, fraud & compliance",
    "Funding & capital", "State law / SRO", "Supervisory action",
]

RBI_REGULATIONS: list[dict[str, Any]] = [
    {
        "date": "2010-10-15", "issuer": "Govt. of Andhra Pradesh", "category": "State law / SRO",
        "title": "Andhra Pradesh Microfinance Institutions (Regulation of Money Lending) Ordinance, 2010",
        "ref": "State ordinance (later Act)", "applies": "MFIs operating in Andhra Pradesh", "status": "Historic",
        "provisions": [
            "Mandatory registration of MFIs with district authorities",
            "Restrictions on doorstep recovery and coercive collection",
            "Triggered the 2010 AP microfinance crisis and large write-offs",
        ],
        "impact": "Origin of today's conduct and over-indebtedness rules; a reference case for state-level political risk.",
        "url": RBI_NBFC_NOTIFICATIONS,
    },
    {
        "date": "2011-01-19", "issuer": "RBI", "category": "Microfinance framework",
        "title": "Malegam Committee Report on issues and concerns in the MFI sector",
        "ref": "Sub-Committee of RBI Central Board", "applies": "NBFCs in microfinance", "status": "Historic",
        "provisions": [
            "Recommended a separate NBFC-MFI category",
            "Proposed income limits, indebtedness caps and margin/pricing caps",
            "Proposed limits on number of lenders per borrower",
        ],
        "impact": "Blueprint for the 2011 NBFC-MFI directions; explains the legacy of pricing caps removed in 2022.",
        "url": RBI_NBFC_NOTIFICATIONS,
    },
    {
        "date": "2011-12-02", "issuer": "RBI", "category": "Microfinance framework",
        "title": "Non-Banking Financial Company-Micro Finance Institutions (NBFC-MFIs) - Directions, 2011",
        "ref": "NBFC-MFI Directions 2011", "applies": "NBFC-MFIs", "status": "Superseded",
        "provisions": [
            "Created the NBFC-MFI category with qualifying-asset requirement",
            "Household income and total indebtedness limits for borrowers",
            "Margin cap and interest-rate cap; max two NBFC-MFIs per borrower",
        ],
        "impact": "Legacy rulebook. Replaced by the 2016 Master Direction and finally by the 2022 activity-based framework.",
        "url": RBI_NBFC_NOTIFICATIONS,
    },
    {
        "date": "2016-02-25", "issuer": "RBI", "category": "KYC, fraud & compliance",
        "title": "Master Direction - Know Your Customer (KYC) Direction, 2016",
        "ref": "MD on KYC (updated periodically)", "applies": "All regulated entities incl. NBFCs", "status": "In force (amended)",
        "provisions": [
            "Customer due diligence, OVDs, Aadhaar / V-CIP based onboarding",
            "Periodic KYC updation and risk categorisation",
            "PMLA reporting obligations",
        ],
        "impact": "Core onboarding control for JLG customers; frequent amendments - check the latest updated version.",
        "url": RBI_MD_INDEX,
    },
    {
        "date": "2016-09-01", "issuer": "RBI", "category": "Microfinance framework",
        "title": "Master Direction - NBFC-MFI (Reserve Bank) Directions, 2016",
        "ref": "MD NBFC-MFI 2016", "applies": "NBFC-MFIs", "status": "Superseded",
        "provisions": [
            "Consolidated 2011 NBFC-MFI norms (qualifying assets, pricing, lender limits)",
            "Fair practices and grievance redressal for MFI borrowers",
        ],
        "impact": "Superseded by the Regulatory Framework for Microfinance Loans (effective 01-Apr-2022).",
        "url": RBI_MD_INDEX,
    },
    {
        "date": "2019-11-04", "issuer": "RBI", "category": "Credit, risk & prudential",
        "title": "Liquidity Risk Management Framework for NBFCs and Core Investment Companies",
        "ref": "LRM Framework", "applies": "NBFCs (size-based)", "status": "In force",
        "provisions": [
            "Liquidity Coverage Ratio (LCR) for larger NBFCs (phased)",
            "Granular maturity buckets, tolerance limits and stress testing",
        ],
        "impact": "Drives ALM and treasury buffers; relevant for borrowing mix of MFIs.",
        "url": RBI_NBFC_NOTIFICATIONS,
    },
    {
        "date": "2019-11-08", "issuer": "RBI", "category": "Microfinance framework",
        "title": "Qualifying Assets Criteria - Review of Limits (NBFC-MFIs)",
        "ref": "RBI/2019-20/95 DOR.NBFC (PD) CC. No.103/22.10.038/2019-20", "applies": "NBFC-MFIs", "status": "Superseded",
        "provisions": [
            "Household income: ₹1.25 lakh rural / ₹2.0 lakh urban & semi-urban",
            "Total indebtedness limit raised to ₹1.25 lakh",
            "Disbursal limits: ₹75,000 first cycle / ₹1.25 lakh subsequent cycles",
        ],
        "impact": "Pre-2022 limits; replaced by single ₹3 lakh household-income definition and 50% repayment cap.",
        "url": "https://www.rbi.org.in/scripts/NotificationUser.aspx?Id=11727",
    },
    {
        "date": "2021-10-22", "issuer": "RBI", "category": "NBFC structure (SBR)",
        "title": "Scale Based Regulation (SBR): A Revised Regulatory Framework for NBFCs",
        "ref": "SBR Framework", "applies": "All NBFCs", "status": "Consolidated (Nov-2025)",
        "provisions": [
            "Four layers: Base, Middle, Upper and Top layer",
            "Proportionate regulation - stricter governance & capital as size / risk rises",
            "NPA recognition aligned to 90 DPD for base-layer NBFCs (glide path)",
        ],
        "impact": "Determines which governance, capital and disclosure norms apply to each NBFC / NBFC-MFI.",
        "url": RBI_NBFC_NOTIFICATIONS,
    },
    {
        "date": "2021-11-12", "issuer": "RBI", "category": "Credit, risk & prudential",
        "title": "Prudential norms on IRACP - Clarifications (upgrade of NPAs, SMA/NPA day-end flagging)",
        "ref": "IRACP clarification", "applies": "Banks & NBFCs", "status": "In force",
        "provisions": [
            "NPA upgrade only after full arrears of interest and principal are cleared",
            "Day-end, borrower-level SMA / NPA classification",
        ],
        "impact": "Directly drives DPD bucket movement, roll-rates and NPA reporting in portfolio MIS.",
        "url": RBI_NBFC_NOTIFICATIONS,
    },
    {
        "date": "2021-11-12", "issuer": "RBI", "category": "Conduct & customer protection",
        "title": "Reserve Bank - Integrated Ombudsman Scheme",
        "ref": "RB-IOS", "applies": "Banks, NBFCs, payment entities", "status": "In force",
        "provisions": [
            "One nation - one ombudsman for customer complaints",
            "Covers deficiency in service by regulated entities incl. NBFCs",
        ],
        "impact": "Complaint escalations are a reputational and supervisory signal - track TAT and root causes.",
        "url": RBI_NOTIFICATIONS,
    },
    {
        "date": "2021-11-15", "issuer": "RBI", "category": "Conduct & customer protection",
        "title": "Appointment of Internal Ombudsman by Non-Banking Financial Companies",
        "ref": "Internal Ombudsman - NBFCs", "applies": "Specified NBFCs", "status": "In force",
        "provisions": [
            "Independent review of complaints partly / wholly rejected by the NBFC",
            "Board-level reporting of complaint trends",
        ],
        "impact": "Strengthens grievance governance; relevant to collection-conduct complaints.",
        "url": RBI_NBFC_NOTIFICATIONS,
    },
    {
        "date": "2021-12-14", "issuer": "RBI", "category": "Credit, risk & prudential",
        "title": "Prompt Corrective Action (PCA) Framework for NBFCs",
        "ref": "PCA - NBFCs", "applies": "Middle / Upper layer NBFCs", "status": "In force",
        "provisions": [
            "Triggers on CRAR, Tier-1 capital and net NPA ratio",
            "Graded corrective actions incl. restrictions on dividends / expansion",
        ],
        "impact": "Asset-quality deterioration (NNPA) can trigger restrictions - key board KRI.",
        "url": RBI_NBFC_NOTIFICATIONS,
    },
    {
        "date": "2022-03-14", "issuer": "RBI", "category": "Microfinance framework",
        "title": "Master Direction - Regulatory Framework for Microfinance Loans, Directions, 2022",
        "ref": "RBI/DOR/2021-22/89 DoR.FIN.REC.95/03.10.038/2021-22", "applies": "Banks, SFBs, RRBs, co-op banks and all NBFCs",
        "status": "In force (amended)",
        "provisions": [
            "Microfinance loan = collateral-free loan to a household with annual income up to ₹3 lakh",
            "Loan repayment obligations capped at 50% of monthly household income",
            "Board-approved pricing policy; interest-rate cap removed; no prepayment penalty",
            "Standardised factsheet on pricing; fair-practice and recovery-conduct norms",
            "Applies to all lenders - activity-based, not entity-based, regulation",
        ],
        "impact": "The core microfinance rulebook in force today (effective 01-Apr-2022; updated 25-Jul-2022, 10-Oct-2024, 17-Jul-2025).",
        "url": "https://www.rbi.org.in/Scripts/NotificationUser.aspx/NotificationUser.aspx?Id=12256",
    },
    {
        "date": "2022-04-11", "issuer": "RBI", "category": "KYC, fraud & compliance",
        "title": "Compliance Function and Role of Chief Compliance Officer (CCO) - NBFCs",
        "ref": "CCO - NBFCs", "applies": "Middle & Upper layer NBFCs", "status": "In force",
        "provisions": [
            "Board-approved compliance policy and independent CCO",
            "Minimum tenure and reporting lines for the CCO",
        ],
        "impact": "Governance requirement; compliance testing of microfinance norms sits here.",
        "url": RBI_NBFC_NOTIFICATIONS,
    },
    {
        "date": "2022-09-02", "issuer": "RBI", "category": "Digital lending & technology",
        "title": "Guidelines on Digital Lending",
        "ref": "Digital Lending Guidelines 2022", "applies": "Banks & NBFCs incl. LSPs", "status": "Superseded",
        "provisions": [
            "Disbursal / repayment directly between borrower and RE bank accounts",
            "KFS, cooling-off period and data-privacy obligations for LSPs",
        ],
        "impact": "Replaced by the Digital Lending Directions, 2025.",
        "url": RBI_NBFC_NOTIFICATIONS,
    },
    {
        "date": "2023-08-18", "issuer": "RBI", "category": "Conduct & customer protection",
        "title": "Fair Lending Practice - Penal Charges in Loan Accounts",
        "ref": "Penal charges circular", "applies": "Banks & NBFCs", "status": "Consolidated (Nov-2025)",
        "provisions": [
            "Penal 'charges' instead of penal 'interest'; no capitalisation",
            "Board policy; disclosure in KFS (effective 01-Jan-2024)",
        ],
        "impact": "Now part of NBFC Responsible Business Conduct Directions, 2025.",
        "url": RBI_NBFC_NOTIFICATIONS,
    },
    {
        "date": "2023-08-18", "issuer": "RBI", "category": "Conduct & customer protection",
        "title": "Reset of Floating Interest Rate on EMI-based Personal Loans",
        "ref": "EMI reset circular (updated 01-Oct-2025)", "applies": "Banks & NBFCs", "status": "Consolidated (Nov-2025)",
        "provisions": [
            "Borrower consent / options on tenor vs EMI change at reset",
            "Transparent communication of rate changes",
        ],
        "impact": "Conduct requirement; limited direct impact on fixed-rate JLG loans.",
        "url": RBI_NBFC_NOTIFICATIONS,
    },
    {
        "date": "2023-11-16", "issuer": "RBI", "category": "Funding & capital",
        "title": "Regulatory measures towards consumer credit and bank credit to NBFCs (higher risk weights)",
        "ref": "Risk-weight circular", "applies": "Banks & NBFCs", "status": "In force (amended)",
        "provisions": [
            "Risk weight on consumer credit raised by 25 percentage points",
            "Risk weight on bank exposures to NBFCs raised (rating-linked)",
        ],
        "impact": "Raised cost of bank funding to NBFCs; partly rolled back in Feb-2025 (see below).",
        "url": RBI_NOTIFICATIONS,
    },
    {
        "date": "2024-04-15", "issuer": "RBI", "category": "Conduct & customer protection",
        "title": "Key Facts Statement (KFS) for Loans & Advances",
        "ref": "KFS circular", "applies": "Banks & NBFCs (all retail & MSME loans)", "status": "Consolidated (Nov-2025)",
        "provisions": [
            "Standard KFS with all-in-cost / APR for every retail and MSME loan",
            "No charge can be levied that is not disclosed in the KFS",
        ],
        "impact": "Builds on the microfinance factsheet; now in Responsible Business Conduct Directions, 2025.",
        "url": RBI_NBFC_NOTIFICATIONS,
    },
    {
        "date": "2024-07-15", "issuer": "RBI", "category": "KYC, fraud & compliance",
        "title": "Master Directions on Fraud Risk Management in NBFCs",
        "ref": "MD Fraud Risk Management", "applies": "NBFCs incl. HFCs", "status": "In force",
        "provisions": [
            "Board-approved fraud-risk policy and Early Warning Signals (EWS) framework",
            "Natural justice before classifying a borrower as fraud",
            "Timelines for fraud reporting to RBI",
        ],
        "impact": "Mandates an EWS framework - directly relevant to field-fraud / ghost-borrower monitoring.",
        "url": RBI_MD_INDEX,
    },
    {
        "date": "2024-08-08", "issuer": "RBI", "category": "Credit, risk & prudential",
        "title": "Strengthening of Credit Information Reporting System (fortnightly reporting to CICs)",
        "ref": "CIC reporting circular", "applies": "Banks & NBFCs", "status": "In force",
        "provisions": [
            "Credit data to be reported to credit bureaus fortnightly (from 01-Jan-2025)",
            "Faster capture of new loans and delinquencies",
        ],
        "impact": "Fresher bureau data supports multi-lender / over-indebtedness checks under guardrails.",
        "url": RBI_NOTIFICATIONS,
    },
    {
        "date": "2024-10-17", "issuer": "RBI", "category": "Supervisory action",
        "title": "Business restrictions on four NBFCs incl. two NBFC-MFIs over usurious pricing",
        "ref": "RBI press release (enforcement)", "applies": "Named NBFCs", "status": "Enforcement action",
        "provisions": [
            "Cease-and-desist on sanction / disbursal for pricing and conduct concerns",
            "Concerns cited: weighted-average lending rate & spread, income assessment, collection conduct",
        ],
        "impact": "Signal that 'no pricing cap' does not mean unlimited pricing - board pricing policy is supervised.",
        "url": "https://www.rbi.org.in/Scripts/BS_PressReleaseDisplay.aspx",
    },
    {
        "date": "2025-02-12", "issuer": "Govt. of Karnataka", "category": "State law / SRO",
        "title": "Karnataka Micro Loan and Small Loan (Prevention of Coercive Actions) Ordinance, 2025",
        "ref": "State ordinance", "applies": "Unregulated / micro lenders in Karnataka", "status": "In force",
        "provisions": [
            "Registration of micro-lenders with district authorities",
            "Penalties for coercive recovery practices",
        ],
        "impact": "State-level conduct risk; watch for similar laws in other states.",
        "url": RBI_NBFC_NOTIFICATIONS,
    },
    {
        "date": "2025-02-25", "issuer": "RBI", "category": "Funding & capital",
        "title": "Risk weights on bank exposures to NBFCs and microfinance loans - restored",
        "ref": "Risk-weight review circular", "applies": "Scheduled commercial banks", "status": "In force",
        "provisions": [
            "Nov-2023 increase on bank exposures to NBFCs rolled back (effective 01-Apr-2025)",
            "Microfinance loans treated at lower risk weight (100%) instead of consumer-credit 125%",
        ],
        "impact": "Positive for bank funding cost to NBFC-MFIs.",
        "url": RBI_NOTIFICATIONS,
    },
    {
        "date": "2025-03-24", "issuer": "RBI", "category": "Funding & capital",
        "title": "Master Directions - Priority Sector Lending (Targets and Classification) Directions, 2025",
        "ref": "RBI/FIDD/2024-25/128", "applies": "Banks (incl. bank loans to MFIs / NBFCs for on-lending)", "status": "In force (amended)",
        "provisions": [
            "Bank loans to MFIs / NBFCs for on-lending eligible as PSL (para 22-23)",
            "Effective 01-Apr-2025; updated Jan, Aug and Sep 2026",
        ],
        "impact": "PSL eligibility keeps bank term-loans and securitisation the main funding route for MFIs.",
        "url": "https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=12799",
    },
    {
        "date": "2025-04-01", "issuer": "MFIN / Sa-Dhan (SRO)", "category": "State law / SRO",
        "title": "Industry Guardrails 2.0 (MFIN & Sa-Dhan)",
        "ref": "SRO guardrails", "applies": "Member lenders", "status": "In force",
        "provisions": [
            "Maximum 3 lenders per borrower (reduced from 4)",
            "Total indebtedness cap of ₹2 lakh per borrower (incl. unsecured retail)",
        ],
        "impact": "Main driver of shrinking borrower base and lower PAR since 2025 (MFIN).",
        "url": "https://www.financialexpress.com/business/banking-finance/microfinance-sector-sees-first-portfolio-growth-in-seven-quarters/4266143/",
    },
    {
        "date": "2025-05-08", "issuer": "RBI", "category": "Digital lending & technology",
        "title": "Reserve Bank of India (Digital Lending) Directions, 2025",
        "ref": "Digital Lending Directions 2025", "applies": "Banks & NBFCs incl. LSP arrangements", "status": "In force",
        "provisions": [
            "Consolidates 2022 guidelines; multi-lender LSP disclosures",
            "Reporting of Digital Lending Apps (DLAs) to RBI",
        ],
        "impact": "Applies to app-based collections / onboarding partners.",
        "url": RBI_MD_INDEX,
    },
    {
        "date": "2025-06-06", "issuer": "RBI", "category": "Microfinance framework",
        "title": "Review of Qualifying Assets Criteria (NBFC-MFIs) - 75% reduced to 60%",
        "ref": "RBI/2025-26/44 DoR.FIN.REC.25/03.10.038/2025-26", "applies": "NBFC-MFIs", "status": "In force",
        "provisions": [
            "Qualifying assets of NBFC-MFIs: minimum 60% of total assets (net of intangibles)",
            "Failure for four consecutive quarters - remediation plan to RBI",
        ],
        "impact": "Allows NBFC-MFIs to diversify into non-microfinance products (up to 40% of assets).",
        "url": "https://www.rbi.org.in/scripts/NotificationUser.aspx?Id=12856",
    },
    {
        "date": "2025-11-28", "issuer": "RBI", "category": "NBFC structure (SBR)",
        "title": "RBI (NBFCs - Registration, Exemptions and Framework for Scale Based Regulation) Directions, 2025",
        "ref": "RBI/DOR/2025-26/339 DOR.FIN.REC.No.258/03.10.119/2025-26", "applies": "All NBFCs incl. HFCs", "status": "In force (amended)",
        "provisions": [
            "Part of RBI consolidation of NBFC instructions into 35 Master Directions",
            "SBR layers, registration requirements, exemptions and reporting",
            "Updated as on 01-Jul-2026",
        ],
        "impact": "The current SBR reference - replaces the 2021 framework and 2023 SBR Master Direction.",
        "url": "https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=12965",
    },
    {
        "date": "2025-11-28", "issuer": "RBI", "category": "Conduct & customer protection",
        "title": "RBI (NBFCs - Responsible Business Conduct) Directions, 2025",
        "ref": "RBI/DOR/2025-26/362 DOR.MCS.REC.No.281/01-01-039/2025-26", "applies": "All NBFCs", "status": "In force (amended)",
        "provisions": [
            "Fair Practices Code, KFS, penal charges, pre-payment charges",
            "Guidelines on conduct towards microfinance borrowers",
            "Responsibilities of DSA / DMA / recovery agents; updated as on 01-Jul-2026",
        ],
        "impact": "Single conduct rulebook for collections, recovery agents and disclosures - key for audit checklists.",
        "url": "https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=12942",
    },
]

REG_KEY_RULES = [
    ("Household income ceiling", "₹3 lakh p.a.", "Microfinance loan definition - MD 2022"),
    ("Repayment obligation cap", "50% of monthly income", "All loans of the household - MD 2022"),
    ("NBFC-MFI qualifying assets", "≥ 60% of assets", "Reduced from 75% - 06-Jun-2025"),
    ("Lenders per borrower", "Max 3", "MFIN / Sa-Dhan Guardrails 2.0"),
    ("Total indebtedness", "₹2 lakh", "MFIN / Sa-Dhan Guardrails 2.0"),
    ("Pricing", "Board policy", "No cap - but supervised (Oct-2024 action)"),
    ("Prepayment penalty", "Not allowed", "Microfinance loans - MD 2022"),
    ("Bureau reporting", "Fortnightly", "From 01-Jan-2025"),
]
# =============================================================================
# PATCH: Risk-management regulations for the RBI Regulations Library
# Paste this block in risk_daily_news_app.py directly BELOW the REG_KEY_RULES list
# (and ABOVE "RBI_FEEDS = {"). Nothing else in the existing list is changed.
# =============================================================================
REG_CATEGORIES.append("Risk management")
RISK_KEYWORD_RE = re.compile(r"\brisks?\b|risk management|\bmrm\b|model", re.I)

RBI_REGULATIONS += [
    {
        "date": "2026-12-03", "issuer": "RBI", "category": "Risk management",
        "title": "Guidance on Regulatory Principles for Model Risk Management, 2026 (final)",
        "ref": "RBI Press Release 2026-2027/1635", "applies": "Banks, UCBs, AIFIs, NBFCs incl. HFCs, ARCs, CICs",
        "status": "In force",
        "provisions": [
            "Board-approved Model Risk Management (MRM) Policy covering all models - internal, third-party and AI/ML",
            "Risk-based model tiering, central model inventory (active and decommissioned models)",
            "Independent validation before deployment, incl. third-party models; ongoing monitoring",
            "AI safeguards: kill switches, human oversight, controls for generative / agentic AI; chatbots and face recognition count as models",
            "Fixed-rule pass/fail checks are not 'models'; PD / propensity-to-repay scorecards are",
        ],
        "impact": "Our credit scorecards, early-warning / fraud models and any AI tools need an MRM policy, inventory and independent validation. Reported effective date: 01-Apr-2027 - confirm in the RBI text.",
        "url": "https://www.rbi.org.in/Scripts/BS_PressReleaseDisplay.aspx?prid=64113",
    },
    {
        "date": "2026-06-24", "issuer": "RBI", "category": "Risk management",
        "title": "Draft Guidance on Regulatory Principles for Model Risk Management",
        "ref": "RBI Press Release 2026-2027/528", "applies": "All REs incl. NBFCs, ARCs, CICs", "status": "Superseded",
        "provisions": [
            "Holistic model-lifecycle expectations for all models incl. AI/ML and third-party models",
            "Comments invited till 24-Jul-2026",
        ],
        "impact": "Replaced by the final MRM Guidance of 03-Dec-2026.",
        "url": "https://www.rbi.org.in/scripts/BS_PressReleaseDisplay.aspx?prid=63006",
    },
    {
        "date": "2025-08-13", "issuer": "RBI", "category": "Risk management",
        "title": "Report of the Committee on Framework for Responsible and Ethical Enablement of AI (FREE-AI)",
        "ref": "Committee report", "applies": "Financial sector (advisory)", "status": "Historic",
        "provisions": [
            "Recommendations on responsible and ethical use of AI in finance",
            "Fed into the 2026 Model Risk Management Guidance",
        ],
        "impact": "Background for AI governance; the binding expectations are in the MRM Guidance 2026.",
        "url": "https://www.rbi.org.in/scripts/BS_PressReleaseDisplay.aspx?prid=63006",
    },
    {
        "date": "2024-08-05", "issuer": "RBI", "category": "Risk management",
        "title": "Draft Regulatory Principles for Management of Model Risks in Credit",
        "ref": "Draft circular", "applies": "Banks & NBFCs", "status": "Superseded",
        "provisions": [
            "First RBI draft on governance of credit models (scoring, pricing, provisioning)",
        ],
        "impact": "Widened into the all-model MRM Guidance (draft Jun-2026, final Dec-2026).",
        "url": "https://www.rbi.org.in/scripts/BS_PressReleaseDisplay.aspx?prid=63006",
    },
    {
        "date": "2025-11-28", "issuer": "RBI", "category": "Risk management",
        "title": "RBI (NBFCs - Credit Risk Management) Directions, 2025",
        "ref": "RBI/DOR/2025-26/350 DOR.CRE.REC.No.269/07-02-008/2025-26", "applies": "NBFCs", "status": "In force (amended)",
        "provisions": [
            "Board-approved credit policies and credit-risk evaluation standards",
            "Regulatory restrictions on lending; CDS use by NBFCs; LEI for borrowers; CERSAI filing",
            "Updated as on 01-Jul-2026",
        ],
        "impact": "The consolidated credit-risk rulebook - base reference for credit policy, underwriting and concentration limits.",
        "url": "https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=12954",
    },
    {
        "date": "2025-11-28", "issuer": "RBI", "category": "Risk management",
        "title": "RBI (NBFCs - Managing Risks in Outsourcing) Directions, 2025",
        "ref": "Part of Nov-2025 consolidation", "applies": "NBFCs", "status": "In force",
        "provisions": [
            "Board policy and risk assessment for outsourced activities (incl. collection / recovery agents, IT)",
            "NBFC remains accountable for the outsourced service provider",
        ],
        "impact": "Covers third-party and vendor risk - links with the MRM rule that vendor models need validation.",
        "url": "https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx",
    },
    {
        "date": "2023-11-07", "issuer": "RBI", "category": "Risk management",
        "title": "Master Direction on Information Technology Governance, Risk, Controls and Assurance Practices",
        "ref": "Department of Supervision MD", "applies": "Banks, Middle / Upper / Top layer NBFCs, CICs", "status": "In force",
        "provisions": [
            "Board-level IT strategy and IT / information-security risk management",
            "Business continuity, DR drills, vulnerability and access controls",
        ],
        "impact": "IT and cyber risk baseline; not repealed by the 2025 consolidation. Confirm date / applicability on rbi.org.in.",
        "url": "https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx",
    },
    {
        "date": "2024-02-28", "issuer": "RBI", "category": "Risk management",
        "title": "Draft Disclosure Framework on Climate-related Financial Risks, 2024",
        "ref": "RBI/2023-24/ DOR.SFG.REC./30.01.021/2023-24 (draft)", "applies": "SCBs, Tier-IV UCBs, AIFIs, Top & Upper layer NBFCs",
        "status": "Historic",
        "provisions": [
            "Disclosures on governance, strategy, risk management, metrics & targets (TCFD-aligned)",
            "Physical and transition climate risks to be integrated into risk management",
        ],
        "impact": "Direct only for Upper-layer NBFCs, but physical climate risk (floods, drought) is core to JLG portfolios. Check rbi.org.in for the final version.",
        "url": "https://www.rbi.org.in/Scripts/bs_viewcontent.aspx?Id=4393",
    },
]

REG_KEY_RULES.append(("Model risk management", "Board MRM policy", "All models incl. AI - Guidance 03-Dec-2026"))

RBI_FEEDS = {
    "RBI Notifications": "https://www.rbi.org.in/notifications_rss.xml",
    "RBI Press Releases": "https://www.rbi.org.in/pressreleases_rss.xml",
}
RBI_RELEVANT_RE = re.compile(
    r"nbfc|non-?banking|micro\s?-?financ|\bmfi|master direction|directions?,? 20|fair practice|"
    r"\brisks?\b|risk management|model risk|guidance|"
    r"kyc|digital lending|co-?lending|penal|key facts|credit information|scale based|"
    r"priority sector|risk weight|recovery|gold|monetary policy|regulat|penalty|imposes|cancels|certificate of registration",
    re.I,
)


def google_rss_window(query: str, days: int) -> str:
    encoded = urllib.parse.quote(f"{query} when:{days}d")
    return f"https://news.google.com/rss/search?q={encoded}&hl=en-IN&gl=IN&ceid=IN:en"


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_rbi_updates() -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Latest RBI notifications / press releases relevant to NBFC & microfinance."""
    jobs = [(name, url, False) for name, url in RBI_FEEDS.items()]
    jobs += [
        ("RBI via Google", google_rss_window("site:rbi.org.in NBFC OR microfinance OR \"master direction\"", 60), True),
        ("RBI via Google", google_rss_window("RBI circular NBFC microfinance directions", 30), True),
    ]
    raw: list[dict[str, Any]] = []
    ok = failed = 0

    def worker(job: tuple[str, str, bool]) -> list[dict[str, Any]]:
        name, url, is_google = job
        return parse_feed(fetch_url(url, 1), name, None, is_google, None if is_google else name)

    with ThreadPoolExecutor(max_workers=4) as executor:
        futures = [executor.submit(worker, job) for job in jobs]
        for future in as_completed(futures):
            try:
                raw.extend(future.result())
                ok += 1
            except Exception:
                failed += 1

    cutoff = datetime.now(IST) - timedelta(days=90)
    seen: set[str] = set()
    items: list[dict[str, Any]] = []
    for item in sorted(raw, key=lambda row: row["published"], reverse=True):
        if item["published"] < cutoff:
            continue
        text = f"{item['title']} {item['summary']}"
        if not RBI_RELEVANT_RE.search(text):
            continue
        key = normalized_title(item["title"])
        if not key or key in seen:
            continue
        seen.add(key)
        item.pop("hint", None)
        items.append(item)
    return items, {"ok": ok, "failed": failed, "items": len(items)}


def regulations_frame() -> pd.DataFrame:
    frame = pd.DataFrame(RBI_REGULATIONS)
    frame["date"] = pd.to_datetime(frame["date"])
    frame["year"] = frame["date"].dt.year
    frame["era"] = frame["date"].apply(lambda value: "New (2022 onwards)" if value >= pd.Timestamp("2022-01-01") else "Legacy (before 2022)")
    return frame.sort_values("date", ascending=False).reset_index(drop=True)


def reg_card(row: Any) -> str:
    css_class, _ = REG_STATUS_STYLE.get(row.status, ("inforce", "#047857"))
    provisions = "".join(f"<li>{html.escape(point)}</li>" for point in row.provisions)
    return (
        f'<article class="reg-card {css_class}">'
        f'<div class="card-top"><span class="pill rs-{css_class}">{html.escape(row.status)}</span>'
        f'<span class="pill reg">{html.escape(row.category)}</span>'
        f'<span class="pill source">{html.escape(row.issuer)}</span>'
        f'<span class="pill">{html.escape(row.era)}</span></div>'
        f'<a class="news-title" href="{safe_url(row.url)}" target="_blank" rel="noopener noreferrer">{html.escape(row.title)}</a>'
        f'<div class="card-meta"><strong>{row.date:%d-%b-%Y}</strong> &nbsp;·&nbsp; Applies to: {html.escape(row.applies)}'
        f'<br>Ref: {html.escape(row.ref)}</div>'
        f'<ul class="reg-list">{provisions}</ul>'
        f'<div class="reg-impact"><b>Management takeaway:</b> {html.escape(row.impact)}</div>'
        f'<div class="card-meta" style="margin:8px 0 0"><a href="{safe_url(row.url)}" target="_blank" rel="noopener noreferrer">Source ↗</a></div>'
        f'</article>'
    )


def reg_timeline_html(frame: pd.DataFrame) -> str:
    dots = []
    for row in frame.sort_values("date").itertuples(index=False):
        _, color = REG_STATUS_STYLE.get(row.status, ("inforce", "#047857"))
        short = row.title if len(row.title) <= 70 else row.title[:67] + "..."
        dots.append(
            f'<div class="tl-item"><div class="tl-dot" style="background:{color}"></div>'
            f'<div class="tl-date">{row.date:%b %Y}</div>'
            f'<div class="tl-text">{html.escape(short)}</div>'
            f'<div class="tl-status" style="color:{color}">{html.escape(row.status)}</div></div>'
        )
    return f'<div class="tl-wrap"><div class="tl-line"></div>{"".join(dots)}</div>'


# =============================================================================
# NEW 2/2 : MFIN / INDUSTRY PERFORMANCE DATA (open public sources)
# -----------------------------------------------------------------------------
# Figures are taken from public releases (MFIN Micrometer, SIDBI Microfinance Pulse
# and media coverage of these reports). Each figure has a source id.
# "Derived" = calculated here from the published numbers (not published directly).
# To update next quarter: edit MFIN_LATEST / MFIN_LENDER_MIX and append one row to
# MFIN_TREND - the tab redraws automatically.
# =============================================================================
MFIN_SOURCES = {
    "S1": ("MFIN - MicroMeter reports (official library)", "https://mfinindia.org/Resources/micrometer"),
    "S2": ("MFIN press release - Micrometer Q1 FY 26-27 (data as on 30-Jun-2026)",
           "https://mfinindia.org/assets/upload_image/news/pdf/Micrometer%20Q1%20FY%2026-27%20Press%20Release.pdf"),
    "S3": ("Financial Express - Micrometer Q2 FY27: Banks' MF portfolio shrinks 33% (07-Dec-2026)",
           "https://www.financialexpress.com/business/banking-finance-banks-microfinance-portfolio-shrinks-33-in-q2-nbfc-mfis-buck-trend-4403621/"),
    "S4": ("New Indian Express - Micrometer Q2 FY27: bad-loan burden (08-Dec-2026)",
           "https://www.newindianexpress.com/business/2026/Dec/08/microfinances-bad-loan-burden-persists-despite-sharp-fall-in-fresh-delinquencies"),
    "S5": ("EQMint - Micrometer 59th edition explainer (07-Dec-2026)", "https://eqmint.com/india-microfinance-industry-micrometer-data/"),
    "S6": ("SIDBI - Microfinance Pulse, 29th edition (Sep-2026)", "https://www.sidbi.in/en/microfinance-pulse"),
    "S7": ("CNBC-TV18 - Micrometer Q4 FY26 (15-Jun-2026)",
           "https://www.cnbctv18.com/business/finance/microfinance-loan-portfolio-expands-first-time-seven-quarters-mfin-data-ws-el-19925326.htm"),
    "S8": ("Financial Express - Micrometer Q4 FY26 (12-Jun-2026)",
           "https://www.financialexpress.com/business/banking-finance/microfinance-sector-sees-first-portfolio-growth-in-seven-quarters/4266143/"),
}
MFIN_OTHER_SOURCES = [
    ("CRIF High Mark - MicroLend", "Bureau-based microfinance portfolio, PAR & geography (quarterly)", "https://www.crifhighmark.com"),
    ("Sa-Dhan - Bharat Microfinance Report", "Annual sector report; SRO for microfinance", "https://www.sa-dhan.net"),
    ("NABARD - Status of Microfinance in India", "SHG-Bank Linkage data (annual)", "https://www.nabard.org"),
    ("RBI - Financial Stability Report & Statistics", "System-level NBFC asset quality and funding", "https://www.rbi.org.in"),
    ("SIDBI - Microfinance Pulse", "Equifax-based industry pulse (quarterly)", "https://www.sidbi.in/en/microfinance-pulse"),
    ("MFIN - MicroMeter", "Flagship quarterly industry report (CRIF data + member data)", "https://mfinindia.org/Resources/micrometer"),
]

MFIN_LATEST = {
    "edition": "59th MicroMeter · Q2 FY 2026-27",
    "as_of": "30-Sep-2026",
    "released": "04-Dec-2026",
    "glp_cr": 324788, "glp_yoy": -4.3, "glp_qoq": -1.2,
    "disb_cr": 56375, "disb_yoy": -6.0,
    "borrowers_cr": 6.0, "borrowers_prev_cr": 7.0,
    "accounts_cr": 9.2, "accounts_prev_cr": 11.7,
    "par_31_180": 1.6, "par_31_180_prev": 4.7,
    "par_180_cr": 51960, "par_180_share": 16.0, "par_180_prev_cr": 54921,
    "nbfcmfi_funding_cr": 20641, "funding_yoy": 18.1, "bank_share_of_funding": 87.4,
    "peak_glp_cr": 433697, "peak_label": "Mar-2024",
}

# Lender-type mix as on 30-Sep-2026 (S3, S4). "Derived" rows/values are computed here.
MFIN_LENDER_MIX = [
    {"Lender type": "NBFC-MFIs", "Portfolio (₹ Cr)": 145830, "Share %": 44.9, "YoY %": 9.5, "PAR 31-180 %": 1.5, "PAR 31-180 % (yr ago)": 4.8, "Note": "≈₹1.46 lakh Cr reported; ₹ value derived from 44.9% share", "Source": "S3, S4"},
    {"Lender type": "Banks", "Portfolio (₹ Cr)": 70965, "Share %": 21.8, "YoY %": -33.4, "PAR 31-180 %": 1.9, "PAR 31-180 % (yr ago)": 4.8, "Note": "Fall partly due to reclassification to retail & write-offs", "Source": "S3, S4"},
    {"Lender type": "Small Finance Banks", "Portfolio (₹ Cr)": 51192, "Share %": 15.8, "YoY %": -8.5, "PAR 31-180 %": 1.5, "PAR 31-180 % (yr ago)": 5.1, "Note": "Share % derived", "Source": "S3, S4"},
    {"Lender type": "NBFCs", "Portfolio (₹ Cr)": 42740, "Share %": 13.2, "YoY %": 6.9, "PAR 31-180 %": 1.3, "PAR 31-180 % (yr ago)": 3.4, "Note": "Share % derived", "Source": "S3, S4"},
    {"Lender type": "Others (balance)", "Portfolio (₹ Cr)": 14061, "Share %": 4.3, "YoY %": None, "PAR 31-180 %": None, "PAR 31-180 % (yr ago)": None, "Note": "Derived: industry GLP minus the four lender types", "Source": "Derived"},
]

# Industry trend points (only quarters with a published figure are included)
MFIN_TREND = [
    {"Quarter end": "2024-03-31", "GLP (₹ Cr)": 433697, "PAR 31-180 %": None, "Unique borrowers (Cr)": None, "Active loans (Cr)": None, "Disbursement (₹ Cr)": 107000, "Source": "S5, S8 (peak GLP; Q4 FY24 disb ≈₹1.07 lakh Cr)"},
    {"Quarter end": "2024-06-30", "GLP (₹ Cr)": None, "PAR 31-180 %": None, "Unique borrowers (Cr)": 8.1, "Active loans (Cr)": None, "Disbursement (₹ Cr)": None, "Source": "S5 (borrower peak)"},
    {"Quarter end": "2024-12-31", "GLP (₹ Cr)": None, "PAR 31-180 %": 6.5, "Unique borrowers (Cr)": None, "Active loans (Cr)": None, "Disbursement (₹ Cr)": None, "Source": "S4 (PAR peak ≈6.5%)"},
    {"Quarter end": "2025-03-31", "GLP (₹ Cr)": 375000, "PAR 31-180 %": 6.3, "Unique borrowers (Cr)": 7.8, "Active loans (Cr)": 13.3, "Disbursement (₹ Cr)": None, "Source": "S8 (GLP ≈₹3.75 lakh Cr)"},
    {"Quarter end": "2025-06-30", "GLP (₹ Cr)": None, "PAR 31-180 %": 5.6, "Unique borrowers (Cr)": None, "Active loans (Cr)": None, "Disbursement (₹ Cr)": None, "Source": "S2"},
    {"Quarter end": "2025-09-30", "GLP (₹ Cr)": None, "PAR 31-180 %": 4.7, "Unique borrowers (Cr)": 7.0, "Active loans (Cr)": 11.7, "Disbursement (₹ Cr)": None, "Source": "S3, S4"},
    {"Quarter end": "2026-03-31", "GLP (₹ Cr)": 325000, "PAR 31-180 %": 2.0, "Unique borrowers (Cr)": 6.4, "Active loans (Cr)": 10.1, "Disbursement (₹ Cr)": 77524, "Source": "S7, S8 (GLP ≈₹3.25 lakh Cr)"},
    {"Quarter end": "2026-06-30", "GLP (₹ Cr)": 328708, "PAR 31-180 %": 1.6, "Unique borrowers (Cr)": None, "Active loans (Cr)": None, "Disbursement (₹ Cr)": 61718, "Source": "S2"},
    {"Quarter end": "2026-09-30", "GLP (₹ Cr)": 324788, "PAR 31-180 %": 1.6, "Unique borrowers (Cr)": 6.0, "Active loans (Cr)": 9.2, "Disbursement (₹ Cr)": 56375, "Source": "S3, S4"},
]

MFIN_STATE_STRESS = [
    {"State": "Rajasthan", "PAR 31-180 % (Sep-2026)": 2.9, "Comment": "Highest among top-15 MFI states", "Source": "S4"},
    {"State": "Madhya Pradesh", "PAR 31-180 % (Sep-2026)": 2.3, "Comment": "Second highest", "Source": "S4"},
    {"State": "Uttar Pradesh", "PAR 31-180 % (Sep-2026)": 1.9, "Comment": "Top-3 state by portfolio", "Source": "S4"},
]
MFIN_GEO_FACTS = [
    ("Largest region", "East & North-East · 36.6% share (Jun-2026)", "S2"),
    ("Top 3 states by portfolio", "Bihar, Uttar Pradesh, Tamil Nadu (Jun-2026)", "S2"),
    ("Top-10 state concentration", "~83% of industry portfolio (Jun-2026)", "S2"),
    ("Reach", "36 States/UTs · 718 districts (Jun-2026)", "S2"),
    ("Aspirational districts", "15% of industry portfolio (SIDBI Pulse, Sep-2026)", "S6"),
]

SIDBI_PULSE = {
    "edition": "Microfinance Pulse · 29th edition", "as_of": "Sep-2026",
    "pos": "₹3.29 lakh Cr", "pos_note": "+1% QoQ",
    "borrowers": "7.34 Cr", "borrowers_note": "active borrowers",
    "disb": "₹58,279 Cr", "disb_note": "+3% YoY (Jul-Sep 2026)",
    "dpd30": "1.8%", "dpd30_note": "30+ DPD vs 5.3% a year ago",
}

INDUSTRY_NEWS_QUERIES = [
    "MFIN Micrometer microfinance",
    "SIDBI Microfinance Pulse",
    "CRIF High Mark microfinance MicroLend",
    "Sa-Dhan microfinance report",
    "microfinance industry portfolio PAR quarter India",
    "microfinance gross loan portfolio India",
]


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_industry_news() -> list[dict[str, Any]]:
    """Recent media coverage of industry data releases (last 45 days)."""
    raw: list[dict[str, Any]] = []

    def worker(query: str) -> list[dict[str, Any]]:
        return parse_feed(fetch_url(google_rss_window(query, 45), 1), "Google", None, True, None)

    with ThreadPoolExecutor(max_workers=6) as executor:
        futures = [executor.submit(worker, query) for query in INDUSTRY_NEWS_QUERIES]
        for future in as_completed(futures):
            try:
                raw.extend(future.result())
            except Exception:
                pass
    seen: set[str] = set()
    output: list[dict[str, Any]] = []
    for item in sorted(raw, key=lambda row: row["published"], reverse=True):
        text = f"{item['title']} {item['summary']}"
        if not MF_RE.search(text) or not is_india_story(text, item.get("source", "")):
            continue
        key = normalized_title(item["title"])
        if not key or key in seen:
            continue
        seen.add(key)
        item.pop("hint", None)
        output.append(item)
    return output[:40]


def simple_news_card(title: str, link: str, source: str, published: datetime, badge: str = "", badge_class: str = "source") -> str:
    pill = f'<span class="pill {badge_class}">{html.escape(badge)}</span>' if badge else ""
    return (
        f'<article class="news-card Information"><div class="card-top">{pill}'
        f'<span class="pill">{html.escape(source)}</span></div>'
        f'<a class="news-title" href="{safe_url(link)}" target="_blank" rel="noopener noreferrer">{html.escape(title)}</a>'
        f'<div class="card-meta">{published:%d-%b-%Y %I:%M %p} IST</div></article>'
    )


def fmt_cr(value: float) -> str:
    """₹ crore with Indian lakh-crore shorthand."""
    if value >= 100000:
        return f"₹{value / 100000:,.2f} L Cr"
    return f"₹{value:,.0f} Cr"


def src_links(ids: str) -> str:
    parts = []
    for sid in re.findall(r"S\d+", ids or ""):
        name, url = MFIN_SOURCES.get(sid, ("", ""))
        if url:
            parts.append(f'<a href="{safe_url(url)}" target="_blank" rel="noopener noreferrer" title="{html.escape(name, quote=True)}">{sid}</a>')
    return " · ".join(parts)


NEW_TABS_CSS = r"""
<style>
/* ===== RBI Regulations Library ===== */
.reg-hero,.mfin-hero{position:relative;overflow:hidden;border-radius:18px;padding:18px 22px;margin:6px 0 14px;color:#fff;
 background:linear-gradient(115deg,#0B1F33 0%,#1E1B4B 45%,#5B21B6 100%);border-bottom:4px solid var(--gold);box-shadow:var(--sh)}
.mfin-hero{background:linear-gradient(115deg,#0B1F33 0%,#0E3A4A 40%,#0F766E 100%)}
.reg-hero h3,.mfin-hero h3{margin:2px 0 4px;font-size:1.35rem;font-weight:800;color:#fff}
.reg-hero .k,.mfin-hero .k{font-size:.7rem;letter-spacing:.16em;text-transform:uppercase;color:#FDE68A;font-weight:800}
.reg-hero p,.mfin-hero p{margin:0;font-size:.84rem;color:#E2E8F0;line-height:1.55}
.reg-hero .chip,.mfin-hero .chip{display:inline-block;margin:8px 6px 0 0;padding:4px 11px;border-radius:999px;font-size:.72rem;font-weight:700;
 background:rgba(255,255,255,.14);border:1px solid rgba(255,255,255,.3);color:#fff}
.rule-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px;margin:4px 0 14px}
.rule-card{background:#fff;border:1px solid var(--line);border-left:5px solid var(--purple);border-radius:14px;padding:12px 14px;box-shadow:var(--sh);
 transition:transform .2s,box-shadow .2s}
.rule-card:hover{transform:translateY(-3px);box-shadow:var(--sh2)}
.rule-card .rl{font-size:.7rem;font-weight:800;text-transform:uppercase;letter-spacing:.05em;color:var(--ink2)}
.rule-card .rv{font-size:1.3rem;font-weight:800;color:#5B21B6;margin:4px 0 2px}
.rule-card .rn{font-size:.72rem;color:var(--muted);font-weight:600}
.reg-card{background:#fff;border:1px solid var(--line);border-left:5px solid var(--green);border-radius:16px;padding:15px 17px;margin:0 0 12px;
 box-shadow:var(--sh);transition:transform .2s,box-shadow .2s}
.reg-card:hover{transform:translateY(-3px);box-shadow:var(--sh2)}
.reg-card.amended{border-left-color:#0E7490}.reg-card.consol{border-left-color:#7C3AED}
.reg-card.superseded{border-left-color:#94A3B8;background:linear-gradient(90deg,#F8FAFC 0,#fff 35%)}
.reg-card.historic{border-left-color:#B45309;background:linear-gradient(90deg,#FFFBEB 0,#fff 35%)}
.reg-card.enforce{border-left-color:var(--red);background:linear-gradient(90deg,#FFF1F2 0,#fff 35%)}
.pill.rs-inforce{background:#D1FAE5;color:#065F46;border-color:#A7F3D0}
.pill.rs-amended{background:#CFFAFE;color:#155E75;border-color:#A5F3FC}
.pill.rs-consol{background:#EDE9FE;color:#5B21B6;border-color:#DDD6FE}
.pill.rs-superseded{background:#F1F5F9;color:#475569;border-color:#CBD5E1}
.pill.rs-historic{background:#FEF3C7;color:#92400E;border-color:#FDE68A}
.pill.rs-enforce{background:#FEE2E2;color:#991B1B;border-color:#FECACA}
.reg-list{margin:4px 0 8px 18px;padding:0;font-size:.82rem;color:#334155;line-height:1.55}
.reg-impact{font-size:.8rem;color:#0B3B36;background:var(--mint);border:1px solid #BCE7DF;border-radius:10px;padding:8px 10px}
.tl-wrap{position:relative;display:flex;gap:0;overflow-x:auto;padding:16px 6px 10px;background:#fff;border:1px solid var(--line);
 border-radius:14px;box-shadow:var(--sh);margin-bottom:14px}
.tl-line{position:absolute;left:12px;right:12px;top:31px;height:3px;background:linear-gradient(90deg,#B45309,#0F766E,#7C3AED)}
.tl-item{position:relative;flex:0 0 150px;padding:0 8px;text-align:center}
.tl-dot{width:14px;height:14px;border-radius:50%;margin:8px auto 6px;border:3px solid #fff;box-shadow:0 0 0 2px #CBD5E1;position:relative;z-index:1}
.tl-date{font-size:.72rem;font-weight:800;color:var(--navy)}
.tl-text{font-size:.68rem;color:#475569;line-height:1.35;margin-top:3px}
.tl-status{font-size:.62rem;font-weight:800;text-transform:uppercase;letter-spacing:.04em;margin-top:3px}
/* ===== MFIN industry ===== */
.src-note{font-size:.72rem;color:var(--muted);margin:-8px 0 12px;font-weight:600}
.src-note a,.fact-card a{color:var(--em)!important;font-weight:800;text-decoration:none}
.fact-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px;margin:6px 0 14px}
.fact-card{background:#fff;border:1px solid var(--line);border-top:4px solid var(--em2);border-radius:14px;padding:12px 14px;box-shadow:var(--sh)}
.fact-card .fl{font-size:.7rem;font-weight:800;text-transform:uppercase;letter-spacing:.05em;color:var(--ink2)}
.fact-card .fv{font-size:.92rem;font-weight:700;color:var(--navy);margin-top:4px;line-height:1.45}
.pulse-card{background:linear-gradient(135deg,#FFFFFF 0,#F0FDFA 100%);border:1px solid #BCE7DF;border-radius:16px;padding:14px 16px;box-shadow:var(--sh)}
.pulse-card .pv{font-size:1.5rem;font-weight:800;color:var(--em)}
.pulse-card .pl{font-size:.72rem;font-weight:800;text-transform:uppercase;color:var(--ink2);letter-spacing:.05em}
.pulse-card .pn{font-size:.72rem;color:var(--muted);font-weight:600}
.readout{background:#fff;border:1px solid var(--line);border-left:5px solid var(--gold);border-radius:14px;padding:14px 18px;box-shadow:var(--sh);margin:6px 0 14px}
.readout li{font-size:.86rem;color:#334155;line-height:1.6;margin-bottom:4px}
.readout b{color:var(--navy)}
@media(max-width:640px){.tl-item{flex-basis:120px}.rule-card .rv{font-size:1.1rem}}
@media print{.reg-card,.rule-card,.fact-card,.pulse-card{box-shadow:none!important;break-inside:avoid}}
</style>
"""
st.markdown(NEW_TABS_CSS, unsafe_allow_html=True)


# -----------------------------------------------------------------------------
# Load live data
# -----------------------------------------------------------------------------
now = datetime.now(IST)

HERO_HTML = r"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>
*{box-sizing:border-box}
html,body{margin:0;padding:0 2px 12px;background:transparent;font-family:"Segoe UI Variable Text","Segoe UI",Inter,Arial,sans-serif}
.hdr{position:relative;overflow:hidden;color:#fff;padding:20px 26px 16px;border-radius:18px;background:#0B1F33;
 border-bottom:4px solid #F5B942;box-shadow:0 10px 24px rgba(11,31,51,.25)}
/* three colour themes that cross-fade continuously */
.bg{position:absolute;inset:0;z-index:0;opacity:0;animation:fade 18s ease-in-out infinite}
.bg1{background:linear-gradient(115deg,#0B1F33 0%,#0E3A4A 35%,#0F766E 70%,#14B8A6 100%);animation-delay:-1s}
.bg2{background:linear-gradient(115deg,#0B1F33 0%,#0C4A6E 40%,#0E7490 70%,#06B6D4 100%);animation-delay:5s}
.bg3{background:linear-gradient(115deg,#1E1B4B 0%,#1E3A8A 35%,#0F766E 75%,#10B981 100%);animation-delay:11s}
@keyframes fade{0%{opacity:0}8%{opacity:1}36%{opacity:1}44%{opacity:0}100%{opacity:0}}
/* soft light sweep */
.shine{position:absolute;top:0;bottom:0;width:35%;z-index:0;left:-40%;
 background:linear-gradient(100deg,transparent,rgba(255,255,255,.12),transparent);animation:sweep 7s ease-in-out infinite}
@keyframes sweep{0%{left:-40%}60%{left:110%}100%{left:110%}}
.glow{position:absolute;z-index:0;width:320px;height:320px;right:-80px;top:-150px;border-radius:50%;
 background:radial-gradient(circle,rgba(245,185,66,.30),transparent 70%)}
.top{position:relative;z-index:1;display:flex;justify-content:space-between;align-items:flex-start;gap:14px;flex-wrap:wrap}
.brand{display:flex;gap:14px;align-items:center}
.logo{width:56px;height:56px;border-radius:15px;display:flex;align-items:center;justify-content:center;font-size:28px;
 background:rgba(255,255,255,.16);border:1px solid rgba(255,255,255,.32)}
.eyebrow{font-size:11px;letter-spacing:2.5px;text-transform:uppercase;color:#A7F3D0;font-weight:800}
h1{margin:2px 0 0;font-family:"Segoe UI Variable Display","Segoe UI",Arial,sans-serif;font-size:30px;font-weight:800;color:#fff;
 letter-spacing:-.01em;text-shadow:0 2px 10px rgba(0,0,0,.25)}
.sub{color:#E0F2F1;font-size:13.5px;margin-top:3px;font-weight:500}
.right{display:flex;flex-direction:column;align-items:flex-end;gap:8px}
.live{white-space:nowrap;background:rgba(16,185,129,.22);border:1px solid rgba(167,243,208,.6);border-radius:999px;
 padding:6px 14px;font-size:12.5px;font-weight:800;color:#ECFDF5;font-variant-numeric:tabular-nums}
.dot{display:inline-block;width:8px;height:8px;border-radius:50%;background:#34D399;margin-right:6px;animation:pulse 1.8s infinite}
@keyframes pulse{0%{box-shadow:0 0 0 0 rgba(52,211,153,.75)}70%{box-shadow:0 0 0 9px rgba(52,211,153,0)}100%{box-shadow:0 0 0 0 rgba(52,211,153,0)}}
.clock{font-size:12.5px;color:#F1F5F9;text-align:right;line-height:1.55;font-weight:600;font-variant-numeric:tabular-nums}
.clock b{color:#F5B942}
.act{display:flex;gap:8px}
.hbtn{height:34px;padding:0 16px;border-radius:999px;border:1px solid rgba(255,255,255,.5);background:rgba(255,255,255,.16);
 color:#fff;font:700 13px "Segoe UI",Arial,sans-serif;cursor:pointer;transition:background .2s,transform .15s}
.hbtn:hover{background:#fff;color:#0B1F33;transform:translateY(-1px)}
.hbtn.chat{background:#F5B942;color:#0B1F33;border-color:#F5B942}
.chips{position:relative;z-index:1;margin-top:10px}
.chip{display:inline-block;background:rgba(255,255,255,.14);color:#fff;border:1px solid rgba(255,255,255,.32);
 border-radius:999px;padding:5px 13px;font-size:12.5px;font-weight:600;margin:6px 6px 0 0}
@media(max-width:820px){.right{align-items:flex-start}h1{font-size:24px}}
</style></head><body>
<div class="hdr">
 <div class="bg bg1"></div><div class="bg bg2"></div><div class="bg bg3"></div><div class="shine"></div><div class="glow"></div>
 <div class="top">
  <div class="brand">
   <div class="logo"></div>
   <div>
    <div class="eyebrow">Svatantra &middot; Risk Analytics &middot; India</div>
    <h1>Risk Daily News</h1>
    <div class="sub">Microfinance &middot; JLG/SHG &middot; NBFC &middot; Regulatory &middot; Climate &middot; Village &amp; Local News &middot; Live TV &middot; Portfolio Early Warning</div>
   </div>
  </div>
  <div class="right">
   <div class="live"><span class="dot"></span>LIVE &middot; next refresh in <span id="cd">--:--</span></div>
   <div class="clock"><span id="clk">__NOW__</span><br>Data loaded <b>__LOADED__</b></div>
   <div class="act">
    <button class="hbtn" id="bFull" type="button">&#x26F6; Full screen</button>
    <button class="hbtn" id="bPrint" type="button"> Print / PDF</button>
    <button class="hbtn chat" id="bChat" type="button">💬 RDNFK Chatbot</button>
   </div>
  </div>
 </div>
 <div class="chips">
  <span class="chip"> India-only coverage</span><span class="chip"> Bank-only news excluded</span>
  <span class="chip"> 10 regional languages</span><span class="chip"> Live news channels</span>
  <span class="chip">⚡ Rules-based risk scoring</span>
 </div>
</div>
<script>
(function(){
 var P=null; try{P=window.parent.document;}catch(e){P=null;}
 var fb=document.getElementById('bFull'), pb=document.getElementById('bPrint');
 function isFull(){return P&&(P.fullscreenElement||P.webkitFullscreenElement);}
 function label(){fb.innerHTML=isFull()?'✕ Exit full screen':'&#x26F6; Full screen';}
 fb.addEventListener('click',function(){
  if(!P){return;}
  var d=P.documentElement;
  try{
   if(!isFull()){(d.requestFullscreen||d.webkitRequestFullscreen).call(d);}
   else{(P.exitFullscreen||P.webkitExitFullscreen).call(P);}
  }catch(e){}
 });
 if(P){P.addEventListener('fullscreenchange',label);P.addEventListener('webkitfullscreenchange',label);}
 pb.addEventListener('click',function(){try{window.parent.print();}catch(e){window.print();}});
  var cb=document.getElementById('bChat');
 cb.addEventListener('click',function(){
  var W=null; try{W=window.parent;}catch(e){W=null;}
  if(W&&W.RDNFK_open){W.RDNFK_open();}
  else{cb.textContent='⏳ Loading data...';setTimeout(function(){cb.textContent='💬 RDNFK Chatbot';},2500);}
 });
 var left=__REFRESH__, clk=document.getElementById('clk'), cd=document.getElementById('cd');
 function tick(){
  clk.textContent=new Date().toLocaleString('en-IN',{timeZone:'Asia/Kolkata',weekday:'long',day:'2-digit',
   month:'long',year:'numeric',hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:true})+' IST';
  var m=Math.floor(left/60), s=left%60; cd.textContent=m+':'+(s<10?'0':'')+s; if(left>0){left--;}
 }
 tick(); setInterval(tick,1000);
})();
</script></body></html>"""

components.html(
    HERO_HTML.replace("__NOW__", now.strftime("%A, %d %B %Y · %I:%M %p IST"))
             .replace("__LOADED__", now.strftime("%I:%M %p IST"))
             .replace("__REFRESH__", str(REFRESH_SECONDS)),
    height=228,
)
with st.spinner("Loading and classifying the latest risk news..."):
    news, status = fetch_news()
    market = market_data()
    local_news, local_status = fetch_local_news()
    live_news, live_status = fetch_live_headlines()

if not news:
    st.error("No relevant stories were received. Check VM internet/proxy access and try Refresh News.")
    st.stop()

save_archive(news)
df = pd.DataFrame(news)
df["published"] = pd.to_datetime(df["published"], utc=True).dt.tz_convert(IST)

local_df = pd.DataFrame(local_news)
if not local_df.empty:
    local_df["published"] = pd.to_datetime(local_df["published"], utc=True).dt.tz_convert(IST)

live_df = pd.DataFrame(live_news)
if not live_df.empty:
    live_df["published"] = pd.to_datetime(live_df["published"], utc=True).dt.tz_convert(IST)

# -----------------------------------------------------------------------------
# Sidebar controls
# -----------------------------------------------------------------------------
portfolio: pd.DataFrame | None = None
with st.sidebar:
    st.header("⚙️ Control Panel")
    if st.button("↻ Refresh News", use_container_width=True, type="primary"):
        st.cache_data.clear()
        st.rerun()
    st.caption(f"Automatic source cache: {REFRESH_SECONDS // 60} minutes")

    uploaded = st.file_uploader("Optional portfolio file", type=["csv", "xlsx", "xls"], help="State is mandatory; District, Branch, POS, PAR30 and Customers are optional.")
    if uploaded is not None:
        try:
            portfolio = normalise_portfolio(uploaded)
            st.success(f"Portfolio loaded: {len(portfolio):,} rows")
        except Exception as exc:
            st.error(str(exc))

    st.caption(
        f"Sources: {status['ok']}/{status['ok'] + status['failed']} · Raw: {status['raw']:,} · "
        f"Bank-only removed: {status['bank_dropped']:,} · Outside-India removed: {status['foreign_dropped']:,} · "
        f"Moneycontrol: {status['moneycontrol']:,}"
    )
    st.caption(
        f"Local-language feeds: {local_status['ok']}/{local_status['ok'] + local_status['failed']} · "
        f"Stories: {local_status['stories']:,} · Outside-India removed: {local_status['foreign_dropped']:,}"
    )
    st.caption(
        f"Live channel feeds: {live_status['ok']}/{live_status['ok'] + live_status['failed']} · "
        f"Headlines: {live_status['stories']:,} · Outside-India removed: {live_status['foreign_dropped']:,}"
    )
    st.divider()
    search = st.text_input("Search", placeholder="company, district, event, risk...")
    hours = st.select_slider("Time window", options=[6, 12, 24, 48], value=48, format_func=lambda value: f"Last {value}h")
    streams = st.multiselect("Stream", [STREAM_MF, STREAM_CLIMATE], default=[STREAM_MF, STREAM_CLIMATE])
    severity = st.multiselect("Risk band", SEVERITY_ORDER, default=SEVERITY_ORDER)
    available_sources = sorted(df["source"].dropna().unique())
    chosen_sources = st.multiselect("Source", available_sources, default=[])
    available_categories = sorted(df["category"].dropna().unique())
    chosen_categories = st.multiselect("Category", available_categories, default=available_categories)
    all_states = sorted({state for values in df["states"] for state in values})
    chosen_states = st.multiselect("State", all_states, default=[])
    min_score = st.slider("Minimum risk score", 0, 100, 0, 5)

# -----------------------------------------------------------------------------
# Filtered view and headline indicators
# -----------------------------------------------------------------------------
filtered = df[
    (df["published"] >= pd.Timestamp(now - timedelta(hours=hours)))
    & df["stream"].isin(streams)
    & df["severity"].isin(severity)
    & df["category"].isin(chosen_categories)
    & (df["risk_score"] >= min_score)
].copy()
if chosen_sources:
    filtered = filtered[filtered["source"].isin(chosen_sources)]
if chosen_states:
    filtered = filtered[filtered["states"].apply(lambda values: any(state in values for state in chosen_states))]
if search:
    needle = search.lower()
    searchable = (
        filtered["title"].fillna("") + " " + filtered["source"].fillna("") + " "
        + filtered["summary"].fillna("") + " "
        + filtered["states"].apply(" ".join) + " " + filtered["companies"].apply(" ".join)
    ).str.lower()
    filtered = filtered[searchable.str.contains(needle, regex=False)]
filtered = filtered.sort_values(["risk_score", "published"], ascending=[False, False])

mf_view = filtered[filtered["stream"] == STREAM_MF]
climate_view = filtered[filtered["stream"] == STREAM_CLIMATE]
regulatory_view = filtered[filtered["regulatory"]]
high_view = filtered[filtered["severity"].isin(["Critical", "High"])]
company_names = sorted({company for values in filtered["companies"] for company in values})
state_names = sorted({state for values in filtered["states"] for state in values})

metrics = [
    ("Distinct Events", len(filtered), "after clustering", "#1f5fa8"),
    ("Critical", int((filtered["severity"] == "Critical").sum()), "score ≥ 75", "#dc2626"),
    ("High", int((filtered["severity"] == "High").sum()), "score 50–74", "#ea580c"),
    ("Regulatory", len(regulatory_view), "RBI / policy", "#7c3aed"),
    ("Climate", len(climate_view), "weather / agriculture", "#0e7490"),
    ("Local News", len(local_df), "regional languages", "#9333ea"),
    ("Companies", len(company_names), "tracked names", "#0f9d72"),
    ("States", len(state_names), "mentioned", "#d97706"),
]
render_html('<div class="metric-grid">' + "".join(metric_card(*item) for item in metrics) + "</div>")
ticker_rows = filtered.head(15)
if not ticker_rows.empty:
    n = len(ticker_rows)
    line_h = 46
    seg = 100 / n
    frames = []
    for i in range(n):
        frames.append(f"{i * seg:.3f}%{{transform:translateY(-{i * line_h}px)}}")
        frames.append(f"{i * seg + seg * 0.85:.3f}%{{transform:translateY(-{i * line_h}px)}}")
    frames.append(f"100%{{transform:translateY(-{n * line_h}px)}}")
    lines = [
        f'<a class="wire-line" href="{safe_url(row.link)}" target="_blank" rel="noopener noreferrer">'
        f'<span class="wire-n">{idx:02d}/{n:02d}</span>'
        f'<span class="tick-sev {html.escape(row.severity)}">{html.escape(row.severity)}</span>'
        f'<span class="wire-t">{html.escape(row.title)}</span>'
        f'<span class="wire-src">{html.escape(row.source)} · {row.published:%d-%b %I:%M %p}</span></a>'
        for idx, row in enumerate(ticker_rows.itertuples(index=False), start=1)
    ]
    render_html(
        f'<style>@keyframes wireRoll{{{"".join(frames)}}}</style>'
        f'<div class="wire"><div class="wire-label"><span class="wire-dot"></span>RISK WIRE</div>'
        f'<div class="wire-window"><div class="wire-roll" style="animation-duration:{n * 4}s">'
        f'{"".join(lines)}{lines[0]}</div><div class="wire-bar"></div></div></div>'
    )
install_chatbot(
    df=df, local_df=local_df, live_df=live_df, market=market, now=now,
    lookback_hours=LOOKBACK_HOURS, company_patterns=COMPANY_PATTERNS, market_symbols=MARKET_SYMBOLS,
    states=STATES, state_aliases=STATE_ALIASES,
    regulations=RBI_REGULATIONS, key_rules=REG_KEY_RULES,
    mfin={
        "latest": MFIN_LATEST, "lenders": MFIN_LENDER_MIX, "trend": MFIN_TREND,
        "states": MFIN_STATE_STRESS, "geo": [list(x) for x in MFIN_GEO_FACTS],
        "sidbi": SIDBI_PULSE, "sources": {k: list(v) for k, v in MFIN_SOURCES.items()},
    },
)
# -----------------------------------------------------------------------------
# Main pages
# -----------------------------------------------------------------------------
tabs = st.tabs([
    "📋 Executive Brief", "🏦 MFI / NBFC", "🏢 Company Watch", "⚖️ Regulatory", "📜 RBI Regulations Library",
    "📊 MFIN Industry Data", "🌦️ Climate", "🏘️ Village & Local News", "📺 Live TV & Headlines", "🗺️ Geography",
    "🚨 High Risk", "📈 Risk Trends", "💹 Market", "🗄️ Archive", "📤 Export",
])
(tab_brief, tab_mf, tab_company, tab_reg, tab_rbi_lib, tab_mfin, tab_climate, tab_local, tab_live,
 tab_geo, tab_high, tab_trends, tab_market, tab_archive, tab_export) = tabs

with tab_brief:
    section_header("Morning intelligence", "Executive Risk Brief", f"Based on {len(filtered)} filtered, clustered events")
    critical_count = int((filtered["severity"] == "Critical").sum())
    high_count = int((filtered["severity"] == "High").sum())
    multi_source = int((filtered["source_count"] > 1).sum())
    render_html(
        f'<div class="summary-grid"><div class="summary-card red"><div class="num">{critical_count}</div><div class="label">Critical events requiring attention</div></div>'
        f'<div class="summary-card orange"><div class="num">{high_count}</div><div class="label">High-risk events to monitor</div></div>'
        f'<div class="summary-card blue"><div class="num">{multi_source}</div><div class="label">Events confirmed by multiple sources</div></div></div>'
    )

    if critical_count:
        top = filtered.iloc[0]
        render_html(
            f'<div class="alert-box"><strong>Priority signal:</strong> {html.escape(top.title)} '
            f'({int(top.risk_score)}/100 · {html.escape(top.source)}).</div>'
        )
    elif high_count:
        render_html('<div class="alert-box"><strong>Watch status:</strong> No critical item, but high-risk developments are present in the selected window.</div>')
    else:
        render_html('<div class="ok-box"><strong>No critical or high-risk event detected</strong> in the current filtered view.</div>')

    left, right = st.columns([1.65, 1])
    with left:
        section_header("Priority queue", "Top items requiring Risk attention", "Highest score first")
        render_cards(filtered, portfolio, columns=1, limit=6)
    with right:
        section_header("Concentration", "Signals by category", "Current filtered view")
        category_counts = filtered["category"].value_counts().head(8)
        if not category_counts.empty:
            st.bar_chart(category_counts, color="#1f5fa8")
        section_header("Coverage", "Most-mentioned states", "Current filtered view")
        state_series = pd.Series([state for values in filtered["states"] for state in values], dtype="object").value_counts().head(8)
        if not state_series.empty:
            st.bar_chart(state_series, color="#0f9d72")
        else:
            st.info("No state mentions in the selected view.")

with tab_mf:
    section_header("Sector intelligence", "Microfinance, JLG, SHG and NBFC", f"{len(mf_view)} events")
    render_cards(mf_view, portfolio, columns=2)

with tab_company:
    section_header("Tracked entities", "Company Watch", f"{len(company_names)} companies mentioned")
    if not company_names:
        st.info("No tracked company is mentioned in the current filtered view.")
    else:
        company_columns = st.columns(3)
        for index, company in enumerate(company_names):
            company_frame = filtered[filtered["companies"].apply(lambda values, name=company: name in values)]
            top_row = company_frame.sort_values(["risk_score", "published"], ascending=[False, False]).iloc[0]
            high_events = int(company_frame["severity"].isin(["Critical", "High"]).sum())
            regulatory_events = int(company_frame["regulatory"].sum())
            asset_events = int((company_frame["category"] == "Asset Quality & Stress").sum())
            with company_columns[index % 3]:
                render_html(
                    f'<div class="company-card"><div class="company-name">{html.escape(company)}</div>'
                    f'<div class="company-stats"><div class="mini-stat"><b>{len(company_frame)}</b><span>Events</span></div>'
                    f'<div class="mini-stat"><b>{high_events}</b><span>High+</span></div>'
                    f'<div class="mini-stat"><b>{regulatory_events}</b><span>Regulatory</span></div>'
                    f'<div class="mini-stat"><b>{asset_events}</b><span>Asset quality</span></div></div>'
                    f'<div class="card-summary"><strong>Top concern:</strong> {html.escape(top_row.title)}</div></div>'
                )
        selected_company = st.selectbox("Open company news", company_names)
        selected_company_frame = filtered[filtered["companies"].apply(lambda values: selected_company in values)]
        render_cards(selected_company_frame, portfolio, columns=2)

with tab_reg:
    section_header("Policy radar", "Regulatory Watch", f"{len(regulatory_view)} items")
    official = regulatory_view[regulatory_view["source_tier"] == 1]
    if not official.empty:
        render_html(f'<div class="insight"><strong>{len(official)} official / Tier-1 regulatory item(s)</strong><p>Official sources are placed first, followed by media coverage.</p></div>')
    render_cards(regulatory_view.sort_values(["source_tier", "risk_score", "published"], ascending=[True, False, False]), portfolio, columns=2)

# =============================================================================
# NEW TAB 1 : RBI Regulations Library
# =============================================================================
with tab_rbi_lib:
    reg_df = regulations_frame()
    in_force_mask = reg_df["status"].isin(["In force", "In force (amended)"])
    latest_reg = reg_df.iloc[0]
    render_html(
        '<div class="reg-hero"><div class="k">Regulatory rulebook · Management view</div>'
        '<h3>RBI Regulations Library - Microfinance &amp; NBFC (legacy to current)</h3>'
        '<p>One place for the rules that govern our business - from the 2010 AP crisis and 2011 NBFC-MFI directions to the 2022 '
        'microfinance framework, the 2025 qualifying-asset change and RBI\'s 28-Nov-2025 consolidation of NBFC instructions into '
        '35 Master Directions. Every item links to its official / public source.</p>'
        '<span class="chip">Status: In force · Amended · Consolidated · Superseded · Historic</span>'
        '<span class="chip">Live RBI feed (last 90 days)</span><span class="chip">Export to CSV / Excel</span></div>'
    )
    reg_metrics = [
        ("Regulations tracked", len(reg_df), "legacy + current", "#5B21B6"),
        ("In force", int(in_force_mask.sum()), "incl. amended", "#047857"),
        ("Consolidated / superseded", int(reg_df["status"].isin(["Consolidated (Nov-2025)", "Superseded"]).sum()), "history kept for audit", "#64748B"),
        ("New (2022 onwards)", int((reg_df["era"] == "New (2022 onwards)").sum()), "current regime", "#0E7490"),
        ("Enforcement / state", int(reg_df["category"].isin(["Supervisory action", "State law / SRO"]).sum()), "actions, state laws, SRO", "#DC2626"),
        ("Latest entry", f"{latest_reg['date']:%b-%Y}", latest_reg["issuer"], "#D97706"),
    ]
    render_html('<div class="metric-grid">' + "".join(metric_card(*item) for item in reg_metrics) + "</div>")

    section_header("At a glance", "Current microfinance rulebook - key limits", "What applies today")
    render_html(
        '<div class="rule-grid">' + "".join(
            f'<div class="rule-card"><div class="rl">{html.escape(label)}</div><div class="rv">{html.escape(value)}</div>'
            f'<div class="rn">{html.escape(note)}</div></div>'
            for label, value, note in REG_KEY_RULES
        ) + "</div>"
    )

    reg_sub_cards, reg_sub_timeline, reg_sub_table, reg_sub_live = st.tabs(
        ["🗂️ Regulation cards", "🕰️ Timeline (old → new)", "📑 Register table", "🔔 Latest from RBI"]
    )

    with reg_sub_cards:
        f1, f2, f3, f4 = st.columns([1.3, 1.3, 1, 1.3])
        chosen_reg_cat = f1.multiselect("Category", REG_CATEGORIES, default=[], key="reg_cat", placeholder="All categories")
        chosen_reg_status = f2.multiselect("Status", list(REG_STATUS_STYLE.keys()), default=[], key="reg_status", placeholder="All statuses")
        chosen_era = f3.selectbox("Era", ["All", "New (2022 onwards)", "Legacy (before 2022)"], key="reg_era")
        reg_search = f4.text_input("Search regulations", key="reg_search", placeholder="qualifying assets, KFS, fraud...")
        risk_only = st.toggle("⚠️ Risk management only", value=False, key="reg_risk_only")
        reg_view = reg_df.copy()
        if chosen_reg_cat:
            reg_view = reg_view[reg_view["category"].isin(chosen_reg_cat)]
        if chosen_reg_status:
            reg_view = reg_view[reg_view["status"].isin(chosen_reg_status)]
        if risk_only:
            reg_view = reg_view[(reg_view["title"] + " " + reg_view["category"] + " " + reg_view["impact"] + " "
                       + reg_view["provisions"].apply(" ".join)).str.contains(RISK_KEYWORD_RE)]
        if chosen_era != "All":
            reg_view = reg_view[reg_view["era"] == chosen_era]
        if reg_search:
            haystack = (
                reg_view["title"] + " " + reg_view["ref"] + " " + reg_view["impact"] + " "
                + reg_view["provisions"].apply(" ".join) + " " + reg_view["applies"]
            ).str.lower()
            reg_view = reg_view[haystack.str.contains(reg_search.lower(), regex=False)]

        chart_left, chart_right = st.columns(2)
        with chart_left:
            st.caption("Regulations by category (current filter)")
            if not reg_view.empty:
                st.bar_chart(reg_view["category"].value_counts(), color="#7C3AED")
        with chart_right:
            st.caption("Regulations by status (current filter)")
            if not reg_view.empty:
                st.bar_chart(reg_view["status"].value_counts(), color="#0F766E")

        section_header("Rulebook", "Regulation cards", f"{len(reg_view)} of {len(reg_df)} shown · newest first")
        if reg_view.empty:
            st.info("No regulation matches the current filters.")
        else:
            reg_columns = st.columns(2)
            for index, row in enumerate(reg_view.itertuples(index=False)):
                with reg_columns[index % 2]:
                    render_html(reg_card(row))

    with reg_sub_timeline:
        section_header("Evolution", "From the 2010 AP crisis to the 2025 consolidation", "Scroll sideways ➜")
        render_html(reg_timeline_html(reg_df))
        per_year = reg_df.groupby(["year", "era"]).size().unstack(fill_value=0)
        st.caption("Number of key regulations / actions per year")
        st.bar_chart(per_year, color=["#B45309", "#0F766E"][: len(per_year.columns)])
        render_html(
            '<div class="insight"><strong>How to read this</strong><p>Legacy (before 2022) = entity-based NBFC-MFI rules with '
            'pricing caps and qualifying-asset tests. New regime (2022 onwards) = activity-based rules that apply to every lender '
            'giving microfinance loans, with household-income and repayment-to-income limits, followed by conduct (KFS, penal '
            'charges), fraud-risk, bureau-reporting and the Nov-2025 consolidation.</p></div>'
        )

    with reg_sub_table:
        section_header("Audit register", "All regulations - tabular view", f"{len(reg_df)} rows")
        reg_table = reg_df[["date", "status", "category", "issuer", "title", "ref", "applies", "impact", "url"]].copy()
        reg_table["key provisions"] = reg_df["provisions"].apply(lambda points: " | ".join(points))
        st.dataframe(
            reg_table,
            hide_index=True,
            use_container_width=True,
            column_config={
                "date": st.column_config.DateColumn("Date", format="DD-MMM-YYYY"),
                "url": st.column_config.LinkColumn("Source", display_text="Open ↗"),
                "title": st.column_config.TextColumn("Regulation", width="large"),
                "impact": st.column_config.TextColumn("Management takeaway", width="large"),
            },
        )
        reg_export = reg_table.copy()
        reg_export["date"] = reg_export["date"].dt.strftime("%Y-%m-%d")
        dl1, dl2 = st.columns(2)
        with dl1:
            st.download_button(
                "Download regulations register (CSV)",
                reg_export.to_csv(index=False).encode("utf-8-sig"),
                f"RBI_Regulations_Register_{now:%Y-%m-%d}.csv",
                "text/csv",
                use_container_width=True,
            )
        with dl2:
            reg_xlsx = None
            try:
                reg_buffer = io.BytesIO()
                with pd.ExcelWriter(reg_buffer, engine="openpyxl") as writer:
                    reg_export.to_excel(writer, sheet_name="RBI Regulations", index=False)
                reg_xlsx = reg_buffer.getvalue()
            except Exception:
                reg_xlsx = None
            if reg_xlsx:
                st.download_button(
                    "Download regulations register (Excel)",
                    reg_xlsx,
                    f"RBI_Regulations_Register_{now:%Y-%m-%d}.xlsx",
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    use_container_width=True,
                )
            else:
                st.button("Excel unavailable", disabled=True, use_container_width=True, key="reg_xlsx_na")

    with reg_sub_live:
        section_header("New & upcoming", "Latest RBI notifications / press releases", "NBFC & microfinance relevant · last 90 days")
        try:
            rbi_items, rbi_status = fetch_rbi_updates()
        except Exception:
            rbi_items, rbi_status = [], {"ok": 0, "failed": 0, "items": 0}
        st.caption(f"RBI feeds reachable: {rbi_status['ok']}/{rbi_status['ok'] + rbi_status['failed']} · Relevant items: {rbi_status['items']}")
        render_html(
            '<div class="insight"><strong>Use this to keep the library current</strong><p>New circulars that matter for NBFCs / '
            'microfinance appear here automatically. When a new direction is issued, add one row to <b>RBI_REGULATIONS</b> in the '
            'script so it joins the management register. Always read the official text on rbi.org.in before acting.</p></div>'
        )
        if not rbi_items:
            st.info("No RBI items received. Check internet / proxy access to rbi.org.in and press Refresh News.")
        else:
            rbi_columns = st.columns(2)
            for index, item in enumerate(rbi_items[:40]):
                with rbi_columns[index % 2]:
                    render_html(simple_news_card(item["title"], item["link"], item["source"], item["published"], "RBI update", "reg"))

# =============================================================================
# NEW TAB 2 : MFIN / Industry Performance Data
# =============================================================================
with tab_mfin:
    m = MFIN_LATEST
    render_html(
        f'<div class="mfin-hero"><div class="k">Industry performance · Open-source data</div>'
        f'<h3>Microfinance Industry Dashboard - {html.escape(m["edition"])}</h3>'
        f'<p>Industry data as on <b>{html.escape(m["as_of"])}</b> (released {html.escape(m["released"])}). Primary source: MFIN MicroMeter '
        f'(credit-bureau data from CRIF High Mark covering the whole industry), cross-checked with SIDBI Microfinance Pulse. '
        f'Every figure below carries its source; values marked "derived" are calculated here from published numbers.</p>'
        f'<span class="chip">MFIN MicroMeter</span><span class="chip">SIDBI Microfinance Pulse</span>'
        f'<span class="chip">Lender-wise · Trend · Asset quality · Geography</span></div>'
    )

    fall_from_peak = (m["peak_glp_cr"] - m["glp_cr"]) / m["peak_glp_cr"] * 100
    avg_per_borrower = m["glp_cr"] * 1e7 / (m["borrowers_cr"] * 1e7)
    mfin_metrics = [
        ("Industry GLP", fmt_cr(m["glp_cr"]), f"YoY {m['glp_yoy']:+.1f}% · QoQ {m['glp_qoq']:+.1f}%", "#0F766E"),
        ("Disbursement (qtr)", fmt_cr(m["disb_cr"]), f"YoY {m['disb_yoy']:+.1f}%", "#2563EB"),
        ("PAR 31-180", f"{m['par_31_180']:.1f}%", f"vs {m['par_31_180_prev']:.1f}% a year ago", "#047857"),
        ("PAR 180+", fmt_cr(m["par_180_cr"]), f"~{m['par_180_share']:.0f}% of GLP (legacy stock)", "#DC2626"),
        ("Unique borrowers", f"{m['borrowers_cr']:.1f} Cr", f"vs {m['borrowers_prev_cr']:.1f} Cr a year ago", "#7C3AED"),
        ("Active loans", f"{m['accounts_cr']:.1f} Cr", f"vs {m['accounts_prev_cr']:.1f} Cr a year ago", "#D97706"),
        ("NBFC-MFI funding (qtr)", fmt_cr(m["nbfcmfi_funding_cr"]), f"YoY {m['funding_yoy']:+.1f}% · banks {m['bank_share_of_funding']:.1f}%", "#0E7490"),
        ("Below peak GLP", f"{fall_from_peak:.1f}%", f"vs {fmt_cr(m['peak_glp_cr'])} in {m['peak_label']} (derived)", "#EA580C"),
    ]
    render_html('<div class="metric-grid">' + "".join(metric_card(*item) for item in mfin_metrics) + "</div>")
    render_html(f'<div class="src-note">Sources: {src_links("S3 S4 S5")} · Avg. GLP per unique borrower ≈ ₹{avg_per_borrower:,.0f} (derived, indicative).</div>')

    section_header("Management read-out", "What the latest industry data says", f"As on {m['as_of']}")
    render_html(
        '<div class="readout"><ul>'
        f'<li><b>Book still shrinking YoY, stabilising QoQ:</b> GLP {fmt_cr(m["glp_cr"])} ({m["glp_yoy"]:+.1f}% YoY, {m["glp_qoq"]:+.1f}% QoQ) '
        f'after two quarters of sequential growth; still ~{fall_from_peak:.0f}% below the {m["peak_label"]} peak.</li>'
        f'<li><b>Fresh delinquency normalised:</b> PAR 31-180 at {m["par_31_180"]:.1f}% vs {m["par_31_180_prev"]:.1f}% a year ago and ~6.5% peak (Dec-2024) - '
        'but flat versus June, so improvement has plateaued.</li>'
        f'<li><b>Legacy stock remains:</b> {fmt_cr(m["par_180_cr"])} (~{m["par_180_share"]:.0f}% of GLP) is 180+ DPD - watch write-off and credit-cost guidance.</li>'
        '<li><b>Lender mix shifting to NBFC-MFIs:</b> NBFC-MFIs grew +9.5% YoY to 44.9% share; banks fell -33.4% (partly reclassification to retail, '
        'which RBI requires to be reclassified back within six months - may change reported ratios).</li>'
        f'<li><b>Fewer, larger borrowers:</b> unique borrowers {m["borrowers_cr"]:.1f} Cr vs {m["borrowers_prev_cr"]:.1f} Cr; guardrails (max 3 lenders, ₹2 lakh cap) '
        'are concentrating lending on existing, credit-tested customers.</li>'
        '<li><b>State watch-list:</b> Rajasthan (PAR 31-180 ~2.9%), Madhya Pradesh (~2.3%) and Uttar Pradesh (~1.9%) are the highest among top-15 states.</li>'
        f'</ul><div class="src-note" style="margin:6px 0 0">Sources: {src_links("S3 S4 S5 S8")}</div></div>'
    )

    mf_sub_lender, mf_sub_trend, mf_sub_geo, mf_sub_pulse, mf_sub_src = st.tabs(
        ["🏦 Lender-wise", "📈 Trends", "🗺️ Geography", "🔁 Cross-check: SIDBI Pulse", "🔗 Sources & live updates"]
    )

    with mf_sub_lender:
        section_header("Market structure", "Portfolio & asset quality by lender type", f"As on {m['as_of']}")
        lender_df = pd.DataFrame(MFIN_LENDER_MIX)
        lc_left, lc_right = st.columns([1.1, 1])
        with lc_left:
            st.caption("Share of industry portfolio (%)")
            st.bar_chart(lender_df.set_index("Lender type")["Share %"], color="#0F766E")
        with lc_right:
            st.caption("PAR 31-180 %: now vs a year ago")
            par_compare = lender_df.dropna(subset=["PAR 31-180 %"]).set_index("Lender type")[["PAR 31-180 % (yr ago)", "PAR 31-180 %"]]
            try:
                st.bar_chart(par_compare, color=["#F59E0B", "#0F766E"], stack=False)
            except TypeError:
                st.bar_chart(par_compare, color=["#F59E0B", "#0F766E"])
        st.caption("YoY portfolio growth by lender type (%)")
        st.bar_chart(lender_df.dropna(subset=["YoY %"]).set_index("Lender type")["YoY %"], color="#2563EB")
        st.dataframe(
            lender_df,
            hide_index=True,
            use_container_width=True,
            column_config={
                "Portfolio (₹ Cr)": st.column_config.NumberColumn("Portfolio (₹ Cr)", format="%,d"),
                "Share %": st.column_config.ProgressColumn("Share %", min_value=0, max_value=100, format="%.1f%%"),
                "YoY %": st.column_config.NumberColumn("YoY %", format="%+.1f%%"),
                "PAR 31-180 %": st.column_config.NumberColumn("PAR 31-180 %", format="%.1f%%"),
                "PAR 31-180 % (yr ago)": st.column_config.NumberColumn("PAR 31-180 % (yr ago)", format="%.1f%%"),
            },
        )
        render_html(f'<div class="src-note">Sources: {src_links("S3 S4")}</div>')

    with mf_sub_trend:
        section_header("Cycle view", "Industry trend - peak, stress and recovery", "Published quarter-end points only")
        trend_df = pd.DataFrame(MFIN_TREND)
        trend_df["Quarter end"] = pd.to_datetime(trend_df["Quarter end"])
        trend_idx = trend_df.set_index("Quarter end")
        t1, t2 = st.columns(2)
        with t1:
            st.caption("Gross loan portfolio (₹ Cr)")
            st.bar_chart(trend_idx["GLP (₹ Cr)"].dropna(), color="#0F766E")
        with t2:
            st.caption("PAR 31-180 (%) - stress peak Dec-2024, normalised by 2026")
            st.line_chart(trend_idx["PAR 31-180 %"].dropna(), color="#DC2626")
        t3, t4 = st.columns(2)
        with t3:
            st.caption("Unique borrowers & active loans (Crore)")
            st.line_chart(trend_idx[["Unique borrowers (Cr)", "Active loans (Cr)"]].dropna(how="all"), color=["#7C3AED", "#D97706"])
        with t4:
            st.caption("Quarterly disbursement (₹ Cr)")
            st.bar_chart(trend_idx["Disbursement (₹ Cr)"].dropna(), color="#2563EB")
        trend_show = trend_df.copy()
        trend_show["Quarter end"] = trend_show["Quarter end"].dt.strftime("%d-%b-%Y")
        st.dataframe(trend_show, hide_index=True, use_container_width=True)
        render_html(
            f'<div class="src-note">Blank cells = figure not published in the sources used (not zero). Mar-2025 and Mar-2026 GLP are rounded '
            f'(₹3.75 / ₹3.25 lakh Cr). Sources: {src_links("S2 S3 S4 S5 S7 S8")}</div>'
        )

    with mf_sub_geo:
        section_header("Where the book sits", "Geography & state stress", "MFIN MicroMeter")
        render_html(
            '<div class="fact-grid">' + "".join(
                f'<div class="fact-card"><div class="fl">{html.escape(label)}</div><div class="fv">{html.escape(value)}</div>'
                f'<div class="src-note" style="margin:6px 0 0">Source: {src_links(sid)}</div></div>'
                for label, value, sid in MFIN_GEO_FACTS
            ) + "</div>"
        )
        state_df = pd.DataFrame(MFIN_STATE_STRESS)
        g1, g2 = st.columns([1, 1.2])
        with g1:
            st.caption("Highest PAR 31-180 among top-15 MFI states (Sep-2026)")
            st.bar_chart(state_df.set_index("State")["PAR 31-180 % (Sep-2026)"], color="#DC2626")
        with g2:
            st.dataframe(state_df, hide_index=True, use_container_width=True)
            if portfolio is not None and not portfolio.empty:
                own = portfolio.groupby("State", as_index=False).agg(POS=("POS", "sum"))
                own["Our share %"] = own["POS"] / own["POS"].sum() * 100 if own["POS"].sum() else 0.0
                watch = own[own["State"].str.casefold().isin([s.casefold() for s in state_df["State"]])]
                if not watch.empty:
                    render_html(
                        f'<div class="alert-box"><strong>Our exposure to industry watch-list states:</strong> '
                        f'{watch["Our share %"].sum():.1f}% of uploaded POS ({", ".join(watch["State"])}).</div>'
                    )
                else:
                    render_html('<div class="ok-box">No uploaded portfolio exposure to the industry watch-list states.</div>')
            else:
                st.caption("Tip: upload the optional portfolio file in the sidebar to compare our state exposure with industry stress states.")

    with mf_sub_pulse:
        p = SIDBI_PULSE
        section_header("Second source", f"SIDBI {p['edition']}", f"As of {p['as_of']} · Equifax bureau data")
        render_html(
            '<div class="fact-grid">'
            f'<div class="pulse-card"><div class="pl">Portfolio outstanding</div><div class="pv">{p["pos"]}</div><div class="pn">{p["pos_note"]}</div></div>'
            f'<div class="pulse-card"><div class="pl">Active borrowers</div><div class="pv">{p["borrowers"]}</div><div class="pn">{p["borrowers_note"]}</div></div>'
            f'<div class="pulse-card"><div class="pl">Disbursement (qtr)</div><div class="pv">{p["disb"]}</div><div class="pn">{p["disb_note"]}</div></div>'
            f'<div class="pulse-card"><div class="pl">30+ DPD</div><div class="pv">{p["dpd30"]}</div><div class="pn">{p["dpd30_note"]}</div></div>'
            '</div>'
        )
        compare = pd.DataFrame(
            [
                {"Metric": "Portfolio (₹ lakh Cr)", "MFIN MicroMeter (CRIF)": round(m["glp_cr"] / 100000, 2), "SIDBI Pulse (Equifax)": 3.29},
                {"Metric": "Disbursement in Jul-Sep 2026 (₹ Cr)", "MFIN MicroMeter (CRIF)": m["disb_cr"], "SIDBI Pulse (Equifax)": 58279},
                {"Metric": "Delinquency (%)", "MFIN MicroMeter (CRIF)": m["par_31_180"], "SIDBI Pulse (Equifax)": 1.8},
            ]
        )
        st.dataframe(compare, hide_index=True, use_container_width=True)
        render_html(
            f'<div class="insight"><strong>Why the two sources differ</strong><p>MFIN uses CRIF High Mark bureau data; SIDBI Pulse uses '
            f'Equifax. Coverage, borrower definitions (unique vs active) and delinquency buckets (PAR 31-180 vs 30+ DPD) differ, so '
            f'compare direction of change rather than exact levels. Both show the same picture: modest growth, sharply better asset '
            f'quality, larger ticket sizes. Sources: {src_links("S6 S3")}</p></div>'
        )

    with mf_sub_src:
        section_header("Evidence", "Source register", "Every figure in this tab maps to one of these")
        src_df = pd.DataFrame([{"ID": sid, "Source": name, "Link": url} for sid, (name, url) in MFIN_SOURCES.items()])
        st.dataframe(src_df, hide_index=True, use_container_width=True, column_config={"Link": st.column_config.LinkColumn("Link", display_text="Open ↗")})

        section_header("Where to get more", "Other open-source industry data", "Public, free to access")
        render_html(
            '<div class="fact-grid">' + "".join(
                f'<div class="fact-card"><div class="fl">{html.escape(name)}</div><div class="fv">{html.escape(desc)}</div>'
                f'<div class="src-note" style="margin:6px 0 0"><a href="{safe_url(url)}" target="_blank" rel="noopener noreferrer">Open ↗</a></div></div>'
                for name, desc, url in MFIN_OTHER_SOURCES
            ) + "</div>"
        )

        all_industry = io.StringIO()
        all_industry.write("# Lender mix\n")
        pd.DataFrame(MFIN_LENDER_MIX).to_csv(all_industry, index=False)
        all_industry.write("\n# Trend\n")
        pd.DataFrame(MFIN_TREND).to_csv(all_industry, index=False)
        all_industry.write("\n# State stress\n")
        pd.DataFrame(MFIN_STATE_STRESS).to_csv(all_industry, index=False)
        all_industry.write("\n# Sources\n")
        src_df.to_csv(all_industry, index=False)
        st.download_button(
            "Download industry data with sources (CSV)",
            all_industry.getvalue().encode("utf-8-sig"),
            f"MFIN_Industry_Data_{now:%Y-%m-%d}.csv",
            "text/csv",
        )

        section_header("Live", "Latest industry-data coverage in the media", "MFIN · SIDBI · CRIF · Sa-Dhan · last 45 days")
        try:
            industry_news = fetch_industry_news()
        except Exception:
            industry_news = []
        if not industry_news:
            st.info("No industry-data news received. Check internet / proxy access and press Refresh News.")
        else:
            news_columns = st.columns(2)
            for index, item in enumerate(industry_news):
                with news_columns[index % 2]:
                    render_html(simple_news_card(item["title"], item["link"], item["source"], item["published"], "Industry data", "source"))

with tab_climate:
    section_header("Physical-risk monitoring", "Climate Risk", f"{len(climate_view)} events")
    if not climate_view.empty:
        event_types = climate_view["category"].value_counts()
        chart_col, cards_col = st.columns([0.8, 1.5])
        with chart_col:
            st.bar_chart(event_types, color="#0e7490")
        with cards_col:
            render_cards(climate_view, portfolio, columns=1)
    else:
        st.info("No climate events match the current filters.")

with tab_local:
    section_header(
        "Grassroots signals",
        "Village & Local-Language News",
        f"{len(local_df)} stories · last {LOCAL_LOOKBACK_HOURS}h · {local_df['language'].nunique() if not local_df.empty else 0} languages",
    )
    render_html(
        '<div class="insight"><strong>Small-village and district news from regional-language media - India only</strong>'
        '<p>Microfinance / SHG, loan-recovery harassment, village floods and farmer crop-loss stories in Hindi, Marathi, '
        'Tamil, Telugu, Kannada, Bengali, Odia, Gujarati, Malayalam and Punjabi. Click "Translate to English" on any card. '
        'Red cards contain alert words such as suicide, harassment, threat, flood or death. A story is shown only when it comes '
        'from an Indian publisher or clearly refers to an Indian place / authority; news about other countries is removed.</p></div>'
    )
    if local_df.empty:
        st.info("No local-language stories were received. Check internet / proxy access and press Refresh News.")
    else:
        all_langs = sorted(local_df["language"].unique())
        lc1, lc2, lc3, lc4 = st.columns([1.4, 1.4, 1.4, 0.8])
        chosen_langs = lc1.multiselect("Language", all_langs, default=all_langs, key="local_lang")
        chosen_themes = lc2.multiselect("Theme", LOCAL_THEMES, default=LOCAL_THEMES, key="local_theme")
        local_search = lc3.text_input("Search (any language / script)", key="local_search")
        with lc4:
            st.write("")
            alerts_only = st.toggle("Alerts only", value=False, key="local_alerts")

        local_view = local_df[local_df["language"].isin(chosen_langs) & local_df["theme"].isin(chosen_themes)]
        if alerts_only:
            local_view = local_view[local_view["alert"]]
        if local_search:
            local_view = local_view[(local_view["title"] + " " + local_view["source"]).str.contains(local_search, case=False, regex=False)]

        local_metrics = [
            ("Local stories", len(local_view), "after filters", "#9333ea"),
            ("Alert stories", int(local_view["alert"].sum()), "suicide / harassment / flood", "#dc2626"),
            ("Languages", local_view["language"].nunique(), "regional", "#1f5fa8"),
            ("Sources", local_view["source"].nunique(), "local publications", "#0f9d72"),
        ]
        render_html('<div class="metric-grid">' + "".join(metric_card(*item) for item in local_metrics) + "</div>")

        if not local_view.empty:
            ch1, ch2 = st.columns(2)
            with ch1:
                st.caption("Stories by language")
                st.bar_chart(local_view["language"].value_counts(), color="#9333ea")
            with ch2:
                st.caption("Stories by theme")
                st.bar_chart(local_view["theme"].value_counts(), color="#0e7490")

            local_sorted = local_view.sort_values(["alert", "published"], ascending=[False, False]).head(150)
            card_columns = st.columns(2)
            for index, row in enumerate(local_sorted.itertuples(index=False)):
                with card_columns[index % 2]:
                    render_html(local_card(row))

            local_export = local_view[["published", "language", "theme", "alert", "source", "title", "link"]].copy()
            local_export["published"] = local_export["published"].dt.strftime("%Y-%m-%d %H:%M IST")
            st.download_button(
                "Download local news (CSV)",
                local_export.to_csv(index=False).encode("utf-8-sig"),
                f"Local_Village_News_{now:%Y-%m-%d}.csv",
                "text/csv",
            )
        else:
            st.info("No local stories match the current filters.")

with tab_live:
    section_header("Broadcast monitor", "Live TV & Headlines", f"{len(live_df)} India headlines · last {LIVE_LOOKBACK_HOURS}h")
    render_html(
        '<div class="insight"><strong>Live streams and latest India headlines from big news channels</strong>'
        '<p>Watch official YouTube live streams of Indian news channels and track the newest India headlines from NDTV, '
        'India Today, Aaj Tak, Times of India, Hindustan Times, The Hindu, Indian Express, News18, ABP, Zee News, Republic and more. '
        'Headlines about other countries are removed. Red cards are breaking news from the last 60 minutes.</p></div>'
    )

    st.markdown("##### 📺 Live channels")
    channel_names = list(LIVE_TV_CHANNELS.keys())
    picked_channels = st.multiselect(
        "Channels to watch", channel_names, default=channel_names[:4], key="live_channels",
        help="Streams are muted by default - press play / unmute on the player. The page auto-refreshes every 5 minutes, which restarts the players.",
    )
    if picked_channels:
        tv_columns = st.columns(2)
        for index, channel in enumerate(picked_channels):
            channel_id = LIVE_TV_CHANNELS[channel]
            youtube_page = f"https://www.youtube.com/channel/{channel_id}/live"
            with tv_columns[index % 2]:
                render_html(
                    f'<div class="tv-card"><div class="tv-head"><span>{html.escape(channel)}</span>'
                    f'<span><span class="on">● LIVE</span> &nbsp;<a href="{youtube_page}" target="_blank" rel="noopener noreferrer">Open on YouTube ↗</a></span></div></div>'
                )
                embed_url = f"https://www.youtube.com/embed/live_stream?channel={channel_id}&mute=1&autoplay=0"
                if hasattr(st, "iframe"):
                    st.iframe(embed_url, height=300)
                else:
                    components.iframe(embed_url, height=300)
    else:
        st.info("Select one or more channels to watch.")

    st.markdown("##### 🗞️ Latest India headlines")
    if live_df.empty:
        st.info("No channel headlines were received. Check internet / proxy access and press Refresh News.")
    else:
        live_channels = sorted(live_df["source"].unique())
        hc1, hc2, hc3 = st.columns([1.6, 1.4, 1])
        chosen_live = hc1.multiselect("Channel / publisher", live_channels, default=live_channels, key="live_src")
        live_search = hc2.text_input("Search headlines", key="live_search", placeholder="state, leader, event...")
        live_hours = hc3.select_slider("Window", options=[1, 3, 6, 12, 24], value=24, key="live_hours", format_func=lambda value: f"Last {value}h")

        live_view = live_df[
            live_df["source"].isin(chosen_live)
            & (live_df["published"] >= pd.Timestamp(now - timedelta(hours=live_hours)))
        ]
        if live_search:
            live_view = live_view[(live_view["title"] + " " + live_view["summary"]).str.contains(live_search, case=False, regex=False)]
        live_view = live_view.sort_values("published", ascending=False)

        breaking_count = int((live_view["published"] >= pd.Timestamp(now - timedelta(minutes=60))).sum())
        live_metrics = [
            ("Headlines", len(live_view), "after filters", "#1f5fa8"),
            ("Breaking", breaking_count, "last 60 min", "#dc2626"),
            ("Channels", live_view["source"].nunique(), "publishers", "#0f9d72"),
            ("States", len({s for values in live_view["states"] for s in values}), "mentioned", "#d97706"),
        ]
        render_html('<div class="metric-grid">' + "".join(metric_card(*item) for item in live_metrics) + "</div>")

        if not live_view.empty:
            left_live, right_live = st.columns([2.2, 1])
            with right_live:
                st.caption("Headlines by channel")
                st.bar_chart(live_view["source"].value_counts(), color="#1f5fa8")
            with left_live:
                live_columns = st.columns(2)
                for index, row in enumerate(live_view.head(120).itertuples(index=False)):
                    with live_columns[index % 2]:
                        render_html(live_card(row, now))
            live_export = live_view[["published", "source", "title", "link"]].copy()
            live_export["published"] = live_export["published"].dt.strftime("%Y-%m-%d %H:%M IST")
            st.download_button(
                "Download headlines (CSV)",
                live_export.to_csv(index=False).encode("utf-8-sig"),
                f"India_Live_Headlines_{now:%Y-%m-%d_%H%M}.csv",
                "text/csv",
            )
        else:
            st.info("No headlines match the current filters.")

with tab_geo:
    section_header("Location intelligence", "Geography Early Warning", f"{len(state_names)} states mentioned")
    geo_rows: list[dict[str, Any]] = []
    for state in state_names:
        state_frame = filtered[filtered["states"].apply(lambda values, target=state: target in values)]
        row_data: dict[str, Any] = {
            "State": state,
            "Events": len(state_frame),
            "Critical / High": int(state_frame["severity"].isin(["Critical", "High"]).sum()),
            "Max score": int(state_frame["risk_score"].max()),
            "Latest": state_frame["published"].max(),
        }
        if portfolio is not None:
            exposure = portfolio[portfolio["State"].str.casefold() == state.casefold()]
            row_data.update(
                {
                    "Portfolio POS": float(exposure["POS"].sum()),
                    "Branches": int(exposure["Branch"].replace("", pd.NA).nunique()),
                    "Customers": int(exposure["Customers"].sum()),
                }
            )
        geo_rows.append(row_data)
    geo = pd.DataFrame(geo_rows)
    if geo.empty:
        st.info("No state-level mentions in the selected view.")
    else:
        geo = geo.sort_values(["Max score", "Events"], ascending=False)
        formats: dict[str, Any] = {"Latest": st.column_config.DatetimeColumn("Latest", format="DD-MMM HH:mm")}
        if "Portfolio POS" in geo.columns:
            formats["Portfolio POS"] = st.column_config.NumberColumn("Portfolio POS", format="₹ %.2f")
        st.dataframe(geo, hide_index=True, use_container_width=True, column_config=formats)
        st.bar_chart(geo.set_index("State")["Events"], color="#0f9d72")

with tab_high:
    section_header("Escalation queue", "Critical and High Risk", f"{len(high_view)} events")
    render_cards(high_view, portfolio, columns=2)

with tab_trends:
    section_header("Early-warning movement", "Risk Trends", f"Rolling {ARCHIVE_DAYS}-day archive")
    archive = load_archive(ARCHIVE_DAYS)
    if archive.empty:
        st.info("Trend history will appear after the archive has accumulated data.")
    else:
        daily = archive.assign(Date=archive["published"].dt.date).groupby("Date").agg(Events=("event_id", "count"), Average_Risk=("risk_score", "mean"), High_Risk=("severity", lambda values: values.isin(["Critical", "High"]).sum()))
        col_a, col_b = st.columns(2)
        with col_a:
            st.caption("Daily event volume")
            st.line_chart(daily[["Events", "High_Risk"]], color=["#1f5fa8", "#dc2626"])
        with col_b:
            st.caption("Average risk score")
            st.line_chart(daily[["Average_Risk"]], color="#d97706")

        theme_rows = []
        for theme, pattern in THEME_PATTERNS.items():
            today_mask = filtered["title"].str.contains(pattern, case=False, regex=True) | filtered["summary"].str.contains(pattern, case=False, regex=True)
            seven_cutoff = pd.Timestamp(now - timedelta(days=7))
            archive_text = archive["title"].fillna("")
            seven_count = int(((archive["published"] >= seven_cutoff) & archive_text.str.contains(pattern, case=False, regex=True)).sum())
            theme_rows.append({"Theme": theme, "Current view": int(today_mask.sum()), "Last 7 days": seven_count})
        st.dataframe(pd.DataFrame(theme_rows), hide_index=True, use_container_width=True)

        recent_cutoff = pd.Timestamp(now - timedelta(hours=6))
        previous_cutoff = pd.Timestamp(now - timedelta(hours=12))
        velocity_rows = []
        for company in COMPANY_PATTERNS:
            company_mask = archive["companies"].apply(lambda values, name=company: name in values)
            current_count = int((company_mask & (archive["published"] >= recent_cutoff)).sum())
            previous_count = int((company_mask & (archive["published"] >= previous_cutoff) & (archive["published"] < recent_cutoff)).sum())
            if current_count or previous_count:
                velocity = ((current_count - previous_count) / previous_count * 100) if previous_count else (100.0 if current_count else 0.0)
                velocity_rows.append({"Company": company, "Last 6h": current_count, "Previous 6h": previous_count, "Velocity %": velocity})
        if velocity_rows:
            st.caption("Company news velocity")
            st.dataframe(pd.DataFrame(velocity_rows).sort_values("Velocity %", ascending=False), hide_index=True, use_container_width=True, column_config={"Velocity %": st.column_config.NumberColumn("Velocity %", format="%+.0f%%")})

with tab_market:
    section_header("Listed-entity monitor", "Market Watch", "Yahoo Finance delayed market data")
    if market:
        market_frame = pd.DataFrame(market)
        anomaly_count = int(market_frame["Alert"].isin(["High", "Watch"]).sum())
        if anomaly_count:
            render_html(f'<div class="alert-box"><strong>{anomaly_count} market anomaly signal(s)</strong> based on absolute daily move thresholds of 3% and 5%.</div>')
        st.dataframe(
            getattr(market_frame.style, "map", None) and market_frame.style.map(lambda value: "color:#b91c1c;font-weight:700" if isinstance(value, (int, float)) and value < 0 else "color:#047857;font-weight:700" if isinstance(value, (int, float)) and value > 0 else "", subset=["Change", "Change %", "5D %"]).format({"LTP": "{:,.2f}", "Change": "{:+,.2f}", "Change %": "{:+.2f}%", "5D %": "{:+.2f}%"}) or market_frame.style.applymap(lambda value: "color:#b91c1c;font-weight:700" if isinstance(value, (int, float)) and value < 0 else "color:#047857;font-weight:700" if isinstance(value, (int, float)) and value > 0 else "", subset=["Change", "Change %", "5D %"]).format({"LTP": "{:,.2f}", "Change": "{:+,.2f}", "Change %": "{:+.2f}%", "5D %": "{:+.2f}%"}),
            hide_index=True,
            use_container_width=True,
        )
    else:
        st.warning("Market feed is currently unavailable.")

with tab_archive:
    archive = load_archive(ARCHIVE_DAYS)
    section_header("Persistent evidence", "30-Day News Archive", f"{len(archive)} stored events")
    if archive.empty:
        st.info("No archived items yet.")
    else:
        archive_display = archive[["published", "severity", "risk_score", "stream", "category", "source", "title", "link"]].copy()
        st.dataframe(
            archive_display,
            hide_index=True,
            use_container_width=True,
            column_config={
                "published": st.column_config.DatetimeColumn("Published", format="DD-MMM-YYYY HH:mm"),
                "link": st.column_config.LinkColumn("Article", display_text="Open"),
                "risk_score": st.column_config.ProgressColumn("Risk score", min_value=0, max_value=100, format="%d"),
            },
        )

with tab_export:
    section_header("Management output", "Export Current View", f"{len(filtered)} events")
    export = export_frame(filtered)
    csv_bytes = export.to_csv(index=False).encode("utf-8-sig")
    excel_bytes = to_excel_bytes(export)
    html_bytes = export.to_html(index=False, escape=True).encode("utf-8")
    pdf_bytes = to_pdf_bytes(filtered, now)
    download_columns = st.columns(4)
    with download_columns[0]:
        st.download_button("Download CSV", csv_bytes, f"Risk_Daily_News_{now:%Y-%m-%d}.csv", "text/csv", use_container_width=True)
    with download_columns[1]:
        if excel_bytes:
            st.download_button("Download Excel", excel_bytes, f"Risk_Daily_News_{now:%Y-%m-%d}.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", use_container_width=True)
        else:
            st.button("Excel unavailable", disabled=True, use_container_width=True)
    with download_columns[2]:
        st.download_button("Download HTML", html_bytes, f"Risk_Daily_News_{now:%Y-%m-%d}.html", "text/html", use_container_width=True)
    with download_columns[3]:
        if pdf_bytes:
            st.download_button("Download PDF", pdf_bytes, f"Risk_Daily_News_{now:%Y-%m-%d}.pdf", "application/pdf", use_container_width=True)
        else:
            st.button("PDF unavailable", disabled=True, use_container_width=True)

    st.caption("Exports contain the current filter selection. Excel requires openpyxl; PDF requires reportlab.")
    st.dataframe(
        export,
        hide_index=True,
        use_container_width=True,
        column_config={"link": st.column_config.LinkColumn("Article", display_text="Open")},
    )

# -----------------------------------------------------------------------------
# Footer
# -----------------------------------------------------------------------------
tracked = " · ".join(MARKET_SYMBOLS.keys())
render_html(
    f'<div class="footer"><b>Developed by Faiz Khan</b><div class="small">Risk Daily News · Microfinance, JLG/SHG, NBFC, regulatory, climate-risk, village-level and live-channel monitoring for India</div>'
    f'<div class="small"><b>Tracked companies / index:</b> {html.escape(tracked)}</div>'
    f'<div class="small">India-only coverage: stories about other countries with no India link are excluded. Bank-only news is excluded; mixed bank/NBFC developments are retained. '
    f'Risk scores and tags are rules-based and should be verified against the original source before action.</div></div>'
)

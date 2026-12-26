"""NSE and BSE corporate announcements: fetch, keep the price-moving ones.

Both sources are public and need no login:
- NSE: the JSON feed behind nseindia.com's corporate announcements page.
- BSE: bseindia.com's announcements RSS.
Most filings are paperwork (trading-window notices, meeting dates, analyst
meets), so only material categories and wording get through.
"""
from __future__ import annotations

import calendar
import hashlib
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

import httpx

IST = timezone(timedelta(hours=5, minutes=30))
NSE_URL = "https://www.nseindia.com/api/corporate-announcements?index=equities"
BSE_RSS = "https://www.bseindia.com/data/xml/announcements.xml"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                         "(KHTML, like Gecko) Chrome/128.0 Safari/537.36",
           "Accept": "application/json, application/xml"}

# NSE categories that can move a price on their own.
MATERIAL = {
    "Bagging/Receiving of orders/contracts", "Awarding of order(s)/contract(s)",
    "Acquisition", "Outcome of Board Meeting",
    "Commencement of commercial production/operations", "Capacity addition",
    "Action(s) initiated or orders passed", "Action(s) taken or orders passed",
    "Pendency of Litigation(s)/dispute(s) or the outcome impacting the Company",
    "Agreements", "Disclosure of material issue", "Strikes/Lockouts/Disturbances",
    "Corporate Insolvency Resolution Process", "Demerger", "Amalgamation/Merger",
    "Scheme of Arrangement", "Buyback", "Bonus",
    "Adoption of new line(s) of business", "Rumour Verification - Regulation 30(11)",
    "News Verification", "Fund Raising",
    "Granting/withdrawal/surrender/cancellation/suspension of key licenses/ regulatory approvals",
    "Spurt in Volume", "Price movement", "Suspension of Trading",
}
MIXED = {"Updates", "General Updates", "Press Release"}   # kept only with a KEEP word
KEEP = re.compile(
    r"\border|contract|\bL-?1\b|bidder|acqui|agreement|\bMoU\b|memorandum of "
    r"understanding|joint venture|approv|USFDA|\bFDA\b|warning letter|penalt|"
    r"\bfire\b|accident|shut ?down|clarif|fund ?rais|bonus|buy-?back|"
    r"merger|demerger|divest|slump sale|insolvency|default|fraud|search and "
    r"seizure|capacity|commissioned|commercial production|launch", re.IGNORECASE)
JUNK = re.compile(
    r"insider trading|\bSAST\b|takeovers?\)? regulations|investor meet|"
    r"analyst|conference|con\. ?call|annual general|\bAGM\b|newspaper|"
    r"transfer requests|trading window|postal ballot|proxy advisory|"
    r"auditor|share certificate|record date|e-?voting|scrutini|new branch|"
    r"tax deduction|non-credit|unclaimed|\bIEPF\b|notice to (equity )?share|"
    r"prior intimation|reclassification", re.IGNORECASE)
BSE_JUNK = re.compile(
    r"meeting of the Board of Directors of the Company is scheduled|not holding Bo(ar)?d Meeting|"
    r"clarification (?:letter )?(?:on|regarding) (?:the )?(?:increase|volume|movement)|"
    r"Daily Report pursuant to Regulation 18|Code of Practices and Procedures", re.IGNORECASE)


def nse_wanted(item: dict) -> bool:
    desc = str(item.get("desc") or "").strip()
    text = str(item.get("attchmntText") or "")
    if desc in MATERIAL:
        return not JUNK.search(text)
    return desc in MIXED and bool(KEEP.search(text)) and not JUNK.search(text)


def bse_wanted(desc: str) -> bool:
    """The RSS has no category, so the wording decides."""
    return bool(KEEP.search(desc)) and not JUNK.search(desc) and not BSE_JUNK.search(desc)


def nse_items(raw: list) -> list[dict]:
    """NSE JSON -> [{uid, exchange, symbol, ts, text, link}] for wanted filings."""
    out = []
    for it in raw:
        sym = str(it.get("symbol") or "")
        try:
            ts = datetime.strptime(it["an_dt"], "%d-%b-%Y %H:%M:%S").replace(tzinfo=IST).timestamp()
        except (KeyError, TypeError, ValueError):
            continue
        if not sym or not it.get("seq_id") or not nse_wanted(it):
            continue
        body = " ".join(str(it.get("attchmntText") or "").split())
        if body.upper().startswith(f"{sym}:"):
            body = body[len(sym) + 1:].lstrip()
        out.append({"uid": f"nse:{it['seq_id']}", "exchange": "NSE", "symbol": sym, "ts": ts,
                    "text": body, "link": str(it.get("attchmntFile") or "").strip(),
                    "category": str(it.get("desc") or "")})
    return out


def bse_items(xml: bytes) -> list[dict]:
    """BSE RSS -> [{uid, exchange, code, ts, text, link}] for wanted filings."""
    out = []
    for it in ET.fromstring(xml.decode("utf-8-sig")).findall("./channel/item"):
        try:
            ts = calendar.timegm(time.strptime((it.findtext("pubDate") or "").strip(),
                                               "%d-%b-%Y %H:%M:%S")) - 19800
        except ValueError:
            continue
        desc = " ".join((it.findtext("description") or "").split())
        link = (it.findtext("link") or "").strip()
        code = (it.findtext("scripcode") or "").strip()
        if not code or not bse_wanted(desc):
            continue
        uid = "bse:" + hashlib.sha1((link or f"{code}{ts}{desc}").encode()).hexdigest()[:20]
        out.append({"uid": uid, "exchange": "BSE", "code": code, "ts": ts, "text": desc,
                    "link": link, "category": ""})
    return out


class Feeds:
    def __init__(self) -> None:
        self.http = httpx.Client(headers=HEADERS, timeout=30.0, follow_redirects=True)

    def nse(self) -> list[dict]:
        # A unique parameter per request: the plain URL is served from a stale cache.
        r = self.http.get(f"{NSE_URL}&_={time.time_ns()}")
        r.raise_for_status()
        got = r.json()
        return nse_items(got if isinstance(got, list) else [])

    def bse(self) -> list[dict]:
        r = self.http.get(f"{BSE_RSS}?_={time.time_ns()}")
        r.raise_for_status()
        return bse_items(r.content)

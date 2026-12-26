"""Dhan: the stock list (public, no key) and prices (needs your own API key).

Without DHAN_CLIENT_ID and DHAN_ACCESS_TOKEN the bot still posts every
announcement, but with no price line and no reaction chart.
"""
from __future__ import annotations

import csv
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

IST = timezone(timedelta(hours=5, minutes=30))
BASE = "https://api.dhan.co/v2"
MASTER = "https://images.dhan.co/api-data/api-scrip-master-detailed.csv"
NIFTY = ("13", "IDX_I", "INDEX")


def is_share(isin: str) -> bool:
    """Company equity shares are INE + issuer + '01' (funds are INF..., bonds another code)."""
    return isin.startswith("INE") and isin[7:9] == "01"


def build_scrips(path: Path) -> None:
    """Dhan's scrip master (~35 MB, streamed) -> a small CSV:
    exchange, security_id, symbol, name, nse_symbol."""
    tmp = path.with_suffix(".tmp")
    with httpx.stream("GET", MASTER, timeout=120) as r, tmp.open("wb") as f:
        r.raise_for_status()
        for chunk in r.iter_bytes():
            f.write(chunk)
    bse, nse = {}, {}
    with tmp.open(encoding="utf-8", newline="") as f:
        for x in csv.DictReader(f):
            if x["SEGMENT"] != "E" or x["INSTRUMENT"] != "EQUITY" or not is_share(x["ISIN"]):
                continue
            row = (x["SECURITY_ID"], x["UNDERLYING_SYMBOL"], x["DISPLAY_NAME"])
            (bse if x["EXCH_ID"] == "BSE" else nse if x["EXCH_ID"] == "NSE" else {})[x["ISIN"]] = row
    tmp.unlink()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["exchange", "security_id", "symbol", "name", "nse_symbol"])
        for isin, (sid, sym, name) in nse.items():
            w.writerow(["NSE", sid, sym, name, sym])
        for isin, (sid, sym, name) in bse.items():
            w.writerow(["BSE", sid, sym, name, nse.get(isin, ("", "", ""))[1]])


class Scrips:
    """NSE symbol -> (security id, name); BSE code -> (symbol, name, NSE symbol)."""

    def __init__(self, path: Path) -> None:
        if not path.exists() or time.time() - path.stat().st_mtime > 7 * 86400:
            build_scrips(path)
        self.nse, self.bse = {}, {}
        with path.open(encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                if r["exchange"] == "NSE":
                    self.nse[r["symbol"]] = (r["security_id"], r["name"])
                else:
                    self.bse[r["security_id"]] = (r["symbol"], r["name"], r["nse_symbol"])


class Dhan:
    def __init__(self, client_id: str, token: str) -> None:
        self.on = bool(client_id and token)
        self.http = httpx.Client(base_url=BASE, timeout=15.0, headers={
            "access-token": token, "client-id": client_id, "Content-Type": "application/json"})
        self._last = 0.0

    def _post(self, path: str, body: dict):
        """One paced call (Dhan rate-limits market data hard); None on any failure."""
        if not self.on:
            return None
        for attempt in range(3):
            time.sleep(max(0.0, 1.1 - (time.time() - self._last)))
            self._last = time.time()
            try:
                r = self.http.post(path, json=body)
            except httpx.HTTPError:
                return None
            if r.status_code == 429:
                time.sleep(2 ** attempt)
                continue
            return r.json() if r.status_code == 200 else None
        return None

    def quote(self, security_id: str, segment: str = "NSE_EQ") -> tuple[float, float] | None:
        """(last price, previous close), or None. Never a made-up price."""
        got = self._post("/marketfeed/ohlc", {segment: [int(security_id)]})
        node = ((got or {}).get("data") or {}).get(segment, {}).get(str(security_id)) or {}
        try:
            return float(node["last_price"]), float((node.get("ohlc") or {})["close"])
        except (KeyError, TypeError, ValueError):
            return None

    def bars(self, security_id: str, segment: str, instrument: str, day: datetime) -> list[tuple]:
        """That day's 1-minute bars [(ts, open, high, low, close, volume)]."""
        d = day.astimezone(IST)
        got = self._post("/charts/intraday", {
            "securityId": str(security_id), "exchangeSegment": segment, "instrument": instrument,
            "interval": "1", "oi": False,
            # Dhan leaves out the bar stamped exactly at fromDate, so ask from a second earlier.
            "fromDate": d.strftime("%Y-%m-%d 09:14:59"),
            "toDate": (d + timedelta(days=1)).strftime("%Y-%m-%d 09:15:00")})
        if not isinstance(got, dict):
            return []
        ts = got.get("timestamp") or []
        cols = [got.get(k) or [] for k in ("open", "high", "low", "close", "volume")]
        n = min([len(ts)] + [len(c) for c in cols])
        return [(float(ts[i]), *(float(c[i]) for c in cols)) for i in range(n)]

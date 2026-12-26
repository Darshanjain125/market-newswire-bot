"""The loop: poll NSE and BSE, post each new announcement, then reply with the
stock's reaction chart CHART_DELAY_MINS later. Run: python -m newswire.bot"""
from __future__ import annotations

import logging
import os
import sqlite3
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx
from dotenv import load_dotenv

from newswire.dhan import NIFTY, Dhan, Scrips
from newswire.feeds import Feeds
from newswire.post import caption, chart_png, in_session, news_post, pct_points, price_line

log = logging.getLogger("newswire")
MAX_AGE = 600               # older than this when first seen = history, not news
SAME_EVENT_SECS = 3600      # the other exchange filed the same stock within this = same event
SCHEMA = """CREATE TABLE IF NOT EXISTS posts(
  uid TEXT PRIMARY KEY, symbol TEXT, segment TEXT, security_id TEXT, ts REAL,
  text TEXT, message_id INTEGER, chart TEXT)"""


class Telegram:
    def __init__(self, token: str, chat: str) -> None:
        self.url, self.chat = f"https://api.telegram.org/bot{token}", chat
        self.http = httpx.Client(timeout=30.0)

    def _call(self, method: str, **kw) -> int | None:
        """message_id, or None. Waits out Telegram's flood control (429 retry_after)."""
        for _ in range(3):
            try:
                r = self.http.post(f"{self.url}/{method}", **kw).json()
            except (httpx.HTTPError, ValueError):
                return None
            if r.get("ok"):
                return r["result"]["message_id"]
            wait = (r.get("parameters") or {}).get("retry_after")
            if not wait:
                log.warning("telegram %s: %s", method, r.get("description"))
                return None
            time.sleep(min(wait, 300))
        return None

    def send(self, text: str) -> int | None:
        return self._call("sendMessage", data={"chat_id": self.chat, "text": text,
                                               "disable_web_page_preview": True})

    def photo(self, png: bytes, text: str, reply_to: int | None) -> int | None:
        data = {"chat_id": self.chat, "caption": text}
        if reply_to:
            data["reply_to_message_id"] = reply_to
        return self._call("sendPhoto", data=data, files={"photo": ("chart.png", png, "image/png")})


class NewsWire:
    def __init__(self, tg: Telegram, dhan: Dhan, scrips: Scrips, db: sqlite3.Connection,
                 feeds: Feeds | None = None, delay_mins: float = 90) -> None:
        self.tg, self.dhan, self.scrips, self.db = tg, dhan, scrips, db
        self.feeds, self.delay = feeds, delay_mins
        db.execute(SCHEMA)

    def resolve(self, it: dict) -> tuple[str, str, str, str, bool] | None:
        """(symbol, name, segment, security id, NSE-listed) or None for funds/bonds/unknown."""
        if it["exchange"] == "NSE":
            sid, name = self.scrips.nse.get(it["symbol"], ("", ""))
            return (it["symbol"], name, "NSE_EQ", sid, True) if sid else None
        bse = self.scrips.bse.get(it["code"])
        if not bse:
            return None
        sym, name, nse_sym = bse
        if nse_sym in self.scrips.nse:          # NSE-listed: price and chart it from NSE
            return nse_sym, self.scrips.nse[nse_sym][1] or name, "NSE_EQ", self.scrips.nse[nse_sym][0], True
        return sym, name, "BSE_EQ", it["code"], False

    def handle(self, it: dict, now: float) -> bool:
        if now - it["ts"] > MAX_AGE or self.db.execute("SELECT 1 FROM posts WHERE uid=?", (it["uid"],)).fetchone():
            return False
        r = self.resolve(it)
        if not r:
            return False
        sym, name, seg, sid, nse_listed = r
        dup = self.db.execute("SELECT 1 FROM posts WHERE symbol=? AND message_id IS NOT NULL AND ABS(ts-?)<=?",
                              (sym, it["ts"], SAME_EVENT_SECS)).fetchone()
        mid = None
        if not dup:                             # whichever exchange files first wins
            price = price_line(self.dhan.quote(sid, seg), in_session(now))
            mid = self.tg.send(news_post(it, sym, name, nse_listed, price))
            if mid is None:
                return False                    # channel unreachable: retried on the next poll
        chart = "WAIT" if mid and self.dhan.on and in_session(it["ts"]) else "NONE"
        self.db.execute("INSERT INTO posts VALUES(?,?,?,?,?,?,?,?)",
                        (it["uid"], sym, seg, sid, it["ts"], it["text"], mid, chart))
        self.db.commit()
        return mid is not None

    def charts(self, now: float) -> int:
        """One due chart per call (Dhan's rate limit)."""
        row = self.db.execute("SELECT uid, symbol, segment, security_id, ts, text, message_id FROM posts "
                              "WHERE chart='WAIT' AND ts<=? ORDER BY ts LIMIT 1",
                              (now - 60 * self.delay,)).fetchone()
        if not row:
            return 0
        uid, sym, seg, sid, t, text, mid = row
        day = datetime.fromtimestamp(t, UTC)
        price = pct_points(self.dhan.bars(sid, seg, "EQUITY", day), t, now)
        state = "NO_DATA"
        if len(price) >= 10:
            nifty = pct_points(self.dhan.bars(*NIFTY, day), t, now)
            ok = self.tg.photo(chart_png(sym, t, price, nifty), caption(sym, t, price, nifty, text), mid)
            state = "SENT" if ok else "FAILED"
        self.db.execute("UPDATE posts SET chart=? WHERE uid=?", (state, uid))
        self.db.commit()
        return int(state == "SENT")

    def step(self, now: float | None = None) -> int:
        now = time.time() if now is None else now
        n = 0
        for name in ("nse", "bse"):
            try:
                items = getattr(self.feeds, name)()
            except Exception as exc:            # noqa: BLE001 - one feed down must not stop the other
                log.warning("%s feed: %s", name, str(exc)[:160])
                continue
            n += sum(self.handle(it, now) for it in sorted(items, key=lambda x: x["ts"]))
        return n + self.charts(now)


def main() -> None:
    load_dotenv()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    data = Path(os.getenv("DATA_DIR", "data"))
    data.mkdir(exist_ok=True)
    tg = Telegram(os.environ["TELEGRAM_BOT_TOKEN"], os.environ["TELEGRAM_CHANNEL"])
    dhan = Dhan(os.getenv("DHAN_CLIENT_ID", ""), os.getenv("DHAN_ACCESS_TOKEN", ""))
    if not dhan.on:
        log.warning("No Dhan API key: posts will have no price and no reaction chart.")
    wire = NewsWire(tg, dhan, Scrips(data / "scrips.csv"), sqlite3.connect(data / "newswire.db"),
                    Feeds(), float(os.getenv("CHART_DELAY_MINS", "90")))
    every = float(os.getenv("POLL_SECS", "20"))
    while True:
        try:
            n = wire.step()
            if n:
                log.info("posted %d", n)
        except Exception:
            log.exception("step failed")
        time.sleep(every)


if __name__ == "__main__":
    main()

"""What goes to the channel: the announcement post, and later the reaction chart."""
from __future__ import annotations

import io
import re
from datetime import datetime, timedelta, timezone
from datetime import time as dtime
from urllib.parse import quote

IST = timezone(timedelta(hours=5, minutes=30))
DISCLAIMER = "Information only, not investment advice."
CAPTION_MAX = 1024          # Telegram's limit for a photo caption


def hms(ts: float) -> str:
    return datetime.fromtimestamp(ts, IST).strftime("%d %b %Y %H:%M:%S IST")


def in_session(ts: float) -> bool:
    """Inside NSE's normal equity session (Mon-Fri 09:15-15:30 IST)?"""
    # ponytail: exchange holidays are not listed; a holiday post just gets no chart (no bars).
    d = datetime.fromtimestamp(ts, IST)
    return d.weekday() < 5 and dtime(9, 15) <= d.time() < dtime(15, 30)


def price_line(q: tuple[float, float] | None, live: bool) -> str:
    """'Price ₹369.85 (+1.20% today)', or '' without a quote (no Dhan key)."""
    if not q:
        return ""
    ltp, prev = q
    return f"{'Price' if live else 'Last price'} ₹{ltp:,.2f}" + (
        f" ({(ltp / prev - 1) * 100:+.2f}% today)" if prev else "") + "\n"


def tag(symbol: str) -> str:
    return "#" + re.sub(r"[^A-Za-z0-9_]", "", symbol)


def news_post(item: dict, symbol: str, name: str, nse_listed: bool, price: str = "") -> str:
    """The announcement, quoted as filed, with its source, time and links."""
    head = f"{symbol} · {name or symbol}" + ("" if nse_listed else " (BSE)")
    links = f"Filing (PDF): {item['link']}\n" if item.get("link") else ""
    if nse_listed:
        links += f"NSE quote: https://www.nseindia.com/get-quotes/equity?symbol={quote(symbol)}\n"
    cat = f" ({item['category']})" if item.get("category") else ""
    body = re.sub(r"\s*https?://\S+", "", item["text"]).strip()
    return (f"{head}\n{price}{body}\n\nSource: {item['exchange']} filing{cat} · {hms(item['ts'])}\n"
            f"{links}{tag(symbol)}\n{DISCLAIMER}")


def pct_points(bars: list, t: float, now_ts: float) -> list[tuple[float, float]]:
    """[(minutes from the news, % from the last close before it)] for completed
    1-minute bars from 30 min before to 60 min after."""
    done = [b for b in bars if b[0] + 60 <= now_ts and t - 31 * 60 <= b[0] <= t + 60 * 60]
    ref = next((b[4] for b in reversed(done) if b[0] + 60 <= t), None)
    return [((b[0] + 60 - t) / 60, (b[4] / ref - 1) * 100) for b in done] if ref else []


def at(points: list, minute: float):
    return next((v for m, v in points if minute <= m <= minute + 2), None)


def chart_png(symbol: str, t: float, price: list, nifty: list) -> bytes:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, a = plt.subplots(figsize=(10, 5), dpi=110)
    a.plot(*zip(*price), color="#1f6feb", lw=2, label=f"{symbol} %")
    if nifty:
        a.plot(*zip(*nifty), color="#8b949e", lw=1.4, ls="--", label="Nifty 50 %")
    a.axvline(0, color="#d29922", lw=1.2)
    a.axhline(0, color="#c9d1d9", lw=0.8)
    a.axvspan(0, 30, color="#d29922", alpha=0.06)
    a.grid(alpha=0.25)
    a.set_xlim(-30, 60)
    a.set_xlabel("minutes from the announcement")
    a.set_ylabel("% from last price before it")
    a.legend(loc="best", frameon=False)
    a.set_title(f"{symbol} - price around the announcement at "
                f"{datetime.fromtimestamp(t, IST).strftime('%H:%M IST, %d %b %Y')}", loc="left", fontsize=12)
    fig.text(0.01, 0.01, "Data: Dhan 1-minute bars. Timing shows correlation, not cause.",
             fontsize=8, color="#57606a")
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    buf = io.BytesIO()
    fig.savefig(buf, format="png")
    plt.close(fig)
    return buf.getvalue()


def caption(symbol: str, t: float, price: list, nifty: list, news: str = "") -> str:
    def p(v):
        return "n/a" if v is None else f"{v:+.2f}%"
    after = [v for m, v in price if 0 < m <= 30]
    head = f"{symbol}: how the stock reacted to the announcement of {hms(t)}"
    lines = [f"Stock  15 min {p(at(price, 15))}  30 min {p(at(price, 30))}  60 min {p(at(price, 60))}",
             f"Range in 30 min: high {p(max(after) if after else None)}, low {p(min(after) if after else None)}",
             f"Nifty 50  30 min {p(at(nifty, 30))}", "",
             "Other factors may also have moved the price: this shows timing, not cause.", DISCLAIMER]
    text = head + "\n" + "\n".join(lines)
    room = CAPTION_MAX - len(text) - len("\n\nThe news: \n")
    if news and room > 40:
        news = news if len(news) <= room else news[:room - 1].rstrip() + "…"
        text = f"{head}\n\nThe news: {news}\n\n" + "\n".join(lines)
    return text


def demo() -> None:
    t = datetime(2026, 12, 24, 10, 0, tzinfo=IST).timestamp()
    item = {"exchange": "NSE", "ts": t, "text": "Abc Ltd wins order worth Rs 2,500 crore https://x/y.pdf",
            "link": "https://x/a.pdf", "category": "Bagging/Receiving of orders/contracts"}
    p = news_post(item, "M&M", "Mahindra", True, price_line((102.5, 100), True))
    assert "Price ₹102.50 (+2.50% today)\n" in p and "symbol=M%26M" in p and "#MM" in p
    assert "Filing (PDF): https://x/a.pdf" in p and "https://x/y.pdf" not in p and DISCLAIMER in p
    assert "(BSE)" in news_post(dict(item, exchange="BSE"), "ABC", "Abc", False) and price_line(None, True) == ""
    assert in_session(t) and not in_session(t + 6 * 3600) and not in_session(t + 2 * 86400)  # Sat
    bars = [(t + 60 * i, 0, 0, 0, 100 + i, 0) for i in range(-40, 70)]
    pts = pct_points(bars, t, t + 3600)
    assert pts[0][0] == -30 and at(pts, 15) is not None and pts[-1][0] <= 60
    c = caption("ABC", t, pts, [], "x" * 3000)
    assert len(c) <= CAPTION_MAX and "x…" in c and DISCLAIMER in c

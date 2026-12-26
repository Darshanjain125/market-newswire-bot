# Market NewsWire Bot

A small Telegram bot that watches **every corporate announcement on NSE and BSE**, posts the
price-moving ones to a public Telegram channel within seconds, and **90 minutes later replies
with a chart of how the stock reacted** — the stock against the Nifty 50, from 30 minutes before
the announcement to 60 minutes after.

Live channel: **[t.me/MarketNewsWire](https://t.me/MarketNewsWire)** (Market NewsWire), running 24×7 on an
Oracle Cloud Ubuntu server.

> Built by a Chartered Accountant using AI models (Claude) as the coding partner: I designed what
> it should do, set up the server, Telegram and the broker API, and tested it; the AI wrote most of
> the code. This repository is the public, stand-alone version of the news part of a larger private
> project.

## What a post looks like

```
ABC · Abc Ltd
Price ₹369.85 (+1.20% today)
Abc Ltd has informed the Exchange about receiving an order worth Rs 283 crore

Source: NSE filing (Bagging/Receiving of orders/contracts) · 24 Dec 2026 10:00:00 IST
Filing (PDF): https://nsearchives.nseindia.com/...
NSE quote: https://www.nseindia.com/get-quotes/equity?symbol=ABC
#ABC
Information only, not investment advice.
```

…and 90 minutes later, as a reply to that post, a chart with:

```
ABC: how the stock reacted to the announcement of 24 Dec 2026 10:00:00 IST
Stock  15 min +1.10%  30 min +2.40%  60 min +1.90%
Range in 30 min: high +2.80%, low -0.20%
Nifty 50  30 min +0.10%
```

## How it works

```
NSE announcements JSON ─┐                     ┌─> post to the channel (price from Dhan)
                        ├─> keep material ones ┤
BSE announcements RSS ──┘   (orders, M&A,      └─> 90 min later: 1-minute bars from Dhan
                             approvals, fund       -> % move vs Nifty 50 -> chart as a reply
                             raising, ...)
```

- **Filters:** NSE files ~1,000 items a day and most are paperwork (trading-window notices, meeting
  dates, analyst meets). Only material categories and wording get through (`newswire/feeds.py`).
- **One event, one post:** if NSE and BSE both file for the same stock within an hour, only the
  first is posted. A restart never posts the same filing twice (SQLite `data/newswire.db`).
- **BSE-only companies** are posted too, priced and charted from their BSE listing.
- **Charts** only for announcements made during market hours (Mon–Fri 09:15–15:30 IST).

## ⚠️ You need your own API keys

| Key | Needed for | Without it |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHANNEL` | posting | the bot cannot run |
| `DHAN_CLIENT_ID` + `DHAN_ACCESS_TOKEN` | **correct prices** and the reaction chart | posts go out with **no price and no chart** |

The announcements themselves are public. **Prices are not**: this bot reads them from the
[Dhan](https://dhanhq.co) broker API, so you need your own Dhan account with API access. Dhan
access tokens expire, so renew them when prices stop appearing. Never share or commit your keys —
`.env` is git-ignored.

## Run it

```bash
python -m venv .venv
.venv/bin/pip install -r requirements.txt        # Windows: .venv\Scripts\pip ...
cp .env.example .env                               # then fill in your keys
.venv/bin/python -m newswire.bot
```

1. Create a bot with [@BotFather](https://t.me/BotFather) and copy its token.
2. Create a channel and add the bot as an **admin** with permission to post.
3. Put the channel (`@name` or its `-100…` id) and the keys in `.env`.

On first start it downloads Dhan's public stock list (~35 MB) to `data/scrips.csv` and refreshes
it weekly. For a 24×7 server, `deploy/newswire.service` is a ready systemd unit.

Note: BSE's site does not answer every network (it timed out from a home connection in testing
but works from a cloud server); NSE posts still go out when BSE is unreachable.

## Tests

```bash
python -m pytest -q
```

## Disclaimer

For information and education only. Not investment advice. A price move after an announcement
shows timing (correlation), not proof that the announcement caused it. Check the exchange's own
filing before acting on anything. NSE, BSE and Dhan are not affiliated with this project.

## Licence

MIT

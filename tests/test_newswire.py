import sqlite3
from datetime import datetime

from newswire import post
from newswire.bot import NewsWire
from newswire.feeds import IST, bse_items, nse_items

T = datetime(2026, 12, 24, 10, 0, tzinfo=IST).timestamp()
NSE_RAW = {"seq_id": "1", "symbol": "ABC", "an_dt": "24-Dec-2026 10:00:00",
           "desc": "Bagging/Receiving of orders/contracts",
           "attchmntText": "ABC: Abc Ltd wins order worth Rs 283 crore", "attchmntFile": "https://x/a.pdf"}


class FakeTG:
    def __init__(self):
        self.sent, self.photos = [], []

    def send(self, text):
        self.sent.append(text)
        return len(self.sent)

    def photo(self, png, text, reply_to):
        self.photos.append((text, reply_to))
        return 99


class FakeDhan:
    on = True

    def quote(self, sid, seg):
        return (102.5, 100.0)

    def bars(self, sid, seg, instrument, day):
        return [(T + 60 * i, 0, 0, 0, 100 + i, 0) for i in range(-40, 70)]


class FakeScrips:
    nse = {"ABC": ("500", "Abc Ltd")}
    bse = {"500001": ("ABC", "Abc Ltd", "ABC"), "500002": ("XYZ", "Xyz Ltd", "")}


class FakeFeeds:
    def __init__(self, nse, bse):
        self._n, self._b = nse, bse

    def nse(self):
        return self._n

    def bse(self):
        return self._b


def test_post_format():
    post.demo()


def test_filters():
    junk = dict(NSE_RAW, seq_id="2", desc="Trading Window", attchmntText="Trading window closure")
    pit = dict(NSE_RAW, seq_id="3", desc="Updates", attchmntText="Insider Trading disclosure - order")
    l1 = dict(NSE_RAW, seq_id="4", desc="Updates", attchmntText="Company emerged as L-1 bidder")
    got = nse_items([NSE_RAW, junk, pit, l1])
    assert [g["uid"] for g in got] == ["nse:1", "nse:4"]
    assert got[0]["text"] == "Abc Ltd wins order worth Rs 283 crore" and got[0]["ts"] == T
    xml = (b"<rss><channel><item><link>https://www.bseindia.com/x.pdf</link><scripcode>500001</scripcode>"
           b"<description>Intimation of receiving of work order</description>"
           b"<pubDate>24-Dec-2026 10:00:30</pubDate></item><item><scripcode>500002</scripcode>"
           b"<description>Intimation of analyst meet</description>"
           b"<pubDate>24-Dec-2026 10:01:00</pubDate></item></channel></rss>")
    b = bse_items(xml)
    assert len(b) == 1 and b[0]["code"] == "500001" and b[0]["ts"] == T + 30


def test_post_once_then_chart():
    xml_item = {"uid": "bse:1", "exchange": "BSE", "code": "500001", "ts": T + 30,
                "text": "Receipt of order", "link": "", "category": ""}
    bse_only = dict(xml_item, uid="bse:2", code="500002")
    tg = FakeTG()
    w = NewsWire(tg, FakeDhan(), FakeScrips(), sqlite3.connect(":memory:"),
                 FakeFeeds(nse_items([NSE_RAW]), [xml_item, bse_only]))
    assert w.step(T + 60) == 2                      # NSE post + BSE-only XYZ; ABC's BSE filing = same event
    assert tg.sent[0].startswith("ABC · Abc Ltd\nPrice ₹102.50") and "(BSE)" in tg.sent[1]
    assert w.step(T + 120) == 0, "never posted twice"
    assert w.step(T + 91 * 60) == 1 and tg.photos[0][1] == 1   # chart replies to the first post
    assert "The news: Abc Ltd wins order" in tg.photos[0][0]


def test_stale_and_no_key():
    tg = FakeTG()
    d = FakeDhan()
    d.on = False
    w = NewsWire(tg, d, FakeScrips(), sqlite3.connect(":memory:"), FakeFeeds(nse_items([NSE_RAW]), []))
    assert w.step(T + 3600) == 0                    # an hour-old filing is history
    w.db.execute("DELETE FROM posts")
    assert w.step(T + 60) == 1 and w.db.execute("SELECT chart FROM posts").fetchone()[0] == "NONE"

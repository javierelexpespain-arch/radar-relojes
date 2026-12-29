#!/usr/bin/env python3
"""Vinted watch radar v2 — finds watches listed well below their usual Vinted price
and sends them to Telegram with a 1-10 score. Read-only: it only reads public pages.

What it looks for:
  * normal    — model searches; price compared with the same reference (e.g. 6309, SNQ147)
                or, if no reference is found, with the usual price for that search
  * misspell  — misspelled brands ("seico", "citzen"...) that few buyers ever see
  * vague     — vague titles ("old watch", "grandad watch") under a low price cap
  * joblot    — job lots / bundles under a price cap that mention good brands
  * drops     — watches it is following that the seller has just reduced

Environment variables:
  TELEGRAM_TOKEN    bot token from @BotFather
  TELEGRAM_CHAT_ID  your chat id   (helper:  python vinted_radar.py --chat-id)
Options:
  --test       run once and print matches instead of sending them
  --chat-id    print the chat id of whoever last messaged the bot
"""
import html, json, os, re, statistics, sys, time, random
from datetime import datetime, timezone
from pathlib import Path

import requests

try:
    sys.stdout.reconfigure(line_buffering=True)   # show progress live in the GitHub log
except Exception:
    pass

HERE = Path(__file__).resolve().parent
CONFIG = json.loads((HERE / "config.json").read_text(encoding="utf-8"))
STATE_FILE = HERE / "state.json"
DOMAIN = CONFIG.get("domain", "www.vinted.co.uk")
BASE = f"https://{DOMAIN}"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
DAY = 86400


def words_rx(words):
    return [re.compile(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", re.I) for w in words]


EXCLUDE = words_rx(CONFIG["exclude_words"])
JOBLOT_EXCLUDE = words_rx(CONFIG.get("joblot_exclude_words", []))
GOOD = words_rx(CONFIG.get("good_words", []))
BAD = words_rx(CONFIG.get("bad_words", []))
BRANDS = words_rx(CONFIG.get("good_brands", []))


def sleep():
    a, b = CONFIG.get("delay_seconds", [2.5, 5])
    time.sleep(random.uniform(a, b))


# ---------------- state ----------------
def load_state():
    st = {}
    if STATE_FILE.exists():
        try:
            st = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            st = {}
    for k in ("seen", "refs", "obs", "lookups", "watch"):
        st.setdefault(k, {})
    st.setdefault("cursor", 0)
    return st


def save_state(st):
    now = time.time()
    st["seen"] = dict(sorted(st["seen"].items(), key=lambda kv: kv[1])[-6000:])
    for code in list(st["obs"]):                      # keep 90 days, 60 prices per reference
        keep = [o for o in st["obs"][code] if now - o[1] < 90 * DAY][-60:]
        if keep:
            st["obs"][code] = keep
        else:
            del st["obs"][code]
    for iid in list(st["watch"]):                     # follow a watch for 30 days max
        if now - st["watch"][iid]["t"] > 30 * DAY:
            del st["watch"][iid]
    if len(st["watch"]) > 200:
        st["watch"] = dict(sorted(st["watch"].items(), key=lambda kv: kv[1]["t"])[-200:])
    STATE_FILE.write_text(json.dumps(st, separators=(",", ":")), encoding="utf-8")


# ---------------- vinted ----------------
CARD_RX = re.compile(
    r'<img src="([^"]+)" alt="([^"]+)"[^>]*data-testid="product-item-id-(\d+)--image--img"')
HREF_RX = re.compile(r'href="(/items/(\d+)-[^"?]+)')
FAV_RX = re.compile(r'favourited by (\d+) users?"[^>]*data-testid="product-item-id-(\d+)--favourite"')
ALT_RX = re.compile(
    r"^(.*), brand: ([^,]*)(?:, condition: ([^,]*))?(?:, size: ([^,]*))?, ([\d.,]+) £, ([\d.,]+) £$")
LD_RX = re.compile(r'<script type="application/ld\+json">(.*?)</script>', re.S)


def parse_catalog(page):
    hrefs = {m.group(2): m.group(1) for m in HREF_RX.finditer(page)}
    favs = {m.group(2): int(m.group(1)) for m in FAV_RX.finditer(page)}
    out, seen = [], set()
    for m in CARD_RX.finditer(page):
        photo, alt, iid = html.unescape(m.group(1)), html.unescape(m.group(2)), m.group(3)
        if iid in seen:
            continue
        seen.add(iid)
        a = ALT_RX.match(alt)
        if not a:
            continue
        out.append({
            "id": iid, "title": a.group(1), "brand": a.group(2), "cond": a.group(3) or "",
            "price": float(a.group(5).replace(",", "")),
            "total": float(a.group(6).replace(",", "")),
            "url": BASE + hrefs.get(iid, f"/items/{iid}"),
            "photo": photo, "fav": favs.get(iid, 0),
        })
    return out


class Vinted:
    def __init__(self):
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": UA, "Accept-Language": "en-GB,en;q=0.9"})
        self.blocked = 0
        self.streak = 0
        self._cookie()

    def _cookie(self):
        t0 = time.time()
        r = self.s.get(BASE + "/", timeout=25)
        print(f"  home page: status {r.status_code}, {len(r.content)//1024} KB, {time.time()-t0:.1f}s")

    def _get(self, path, params=None):
        if self.streak >= 4:
            raise RuntimeError("Vinted is blocking this connection (403 several times in a row)")
        r = None
        for attempt in range(2):
            t0 = time.time()
            r = self.s.get(BASE + path, params=params, headers={"Accept": "text/html"}, timeout=30)
            if r.status_code in (401, 403):
                self.blocked += 1; self.streak += 1
                print(f"  {path} -> {r.status_code} ({time.time()-t0:.1f}s)")
                if self.streak >= 4:
                    break
                time.sleep(5); self._cookie(); continue
            self.streak = 0
            if r.status_code == 429:
                time.sleep(30 * (attempt + 1)); continue
            if r.status_code == 404:
                return None
            r.raise_for_status()
            return r.text
        print(f"  could not read {path} {params or ''} (status {r.status_code if r else '?'})")
        return None

    def search(self, text, order="newest_first", price_to=None):
        params = {"search_text": text, "order": order}
        if price_to:
            params["price_to"] = price_to
        page = self._get("/catalog", params)
        return parse_catalog(page) if page else []

    def item_price(self, url):
        """Current price of one listing, or None if it is gone/sold."""
        page = self._get(url.replace(BASE, ""))
        if not page:
            return None
        for block in LD_RX.findall(page):
            try:
                data = json.loads(html.unescape(block))
            except Exception:
                continue
            offers = data.get("offers") if isinstance(data, dict) else None
            if isinstance(offers, dict) and offers.get("price"):
                if "SoldOut" in str(offers.get("availability", "")) or "OutOfStock" in str(offers.get("availability", "")):
                    return None
                return float(offers["price"])
        return None


# ---------------- analysis ----------------
CAL_RX = re.compile(r"(?<![\dA-Z])(\d[0-9A-Z]\d\d)[-–]([0-9A-Z]{4})(?![0-9A-Z])", re.I)
CAL_ONLY_RX = re.compile(r"(?<![\d])(6309|6119|6139|6105|6306|7009|7S26|7S36|4R36|4R35|6R15|7002|7548|"
                         r"7A28|7A38|7T62|7T32|7N42|7N43|5M62|5M42|5M43|5M45|8F32|8F35|6A32|7D46|7D48|"
                         r"V657|H601|H558|8T63|E110|E168|5502|NH35)(?![\d])", re.I)
MODEL_RX = re.compile(r"(?<![A-Z0-9])((?:S[A-Z]{2}|SKX|SKA|SUN|SNQ|SNP|SNK|SNZ[A-Z]|SRP[A-Z]?|SPB|SSB|SSK|SUR|"
                      r"SNE|SNJ|SNDZ?|SNA|SSC|NY|BN|BJ|CA|AT|JY|BM|AW|CB|EO|EP|NB|NJ|PRX|T\d{3})\d{2,4}[A-Z]?\d?)"
                      r"(?![A-Z0-9])", re.I)
IGNORE_CODES = {"WR100", "WR200", "WR50"}


def codes_in(title):
    """Most specific reference first: model code, then calibre-case, then calibre."""
    out = []
    for m in MODEL_RX.finditer(title):
        c = m.group(1).upper()
        if c not in IGNORE_CODES:
            out.append(c)
    for m in CAL_RX.finditer(title):
        out.append(f"{m.group(1).upper()}-{m.group(2).upper()}")
        out.append(m.group(1).upper())
    for m in CAL_ONLY_RX.finditer(title):
        out.append(m.group(1).upper())
    seen, res = set(), []
    for c in out:
        if c not in seen:
            seen.add(c); res.append(c)
    return res


def is_clean(title, kind="normal"):
    rx = JOBLOT_EXCLUDE if kind == "joblot" else EXCLUDE
    return not any(r.search(title) for r in rx)


def remember_prices(st, items):
    now = time.time()
    for it in items:
        if not is_clean(it["title"]) or it["total"] < 10:
            continue
        for c in codes_in(it["title"]):
            lst = st["obs"].setdefault(c, [])
            if not any(o[2] == it["id"] for o in lst):
                lst.append([it["total"], now, it["id"]])


def code_reference(st, item_id, codes):
    """(median, n, code) for the most specific reference with enough prices (excluding this item)."""
    need = CONFIG.get("min_reference_items", 6)
    for c in codes:
        prices = [o[0] for o in st["obs"].get(c, []) if o[2] != item_id]
        if len(prices) >= need:
            return statistics.median(prices), len(prices), c
    return None, 0, None


def search_reference(v, st, q, budget):
    ref = st["refs"].get(q)
    if ref and time.time() - ref["t"] < CONFIG.get("reference_cache_hours", 24) * 3600:
        return ref["median"], ref["n"]
    if budget["refresh"] <= 0:
        return (ref["median"], ref["n"]) if ref else (None, 0)
    budget["refresh"] -= 1
    items = v.search(q, order="relevance")
    sleep()
    remember_prices(st, items)
    prices = [i["total"] for i in items if is_clean(i["title"]) and i["total"] >= 10]
    if len(prices) < CONFIG.get("min_reference_items", 6):
        return None, len(prices)
    med = statistics.median(prices)
    st["refs"][q] = {"median": med, "n": len(prices), "t": time.time()}
    return med, len(prices)


def lookup_code(v, st, code, budget):
    """Search Vinted for one reference we have too few prices for (cached for days)."""
    last = st["lookups"].get(code, 0)
    if budget["lookups"] <= 0 or time.time() - last < CONFIG.get("code_lookup_days", 7) * DAY:
        return
    budget["lookups"] -= 1
    st["lookups"][code] = time.time()
    remember_prices(st, v.search(code, order="relevance"))
    sleep()


def score(item, ratio, kind):
    t = item["title"]
    if ratio is not None:
        s = (0.9 - ratio) / 0.5 * 10          # 40% of normal -> 10, 65% -> 5
    else:
        s = {"misspell": 6, "vague": 5, "joblot": 5}.get(kind, 4)
    if kind in ("misspell", "vague"):
        s += 1
    if item.get("fav", 0) >= 10:
        s += 1
    c = item.get("cond", "").lower()
    if c.startswith("new") or c.startswith("very good"):
        s += 1
    elif c.startswith("satisf"):
        s -= 1
    if any(r.search(t) for r in GOOD):
        s += 1
    if any(r.search(t) for r in BAD):
        s -= 2
    if kind == "joblot":
        s += min(3, sum(1 for r in BRANDS if r.search(t)))
    return max(1, min(10, round(s)))


# ---------------- telegram ----------------
def tg(method, **data):
    token = os.environ["TELEGRAM_TOKEN"]
    r = requests.post(f"https://api.telegram.org/bot{token}/{method}", data=data, timeout=20)
    return r.json()


LABEL = {"normal": "Chollo", "misspell": "Mal escrito (pocos lo ven)", "vague": "Título vago",
         "joblot": "Lote", "drop": "Bajada de precio"}


def caption(a):
    it, kind = a["item"], a["kind"]
    lines = [f"{'⭐' * max(1, a['score'] // 2)} <b>{a['score']}/10</b> · {LABEL[kind]}",
             f"⌚ <b>{html.escape(it['title'][:120])}</b>",
             f"💷 <b>£{it['total']:.2f}</b>" + (f"  (antes £{a['old']:.2f})" if a.get("old") else "")]
    if a.get("ref"):
        ref_txt = f"ref. {a['code']}" if a.get("code") else f"búsqueda '{a['q']}'"
        lines.append(f"📊 Normal en Vinted ~£{a['ref']:.0f} ({ref_txt}, {a['n']} anuncios) → "
                     f"{it['total']/a['ref']:.0%} · margen bruto ~£{a['ref']-it['total']:.0f}")
    lines.append(f"🏷 {html.escape(it['brand'])} · {it['cond']} · ❤️ {it.get('fav', 0)}")
    lines.append("⚠️ Revisa fotos, tapa y que funcione antes de comprar.")
    lines.append(it["url"])
    return "\n".join(lines)


def send(a):
    chat = os.environ["TELEGRAM_CHAT_ID"]
    cap = caption(a)
    if a["item"].get("photo"):
        res = tg("sendPhoto", chat_id=chat, photo=a["item"]["photo"], caption=cap, parse_mode="HTML")
        if res.get("ok"):
            return
    tg("sendMessage", chat_id=chat, text=cap, parse_mode="HTML")


# ---------------- main ----------------
def evaluate(v, st, it, s, budget, search_med, search_n):
    """Returns an alert dict or None; may add the item to the watchlist."""
    kind, t, price = s.get("type", "normal"), it["title"], it["total"]
    if not is_clean(t, kind):
        return None
    codes = codes_in(t)
    med, n, code = code_reference(st, it["id"], codes)
    if med is None and codes:
        lookup_code(v, st, codes[0], budget)
        med, n, code = code_reference(st, it["id"], codes)
    if med is None and kind == "normal":
        med, n, code = search_med, search_n, None
    ratio = price / med if med else None
    base = {"item": it, "kind": kind, "q": s["q"], "ref": med, "n": n, "code": code}

    if kind == "joblot":
        if not any(r.search(t) for r in BRANDS) and not re.search(r"automatic|mechanical|vintage", t, re.I):
            return None
        return {**base, "score": score(it, None, kind)}
    if kind in ("misspell", "vague"):
        if ratio is not None and ratio > CONFIG["watch_ratio"]:
            return None
        return {**base, "score": score(it, ratio, kind)}
    if ratio is None:
        return None
    if ratio <= CONFIG["ratio_max"]:
        return {**base, "score": score(it, ratio, kind)}
    if ratio <= CONFIG["watch_ratio"]:            # close: follow it in case the seller reduces it
        st["watch"][it["id"]] = {"url": it["url"], "price": price, "ref": med, "n": n, "code": code,
                                 "q": s["q"], "title": t, "brand": it["brand"], "cond": it["cond"],
                                 "photo": it["photo"], "fav": it.get("fav", 0), "t": time.time(),
                                 "checked": time.time()}
    return None


def check_watchlist(v, st, alerts):
    now = time.time()
    ids = sorted((i for i in st["watch"] if now - st["watch"][i].get("checked", 0) > 1800),
                 key=lambda i: st["watch"][i].get("checked", 0))
    for iid in ids[: CONFIG.get("watchlist_checks_per_run", 8)]:
        w = st["watch"][iid]
        w["checked"] = time.time()
        try:
            new = v.item_price(w["url"])
        except Exception as e:
            print(f"  watch {iid}: {e}"); continue
        sleep()
        if new is None:                       # sold or removed
            del st["watch"][iid]; continue
        # the item page shows the seller price; compare like with like (fees added ≈ 5% + 70p)
        new_total = round(new * 1.05 + 0.70, 2)
        old = w["price"]
        if new_total < old * (1 - CONFIG.get("drop_min_pct", 0.12)) or new_total <= CONFIG["ratio_max"] * w["ref"]:
            item = {"id": iid, "title": w["title"], "brand": w["brand"], "cond": w["cond"],
                    "total": new_total, "url": w["url"], "photo": w["photo"], "fav": w.get("fav", 0)}
            ratio = new_total / w["ref"]
            alerts.append({"item": item, "kind": "drop", "q": w["q"], "ref": w["ref"], "n": w["n"],
                           "code": w.get("code"), "old": old, "score": min(10, score(item, ratio, "normal") + 1)})
            del st["watch"][iid]
        else:
            w["price"] = min(old, new_total)


def run(test=False):
    st = load_state()
    first_run = not st["seen"]
    v = Vinted()
    budget = {"refresh": CONFIG.get("max_ref_refresh_per_run", 8),
              "lookups": CONFIG.get("max_code_lookups_per_run", 3)}
    searches = CONFIG["searches"]
    k = CONFIG.get("searches_per_run", len(searches))
    start = st["cursor"] % len(searches)
    batch = (searches[start:] + searches[:start])[:k]
    st["cursor"] = (start + k) % len(searches)

    alerts = []
    for s in batch:
        q, kind = s["q"], s.get("type", "normal")
        try:
            smed, sn = search_reference(v, st, q, budget) if kind == "normal" else (None, 0)
            items = v.search(q, order="newest_first", price_to=s["max_price"])
            remember_prices(st, items)
        except Exception as e:
            print(f"[{q}] error: {e}"); continue
        new = 0
        for it in items:
            if it["id"] in st["seen"]:
                continue
            st["seen"][it["id"]] = int(time.time())
            new += 1
            try:
                a = evaluate(v, st, it, s, budget, smed, sn)
            except Exception as e:
                print(f"  eval error {it['id']}: {e}"); a = None
            if a and a["score"] >= CONFIG.get("min_score", 5):
                alerts.append(a)
        print(f"[{q}] {kind} ref={smed and round(smed)} n={sn} listed={len(items)} new={new}")
        sleep()

    if not first_run:
        try:
            check_watchlist(v, st, alerts)
        except Exception as e:
            print(f"watchlist error: {e}")

    if v.blocked >= 5:
        print("WARNING: Vinted returned 401/403 many times — it may be blocking this server.")

    if first_run and not test:
        print(f"First run: stored {len(st['seen'])} existing listings, no alerts sent. "
              f"Following {len(st['watch'])} watches for price drops.")
        save_state(st)
        return

    alerts.sort(key=lambda a: -a["score"])
    alerts = alerts[: CONFIG.get("max_alerts_per_run", 12)]
    for a in alerts:
        if test:
            print(f"ALERT {a['score']}/10 {a['kind']} £{a['item']['total']:.2f} ref={a.get('ref')} "
                  f"code={a.get('code')} | {a['item']['title']} | {a['item']['url']}")
        else:
            send(a); time.sleep(1)
    print(f"{len(alerts)} alerts · watching {len(st['watch'])} · "
          f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC")
    if not test:
        save_state(st)


def print_chat_id():
    res = tg("getUpdates")
    for u in reversed(res.get("result", [])):
        msg = u.get("message") or u.get("edited_message")
        if msg:
            print("TELEGRAM_CHAT_ID =", msg["chat"]["id"]); return
    print("No messages yet: open your bot in Telegram, send it 'hola', then run this again.")


if __name__ == "__main__":
    if "--chat-id" in sys.argv:
        print_chat_id()
    else:
        run(test="--test" in sys.argv)
#!/usr/bin/env python3
"""Vinted watch radar v2 — finds watches listed well below their usual Vinted price
and sends them to Telegram with a 1-10 score. Read-only: it only reads public pages.

What it looks for:
  * normal    — model searches; price compared with the same reference (e.g. 6309, SNQ147)
                or, if no reference is found, with the usual price for that search
  * misspell  — misspelled brands ("seico", "citzen"...) that few buyers ever see
  * vague     — vague titles ("old watch", "grandad watch") under a low price cap
  * joblot    — job lots / bundles under a price cap that mention good brands
  * drops     — watches it is following that the seller has just reduced

Environment variables:
  TELEGRAM_TOKEN    bot token from @BotFather
  TELEGRAM_CHAT_ID  your chat id   (helper:  python vinted_radar.py --chat-id)
Options:
  --test       run once and print matches instead of sending them
  --chat-id    print the chat id of whoever last messaged the bot
"""
import html, json, os, re, statistics, sys, time, random
from datetime import datetime, timezone
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent
CONFIG = json.loads((HERE / "config.json").read_text(encoding="utf-8"))
STATE_FILE = HERE / "state.json"
DOMAIN = CONFIG.get("domain", "www.vinted.co.uk")
BASE = f"https://{DOMAIN}"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
DAY = 86400


def words_rx(words):
    return [re.compile(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", re.I) for w in words]


EXCLUDE = words_rx(CONFIG["exclude_words"])
JOBLOT_EXCLUDE = words_rx(CONFIG.get("joblot_exclude_words", []))
GOOD = words_rx(CONFIG.get("good_words", []))
BAD = words_rx(CONFIG.get("bad_words", []))
BRANDS = words_rx(CONFIG.get("good_brands", []))


def sleep():
    a, b = CONFIG.get("delay_seconds", [2.5, 5])
    time.sleep(random.uniform(a, b))


# ---------------- state ----------------
def load_state():
    st = {}
    if STATE_FILE.exists():
        try:
            st = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            st = {}
    for k in ("seen", "refs", "obs", "lookups", "watch"):
        st.setdefault(k, {})
    st.setdefault("cursor", 0)
    return st


def save_state(st):
    now = time.time()
    st["seen"] = dict(sorted(st["seen"].items(), key=lambda kv: kv[1])[-6000:])
    for code in list(st["obs"]):                      # keep 90 days, 60 prices per reference
        keep = [o for o in st["obs"][code] if now - o[1] < 90 * DAY][-60:]
        if keep:
            st["obs"][code] = keep
        else:
            del st["obs"][code]
    for iid in list(st["watch"]):                     # follow a watch for 30 days max
        if now - st["watch"][iid]["t"] > 30 * DAY:
            del st["watch"][iid]
    if len(st["watch"]) > 200:
        st["watch"] = dict(sorted(st["watch"].items(), key=lambda kv: kv[1]["t"])[-200:])
    STATE_FILE.write_text(json.dumps(st, separators=(",", ":")), encoding="utf-8")


# ---------------- vinted ----------------
CARD_RX = re.compile(
    r'<img src="([^"]+)" alt="([^"]+)"[^>]*data-testid="product-item-id-(\d+)--image--img"')
HREF_RX = re.compile(r'href="(/items/(\d+)-[^"?]+)')
FAV_RX = re.compile(r'favourited by (\d+) users?"[^>]*data-testid="product-item-id-(\d+)--favourite"')
ALT_RX = re.compile(
    r"^(.*), brand: ([^,]*)(?:, condition: ([^,]*))?(?:, size: ([^,]*))?, ([\d.,]+) £, ([\d.,]+) £$")
LD_RX = re.compile(r'<script type="application/ld\+json">(.*?)</script>', re.S)


def parse_catalog(page):
    hrefs = {m.group(2): m.group(1) for m in HREF_RX.finditer(page)}
    favs = {m.group(2): int(m.group(1)) for m in FAV_RX.finditer(page)}
    out, seen = [], set()
    for m in CARD_RX.finditer(page):
        photo, alt, iid = html.unescape(m.group(1)), html.unescape(m.group(2)), m.group(3)
        if iid in seen:
            continue
        seen.add(iid)
        a = ALT_RX.match(alt)
        if not a:
            continue
        out.append({
            "id": iid, "title": a.group(1), "brand": a.group(2), "cond": a.group(3) or "",
            "price": float(a.group(5).replace(",", "")),
            "total": float(a.group(6).replace(",", "")),
            "url": BASE + hrefs.get(iid, f"/items/{iid}"),
            "photo": photo, "fav": favs.get(iid, 0),
        })
    return out


class Vinted:
    def __init__(self):
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": UA, "Accept-Language": "en-GB,en;q=0.9"})
        self.blocked = 0
        self._cookie()

    def _cookie(self):
        self.s.get(BASE + "/", timeout=25)

    def _get(self, path, params=None):
        r = None
        for attempt in range(3):
            r = self.s.get(BASE + path, params=params, headers={"Accept": "text/html"}, timeout=30)
            if r.status_code in (401, 403):
                self.blocked += 1
                time.sleep(8); self._cookie(); continue
            if r.status_code == 429:
                time.sleep(30 * (attempt + 1)); continue
            if r.status_code == 404:
                return None
            r.raise_for_status()
            return r.text
        print(f"  could not read {path} {params or ''} (status {r.status_code if r else '?'})")
        return None

    def search(self, text, order="newest_first", price_to=None):
        params = {"search_text": text, "order": order}
        if price_to:
            params["price_to"] = price_to
        page = self._get("/catalog", params)
        return parse_catalog(page) if page else []

    def item_price(self, url):
        """Current price of one listing, or None if it is gone/sold."""
        page = self._get(url.replace(BASE, ""))
        if not page:
            return None
        for block in LD_RX.findall(page):
            try:
                data = json.loads(html.unescape(block))
            except Exception:
                continue
            offers = data.get("offers") if isinstance(data, dict) else None
            if isinstance(offers, dict) and offers.get("price"):
                if "SoldOut" in str(offers.get("availability", "")) or "OutOfStock" in str(offers.get("availability", "")):
                    return None
                return float(offers["price"])
        return None


# ---------------- analysis ----------------
CAL_RX = re.compile(r"(?<![\dA-Z])(\d[0-9A-Z]\d\d)[-–]([0-9A-Z]{4})(?![0-9A-Z])", re.I)
CAL_ONLY_RX = re.compile(r"(?<![\d])(6309|6119|6139|6105|6306|7009|7S26|7S36|4R36|4R35|6R15|7002|7548|"
                         r"7A28|7A38|7T62|7T32|7N42|7N43|5M62|5M42|5M43|5M45|8F32|8F35|6A32|7D46|7D48|"
                         r"V657|H601|H558|8T63|E110|E168|5502|NH35)(?![\d])", re.I)
MODEL_RX = re.compile(r"(?<![A-Z0-9])((?:S[A-Z]{2}|SKX|SKA|SUN|SNQ|SNP|SNK|SNZ[A-Z]|SRP[A-Z]?|SPB|SSB|SSK|SUR|"
                      r"SNE|SNJ|SNDZ?|SNA|SSC|NY|BN|BJ|CA|AT|JY|BM|AW|CB|EO|EP|NB|NJ|PRX|T\d{3})\d{2,4}[A-Z]?\d?)"
                      r"(?![A-Z0-9])", re.I)
IGNORE_CODES = {"WR100", "WR200", "WR50"}


def codes_in(title):
    """Most specific reference first: model code, then calibre-case, then calibre."""
    out = []
    for m in MODEL_RX.finditer(title):
        c = m.group(1).upper()
        if c not in IGNORE_CODES:
            out.append(c)
    for m in CAL_RX.finditer(title):
        out.append(f"{m.group(1).upper()}-{m.group(2).upper()}")
        out.append(m.group(1).upper())
    for m in CAL_ONLY_RX.finditer(title):
        out.append(m.group(1).upper())
    seen, res = set(), []
    for c in out:
        if c not in seen:
            seen.add(c); res.append(c)
    return res


def is_clean(title, kind="normal"):
    rx = JOBLOT_EXCLUDE if kind == "joblot" else EXCLUDE
    return not any(r.search(title) for r in rx)


def remember_prices(st, items):
    now = time.time()
    for it in items:
        if not is_clean(it["title"]) or it["total"] < 10:
            continue
        for c in codes_in(it["title"]):
            lst = st["obs"].setdefault(c, [])
            if not any(o[2] == it["id"] for o in lst):
                lst.append([it["total"], now, it["id"]])


def code_reference(st, item_id, codes):
    """(median, n, code) for the most specific reference with enough prices (excluding this item)."""
    need = CONFIG.get("min_reference_items", 6)
    for c in codes:
        prices = [o[0] for o in st["obs"].get(c, []) if o[2] != item_id]
        if len(prices) >= need:
            return statistics.median(prices), len(prices), c
    return None, 0, None


def search_reference(v, st, q, budget):
    ref = st["refs"].get(q)
    if ref and time.time() - ref["t"] < CONFIG.get("reference_cache_hours", 24) * 3600:
        return ref["median"], ref["n"]
    if budget["refresh"] <= 0:
        return (ref["median"], ref["n"]) if ref else (None, 0)
    budget["refresh"] -= 1
    items = v.search(q, order="relevance")
    sleep()
    remember_prices(st, items)
    prices = [i["total"] for i in items if is_clean(i["title"]) and i["total"] >= 10]
    if len(prices) < CONFIG.get("min_reference_items", 6):
        return None, len(prices)
    med = statistics.median(prices)
    st["refs"][q] = {"median": med, "n": len(prices), "t": time.time()}
    return med, len(prices)


def lookup_code(v, st, code, budget):
    """Search Vinted for one reference we have too few prices for (cached for days)."""
    last = st["lookups"].get(code, 0)
    if budget["lookups"] <= 0 or time.time() - last < CONFIG.get("code_lookup_days", 7) * DAY:
        return
    budget["lookups"] -= 1
    st["lookups"][code] = time.time()
    remember_prices(st, v.search(code, order="relevance"))
    sleep()


def score(item, ratio, kind):
    t = item["title"]
    if ratio is not None:
        s = (0.9 - ratio) / 0.5 * 10          # 40% of normal -> 10, 65% -> 5
    else:
        s = {"misspell": 6, "vague": 5, "joblot": 5}.get(kind, 4)
    if kind in ("misspell", "vague"):
        s += 1
    if item.get("fav", 0) >= 10:
        s += 1
    c = item.get("cond", "").lower()
    if c.startswith("new") or c.startswith("very good"):
        s += 1
    elif c.startswith("satisf"):
        s -= 1
    if any(r.search(t) for r in GOOD):
        s += 1
    if any(r.search(t) for r in BAD):
        s -= 2
    if kind == "joblot":
        s += min(3, sum(1 for r in BRANDS if r.search(t)))
    return max(1, min(10, round(s)))


# ---------------- telegram ----------------
def tg(method, **data):
    token = os.environ["TELEGRAM_TOKEN"]
    r = requests.post(f"https://api.telegram.org/bot{token}/{method}", data=data, timeout=20)
    return r.json()


LABEL = {"normal": "Chollo", "misspell": "Mal escrito (pocos lo ven)", "vague": "Título vago",
         "joblot": "Lote", "drop": "Bajada de precio"}


def caption(a):
    it, kind = a["item"], a["kind"]
    lines = [f"{'⭐' * max(1, a['score'] // 2)} <b>{a['score']}/10</b> · {LABEL[kind]}",
             f"⌚ <b>{html.escape(it['title'][:120])}</b>",
             f"💷 <b>£{it['total']:.2f}</b>" + (f"  (antes £{a['old']:.2f})" if a.get("old") else "")]
    if a.get("ref"):
        ref_txt = f"ref. {a['code']}" if a.get("code") else f"búsqueda '{a['q']}'"
        lines.append(f"📊 Normal en Vinted ~£{a['ref']:.0f} ({ref_txt}, {a['n']} anuncios) → "
                     f"{it['total']/a['ref']:.0%} · margen bruto ~£{a['ref']-it['total']:.0f}")
    lines.append(f"🏷 {html.escape(it['brand'])} · {it['cond']} · ❤️ {it.get('fav', 0)}")
    lines.append("⚠️ Revisa fotos, tapa y que funcione antes de comprar.")
    lines.append(it["url"])
    return "\n".join(lines)


def send(a):
    chat = os.environ["TELEGRAM_CHAT_ID"]
    cap = caption(a)
    if a["item"].get("photo"):
        res = tg("sendPhoto", chat_id=chat, photo=a["item"]["photo"], caption=cap, parse_mode="HTML")
        if res.get("ok"):
            return
    tg("sendMessage", chat_id=chat, text=cap, parse_mode="HTML")


# ---------------- main ----------------
def evaluate(v, st, it, s, budget, search_med, search_n):
    """Returns an alert dict or None; may add the item to the watchlist."""
    kind, t, price = s.get("type", "normal"), it["title"], it["total"]
    if not is_clean(t, kind):
        return None
    codes = codes_in(t)
    med, n, code = code_reference(st, it["id"], codes)
    if med is None and codes:
        lookup_code(v, st, codes[0], budget)
        med, n, code = code_reference(st, it["id"], codes)
    if med is None and kind == "normal":
        med, n, code = search_med, search_n, None
    ratio = price / med if med else None
    base = {"item": it, "kind": kind, "q": s["q"], "ref": med, "n": n, "code": code}

    if kind == "joblot":
        if not any(r.search(t) for r in BRANDS) and not re.search(r"automatic|mechanical|vintage", t, re.I):
            return None
        return {**base, "score": score(it, None, kind)}
    if kind in ("misspell", "vague"):
        if ratio is not None and ratio > CONFIG["watch_ratio"]:
            return None
        return {**base, "score": score(it, ratio, kind)}
    if ratio is None:
        return None
    if ratio <= CONFIG["ratio_max"]:
        return {**base, "score": score(it, ratio, kind)}
    if ratio <= CONFIG["watch_ratio"]:            # close: follow it in case the seller reduces it
        st["watch"][it["id"]] = {"url": it["url"], "price": price, "ref": med, "n": n, "code": code,
                                 "q": s["q"], "title": t, "brand": it["brand"], "cond": it["cond"],
                                 "photo": it["photo"], "fav": it.get("fav", 0), "t": time.time(),
                                 "checked": time.time()}
    return None


def check_watchlist(v, st, alerts):
    now = time.time()
    ids = sorted((i for i in st["watch"] if now - st["watch"][i].get("checked", 0) > 1800),
                 key=lambda i: st["watch"][i].get("checked", 0))
    for iid in ids[: CONFIG.get("watchlist_checks_per_run", 8)]:
        w = st["watch"][iid]
        w["checked"] = time.time()
        try:
            new = v.item_price(w["url"])
        except Exception as e:
            print(f"  watch {iid}: {e}"); continue
        sleep()
        if new is None:                       # sold or removed
            del st["watch"][iid]; continue
        # the item page shows the seller price; compare like with like (fees added ≈ 5% + 70p)
        new_total = round(new * 1.05 + 0.70, 2)
        old = w["price"]
        if new_total < old * (1 - CONFIG.get("drop_min_pct", 0.12)) or new_total <= CONFIG["ratio_max"] * w["ref"]:
            item = {"id": iid, "title": w["title"], "brand": w["brand"], "cond": w["cond"],
                    "total": new_total, "url": w["url"], "photo": w["photo"], "fav": w.get("fav", 0)}
            ratio = new_total / w["ref"]
            alerts.append({"item": item, "kind": "drop", "q": w["q"], "ref": w["ref"], "n": w["n"],
                           "code": w.get("code"), "old": old, "score": min(10, score(item, ratio, "normal") + 1)})
            del st["watch"][iid]
        else:
            w["price"] = min(old, new_total)


def run(test=False):
    st = load_state()
    first_run = not st["seen"]
    v = Vinted()
    budget = {"refresh": CONFIG.get("max_ref_refresh_per_run", 8),
              "lookups": CONFIG.get("max_code_lookups_per_run", 3)}
    searches = CONFIG["searches"]
    k = CONFIG.get("searches_per_run", len(searches))
    start = st["cursor"] % len(searches)
    batch = (searches[start:] + searches[:start])[:k]
    st["cursor"] = (start + k) % len(searches)

    alerts = []
    for s in batch:
        q, kind = s["q"], s.get("type", "normal")
        try:
            smed, sn = search_reference(v, st, q, budget) if kind == "normal" else (None, 0)
            items = v.search(q, order="newest_first", price_to=s["max_price"])
            remember_prices(st, items)
        except Exception as e:
            print(f"[{q}] error: {e}"); continue
        new = 0
        for it in items:
            if it["id"] in st["seen"]:
                continue
            st["seen"][it["id"]] = int(time.time())
            new += 1
            try:
                a = evaluate(v, st, it, s, budget, smed, sn)
            except Exception as e:
                print(f"  eval error {it['id']}: {e}"); a = None
            if a and a["score"] >= CONFIG.get("min_score", 5):
                alerts.append(a)
        print(f"[{q}] {kind} ref={smed and round(smed)} n={sn} listed={len(items)} new={new}")
        sleep()

    if not first_run:
        try:
            check_watchlist(v, st, alerts)
        except Exception as e:
            print(f"watchlist error: {e}")

    if v.blocked >= 5:
        print("WARNING: Vinted returned 401/403 many times — it may be blocking this server.")

    if first_run and not test:
        print(f"First run: stored {len(st['seen'])} existing listings, no alerts sent. "
              f"Following {len(st['watch'])} watches for price drops.")
        save_state(st)
        return

    alerts.sort(key=lambda a: -a["score"])
    alerts = alerts[: CONFIG.get("max_alerts_per_run", 12)]
    for a in alerts:
        if test:
            print(f"ALERT {a['score']}/10 {a['kind']} £{a['item']['total']:.2f} ref={a.get('ref')} "
                  f"code={a.get('code')} | {a['item']['title']} | {a['item']['url']}")
        else:
            send(a); time.sleep(1)
    print(f"{len(alerts)} alerts · watching {len(st['watch'])} · "
          f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC")
    if not test:
        save_state(st)


def print_chat_id():
    res = tg("getUpdates")
    for u in reversed(res.get("result", [])):
        msg = u.get("message") or u.get("edited_message")
        if msg:
            print("TELEGRAM_CHAT_ID =", msg["chat"]["id"]); return
    print("No messages yet: open your bot in Telegram, send it 'hola', then run this again.")


if __name__ == "__main__":
    if "--chat-id" in sys.argv:
        print_chat_id()
    else:
        run(test="--test" in sys.argv)

"""Bot do wynajmu - Katowice (OLX + Otodom) -> Telegram. Jedno sprawdzenie na uruchomienie."""
import json
import os
import re
import time
import requests

# ====== USTAWIENIA (zmieniasz tylko tutaj) ======
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "")   # z GitHub Secrets
CHAT_ID = os.environ.get("CHAT_ID", "")
MAX_PRICE = 3500                        # czynsz + oplaty razem
# =================================================

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                         "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
           "Accept-Language": "pl-PL,pl;q=0.9"}
SEEN_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "seen.json")
BAD_TITLE = re.compile(r"kawaler|garsonier|studio\b", re.I)


def num(x):
    try:
        return float(str(x).replace(" ", "").replace(",", "."))
    except Exception:
        return None


def get_olx():
    r = requests.get("https://www.olx.pl/api/v1/offers/", headers=HEADERS, timeout=20, params={
        "offset": 0, "limit": 40, "category_id": 15, "query": "Katowice",
        "sort_by": "created_at:desc", "filter_float_price:to": MAX_PRICE})
    r.raise_for_status()
    out = []
    for o in r.json().get("data", []):
        city = (o.get("location", {}).get("city", {}) or {}).get("name", "")
        if city.lower() != "katowice":
            continue
        p = {x.get("key"): x.get("value", {}) for x in o.get("params", [])}
        if (p.get("rooms", {}) or {}).get("key") == "one":
            continue
        title = o.get("title", "")
        if BAD_TITLE.search(title):
            continue
        price = num((p.get("price") or {}).get("value")) or 0
        rent = num((p.get("rent") or {}).get("value") or (p.get("rent") or {}).get("key"))
        total = price + (rent or 0)
        if total > MAX_PRICE:
            continue
        out.append({"id": "olx" + str(o.get("id")), "title": title, "url": o.get("url"),
                    "price": int(price), "rent": None if rent is None else int(rent),
                    "total": int(total), "area": (p.get("m") or {}).get("key", "")})
    return out


def get_otodom():
    url = ("https://www.otodom.pl/pl/wyniki/wynajem/mieszkanie/slaskie/katowice/katowice/katowice"
           "?limit=72&by=LATEST&direction=DESC&priceMax=%d"
           "&roomsNumber=%%5BTWO%%2CTHREE%%2CFOUR%%2CFIVE%%2CSIX_OR_MORE%%5D" % MAX_PRICE)
    r = requests.get(url, headers=HEADERS, timeout=20)
    r.raise_for_status()
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', r.text, re.S)
    data = json.loads(m.group(1))
    items = data["props"]["pageProps"]["data"]["searchAds"]["items"]
    out = []
    for it in items:
        title = it.get("title", "")
        if BAD_TITLE.search(title) or it.get("roomsNumber") == "ONE":
            continue
        price = num((it.get("totalPrice") or {}).get("value")) or 0
        rent = num((it.get("rentPrice") or {}).get("value"))
        total = price + (rent or 0)
        if total > MAX_PRICE:
            continue
        out.append({"id": "oto" + str(it.get("id")), "title": title,
                    "url": "https://www.otodom.pl/pl/oferta/" + str(it.get("slug")),
                    "price": int(price), "rent": None if rent is None else int(rent),
                    "total": int(total), "area": it.get("areaInSquareMeters", "")})
    return out


def telegram(text):
    base = "https://api.telegram.org/bot" + TELEGRAM_TOKEN
    requests.post(base + "/sendMessage", timeout=20,
                  data={"chat_id": CHAT_ID, "text": text})


def load_seen():
    try:
        with open(SEEN_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None  # None = pierwsze uruchomienie


def save_seen(seen):
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(seen[-3000:], f)


def fmt(a):
    rent = "brak info" if a["rent"] is None else "%d zl" % a["rent"]
    return "%s\n%d zl + czynsz %s = %d zl\n%s m2\n%s" % (
        a["title"], a["price"], rent, a["total"], a["area"], a["url"])


def main():
    seen = load_seen()
    first_run = seen is None
    seen = seen or []
    if first_run:
        telegram("Bot wystartowal. Szukam mieszkan w Katowicach do %d zl." % MAX_PRICE)
    for name, fn in (("OLX", get_olx), ("Otodom", get_otodom)):
        try:
            ads = fn()
        except Exception as e:
            print(name, "blad:", e)
            continue
        for a in ads:
            if a["id"] in seen:
                continue
            seen.append(a["id"])
            if not first_run:
                telegram(fmt(a))
        print(name, "ok, ogloszen:", len(ads))
    save_seen(seen)


if __name__ == "__main__":
    main()

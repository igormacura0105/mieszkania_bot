"""Bot do wynajmu - Katowice (Otodom) -> Telegram. Jedno sprawdzenie na uruchomienie."""
import csv
import html
import json
import os
import re
import time
import requests
from datetime import datetime
from zoneinfo import ZoneInfo

# ====== USTAWIENIA (zmieniasz tylko tutaj) ======
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "")   # z GitHub Secrets
CHAT_ID = os.environ.get("CHAT_ID", "")
MAX_PRICE = 3500                        # czynsz najmu + czynsz administracyjny
MAX_PHOTOS = 10                         # Telegram: maks. 10 zdjec naraz
FAV_TITLE = "ULUBIONE MIESZKANIA KATOWICE"   # nazwa grupy na Telegramie
HEARTBEAT_HOURS = 4                     # co ile godzin napisac "dzialam" (8:00-22:00)
# =================================================

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                         "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
           "Accept-Language": "pl-PL,pl;q=0.9"}
HERE = os.path.dirname(os.path.abspath(__file__))
SEEN_FILE = os.path.join(HERE, "seen.json")
CSV_FILE = os.path.join(HERE, "oferty.csv")
FAV_FILE = os.path.join(HERE, "ulubione.csv")
STATE_FILE = os.path.join(HERE, "state.json")
CSV_COLS = ["ID", "Tytul", "Adres", "Pokoje", "m2", "Czynsz najmu", "Czynsz adm", "Razem",
            "zl za m2", "Kaucja", "Mapa", "Link", "Zdjecie", "Dodano"]
BAD_TITLE = re.compile(r"kawaler|garsonier|studio\b", re.I)
NEXT_DATA = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)
SEARCH_URL = ("https://www.otodom.pl/pl/wyniki/wynajem/mieszkanie/slaskie/katowice/katowice/katowice"
              "?limit=72&by=LATEST&direction=DESC&priceMax=%d"
              "&roomsNumber=%%5BTWO%%2CTHREE%%2CFOUR%%2CFIVE%%2CSIX_OR_MORE%%5D" % MAX_PRICE)
OFFER_URL = "https://www.otodom.pl/pl/oferta/"


def num(x):
    try:
        return float(str(x).replace(" ", "").replace(",", "."))
    except Exception:
        return None


def next_data(url):
    r = requests.get(url, headers=HEADERS, timeout=20)
    r.raise_for_status()
    return json.loads(NEXT_DATA.search(r.text).group(1))["props"]["pageProps"]


def get_search():
    """Lista ogloszen z wyszukiwarki (wstepne filtrowanie)."""
    items = next_data(SEARCH_URL)["data"]["searchAds"]["items"]
    out = []
    for it in items:
        if BAD_TITLE.search(it.get("title", "")) or it.get("roomsNumber") == "ONE":
            continue
        total = (num((it.get("totalPrice") or {}).get("value")) or 0) + \
                (num((it.get("rentPrice") or {}).get("value")) or 0)
        if total > MAX_PRICE:
            continue
        out.append({"id": "oto" + str(it.get("id")), "slug": it.get("slug"),
                    "title": it.get("title", "")})
    return out


def get_details(slug):
    """Szczegoly ogloszenia: ceny, metraz, zdjecia, mapa."""
    ad = next_data(OFFER_URL + slug)["ad"]
    ch = {c.get("key"): c.get("value") for c in ad.get("characteristics", [])}
    loc = ad.get("location") or {}
    coords = loc.get("coordinates") or {}
    street = (((loc.get("address") or {}).get("street")) or {}).get("name", "")
    names = [x.get("fullName") for x in (loc.get("reverseGeocoding") or {}).get("locations", [])
             if x.get("fullName")]
    district = names[-1].split(",")[0] if names else ""
    text = re.sub(r"<[^>]+>", " ", html.unescape(ad.get("description", "") or ""))
    m = re.search(r"[^.\n]*\bmedi[^.\n]*", text, re.I)
    return {
        "price": num(ch.get("price")), "rent": num(ch.get("rent")),
        "deposit": num(ch.get("deposit")), "area": ch.get("m"),
        "rooms": ch.get("rooms_num"),
        "lat": coords.get("latitude"), "lon": coords.get("longitude"),
        "place": ", ".join(x for x in (street, district) if x),
        "photos": [i["url"] for i in ad.get("images", []) if i.get("url")][:MAX_PHOTOS],
        "media": re.sub(r"\s+", " ", m.group(0)).strip()[:160] if m else "",
    }


def tg(method, chat_id=None, **data):
    url = "https://api.telegram.org/bot%s/%s" % (TELEGRAM_TOKEN, method)
    r = requests.post(url, json=dict(chat_id=chat_id or CHAT_ID, **data), timeout=30)
    if r.status_code != 200:
        print("Telegram", method, "blad:", r.status_code, r.text[:200])
        return None
    try:
        return r.json().get("result") or True
    except Exception:
        return True


def msg_ids(res):
    if isinstance(res, list):
        return [m.get("message_id") for m in res if isinstance(m, dict)]
    if isinstance(res, dict):
        return [res.get("message_id")]
    return []


def zl(x):
    return "brak info" if x is None else "%d zl" % round(x)


def send_offer(a, d, chat_id=None, button=True):
    """Wysyla oferte: zdjecia, cena+metraz, mapa. Zwraca id wyslanych wiadomosci."""
    url = OFFER_URL + a["slug"]
    ids = []
    ph = d["photos"]
    if len(ph) >= 2:
        media = [{"type": "photo", "media": u} for u in ph]
        media[0]["caption"] = a["title"][:1000]
        ids += msg_ids(tg("sendMediaGroup", chat_id, media=media))
    elif len(ph) == 1:
        ids += msg_ids(tg("sendPhoto", chat_id, photo=ph[0], caption=a["title"][:1000]))
    total = (d["price"] or 0) + (d["rent"] or 0)
    lines = [a["title"], "",
             "CENA",
             "Czynsz najmu: " + zl(d["price"]),
             "Czynsz administracyjny: " + zl(d["rent"]),
             "RAZEM miesiecznie: %d zl" % total,
             "Kaucja (jednorazowo): " + zl(d["deposit"])]
    if d["media"]:
        lines.append("Media (z opisu): " + d["media"])
    lines += ["", "METRAZ: %s m2, pokoje: %s" % (d["area"] or "?", d["rooms"] or "?")]
    if d["place"]:
        lines.append("Adres: " + d["place"])
    lines += ["", url]
    kb = []
    if d["lat"] and d["lon"]:
        kb.append([{"text": "\U0001F4CD Google Maps (satelita)",
                    "url": "https://maps.google.com/?q=%s,%s&t=k&z=19" % (d["lat"], d["lon"])}])
    if button:
        kb.append([{"text": "\u2764\ufe0f Zapisz do ulubionych", "callback_data": "fav:" + a["id"]}])
    extra = {"reply_markup": {"inline_keyboard": kb}} if kb else {}
    ids += msg_ids(tg("sendMessage", chat_id, text="\n".join(lines),
                      disable_web_page_preview=True, **extra))
    return [i for i in ids if i]


def load_seen():
    try:
        with open(SEEN_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None  # None = pierwsze uruchomienie


def save_seen(seen):
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(seen[-3000:], f)


def load_offers():
    try:
        with open(CSV_FILE, encoding="utf-8", newline="") as f:
            rows = list(csv.reader(f))[1:]
        return {r[0]: r for r in rows if r}
    except Exception:
        return {}


def save_offers(rows):
    with open(CSV_FILE, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(CSV_COLS)
        w.writerows(rows)


def make_row(a, d, day):
    total = (d["price"] or 0) + (d["rent"] or 0)
    area = num(d["area"])
    maps = "https://www.google.com/maps?q=%s,%s" % (d["lat"], d["lon"]) if d["lat"] and d["lon"] else ""
    return [a["id"], a["title"], d["place"], d["rooms"] or "", d["area"] or "",
            int(d["price"] or 0), "" if d["rent"] is None else int(d["rent"]), int(total),
            round(total / area, 1) if area else "",
            "" if d["deposit"] is None else int(d["deposit"]),
            maps, OFFER_URL + a["slug"], d["photos"][0] if d["photos"] else "", day]


def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            st = json.load(f)
    except Exception:
        st = {}
    st.setdefault("offset", 0)
    st.setdefault("msgmap", {})
    st.setdefault("cache", {})
    st.setdefault("fav_chat", None)
    return st


def save_state(st):
    while len(st["msgmap"]) > 3000:
        st["msgmap"].pop(next(iter(st["msgmap"])))
    while len(st["cache"]) > 800:
        st["cache"].pop(next(iter(st["cache"])))
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False)


def load_favs():
    try:
        with open(FAV_FILE, encoding="utf-8", newline="") as f:
            rows = list(csv.reader(f))[1:]
        return {r[0]: r for r in rows if r}
    except Exception:
        return {}


def save_favs(favs):
    with open(FAV_FILE, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(CSV_COLS + ["Zapisano"])
        w.writerows(favs.values())


def add_favorite(oid, st, favs):
    if oid in favs:
        return
    row = st["cache"].get(oid)
    if not row:
        tg("sendMessage", text="Nie mam danych tej oferty (mogla wygasnac), wiec jej nie zapisalem.")
        return
    favs[oid] = list(row) + [time.strftime("%Y-%m-%d")]
    title = row[1]
    if st.get("fav_chat"):
        slug = row[11].replace(OFFER_URL, "")
        try:
            send_offer({"id": oid, "slug": slug, "title": title}, get_details(slug),
                       chat_id=st["fav_chat"], button=False)
        except Exception as e:
            print("Ulubione blad:", oid, e)
            tg("sendMessage", st["fav_chat"], text="%s\n%s zl razem\n%s" % (title, row[7], row[11]))
        tg("sendMessage", text="\u2764\ufe0f Zapisano w ulubionych: " + title)
    else:
        tg("sendMessage", text="\u2764\ufe0f Zapisano w arkuszu: %s\n(Czat %s nie jest jeszcze podlaczony.)"
           % (title, FAV_TITLE))


def process_updates(st, favs):
    """Czyta klikniecia przycisku i reakcje na Telegramie."""
    try:
        r = requests.get("https://api.telegram.org/bot%s/getUpdates" % TELEGRAM_TOKEN, timeout=30, params={
            "offset": st["offset"], "timeout": 0,
            "allowed_updates": json.dumps(["message", "callback_query", "message_reaction",
                                           "my_chat_member", "channel_post"])})
        updates = r.json().get("result", [])
    except Exception as e:
        print("getUpdates blad:", e)
        return
    for u in updates:
        st["offset"] = u["update_id"] + 1
        for key in ("message", "my_chat_member", "channel_post"):
            chat = (u.get(key) or {}).get("chat") or {}
            if (chat.get("title") or "").upper().startswith("ULUBIONE MIESZKANIA") and st.get("fav_chat") != chat.get("id"):
                st["fav_chat"] = chat["id"]
                print("Podlaczono czat ulubionych:", chat["id"])
        cb = u.get("callback_query")
        if cb and str((cb.get("message") or {}).get("chat", {}).get("id")) == str(CHAT_ID):
            data = cb.get("data") or ""
            if data.startswith("fav:"):
                add_favorite(data[4:], st, favs)
        mr = u.get("message_reaction")
        if mr and str((mr.get("chat") or {}).get("id")) == str(CHAT_ID):
            new = [x.get("emoji", "") for x in mr.get("new_reaction", [])]
            old = [x.get("emoji", "") for x in mr.get("old_reaction", [])]
            heart = lambda L: any(e.startswith("\u2764") for e in L)
            oid = st["msgmap"].get(str(mr.get("message_id")))
            if oid and heart(new) and not heart(old):
                add_favorite(oid, st, favs)


def main():
    seen = load_seen()
    first_run = seen is None
    seen = seen or []
    offers = load_offers()
    st = load_state()
    favs = load_favs()
    today = time.strftime("%Y-%m-%d")
    if first_run:
        tg("sendMessage", text="Bot wystartowal. Szukam mieszkan w Katowicach do %d zl." % MAX_PRICE)
    if not first_run:
        process_updates(st, favs)
    try:
        ads = get_search()
    except Exception as e:
        print("Otodom blad:", e)
        if not first_run and time.time() - st.get("err", 0) > 3600:
            tg("sendMessage", text="\u26a0\ufe0f Bot nie moze pobrac ofert z Otodom: %s" % str(e)[:150])
            st["err"] = time.time()
        save_favs(favs)
        save_state(st)
        return
    print("Otodom ok, ogloszen:", len(ads))
    rows = []
    for a in ads:
        is_new = a["id"] not in seen
        row = offers.get(a["id"])
        d = None
        if row is None or (is_new and not first_run):
            try:
                d = get_details(a["slug"])
            except Exception as e:
                print("Szczegoly blad:", a["id"], e)
                continue  # sprobuje ponownie przy nastepnym uruchomieniu
            time.sleep(0.5)
            if (d["price"] or 0) + (d["rent"] or 0) > MAX_PRICE or d["rooms"] == "1":
                if is_new:
                    seen.append(a["id"])
                continue
            if row is None:
                row = make_row(a, d, today)
        rows.append(row)
        st["cache"][a["id"]] = row[:12] + [""] + row[13:]
        if is_new:
            seen.append(a["id"])
            if not first_run and d:
                for mid in send_offer(a, d):
                    st["msgmap"][str(mid)] = a["id"]
                st["hb"] = time.time()
                time.sleep(1)
    if not first_run:
        now = time.time()
        hour = datetime.now(ZoneInfo("Europe/Warsaw")).hour
        if "hb" not in st:
            st["hb"] = now
        elif now - st["hb"] >= HEARTBEAT_HOURS * 3600 and 8 <= hour < 22:
            tg("sendMessage", text="\u2705 Bot dziala, ale nowych ofert nie ma. Aktywnych ofert: %d." % len(rows))
            st["hb"] = now
    save_offers(rows)
    save_favs(favs)
    save_state(st)
    save_seen(seen)


if __name__ == "__main__":
    main()

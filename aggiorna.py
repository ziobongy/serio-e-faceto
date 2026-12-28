#!/usr/bin/env python3
"""Legge i feed, scrive sito/notizie.json e manda gli avvisi su Telegram.

Solo libreria standard. Se una fonte non risponde, restano le sue ultime voci.
"""
import hashlib
import html
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from zoneinfo import ZoneInfo

BASE = Path(__file__).resolve().parent
ROMA = ZoneInfo("Europe/Rome")
AGENTE = "Mozilla/5.0 (compatible; SerioEFaceto/1.0; lettore RSS personale)"
ORE_MAX = {"serio": 36, "faceto": 72, "video": 24 * 14}
MAX_PER_FONTE = 25
VUOTE = set("""alla alle allo agli anche ancora ansa come con contro cosa dagli dal dalla dalle
dallo degli dei del della delle dello dopo dove ecco era fra gli hanno nel nella nelle nello negli
non per perche piu poi prima quando quello questa questo sia sono stata stati stato sua sue sugli sui
sul sulla sulle suo tra una uno verso video foto diretta live oggi ieri che chi the and""".split())


# ---------- rete ----------
def scarica(url, tentativi=3):
    for n in range(tentativi):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": AGENTE, "Accept-Language": "it"})
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.read(5_000_000)
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if n == tentativi - 1:
                raise
            time.sleep(2 * (n + 1))


def telegram(testo):
    """True se il messaggio è partito. Non stampa mai il token."""
    token, chat = os.getenv("TELEGRAM_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    corpo = json.dumps({"chat_id": chat, "text": testo, "parse_mode": "HTML"}).encode()
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", corpo,
                                 {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status == 200
    except urllib.error.HTTPError as e:
        print(f"::warning::Telegram ha risposto {e.code}: controlla token e chat id")
    except Exception as e:
        print(f"::warning::Telegram non raggiungibile ({type(e).__name__})")
    return False


# ---------- lettura feed ----------
def nome(el):
    return el.tag.rsplit("}", 1)[-1].lower() if isinstance(el.tag, str) else ""


def testo(s, limite=None):
    s = html.unescape(re.sub(r"<[^>]+>", " ", html.unescape(s or "")))
    s = re.sub(r"\s+", " ", s).strip()
    if limite and len(s) > limite:
        s = s[:limite].rsplit(" ", 1)[0].rstrip(" ,;:.") + "…"
    return s


def url_ok(u):
    u = (u or "").strip()
    return u if re.match(r"https?://", u) else ""


MESI = dict(zip("gen mag giu lug ago set ott dic".split(), "Jan May Jun Jul Aug Sep Oct Dec".split()))


def quando(s):
    # Alcuni feed scrivono la data in italiano: "lun, 28 dic 2026 21:45:00 GMT"
    s = re.sub(r"^\s*\w{3},\s*", "", s or "")
    s = re.sub(r"\b(" + "|".join(MESI) + r")\b", lambda m: MESI[m[1].lower()], s, flags=re.I)
    try:
        d = parsedate_to_datetime(s)
    except (TypeError, ValueError):
        try:
            d = datetime.fromisoformat((s or "").strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


def leggi_feed(dati, fonte, sezione, categoria, adesso):
    voci = []
    for it in ET.fromstring(dati).iter():
        if nome(it) not in ("item", "entry"):
            continue
        c, img, link, yt = {}, "", "", ""
        for el in it.iter():
            n = nome(el)
            if n == "link" and el.get("href"):
                if el.get("rel", "alternate") == "alternate":
                    link = link or el.get("href")
            elif n in ("enclosure", "content", "thumbnail") and el.get("url"):
                tipo = el.get("type", "") + el.get("medium", "")
                if n == "thumbnail" or "image" in tipo:
                    img = img or el.get("url")
            elif n == "videoid":
                yt = (el.text or "").strip()
            elif n not in c and el.text:
                c[n] = el.text
        link = url_ok(link or c.get("link")) or url_ok(c.get("guid"))
        titolo = testo(c.get("title"))
        data = quando(c.get("pubdate") or c.get("published") or c.get("updated") or c.get("date"))
        if not (link and titolo and data):
            continue
        if not re.fullmatch(r"[\w-]{11}", yt):
            yt = ""
        if yt:
            img = f"https://i.ytimg.com/vi/{yt}/hqdefault.jpg"
        voci.append({
            "id": hashlib.sha1(link.encode()).hexdigest()[:12], "s": sezione, "c": categoria,
            "f": fonte, "t": titolo, "d": "" if yt else testo(c.get("description") or c.get("summary"), 160),
            "u": link, "p": min(data, adesso).isoformat(timespec="seconds"),
            "img": url_ok(img).replace("http://", "https://"), "yt": yt})
    voci.sort(key=lambda v: v["p"], reverse=True)
    uniche = {}
    for v in voci:  # certi feed ripetono la stessa notizia con link diversi
        uniche.setdefault(v["t"], v)
    return list(uniche.values())[:MAX_PER_FONTE]


def id_canale(canale, stato):
    if canale.get("id"):
        return canale["id"]
    noti = stato.setdefault("canali", {})
    h = canale["handle"]
    if h not in noti:
        pagina = scarica(f"https://www.youtube.com/{h}").decode("utf-8", "replace")
        m = (re.search(r'youtube\.com/channel/(UC[\w-]{22})"', pagina)
             or re.search(r'"externalId":"(UC[\w-]{22})"', pagina))
        if not m:
            raise ValueError("ID del canale non trovato: scrivilo a mano in fonti.json")
        noti[h] = m[1]
    return noti[h]


def raccogli(conf, vecchie, stato, adesso):
    tutte, salute = [], []
    lavori = [(f["nome"], f["sezione"], f["categoria"], lambda f=f: f["url"]) for f in conf["feed"]]
    lavori += [(y["nome"], "faceto", y["categoria"],
                lambda y=y: "https://www.youtube.com/feeds/videos.xml?channel_id=" + id_canale(y, stato))
               for y in conf["youtube"]]
    for fonte, sezione, cat, trova_url in lavori:
        nuove, errore = [], ""
        try:
            nuove = leggi_feed(scarica(trova_url()), fonte, sezione, cat, adesso)
            if not nuove:
                errore = "nessuna voce leggibile"
        except Exception as e:  # una fonte rotta non deve fermare le altre
            errore = f"{type(e).__name__}: {e}"[:140]
        if errore:
            print(f"::warning::{fonte}: {errore}")
        visti = {v["id"] for v in nuove} | {v["t"] for v in nuove}
        nuove += [v for v in vecchie if v["f"] == fonte and v["id"] not in visti and v["t"] not in visti]
        for v in nuove:
            limite = ORE_MAX["video" if v["yt"] else sezione]
            if adesso - datetime.fromisoformat(v["p"]) <= timedelta(hours=limite):
                tutte.append(v)
        salute.append({"nome": fonte, "ok": not errore})
    return tutte, salute


# ---------- stesso fatto su più testate ----------
def parole(titolo):
    s = unicodedata.normalize("NFKD", titolo.lower()).encode("ascii", "ignore").decode()
    return {p[:6] for p in re.findall(r"[a-z0-9]{3,}", s) if p not in VUOTE}


def simili(a, b):
    comuni = len(a & b)
    return comuni >= 3 and comuni / min(len(a), len(b)) >= 0.5


def raggruppa(voci):
    gruppi = []
    for v in sorted(voci, key=lambda v: v["p"], reverse=True):
        w = parole(v["t"])
        g = next((g for g in gruppi if any(simili(w, x) for x in g["w"])), None)
        if g:
            g["v"].append(v)
            g["w"].append(w)
        else:
            gruppi.append({"v": [v], "w": [w]})
    storie = []
    for g in gruppi:
        fonti = {}
        for v in g["v"]:
            fonti.setdefault(v["f"], v["u"])
        capo = next((v for v in g["v"] if v["img"]), g["v"][0])
        storie.append({**capo, "p": g["v"][0]["p"], "fonti": [{"f": f, "u": u} for f, u in fonti.items()]})
    return storie


def peso(v, adesso):
    ore = (adesso - datetime.fromisoformat(v["p"])).total_seconds() / 3600
    return len(v["fonti"]) * 6 - ore


# ---------- avvisi ----------
def in_silenzio(ora, dalle, alle):
    return (ora >= dalle or ora < alle) if dalle > alle else dalle <= ora < alle


def avvisa(storie, stato, imp, adesso, invia):
    locale = adesso.astimezone(ROMA)
    oggi, ora = locale.date().isoformat(), locale.strftime("%H:%M")
    limite = (adesso - timedelta(hours=48)).isoformat()
    avvisi = stato["avvisi"] = [a for a in stato.get("avvisi", []) if a["quando"] >= limite]
    if in_silenzio(ora, imp["silenzio_dalle"], imp["silenzio_alle"]):
        return
    recente = (adesso - timedelta(hours=12)).isoformat()

    def gia_detto(s):
        return any(a["id"] == s["id"] or simili(parole(a["t"]), parole(s["t"])) for a in avvisi)

    def candidate():
        return [s for s in storie if len(s["fonti"]) >= imp["testate_minime_per_avviso"]
                and s["p"] >= recente and not gia_detto(s)]

    for _ in range(imp["avvisi_massimi_per_giro"]):
        usati = sum(a["giorno"] == oggi for a in avvisi)
        coda = candidate()
        if not coda or usati >= imp["avvisi_massimi_al_giorno"]:
            break
        s = coda[0]
        nomi = ", ".join(f["f"] for f in s["fonti"])
        if not invia(f'<b>{html.escape(s["t"])}</b>\n{html.escape(nomi)}\n{html.escape(s["u"])}'):
            return
        avvisi.append({"id": s["id"], "t": s["t"], "u": s["u"], "giorno": oggi,
                       "quando": adesso.isoformat(timespec="seconds")})

    if ora >= imp["riepilogo_dalle"] and stato.get("riepilogo") != oggi:
        resto = candidate()[:8]
        righe = [f'• <a href="{html.escape(s["u"])}">{html.escape(s["t"])}</a>' for s in resto]
        if not righe or invia("<b>Riepilogo della sera</b>\n" + "\n".join(righe)):
            stato["riepilogo"] = oggi


# ---------- avvio ----------
def leggi_json(p, base):
    try:
        return json.loads(p.read_text("utf-8"))
    except (OSError, ValueError):
        return base


def scrivi_json(p, dati):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(dati, ensure_ascii=False, indent=1) + "\n", "utf-8")


def main(adesso=None, base=BASE):
    adesso = adesso or datetime.now(timezone.utc)
    conf = json.loads((base / "fonti.json").read_text("utf-8"))
    stato = leggi_json(base / "dati/stato.json", {})
    voci, salute = raccogli(conf, stato.get("voci", []), stato, adesso)
    if not voci:
        sys.exit("Nessuna fonte ha risposto: lascio online la versione precedente.")
    storie = sorted(raggruppa([v for v in voci if v["s"] == "serio"]),
                    key=lambda v: peso(v, adesso), reverse=True)
    if os.getenv("TELEGRAM_TOKEN") and os.getenv("TELEGRAM_CHAT_ID"):
        avvisa(storie, stato, conf["impostazioni"], adesso, telegram)
    else:
        print("Telegram non configurato: nessun avviso inviato.")
    stato["voci"] = voci
    scrivi_json(base / "dati/stato.json", stato)
    scrivi_json(base / "sito/notizie.json", {
        "aggiornato": adesso.isoformat(timespec="seconds"),
        "serio": storie[:40],
        "faceto": sorted((v for v in voci if v["s"] == "faceto"), key=lambda v: v["p"], reverse=True)[:80],
        "avvisi": stato.get("avvisi", [])[::-1], "fonti": salute})
    print(f"{len(storie)} notizie, {sum(s['ok'] for s in salute)} fonti su {len(salute)} funzionanti.")


if __name__ == "__main__":
    main()

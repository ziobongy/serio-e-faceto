#!/usr/bin/env python3
"""Legge i feed, scrive sito/notizie.json e manda gli avvisi su Telegram.

Solo libreria standard. Se una fonte non risponde, restano le sue ultime voci.
"""
import hashlib
import html
import json
import math
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from zoneinfo import ZoneInfo

BASE = Path(__file__).resolve().parent
ROMA = ZoneInfo("Europe/Rome")
AGENTE = "Mozilla/5.0 (compatible; SerioEFaceto/1.0; lettore RSS personale)"
ORE_MAX = {"serio": 36, "faceto": 72, "tech": 72, "github": 24 * 8, "video": 24 * 14}
MAX_PER_FONTE = 40
VUOTE = set("""alla alle allo agli anche ancora ansa come con contro cosa dagli dal dalla dalle
dallo degli dei del della delle dello dopo dove ecco era fra gli hanno nel nella nelle nello negli
non per perche piu poi prima quando quello questa questo sia sono stata stati stato sua sue sugli sui
sul sulla sulle suo tra una uno verso video foto diretta live oggi ieri che chi the and""".split())


# ---------- rete ----------
def scarica(url, tentativi=3):
    for n in range(tentativi):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": AGENTE, "Accept-Language": "it"})
            if url.startswith("https://api.github.com/") and os.getenv("GITHUB_TOKEN"):
                req.add_unredirected_header("Authorization", "Bearer " + os.environ["GITHUB_TOKEN"])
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


def leggi_feed(dati, fonte, sezione, categoria, adesso, regole=None):
    regole = regole or {}
    escludi = regole.get("escludi")
    voci = []
    for it in ET.fromstring(dati).iter():
        if nome(it) not in ("item", "entry"):
            continue
        c, img, link, yt, etichette = {}, "", "", "", set()
        for el in it.iter():
            n = nome(el)
            if n == "link" and el.get("href"):
                if el.get("rel", "alternate") == "alternate":
                    link = link or el.get("href")
            elif n in ("enclosure", "content", "thumbnail") and el.get("url"):
                tipo = el.get("type", "") + el.get("medium", "")
                if n == "thumbnail" or "image" in tipo:
                    img = img or el.get("url")
            elif n == "category" and el.text:
                etichette.add(el.text.strip().lower())
            elif n == "videoid":
                yt = (el.text or "").strip()
            elif n not in c and el.text:
                c[n] = el.text
        link = url_ok(link or c.get("link")) or url_ok(c.get("guid"))
        titolo = testo(c.get("title"))
        data = quando(c.get("pubdate") or c.get("published") or c.get("updated") or c.get("date"))
        if not (link and titolo and data) or (escludi and re.search(escludi, titolo, re.I)):
            continue
        if etichette & {e.lower() for e in regole.get("escludi_etichette", [])}:
            continue
        # "etichette": {"AI": "AI"} sposta in un'altra categoria le voci con quell'etichetta
        cat = next((x for e, x in regole.get("etichette", {}).items() if e.lower() in etichette), categoria)
        if not re.fullmatch(r"[\w-]{11}", yt):
            yt = ""
        if yt:
            img = f"https://i.ytimg.com/vi/{yt}/hqdefault.jpg"
        voci.append({
            "id": hashlib.sha1(link.encode()).hexdigest()[:12], "s": sezione, "c": cat,
            "f": fonte, "t": titolo, "d": "" if yt else testo(c.get("description") or c.get("summary"), 160),
            "u": link, "p": min(data, adesso).isoformat(timespec="seconds"),
            "img": url_ok(img).replace("http://", "https://"), "yt": yt})
        punti = re.search(r"Points: (\d+)", c.get("description", ""))
        if regole.get("hacker_news") and punti:
            commenti = re.search(r"# Comments: (\d+)", c["description"])
            voci[-1].update(n=int(punti[1]), d=f'{punti[1]} punti, {commenti[1] if commenti else 0} commenti',
                            fonti=[{"f": fonte, "u": link, "l": "Leggi l’articolo"}])
            if url_ok(c.get("comments")):
                voci[-1]["fonti"].append({"f": fonte, "u": url_ok(c["comments"]), "l": "Commenti su Hacker News"})
    voci.sort(key=lambda v: v["p"], reverse=True)
    uniche = {}
    for v in voci:  # certi feed ripetono la stessa notizia con link diversi
        uniche.setdefault(v["t"], v)
    return list(uniche.values())[:MAX_PER_FONTE]


def leggi_github(dati, fonte, categoria, adesso):
    """Risposta dell'API di ricerca GitHub: repository recenti ordinati per stelle."""
    voci = []
    for r in json.loads(dati)["items"]:
        link, data = url_ok(r.get("html_url")), quando(r.get("created_at"))
        if link and data:
            voci.append({
                "id": hashlib.sha1(link.encode()).hexdigest()[:12], "s": "tech", "c": categoria, "f": fonte,
                "t": testo(r["full_name"]), "d": testo(r.get("description"), 200), "u": link,
                "p": min(data, adesso).isoformat(timespec="seconds"), "img": "", "yt": "",
                "n": int(r["stargazers_count"]), "lang": testo(r.get("language")),
                "fonti": [{"f": fonte, "u": link, "l": "Apri su GitHub"}]})
    return voci


def url_github(conf, adesso):
    dal = (adesso - timedelta(days=conf["giorni"])).date().isoformat()
    return ("https://api.github.com/search/repositories?q=created:%3E%3D" + dal
            + f"&sort=stars&order=desc&per_page={conf['quanti']}")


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
    lavori = [(f["nome"], f["sezione"], f["categoria"], lambda f=f: f["url"], f)
              for f in conf["feed"]]
    lavori += [(y["nome"], "faceto", y["categoria"],
                lambda y=y: "https://www.youtube.com/feeds/videos.xml?channel_id=" + id_canale(y, stato),
                y) for y in conf["youtube"]]
    if conf.get("github"):
        g = conf["github"]
        lavori.append((g["nome"], "tech", g["categoria"], lambda: url_github(g, adesso), "github"))
    for fonte, sezione, cat, trova_url, regole in lavori:
        nuove, errore = [], ""
        try:
            dati = scarica(trova_url())
            nuove = (leggi_github(dati, fonte, cat, adesso) if regole == "github"
                     else leggi_feed(dati, fonte, sezione, cat, adesso, regole))
            if not nuove:
                errore = "nessuna voce leggibile"
        except Exception as e:  # una fonte rotta non deve fermare le altre
            errore = f"{type(e).__name__}: {e}"[:140]
        if errore:
            print(f"::warning::{fonte}: {errore}")
        visti = {v["id"] for v in nuove} | {v["t"] for v in nuove}
        if regole != "github" or errore:  # la classifica GitHub si sostituisce per intero
            nuove += [v for v in vecchie if v["f"] == fonte and v["id"] not in visti and v["t"] not in visti]
        for v in nuove:
            limite = ORE_MAX["video" if v["yt"] else "github" if regole == "github" else sezione]
            if adesso - datetime.fromisoformat(v["p"]) <= timedelta(hours=limite):
                tutte.append(v)
        salute.append({"nome": fonte, "ok": not errore})
    return tutte, salute


# ---------- stesso fatto su più testate ----------
SOGLIA = 0.22  # più alta: unisce meno storie; più bassa: ne unisce di più
SINONIMI = [(re.compile(r), f" {x} ") for r, x in (
    (r"\bstati uniti\b|\bamerican\w+|\bstatunit\w+|\bwashington\b", "usa"),
    (r"\bcuban\w+|\bavana\b", "cuba"),
    (r"\bruss\w+|\bmosca\b|\bcremlino\b", "russia"),
    (r"\bucrain\w+|\bkiev\b", "ucraina"),
    (r"\bcines\w+|\bpechino\b", "cina"),
    (r"\bisraelian\w+|\btel aviv\b", "israele"),
    (r"\biranian\w+|\bteheran\b", "iran"),
    (r"\b(attacc|raid|bombard|colpit)\w*", "attacco"))]


def parole(t):
    t = re.sub(r"['’]", " ", t.lower())
    t = unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode()
    for r, x in SINONIMI:
        t = r.sub(x, t)
    return [p[:6] for p in re.findall(r"[a-z0-9]{3,}", t) if p not in VUOTE]


def pesi(voci):
    """Per ogni voce, parole pesate: il titolo conta di più, le parole comuni di meno."""
    conti = []
    for v in voci:
        c = Counter(set(parole(v["t"])))
        for p in set(parole(v["d"])):
            c[p] += 0.4
        conti.append(c)
    frequenza = Counter(p for c in conti for p in c)
    ris = []
    for c in conti:
        w = {p: n * math.log(1 + len(voci) / frequenza[p]) for p, n in c.items()}
        norma = math.sqrt(sum(x * x for x in w.values())) or 1
        ris.append({p: x / norma for p, x in w.items()})
    return ris


def raggruppa(voci):
    voci = sorted(voci, key=lambda v: v["p"])
    w = pesi(voci)

    def vicinanza(i, gruppo):
        return sum(sum(x * w[j].get(p, 0) for p, x in w[i].items()) for j in gruppo) / len(gruppo)

    gruppi = []
    for i in range(len(voci)):
        punti, g = max(((vicinanza(i, g), g) for g in gruppi), key=lambda x: x[0], default=(0, None))
        if punti >= SOGLIA:
            g.append(i)
        else:
            gruppi.append([i])
    storie = []
    for g in gruppi:
        articoli = [voci[i] for i in reversed(g)]  # dal più recente
        fonti = {}
        for v in articoli:
            fonti.setdefault(v["f"], v["u"])
        # Titolo dall'articolo più recente, foto dal primo che ne ha una
        img = next((v["img"] for v in articoli if v["img"]), "")
        storie.append({**articoli[0], "img": img, "ids": [v["id"] for v in articoli],
                       "fonti": [{"f": f, "u": u} for f, u in fonti.items()]})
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

    # Ricorda anche gli articoli che si aggiungono a una storia già segnalata
    for s in storie:
        for a in avvisi:
            if set(a["ids"]) & set(s["ids"]):
                a["ids"] = sorted(set(a["ids"]) | set(s["ids"]))
    detti = lambda: {i for a in avvisi for i in a["ids"]}

    # Temi che dominano la giornata: pochi avvisi ciascuno, il resto nel riepilogo
    diffuse = Counter(p for s in storie for p in set(parole(s["t"])))
    temi = {p for p, n in diffuse.items() if n >= max(4, len(storie) * 0.15)} - {"usa", "trump", "attacc"}

    def tema_pieno(s):
        return any(sum(a["giorno"] == oggi and t in parole(a["t"]) for a in avvisi)
                   >= imp["avvisi_massimi_per_tema"] for t in temi & set(parole(s["t"])))

    def candidate():
        gia = detti()
        return [s for s in storie if len(s["fonti"]) >= imp["testate_minime_per_avviso"]
                and s["p"] >= recente and not gia & set(s["ids"])]

    for _ in range(imp["avvisi_massimi_per_giro"]):
        usati = sum(a["giorno"] == oggi for a in avvisi)
        coda = [s for s in candidate() if not tema_pieno(s)]
        if not coda or usati >= imp["avvisi_massimi_al_giorno"]:
            break
        s = coda[0]
        nomi = ", ".join(f["f"] for f in s["fonti"])
        if not invia(f'<b>{html.escape(s["t"])}</b>\n{html.escape(nomi)}\n{html.escape(s["u"])}'):
            return
        avvisi.append({"ids": s["ids"], "t": s["t"], "u": s["u"], "giorno": oggi,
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
        if not stato.get("telegram_ok"):  # una volta sola, anche di notte
            stato["telegram_ok"] = telegram("<b>Serio e faceto</b>\nAvvisi attivi: tutto funziona.")
            print("Messaggio di prova:", "inviato" if stato["telegram_ok"] else "NON inviato")
        avvisa(storie, stato, conf["impostazioni"], adesso, telegram)
    else:
        print("Telegram non configurato: nessun avviso inviato.")
    stato["voci"] = voci
    scrivi_json(base / "dati/stato.json", stato)
    scrivi_json(base / "sito/notizie.json", {
        "aggiornato": adesso.isoformat(timespec="seconds"),
        "serio": storie[:40],
        "faceto": sorted((v for v in voci if v["s"] == "faceto"), key=lambda v: v["p"], reverse=True)[:80],
        "tech": sorted((v for v in voci if v["s"] == "tech"), key=lambda v: (v.get("n", 0), v["p"]), reverse=True),
        "avvisi": stato.get("avvisi", [])[::-1], "fonti": salute})
    print(f"{len(storie)} notizie, {sum(s['ok'] for s in salute)} fonti su {len(salute)} funzionanti.")


if __name__ == "__main__":
    main()

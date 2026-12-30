import json
import shutil
import tempfile
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from unittest import mock

import aggiorna as a

ORA = datetime(2026, 12, 29, 11, 0, tzinfo=timezone.utc)
IMP = json.loads((a.BASE / "fonti.json").read_text("utf-8"))["impostazioni"]
TERREMOTO = {"ansa": "Forte terremoto in Islanda, evacuata la capitale",
             "sky": "Islanda, terremoto di magnitudo 6: capitale evacuata",
             "agi": "Terremoto Islanda: evacuata parte della capitale"}


def rss(*titoli, ore=1):
    d = format_datetime(ORA - timedelta(hours=ore))
    return ("<rss><channel>" + "".join(
        f"<item><title><![CDATA[{t}]]></title><link>https://es.it/{abs(hash(t))}</link>"
        f"<description>&lt;p&gt;Testo &lt;b&gt;breve&lt;/b&gt;&lt;/p&gt;</description><pubDate>{d}</pubDate></item>"
        for t in titoli) + "</channel></rss>").encode()


def rete(url, **_):
    for k, t in TERREMOTO.items():
        if k in url:
            return rss(t, f"Altra storia solo di {k} numero {len(k)}")
    if "api.github.com" in url:
        return json.dumps({"items": [{"full_name": "a/b", "html_url": "https://github.com/a/b", "description": None,
                                      "language": None, "stargazers_count": 9, "created_at": "2026-12-27T00:00:00Z"}]}).encode()
    if "youtube.com/@" in url:
        return b'<link rel="canonical" href="https://www.youtube.com/channel/UC' + b"a" * 22 + b'">'
    if "videos.xml" in url:
        return f'''<feed xmlns="http://www.w3.org/2005/Atom" xmlns:yt="http://www.youtube.com/xml/schemas/2015">
        <entry><yt:videoId>abcdefghi{url[-2:]}</yt:videoId><title>Monologo</title>
        <link rel="alternate" href="https://www.youtube.com/watch?v={url[-5:]}"/>
        <published>{ORA.isoformat()}</published></entry></feed>'''.encode()
    if "lercio" in url:
        raise urllib.error.URLError("giù")
    return rss("Titolo qualunque di " + url)


def storia(i, n=3, ore=1):
    parola = ["alfa", "bravo", "charlie", "delta", "echo", "foxtrot", "golf", "hotel"][i]
    return {"ids": [str(i)], "t": f"{parola}uno {parola}due {parola}tre {parola}", "u": "https://x.it/" + str(i),
            "p": (ORA - timedelta(hours=ore)).isoformat(), "fonti": [{"f": str(k), "u": ""} for k in range(n)]}


class Prove(unittest.TestCase):
    def giro(self, base):
        with mock.patch.object(a, "scarica", rete), mock.patch.dict("os.environ", clear=True):
            a.main(ORA, base)
        return json.loads((base / "sito/notizie.json").read_text("utf-8"))

    def test_giro_completo(self):
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            shutil.copy(a.BASE / "fonti.json", base)
            d = self.giro(base)
            self.assertEqual(len(d["serio"][0]["fonti"]), 3)
            self.assertEqual(d["serio"][0]["d"], "Testo breve")
            self.assertTrue(any(v["yt"] for v in d["faceto"]))
            self.assertEqual([v["t"] for v in d["tech"] if v["c"] == "GitHub"], ["a/b"])
            self.assertEqual([f["nome"] for f in d["fonti"] if not f["ok"]], ["Lercio (satira)"])
            self.assertEqual(len(self.giro(base)["faceto"]), len(d["faceto"]))

    def test_limite_per_tema(self):
        storie, stato, inviati = [storia(i) for i in range(6)], {}, []
        for s in storie:
            s["t"] = "Cuba " + s["t"]
        for _ in range(4):
            a.avvisa(storie, stato, IMP, ORA, lambda t: inviati.append(t) or True)
        self.assertEqual(len(inviati), IMP["avvisi_massimi_per_tema"])

    def test_storia_che_cresce_non_si_ripete(self):
        s, stato, inviati = storia(0), {}, []
        for ids in (["0"], ["9", "0"], ["9"]):
            a.avvisa([{**s, "ids": ids}], stato, IMP, ORA, lambda t: inviati.append(t) or True)
        self.assertEqual(len(inviati), 1)

    def test_etichette_e_hacker_news(self):
        def voce(extra):
            return (f"<rss><item><title>T</title><link>https://a.it/1</link><pubDate>{format_datetime(ORA)}</pubDate>"
                    f"{extra}</item></rss>").encode()
        r = {"etichette": {"AI": "AI"}, "escludi_etichette": ["Offerte"]}
        leggi = lambda x, r: a.leggi_feed(voce(x), "f", "tech", "Informatica", ORA, r)
        self.assertEqual(leggi("<category>news</category><category>AI</category>", r)[0]["c"], "AI")
        self.assertEqual(leggi("<category>Offerte</category>", r), [])
        v = leggi("<description>&lt;p&gt;Points: 210&lt;/p&gt;&lt;p&gt;# Comments: 33&lt;/p&gt;</description>"
                  "<comments>https://news.ycombinator.com/item?id=1</comments>", {"hacker_news": True})[0]
        self.assertEqual((v["n"], v["d"], len(v["fonti"])), (210, "210 punti, 33 commenti", 2))

    def test_data_italiana_e_link_nel_guid(self):
        x = b"<rss><item><title>T</title><guid>https://a.it/1</guid><pubDate>lun, 28 dic 2026 21:45:00 GMT</pubDate></item></rss>"
        v = a.leggi_feed(x, "f", "serio", "c", ORA)
        self.assertEqual((v[0]["u"], v[0]["p"][:16]), ("https://a.it/1", "2026-12-28T21:45"))

    def test_link_non_web_scartato(self):
        x = rss("Titolo").replace(b"https://", b"javascript:")
        self.assertEqual(a.leggi_feed(x, "f", "serio", "c", ORA), [])

    def test_tetto_e_riepilogo(self):
        storie, stato, inviati = [storia(i) for i in range(8)], {}, []
        invia = lambda t: inviati.append(t) or True
        for _ in range(4):
            a.avvisa(storie, stato, IMP, ORA, invia)
        self.assertEqual(len(inviati), 5)
        sera = ORA + timedelta(hours=8, minutes=5)
        a.avvisa(storie, stato, IMP, sera, invia)
        a.avvisa(storie, stato, IMP, sera, invia)
        self.assertEqual(len(inviati), 6)
        self.assertEqual(inviati[-1].count("•"), 3)

    def test_notte_poche_testate_ed_errore(self):
        inviati = []
        invia = lambda t: inviati.append(t) or True
        a.avvisa([storia(0)], {}, IMP, ORA.replace(hour=2), invia)
        a.avvisa([storia(0, n=2)], {}, IMP, ORA, invia)
        self.assertEqual(inviati, [])
        stato = {}
        a.avvisa([storia(0)], stato, IMP, ORA, lambda t: False)
        self.assertEqual(stato["avvisi"], [])


if __name__ == "__main__":
    unittest.main()

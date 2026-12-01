# -*- coding: utf-8 -*-
"""Napi YouTube-frissítés a dashboardon (GitHub Actions: .github/workflows/dashboard.yml).

A dashboard.html titkosított csomagját visszafejti, kicseréli benne a YouTube-adatokat (Data API + Analytics),
majd ugyanazzal a sóval újratitkosítja (így a böngészőben „Emlékezz rám”-mal tárolt kulcs érvényes marad).
A nyilvántartás többi része (Drive-lista, gépek, jelenethatárok) a legutóbbi helyi futtatásból marad:
  python _eszkozok/dashboard.py   (a 3b1b-videok projektben; ez másolja ide a yt_analitika.py-t is)

Titkok (GitHub → Settings → Secrets and variables → Actions):
  DASHBOARD_JELSZO — a dashboard jelszava;
  YT_TOKEN         — a helyi _eszkozok/titkos/token.json teljes tartalma (frissítő tokennel).
"""
import base64
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).parent))
import yt_analitika as yta

OLDAL = Path(__file__).resolve().parents[2]
CSOMAG_MINTA = re.compile(r"const CSOMAG = (\{.*?\});")


def main():
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    jelszo = os.environ["DASHBOARD_JELSZO"]
    f = OLDAL / "dashboard.html"
    html = f.read_text(encoding="utf-8")
    m = CSOMAG_MINTA.search(html)
    csomag = json.loads(m.group(1))
    a = yta.visszafejt(csomag, jelszo)

    cred = Credentials.from_authorized_user_info(json.loads(os.environ["YT_TOKEN"]))
    cred.refresh(Request())
    yt = build("youtube", "v3", credentials=cred)
    ya = build("youtubeAnalytics", "v2", credentials=cred)

    idk = [i for i in (yta.yt_azonosito(v.get("yt_link")) for v in a["videok"]) if i]
    stat, csatorna = yta.data_api(yt, idk)
    regi = (a.get("analitika") or {}).get("videok") or {}
    jelenetek = {vid: {k: d[k] for k in ("hossz", "jelenetek") if k in d} for vid, d in regi.items()}
    an = yta.lekeres(stat, ya, jelenetek=jelenetek)

    for v in a["videok"]:
        v["yt"] = stat.get(yta.yt_azonosito(v.get("yt_link")))
    try:
        most = dt.datetime.now(ZoneInfo("Europe/Budapest")).strftime("%Y-%m-%d %H:%M")
    except Exception:   # Windowson tzdata nélkül nincs időzóna-adatbázis: helyi idő
        most = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    nyilv = a.get("nyilvantartas") or a["generalva"]   # a legutóbbi helyi futtatás ideje
    a.update(csatorna=csatorna, analitika=an, nyilvantartas=nyilv,
             generalva=f"{most} (YouTube-adatok automatikusan; nyilvántartás: {nyilv})")

    uj = yta.titkosit(a, jelszo, so=base64.b64decode(csomag["so"]))
    html = html[:m.start(1)] + json.dumps(uj) + html[m.end(1):]
    for v in a["videok"]:   # biztonsági ellenőrzés, mint a dashboard.py-ban
        for t in (v.get("cim"), v.get("konyvtar")):
            if t and len(t) > 6 and t in html:
                raise SystemExit("Olvasható adat került a kimenetbe — nem írom ki.")
    f.write_text(html, encoding="utf-8")
    print(f"kész: {sum(1 for v in a['videok'] if v['yt'])} videó YouTube-adattal, csatorna: {csatorna['nezes']} nézés")


if __name__ == "__main__":
    main()

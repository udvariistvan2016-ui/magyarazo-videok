# -*- coding: utf-8 -*-
"""YouTube Analytics API-lekérések a dashboard.py-nak (csatorna- és videószintű teljesítmény).

Amit lekér (a csatorna első feltöltésétől máig, a dashboard generálásakor):
- csatorna, napi bontás: nézés, nézési idő, feliratkozó ±, lájk, komment, megosztás;
- bontások: forgalmi forrás, YouTube-keresőszavak, külső oldalak, eszköz, operációs rendszer, ország,
  lejátszás helye, feliratkozott-e a néző, kor és nem, megosztás szolgáltatásonként;
- videónként: összesítők, napi nézés, megtartási görbe (+ relatív megtartás), forgalmi források,
  és a jelenethatárok (a jelenetek_oldal.py adataiból), hogy a görbe a jelenetekre vetíthető legyen.

Nem érhető el az API-ból: a borító megjelenései és a kattintási arány (CTR) — ezek csak a Studióban látszanak.
Az adatok 1–2 nap késéssel frissülnek. Kis nézésszámnál a YouTube egyes bontásokat (pl. kor és nem) üresen ad vissza.
Jogkör: yt-analytics.readonly (a yt_feltoltes.JOGOK-ban), az első futáskor böngészős jóváhagyás kell.

A napi felhős frissítés (magyarazo-videok-oldal/.github/dashboard/frissites.py, GitHub Actions) is ezt a modult
használja: a dashboard.py minden futáskor odamásolja. Ezért itt csak szabványos csomagokra lehet hivatkozni,
a projekt többi moduljára csak késleltetett, elhagyható importtal.
"""
import base64
import datetime as dt
import json
import os
import re

KOROK = 600_000

OSSZ_METRIKAK = ("views,estimatedMinutesWatched,averageViewDuration,averageViewPercentage,likes,dislikes,"
                 "comments,shares,subscribersGained,subscribersLost,videosAddedToPlaylists,videosRemovedFromPlaylists")
OSSZ_KULCS = ["nezes", "perc", "atl_mp", "atl_szazalek", "lajk", "nemtetszik", "komment", "megosztas",
              "fel_plusz", "fel_minusz", "listaba", "listabol"]
NAPI_METRIKAK = "views,estimatedMinutesWatched,subscribersGained,subscribersLost,likes,comments,shares"


def yt_azonosito(link):
    m = re.search(r"(?:youtu\.be/|v=)([\w-]{11})", link or "")
    return m.group(1) if m else None


def kulcs(jelszo, so, korok=KOROK):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    return PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=so, iterations=korok).derive(jelszo.encode("utf-8"))


def titkosit(adatok, jelszo, so=None):
    """AES-256-GCM, a kulcs a jelszóból (PBKDF2-SHA256). Azonos `so` mellett a böngészőben tárolt kulcs érvényes marad."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    so, iv = so or os.urandom(16), os.urandom(12)
    nyers = json.dumps(adatok, ensure_ascii=False, default=str).encode("utf-8")
    b = lambda x: base64.b64encode(x).decode("ascii")
    return dict(v=1, korok=KOROK, so=b(so), iv=b(iv), adat=b(AESGCM(kulcs(jelszo, so)).encrypt(iv, nyers, None)))


def visszafejt(csomag, jelszo):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    d = lambda k: base64.b64decode(csomag[k])
    return json.loads(AESGCM(kulcs(jelszo, d("so"), csomag["korok"])).decrypt(d("iv"), d("adat"), None))


def data_api(yt, idk):
    """Data API: videónként nézés, lájk, komment, megjelenés, láthatóság + a csatorna összesítői."""
    stat = {}
    for i in range(0, len(idk), 50):
        for it in yt.videos().list(part="statistics,snippet,status", id=",".join(idk[i:i + 50])).execute()["items"]:
            s = it["statistics"]
            stat[it["id"]] = dict(nezes=int(s.get("viewCount", 0)), lajk=int(s.get("likeCount", 0)),
                                  komment=int(s.get("commentCount", 0)),
                                  megjelent=it["snippet"]["publishedAt"][:10], lathato=it["status"]["privacyStatus"])
    c = yt.channels().list(part="statistics,snippet", mine=True).execute()["items"][0]
    csatorna = dict(nev=c["snippet"]["title"], nezes=int(c["statistics"].get("viewCount", 0)),
                    feliratkozo=int(c["statistics"].get("subscriberCount", 0)),
                    videok=int(c["statistics"].get("videoCount", 0)))
    return stat, csatorna


class Lekero:
    def __init__(self, ya, kezd, veg):
        self.ya, self.kezd, self.veg, self.hibak, self.hivas = ya, kezd, veg, [], 0

    def q(self, nev, **kw):
        """Egy riport sorai; hiba esetén üres lista (a hiba a dashboardon is megjelenik)."""
        import time
        from googleapiclient.errors import HttpError
        self.hivas += 1
        try:
            for proba in range(3):   # az 5xx hibák a YouTube oldalán gyakran alkalmiak: kétszer újrapróbáljuk
                try:
                    r = self.ya.reports().query(ids="channel==MINE", startDate=self.kezd, endDate=self.veg, **kw).execute()
                    return r.get("rows", [])
                except HttpError as e:
                    if e.status_code < 500 or proba == 2:
                        raise
                    time.sleep(2 * (proba + 1))
        except HttpError as e:
            if "accessNotConfigured" in str(e.content):   # az API nincs bekapcsolva a Cloud-projektben: nincs értelme folytatni
                raise SystemExit("A YouTube Analytics API nincs engedélyezve a Google Cloud-projektben. Kapcsold be:\n"
                                 "https://console.developers.google.com/apis/api/youtubeanalytics.googleapis.com/overview"
                                 "\n(vagy futtasd: dashboard.py --nincs-analitika)")
            self.hibak.append(f"{nev}: {e.status_code} {e.reason}"[:300])
            return []


def jelenetek_yt_szerint():
    """YouTube-azonosító → [[kezdőidő mp, jelenetcím], ...] és teljes hossz, a jelenetek_oldal.py VIDEOK-ból."""
    ki = {}
    try:
        import jelenetek_oldal as jo
    except Exception as e:
        print(f"  jelenethatárok nélkül (jelenetek_oldal: {e})")
        return ki
    for v in jo.VIDEOK:
        try:
            a = jo.adatok(v)
            ki[v["yt"]] = dict(hossz=round(a["teljes"], 2),
                               jelenetek=[[round(k, 2), c[0]] for k, c in zip(a["kezd"], a["cimek"])])
        except Exception as e:
            print(f"  {v['mappa']}: jelenethatárok nem számolhatók ({str(e)[:100]})")
    return ki


def lekeres(stat, ya=None, jelenetek=None, kezd=None):
    """stat: a Data API videóstatisztikája {yt-azonosító: {..., nezes, megjelent}}; ya: Analytics-szolgáltatás
    (helyben elhagyható); jelenetek: {yt-azonosító: {hossz, jelenetek}} (helyben a jelenetek_oldal.py-ból).
    Visszaad: dict a dashboardnak."""
    if ya is None:
        from yt_feltoltes import szolgaltatas
        ya = szolgaltatas("youtubeAnalytics", "v2")
    kezd = kezd or min((s["megjelent"] for s in stat.values()), default="2026-01-01")
    veg = dt.date.today().isoformat()
    L = Lekero(ya, kezd, veg)

    def bontas(nev, dim, metr="views,estimatedMinutesWatched", n=25, **kw):
        return L.q(nev, dimensions=dim, metrics=metr, sort="-" + metr.split(",")[0], maxResults=n, **kw)

    a = dict(idoszak=[kezd, veg])
    a["napi"] = L.q("napi", dimensions="day", metrics=NAPI_METRIKAK, sort="day")
    a["bontas"] = dict(
        forras=bontas("forrás", "insightTrafficSourceType"),
        kereses=bontas("keresőszavak", "insightTrafficSourceDetail", "views", filters="insightTrafficSourceType==YT_SEARCH"),
        kulso=bontas("külső oldalak", "insightTrafficSourceDetail", "views", filters="insightTrafficSourceType==EXT_URL"),
        eszkoz=bontas("eszköz", "deviceType"),
        os=bontas("op. rendszer", "operatingSystem"),
        orszag=bontas("ország", "country"),
        hely=bontas("lejátszás helye", "insightPlaybackLocationType"),
        feliratkozott=L.q("feliratkozott", dimensions="subscribedStatus",
                          metrics="views,estimatedMinutesWatched,averageViewDuration"),
        kor_nem=L.q("kor és nem", dimensions="ageGroup,gender", metrics="viewerPercentage", sort="ageGroup"),
        megosztas=bontas("megosztás", "sharingService", "shares"),
    )

    ossz = {r[0]: dict(zip(OSSZ_KULCS, r[1:])) for r in
            L.q("videók összesen", dimensions="video", metrics=OSSZ_METRIKAK, sort="-views", maxResults=200)}
    jel = jelenetek_yt_szerint() if jelenetek is None else jelenetek
    videok = {}
    for vid, s in stat.items():
        if s.get("lathato") == "private" and not ossz.get(vid, {}).get("nezes"):
            continue   # privát, nézés nélkül: nincs mit lekérni
        f = f"video=={vid}"
        videok[vid] = dict(
            ossz=ossz.get(vid),
            napi=L.q(f"{vid} napi", dimensions="day", metrics="views,estimatedMinutesWatched", filters=f, sort="day"),
            megtartas=L.q(f"{vid} megtartás", dimensions="elapsedVideoTimeRatio",
                          metrics="audienceWatchRatio,relativeRetentionPerformance", filters=f, sort="elapsedVideoTimeRatio"),
            forras=bontas(f"{vid} forrás", "insightTrafficSourceType", filters=f),
            **jel.get(vid, {}),
        )
    a["videok"] = videok
    a["hibak"] = L.hibak
    print(f"  Analytics: {L.hivas} lekérés, {len(videok)} videó részletesen"
          + (f", {len(L.hibak)} hiba (lásd a dashboard alján)" if L.hibak else ""))
    return a

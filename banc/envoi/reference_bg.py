"""Banc du calque Battleground : la conversion de REFERENCE, en Python (bibliotheque mgrs), appliquee a la fixture.

C'est la conversion de reference du format du calque (bg_geometry2, bg_missions -> dcs-layers-v1 etendu), mot pour mot dans ses choix : memes
cles, memes valeurs, meme ordre (les lignes de bg_geometry2 par id, puis celles de bg_missions par id, leurs taches par id). Elle ajoute ce que
la reference laissait au hasard et que le script doit trancher : un objet illisible (type inconnu, position ou sommets manquants, rayon non
numerique) est SAUTE ET COMPTE ; les liens sont les https:// seulement, 10 au plus ; les taches, 20 au plus ; l'heure d'une ligne est ecrite en
UTC (AAAA-MM-JJTHH:MM:SSZ ; sans decalage, l'heure locale de la machine du banc, TZ=Europe/Paris).
"""
import datetime
import re
import zoneinfo

import mgrs

NM = 1852.0
M = mgrs.MGRS()
TZ_BANC = "Europe/Paris"
IGNORE = "ignore"


def ll_mgrs(s):
    la, lo = M.toLatLon(s.replace(" ", "").upper())
    return [round(la, 6), round(lo, 6)]


def heure_utc(t, tz=TZ_BANC):
    m = re.fullmatch(r"(\d{4})-(\d\d)-(\d\d)[T ](\d\d):(\d\d):(\d\d)(?:\.\d+)?\s*(Z|[+-]\d\d(?::?\d\d)?)?", t.strip())
    if not m:
        return ""
    y, mo, d, h, mi, s = (int(x) for x in m.groups()[:6])
    dec = m.group(7)
    if dec is None:
        dt = datetime.datetime(y, mo, d, h, mi, s, tzinfo=zoneinfo.ZoneInfo(tz))
    elif dec == "Z":
        dt = datetime.datetime(y, mo, d, h, mi, s, tzinfo=datetime.timezone.utc)
    else:
        sg = -1 if dec[0] == "-" else 1
        c = dec[1:].replace(":", "")
        dt = datetime.datetime(y, mo, d, h, mi, s, tzinfo=datetime.timezone(sg * datetime.timedelta(hours=int(c[:2]), minutes=int(c[2:4] or 0))))
    return dt.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _nombre(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _paire(v):
    return isinstance(v, list) and len(v) == 2 and _nombre(v[0]) and _nombre(v[1])


def _vrai(x):
    return bool(x)


def common(i, d, f, t):
    return {"id": "bg-%d" % i, "name": d.get("title", ""), "author": (d.get("author") or {}).get("name", ""),
            "note": "\n".join(x for x in (f.get("description") or []) if x), "time": t}


def pos(f, centre_d=False):
    pp, ce = (f.get("posPoint") if _paire(f.get("posPoint")) else None), (f.get("center") if _paire(f.get("center")) else None)
    if centre_d and ce:
        return ce
    if pp:
        return pp
    if f.get("posMGRS", "").strip():
        try:
            return ll_mgrs(f["posMGRS"])
        except Exception:
            pass
    return ce


def conv(i, d, t, side, taches):
    f = d.get("fields") or {}
    if f.get("side") != side or _vrai(f.get("hidden")):
        return None
    o = common(i, d, f, heure_utc(t))
    c = f.get("color", "#000000").lower()
    typ = f.get("type")
    if typ in ("markpoint", "recon", "quest"):
        p = pos(f)
        if p is None:
            return IGNORE
        o.update(type="point", lat=p[0], lon=p[1], kind={"markpoint": "other", "recon": "recon", "quest": "mission"}[typ], color=c)
        if typ == "recon":
            o["links"] = [u for u in f.get("screenshot") or [] if u.startswith("https://")][:10]
        if typ == "quest":
            o["tasks"] = [{"title": k["title"], "slots": k["fields"].get("max_flight", 0), "note": "\n".join(k["fields"].get("description") or []),
                           "status": k["fields"].get("status", "")} for k in taches][:20]
        return o
    if typ == "circle":
        p = pos(f, centre_d=True)
        if p is None or not _nombre(f.get("radius")):
            return IGNORE
        o.update(type="circle", lat=p[0], lon=p[1], radiusNm=round(f["radius"] / NM, 2), filled=False, color=c, showName=True)
        return o
    if typ in ("zone", "waypoints", "line", "border"):
        pts = f.get("points")
        if not (isinstance(pts, list) and pts and all(_paire(x) for x in pts)):
            return IGNORE
        if typ == "zone":
            o.update(type="zone", kind="lines", points=pts, closed=True, filled=True, fillOpacity=0.3, color=c)
            return o
        o.update(type="zone", kind="lines", points=pts, closed=False, filled=False, color=c, dash="dash" if typ == "border" else "solid",
                 lineWidth=3 if typ == "waypoints" else 2)
        if typ == "waypoints" and f.get("pointNames"):
            o["labels"] = f["pointNames"]
        return o
    return IGNORE


def attendu(f, serveur, side):
    """(les objets, le nombre d'ignores) que le script doit envoyer pour ce serveur et cette coalition."""
    geo = sorted((r for r in f["geometrie"] if r[1] == serveur), key=lambda r: r[0])
    mis = sorted((r for r in f["missions"] if r[1] == serveur), key=lambda r: r[0])
    items, ignores = [], 0
    for (i, _s, d, t) in geo:
        x = conv(i, d, t, side, [])
        if x == IGNORE:
            ignores += 1
        elif x is not None:
            items.append(x)
    for (i, _s, d, t) in mis:
        taches = [k[2] for k in sorted((k for k in f["taches"] if k[1] == i), key=lambda k: k[0])]
        x = conv(i, d, t, side, taches)
        if x == IGNORE:
            ignores += 1
        elif x is not None:
            items.append(x)
    return items, ignores

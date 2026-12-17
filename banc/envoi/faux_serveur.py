#!/usr/bin/env python3
"""Banc de l'envoi : un faux serveur de la Ready Room, bibliotheque standard seulement, sur 127.0.0.1.

Il tient le contrat de l'envoi (version 0.2.0) au mot pres :
  POST ; Authorization: Bearer <jeton> ; Content-Type: application/gzip (corps = le .rrlog compresse) ;
  X-RR-Fichier (nom encode en pourcent) ; X-RR-Sha256 (sha256 du fichier non compresse, 64 hexa minuscules).
  201 recu ; 200 deja recu (meme sha256) ; 401 jeton absent ou refuse ; 413 trop gros ; 422 illisible
  (gzip invalide, sha256 qui ne correspond pas, en-tete manquant).
Version 1.3.0 : il tient aussi la route de la version (GET /api/agent/version, meme jeton, JSON du contrat, reglable : statut force, JSON,
corps brut, retard, connexion coupee) et fait « depot de releases » : GET <chemin> sert une archive posee par servir(), avec option de
redirection, de retard, de reponse sans Content-Length. Chaque requete (en-tetes compris) est gardee.
Version 1.4.0 : il tient aussi la route du calque Battleground (POST /api/agent/battleground, meme jeton : gzip, X-RR-Sha256 sur le JSON non
compresse, 201 la premiere fois et 200 ensuite pour le meme sha256, 401, 403, 404, 413, 422 ; reglable comme la route des .rrlog : statut force,
connexion coupee, retard) ; il garde le corps decompresse et ses en-tetes.
Version 1.5.0 : la reponse du calque peut porter {"images_manquantes": [...]} (une liste reglee par la porte, ou « toutes celles du calque recu », ou un corps
brut), et il tient la route des images (POST /api/agent/battleground/images : jeton, Content-Type d'image, X-RR-Sha256 = le sha256 des octets bruts ;
201 la premiere fois, 200 ensuite, 401, 413, 422 ; reglable : une file de statuts, un statut force, connexion coupee, retard). Il garde les octets recus.
Il garde ce qu'il recoit (en-tetes, corps decompresse) pour les portes. Reglable : statut force (500...), connexion
coupee, reponse retardee de n s, taille maximale ; et il peut s'arreter (ne plus ecouter) puis repartir sur le meme port.
"""
import gzip
import hashlib
import http.server
import json
import re
import socket
import threading
import time


class FauxServeur:
    def __init__(self, jeton="JETON-DU-BANC", port=0):
        self.jeton = jeton
        self.reglages = {"statut": None, "coupe": False, "retard": 0.0, "max_octets": None}
        self.version = {"statut": 200, "json": None, "brut": None, "retard": 0.0, "coupe": False}
        self.calque = {"statut": None, "coupe": False, "retard": 0.0, "max_octets": None}     # la route du calque Battleground (version 1.4.0)
        self.calque["manquantes"] = None      # None : corps vide (une App ancienne) ; une liste d'empreintes ; "toutes" : celles du calque recu ; bytes : un corps brut
        self.images = {"statuts": [], "statut": None, "coupe": False, "retard": 0.0, "max_octets": None}    # la route des images (version 1.5.0)
        self.depot = {}          # chemin -> reglages d'une reponse du depot de releases (voir servir)
        self.recus = []          # un dict par requete recue, dans l'ordre d'arrivee
        self.vus = set()         # sha256 deja recus (201 la premiere fois, 200 ensuite)
        self.verrou = threading.Lock()
        if port == 0:
            s = socket.socket()
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
            s.close()
        self.port = port
        self.httpd = None
        self.fil = None

    @property
    def adresse(self):
        return f"http://127.0.0.1:{self.port}/api/agent/rrlog"

    def regler(self, **kw):
        self.reglages.update(kw)

    @property
    def racine(self):
        return f"http://127.0.0.1:{self.port}"

    def regler_calque(self, **kw):
        """statut (force), coupe, retard (s), max_octets : la route /api/agent/battleground."""
        self.calque.update(kw)

    def regler_images(self, **kw):
        """statuts (une file : un code par requete, dans l'ordre), statut (force), coupe, retard (s), max_octets : la route /api/agent/battleground/images."""
        self.images.update(kw)

    def regler_version(self, **kw):
        """statut (force), json (le corps du contrat), brut (octets), retard (s), coupe."""
        self.version.update(kw)

    def servir(self, chemin, corps=b"", code=200, location=None, retard=0.0, sans_longueur=False, annonce=None):
        """Pose une reponse du depot : GET <chemin> rend `code` et `corps` ; location : en-tete Location (redirection) ; sans_longueur : pas de
        Content-Length (connexion fermee a la fin) ; annonce : un Content-Length annonce (different de la taille reelle)."""
        self.depot[chemin] = {"corps": corps, "code": code, "location": location, "retard": retard, "sans_longueur": sans_longueur, "annonce": annonce}

    def requetes(self, methode=None, chemin=None):
        return [r for r in self.recus if (methode is None or r["methode"] == methode) and (chemin is None or r["chemin"].split("?")[0] == chemin)]

    def demarrer(self):
        srv = self

        class H(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _repondre(self, code, note="", corps=None):
                self.send_response(code)
                if corps is None:
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                else:
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(corps)))
                    self.end_headers()
                    try:
                        self.wfile.write(corps)
                    except OSError:
                        pass
                return code

            def _enregistrer(self, methode, corps):
                rec = {"methode": methode, "chemin": self.path, "entetes": {k: v for k, v in self.headers.items()},
                       "brut": corps, "decompresse": None, "code": None, "t": time.monotonic()}
                with srv.verrou:
                    srv.recus.append(rec)
                return rec

            def handle_expect_100(self):
                """Expect: 100-continue : un jeton refuse (401) ou un corps trop gros (413) est refuse AVANT le corps ;
                sinon 100 Continue, et le corps suit."""
                rec = self._enregistrer(self.command, b"")
                rec["avant_corps"] = True
                r = srv.reglages
                refus = None
                if r["statut"] is None and not r["coupe"]:
                    if self.headers.get("Authorization", "") != "Bearer " + srv.jeton:
                        refus = 401
                    elif r["max_octets"] is not None and int(self.headers.get("Content-Length") or 0) > r["max_octets"]:
                        refus = 413
                if refus is None:
                    rec["avant_corps"] = False
                    srv.recus.remove(rec)          # la requete sera enregistree par do_POST, avec son corps
                    return super().handle_expect_100()
                rec["code"] = refus
                if r["retard"]:
                    time.sleep(r["retard"])
                self.close_connection = True
                self.send_response_only(refus)
                self.send_header("Content-Length", "0")
                self.send_header("Connection", "close")
                self.end_headers()
                return False

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                corps = self.rfile.read(n) if n else b""
                rec = self._enregistrer("POST", corps)
                if self.path == "/api/agent/battleground":
                    return self._calque(rec, corps)
                if self.path == "/api/agent/battleground/images":
                    return self._image(rec, corps)
                if self.path != "/api/agent/rrlog":          # une autre route que celle du contrat : 404 (sonde de l'assistant, version 0.2.1)
                    rec["code"] = self._repondre(404)
                    return
                r = srv.reglages
                if r["retard"]:
                    time.sleep(r["retard"])
                if r["coupe"]:
                    rec["code"] = "coupe"
                    self.close_connection = True
                    try:
                        self.connection.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                    return
                if r["statut"] is not None:
                    rec["code"] = self._repondre(r["statut"])
                    return
                auth = self.headers.get("Authorization", "")
                if auth != "Bearer " + srv.jeton:
                    rec["code"] = self._repondre(401)
                    return
                if r["max_octets"] is not None and len(corps) > r["max_octets"]:
                    rec["code"] = self._repondre(413)
                    return
                nom, sha = self.headers.get("X-RR-Fichier"), self.headers.get("X-RR-Sha256")
                if not nom or not sha or not re.fullmatch(r"[0-9a-f]{64}", sha):
                    rec["code"] = self._repondre(422)
                    return
                try:
                    brut = gzip.decompress(corps)
                except Exception:
                    rec["code"] = self._repondre(422)
                    return
                rec["decompresse"] = brut
                if hashlib.sha256(brut).hexdigest() != sha:
                    rec["code"] = self._repondre(422)
                    return
                with srv.verrou:
                    deja = sha in srv.vus
                    srv.vus.add(sha)
                rec["code"] = self._repondre(200 if deja else 201)

            def _calque(self, rec, corps):
                r = srv.calque
                if r["retard"]:
                    time.sleep(r["retard"])
                if r["coupe"]:
                    rec["code"] = "coupe"
                    self.close_connection = True
                    try:
                        self.connection.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                    return
                if r["statut"] is not None:
                    rec["code"] = self._repondre(r["statut"])
                    return
                if self.headers.get("Authorization", "") != "Bearer " + srv.jeton:
                    rec["code"] = self._repondre(401)
                    return
                if r["max_octets"] is not None and len(corps) > r["max_octets"]:
                    rec["code"] = self._repondre(413)
                    return
                sha = self.headers.get("X-RR-Sha256")
                if self.headers.get("Content-Encoding") != "gzip" or not sha or not re.fullmatch(r"[0-9a-f]{64}", sha):
                    rec["code"] = self._repondre(422)
                    return
                try:
                    brut = gzip.decompress(corps)
                except Exception:
                    rec["code"] = self._repondre(422)
                    return
                rec["decompresse"] = brut
                if hashlib.sha256(brut).hexdigest() != sha:
                    rec["code"] = self._repondre(422)
                    return
                with srv.verrou:
                    deja = ("calque", sha) in srv.vus
                    srv.vus.add(("calque", sha))
                m = srv.calque.get("manquantes")
                corps_rep = None
                if isinstance(m, (bytes, bytearray)):
                    corps_rep = bytes(m)
                elif m == "toutes":
                    corps_rep = json.dumps({"statut": "recu", "images_manquantes": [im["sha256"] for l in json.loads(brut.decode("utf-8")).get("layers", [])
                                                                                    for it in l.get("items", []) for im in it.get("images", [])]}).encode("utf-8")
                elif isinstance(m, list):
                    corps_rep = json.dumps({"statut": "recu", "images_manquantes": m}).encode("utf-8")
                if srv.calque.get("corps_lent") and corps_rep is not None:       # les en-tetes tout de suite, le corps apres n secondes
                    code_ = 200 if deja else 201
                    self.send_response(code_)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(corps_rep)))
                    self.end_headers()
                    self.wfile.flush()
                    time.sleep(srv.calque["corps_lent"])
                    try:
                        self.wfile.write(corps_rep)
                    except OSError:
                        pass
                    rec["code"] = code_
                    return
                rec["code"] = self._repondre(200 if deja else 201, corps=corps_rep)

            def _image(self, rec, corps):
                r = srv.images
                if r["retard"]:
                    time.sleep(r["retard"])
                if r["coupe"]:
                    rec["code"] = "coupe"
                    self.close_connection = True
                    try:
                        self.connection.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                    return
                statut = r["statut"]
                with srv.verrou:
                    if statut is None and r["statuts"]:
                        statut = r["statuts"].pop(0)
                if statut is not None:
                    rec["code"] = self._repondre(statut)
                    return
                if self.headers.get("Authorization", "") != "Bearer " + srv.jeton:
                    rec["code"] = self._repondre(401)
                    return
                if r["max_octets"] is not None and len(corps) > r["max_octets"]:
                    rec["code"] = self._repondre(413)
                    return
                sha, ct = self.headers.get("X-RR-Sha256"), self.headers.get("Content-Type", "")
                if not sha or not re.fullmatch(r"[0-9a-f]{64}", sha) or ct not in ("image/png", "image/jpeg", "image/webp", "image/gif") or hashlib.sha256(corps).hexdigest() != sha \
                        or self.headers.get("Content-Encoding"):
                    rec["code"] = self._repondre(422)
                    return
                with srv.verrou:
                    deja = ("image", sha) in srv.vus
                    srv.vus.add(("image", sha))
                rec["code"] = self._repondre(200 if deja else 201)

            def _autre(self):
                rec = self._enregistrer(self.command, b"")
                rec["code"] = self._repondre(405)

            def do_GET(self):
                rec = self._enregistrer("GET", b"")
                p = self.path.split("?")[0]
                if p == "/api/agent/version":
                    v = srv.version
                    if v["retard"]:
                        time.sleep(v["retard"])
                    if v["coupe"]:
                        rec["code"] = "coupe"
                        self.close_connection = True
                        try:
                            self.connection.shutdown(socket.SHUT_RDWR)
                        except OSError:
                            pass
                        return
                    if v["statut"] != 200:
                        rec["code"] = self._repondre(v["statut"])
                        return
                    if self.headers.get("Authorization", "") != "Bearer " + srv.jeton:
                        rec["code"] = self._repondre(401)
                        return
                    corps = v["brut"] if v["brut"] is not None else json.dumps(v["json"]).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(corps)))
                    self.end_headers()
                    try:
                        self.wfile.write(corps)
                    except OSError:
                        pass
                    rec["code"] = 200
                    return
                d = srv.depot.get(p)
                if d is None:
                    rec["code"] = self._repondre(404)
                    return
                if d["retard"]:
                    time.sleep(d["retard"])
                self.send_response(d["code"])
                if d["location"]:
                    self.send_header("Location", d["location"])
                if d["sans_longueur"]:
                    self.send_header("Connection", "close")
                    self.close_connection = True
                else:
                    self.send_header("Content-Length", str(d["annonce"] if d["annonce"] is not None else len(d["corps"])))
                self.end_headers()
                try:
                    self.wfile.write(d["corps"])
                except OSError:
                    pass
                rec["code"] = d["code"]

            do_PUT = do_DELETE = do_HEAD = do_PATCH = do_OPTIONS = _autre

        class S(http.server.ThreadingHTTPServer):
            allow_reuse_address = True
            daemon_threads = True

        self.httpd = S(("127.0.0.1", self.port), H)
        self.fil = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.fil.start()

    def arreter(self):
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.fil.join(5)
            self.httpd = None

    def vider(self):
        with self.verrou:
            self.recus.clear()

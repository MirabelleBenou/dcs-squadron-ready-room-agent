#!/usr/bin/env python3
"""Banc de l'envoi : un faux serveur de la Ready Room, bibliotheque standard seulement, sur 127.0.0.1.

Il tient le contrat de l'envoi (version 0.2.0) au mot pres :
  POST ; Authorization: Bearer <jeton> ; Content-Type: application/gzip (corps = le .rrlog compresse) ;
  X-RR-Fichier (nom encode en pourcent) ; X-RR-Sha256 (sha256 du fichier non compresse, 64 hexa minuscules).
  201 recu ; 200 deja recu (meme sha256) ; 401 jeton absent ou refuse ; 413 trop gros ; 422 illisible
  (gzip invalide, sha256 qui ne correspond pas, en-tete manquant).
Il garde ce qu'il recoit (en-tetes, corps decompresse) pour les portes. Reglable : statut force (500...), connexion
coupee, reponse retardee de n s, taille maximale ; et il peut s'arreter (ne plus ecouter) puis repartir sur le meme port.
"""
import gzip
import hashlib
import http.server
import re
import socket
import threading
import time


class FauxServeur:
    def __init__(self, jeton="JETON-DU-BANC", port=0):
        self.jeton = jeton
        self.reglages = {"statut": None, "coupe": False, "retard": 0.0, "max_octets": None}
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

    def demarrer(self):
        srv = self

        class H(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _repondre(self, code, note=""):
                self.send_response(code)
                self.send_header("Content-Length", "0")
                self.end_headers()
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

            def _autre(self):
                rec = self._enregistrer(self.command, b"")
                rec["code"] = self._repondre(405)

            do_GET = do_PUT = do_DELETE = do_HEAD = do_PATCH = do_OPTIONS = _autre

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

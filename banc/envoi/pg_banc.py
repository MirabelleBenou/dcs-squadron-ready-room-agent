#!/usr/bin/env python3
"""Banc du calque Battleground : une VRAIE base PostgreSQL, demarree et effacee par le banc.

Le banc lance son propre serveur (initdb puis pg_ctl, dans un dossier temporaire, sur un port libre, en 127.0.0.1) avec les binaires
PostgreSQL de la machine : PG_BIN (dossier bin), sinon `pg_config --bindir`, sinon le plus haut /usr/lib/postgresql/<n>/bin. Binaires absents :
l'exception est levee et les portes du calque ECHOUENT (jamais sautees). initdb refuse de tourner sous root : sous root, le serveur est lance
par un utilisateur sans privilege (postgres s'il existe, sinon un compte cree pour l'occasion) ; en integration continue le banc n'est pas root.

Le compte du banc (RR_COMPTE) est PROPRIETAIRE de la base et des tables, comme le compte de DCSServerBot ; il n'a ni CREATEROLE ni SUPERUSER.
Le serveur journalise tout (log_statement = all) : le banc relit ce journal pour dire ce que le script a demande a la base.
"""
import glob
import os
import pwd
import shutil
import socket
import subprocess
import tempfile
import time

MDP_COMPTE = "MdpBanc-Zx@/:%q9!"                     # repérable ; porte les caracteres que l'encodage pourcent doit decoder
MDP_COMPTE_URL = "MdpBanc-Zx%40%2F%3A%25q9%21"
COMPTE = "rrbanc"
BASE = "dcsserverbot"
MDP_SUPER = "SuperBanc-0000"


class PgIntrouvable(Exception):
    pass


def dossier_bin():
    cand = []
    if os.environ.get("PG_BIN"):
        cand.append(os.environ["PG_BIN"])
    try:
        out = subprocess.run(["pg_config", "--bindir"], capture_output=True, timeout=20)
        if out.returncode == 0:
            cand.append(out.stdout.decode().strip())
    except (OSError, subprocess.SubprocessError):
        pass
    versions = sorted(glob.glob("/usr/lib/postgresql/*/bin"), key=lambda p: int(p.split("/")[-2]) if p.split("/")[-2].isdigit() else 0, reverse=True)
    cand += versions
    for d in cand:
        if all(os.path.isfile(os.path.join(d, b)) for b in ("initdb", "pg_ctl", "postgres", "psql")):
            return d
    raise PgIntrouvable("binaires PostgreSQL introuvables (initdb, pg_ctl, postgres, psql) : PG_BIN, pg_config ou /usr/lib/postgresql/<n>/bin")


def port_libre():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class BasePG:
    def __init__(self):
        self.bin = dossier_bin()
        self.psql = os.path.join(self.bin, "psql")
        self.racine = tempfile.mkdtemp(prefix="rrpg_")
        self.port = port_libre()
        self.compte, self.mdp, self.base = COMPTE, MDP_COMPTE, BASE
        self.utilisateur = None
        self.ids = {}
        self.demarre = False
        os.chmod(self.racine, 0o755)
        if os.geteuid() == 0:
            self.utilisateur = self._utilisateur_sans_privilege()
        self.data = os.path.join(self.racine, "data")
        self.journal_serveur = os.path.join(self.racine, "serveur.log")
        self.socket_dir = os.path.join(self.racine, "sock")
        os.makedirs(self.socket_dir)
        self._donner(self.socket_dir)
        self._donner(self.racine)

    # ---- utilisateur sans privilege (sous root seulement)
    def _utilisateur_sans_privilege(self):
        try:
            return pwd.getpwnam("postgres")
        except KeyError:
            pass
        try:
            return pwd.getpwnam("rrbanc_pg")
        except KeyError:
            subprocess.run(["useradd", "-m", "-s", "/bin/false", "rrbanc_pg"], check=True, capture_output=True)
            return pwd.getpwnam("rrbanc_pg")

    def _donner(self, chemin):
        if self.utilisateur is not None:
            os.chown(chemin, self.utilisateur.pw_uid, self.utilisateur.pw_gid)

    def _env(self, extra=None):
        e = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANG": "C", "LC_ALL": "C", "HOME": self.racine, "TZ": "UTC"}
        if extra:
            e.update(extra)
        return e

    def _run(self, argv, extra_env=None, entree=None, timeout=120):
        kw = {}
        if self.utilisateur is not None:
            kw = {"user": self.utilisateur.pw_uid, "group": self.utilisateur.pw_gid}
        return subprocess.run(argv, capture_output=True, timeout=timeout, env=self._env(extra_env), input=entree, cwd=self.racine, **kw)

    # ---- le serveur
    def demarrer(self):
        pw = os.path.join(self.racine, "pw")
        with open(pw, "w") as f:
            f.write(MDP_SUPER + "\n")
        self._donner(pw)
        r = self._run([os.path.join(self.bin, "initdb"), "-D", self.data, "-U", "postgres", "-A", "scram-sha-256", "--pwfile=" + pw, "-E", "UTF8", "--no-locale"])
        if r.returncode != 0:
            raise RuntimeError("initdb : " + r.stderr.decode("utf-8", "replace")[:400])
        with open(os.path.join(self.data, "postgresql.conf"), "a") as f:
            f.write("\nlisten_addresses = '127.0.0.1'\nport = %d\nunix_socket_directories = '%s'\nfsync = off\nsynchronous_commit = off\n"
                    "log_statement = 'all'\nlog_min_messages = warning\nlog_line_prefix = '%%m [%%p] '\ntimezone = 'UTC'\n" % (self.port, self.socket_dir))
        r = self._run([os.path.join(self.bin, "pg_ctl"), "-D", self.data, "-l", self.journal_serveur, "-w", "-t", "60", "start"])
        if r.returncode != 0:
            raise RuntimeError("pg_ctl start : " + (r.stderr + r.stdout).decode("utf-8", "replace")[:400])
        self.demarre = True
        self.sql("CREATE ROLE %s LOGIN PASSWORD '%s'" % (self.compte, self.mdp), super_=True, base="postgres")
        self.sql("CREATE DATABASE %s OWNER %s" % (self.base, self.compte), super_=True, base="postgres")
        self.sql("""
            CREATE TABLE bg_geometry2 (id SERIAL PRIMARY KEY, server_name TEXT NOT NULL, data JSONB NOT NULL, time TIMESTAMP NOT NULL);
            CREATE TABLE bg_missions (id SERIAL PRIMARY KEY, server_name TEXT NOT NULL, data JSONB NOT NULL, time TIMESTAMPTZ NOT NULL);
            CREATE TABLE bg_task (id SERIAL PRIMARY KEY, id_mission INTEGER NOT NULL REFERENCES bg_missions(id), data JSONB NOT NULL);
            CREATE TABLE bg_task_user_rltn (id SERIAL PRIMARY KEY, id_task INTEGER NOT NULL, id_user TEXT NOT NULL);
        """)

    def arreter(self):
        if self.demarre:
            try:
                self._run([os.path.join(self.bin, "pg_ctl"), "-D", self.data, "-m", "immediate", "-w", "-t", "30", "stop"])
            except (OSError, subprocess.SubprocessError):
                pass
            self.demarre = False
        shutil.rmtree(self.racine, ignore_errors=True)

    def sql(self, texte, super_=False, base=None):
        """Execute du SQL (le compte du banc, proprietaire ; super_ : le superutilisateur). Leve en cas d'erreur."""
        compte, mdp = ("postgres", MDP_SUPER) if super_ else (self.compte, self.mdp)
        r = self._run([self.psql, "-X", "-q", "-v", "ON_ERROR_STOP=1", "-h", "127.0.0.1", "-p", str(self.port), "-U", compte, "-d", base or self.base, "-f", "-"],
                      extra_env={"PGPASSWORD": mdp}, entree=texte.encode("utf-8"))
        if r.returncode != 0:
            raise RuntimeError("psql : " + r.stderr.decode("utf-8", "replace")[:400])
        return r.stdout.decode("utf-8", "replace")

    def vider(self):
        self.sql("TRUNCATE bg_task_user_rltn, bg_task, bg_missions, bg_geometry2 RESTART IDENTITY")

    def journal(self):
        try:
            return open(self.journal_serveur, encoding="utf-8", errors="replace").read()
        except OSError:
            return ""

    def url(self, compte=None, mdp_url=None, hote="127.0.0.1", base=None, port=None):
        return "postgres://%s:%s@%s:%d/%s" % (compte or self.compte, mdp_url or MDP_COMPTE_URL, hote, port or self.port, base or self.base)

    def charger(self, geometrie, missions, taches, user_rltn=()):
        """geometrie, missions : [(id, server_name, data (dict), time)] ; taches : [(id, id_mission, data)] ; user_rltn : [(id_task, id_user)]."""
        import json
        L = []
        q = lambda s: "'" + str(s).replace("'", "''") + "'"
        for (i, serveur, data, t) in geometrie:
            L.append("INSERT INTO bg_geometry2 (id, server_name, data, time) VALUES (%d, %s, %s::jsonb, %s);" % (i, q(serveur), q(json.dumps(data, ensure_ascii=False)), q(t)))
        for (i, serveur, data, t) in missions:
            L.append("INSERT INTO bg_missions (id, server_name, data, time) VALUES (%d, %s, %s::jsonb, %s);" % (i, q(serveur), q(json.dumps(data, ensure_ascii=False)), q(t)))
        for (i, im, data) in taches:
            L.append("INSERT INTO bg_task (id, id_mission, data) VALUES (%d, %d, %s::jsonb);" % (i, im, q(json.dumps(data, ensure_ascii=False))))
        for (it, iu) in user_rltn:
            L.append("INSERT INTO bg_task_user_rltn (id_task, id_user) VALUES (%d, %s);" % (it, q(iu)))
        self.sql("\n".join(L))

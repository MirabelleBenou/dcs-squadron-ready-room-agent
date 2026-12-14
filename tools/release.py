"""Publie une release GitHub a partir d'une branche release/RRA-V<x.y.z> (bibliotheque standard seulement ; lance par
.github/workflows/release.yml).

  python3 tools/release.py        lit GITHUB_REPOSITORY, GITHUB_REF_NAME, GITHUB_TOKEN ; code 0 si tout va bien, 1 sinon

Les controles, dans l'ordre (le premier defaut arrete tout, rien n'est cree) :
  1. la branche s'appelle release/RRA-V<x.y.z> ;
  2. CHANGELOG.md a la section « ## RRA-V<x.y.z> — AAAA-MM-JJ » ;
  2 bis. maj.json (le manifeste du paquet : version, revision de la tache, revision du chargeur) egale les constantes du code
     (installer_envoi.ps1, readyroom_agent.lua, readyroom_agent_noyau.lua) et la version de la branche ;
  3. aucun tag RRA-V<x.y.z> n'existe, aucune release (meme brouillon) ne le porte.
Puis : l'archive ReadyRoom-Agent-RRA-V<x.y.z>.zip est fabriquee par `git archive --prefix=ReadyRoom-Agent-RRA-V<x.y.z>/`
sur la tete de la branche (les export-ignore de .gitattributes s'appliquent : l'archive est ce que recoit l'administrateur,
a l'octet), son sha256 est joint aux notes (la section du CHANGELOG et le lien de l'archive), la release est creee puis
publiee d'un seul geste du point de vue de l'utilisateur (le brouillon sert seulement a poser le fichier avant la
publication ; il est supprime si une etape echoue), ce qui cree le tag sur la tete de la branche.
Le git et l'API passent par l'objet Deps, que les tests remplacent. Le jeton n'est jamais ecrit : tout texte sorti passe
par Deps.scrub.
"""
import base64
import hashlib
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

API_DEFAUT = 'https://api.github.com'
RE_BRANCHE = re.compile(r'release/(RRA-V\d+\.\d+\.\d+)')
RE_TITRE_SECTION = '## {tag} — '
RE_DATE = r'\d{4}-\d{2}-\d{2}'
PREFIXE_ARCHIVE = 'ReadyRoom-Agent-'


class Echec(Exception):
    """Un controle ou une etape de la publication a echoue ; `quoi` le nomme."""

    def __init__(self, quoi, message):
        super().__init__(message)
        self.quoi = quoi
        self.message = message


class Git:
    def __init__(self, cwd):
        self.cwd = str(cwd)

    def run(self, *args, check=True):
        p = subprocess.run(['git', *args], cwd=self.cwd, capture_output=True, text=True, encoding='utf-8', errors='replace')
        if check and p.returncode != 0:
            raise RuntimeError(f'git {args[0]} failed: {(p.stderr or p.stdout).strip()}')
        return p


class Api:
    """API REST de GitHub. request(methode, chemin_ou_url, corps_json=None, fichier=None) -> (statut, objet JSON ou None)."""

    def __init__(self, token, base=API_DEFAUT):
        self.token = token
        self.base = base

    def request(self, methode, chemin, corps=None, fichier=None):
        url = chemin if chemin.startswith('https://') else self.base + chemin
        h = {'Authorization': f'Bearer {self.token}', 'Accept': 'application/vnd.github+json',
             'X-GitHub-Api-Version': '2022-11-28', 'User-Agent': 'squadron-ready-room-agent-release'}
        data = None
        if corps is not None:
            data = json.dumps(corps).encode('utf-8')
            h['Content-Type'] = 'application/json'
        elif fichier is not None:
            data = open(fichier, 'rb')
            h['Content-Type'] = mimetypes.MimeTypes().guess_type(Path(str(fichier)).name)[0] or 'application/octet-stream'
            h['Content-Length'] = str(os.path.getsize(fichier))
        try:
            req = urllib.request.Request(url, data=data, headers=h, method=methode)
            try:
                with urllib.request.urlopen(req, timeout=600) as r:
                    statut, brut = r.status, r.read()
            except urllib.error.HTTPError as e:
                statut, brut = e.code, e.read()
        finally:
            if hasattr(data, 'close'):
                data.close()
        try:
            return statut, (json.loads(brut.decode('utf-8')) if brut else None)
        except ValueError:
            return statut, None


class Deps:
    """Tout ce que les tests remplacent."""

    def __init__(self, git, api, repo, token=''):
        self.git = git
        self.api = api
        self.repo = repo
        self.token = token
        self.root = Path(git.cwd)
        self.tmp = None

    def dossier_temp(self):
        if self.tmp is None:
            self.tmp = Path(tempfile.mkdtemp(prefix='release-', dir=os.environ.get('RUNNER_TEMP') or None))
        return self.tmp

    def nettoyer(self):
        if self.tmp is not None:
            shutil.rmtree(self.tmp, ignore_errors=True)
        self.tmp = None

    def scrub(self, texte):
        texte = str(texte)
        if self.token:
            for secret in (self.token, base64.b64encode(f'x-access-token:{self.token}'.encode()).decode()):
                texte = texte.replace(secret, '***')
        return texte

    def log(self, texte):
        print(self.scrub(texte), flush=True)


def _msg_api(statut, objet):
    m = objet.get('message') if isinstance(objet, dict) else None
    return f'HTTP {statut}' + (f': {m}' if m else '')


def _appel(deps, quoi, methode, chemin, corps=None, fichier=None, ok=(200, 201, 204)):
    """Appel d'API ; un statut hors `ok` ou une exception reseau est un Echec(quoi)."""
    try:
        statut, objet = deps.api.request(methode, chemin, corps=corps, fichier=fichier)
    except Exception as e:
        raise Echec(quoi, f'{methode} request failed: {deps.scrub(e)}')
    if statut not in ok:
        raise Echec(quoi, f'{methode} request failed ({_msg_api(statut, objet)})')
    return statut, objet


# ------------------------------------------------------------------ les controles

def controle_branche(branche):
    """Controle 1 : le tag (RRA-V<x.y.z>) que la branche annonce."""
    m = RE_BRANCHE.fullmatch(branche)
    if not m:
        raise Echec('1', f'branch name "{branche}" is not release/RRA-V<x.y.z>')
    return m.group(1)


def section_changelog(deps, tag):
    """Controle 2 : le texte de la section du CHANGELOG (titre compris), ou Echec."""
    f = deps.root / 'CHANGELOG.md'
    if not f.is_file():
        raise Echec('2', 'CHANGELOG.md not found')
    lignes = f.read_text(encoding='utf-8').splitlines()
    re_titre = re.compile(re.escape(RE_TITRE_SECTION.format(tag=tag)) + RE_DATE)
    debut = next((i for i, l in enumerate(lignes) if re_titre.fullmatch(l)), None)
    if debut is None:
        raise Echec('2', f'CHANGELOG.md has no line "## {tag} — YYYY-MM-DD"')
    fin = next((i for i in range(debut + 1, len(lignes)) if lignes[i].startswith('## ')), len(lignes))
    corps = '\n'.join(lignes[debut:fin]).strip()
    if not '\n'.join(lignes[debut + 1:fin]).strip():
        raise Echec('2', f'the CHANGELOG section of {tag} is empty')
    return corps


RE_VERSION_RELEASE = re.compile(r'RRA-V(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})')


def verifier_manifeste(racine, tag=None):
    """Controle 2 bis (et test de tools/tests/test_manifeste.py) : la liste des ecarts entre maj.json et le code ; vide si tout concorde.
    tag : la version que la branche annonce (la release) ; sans tag, celle de maj.json suffit (le CHANGELOG peut alors n'avoir pas de date)."""
    racine = Path(racine)
    f = racine / 'maj.json'
    if not f.is_file():
        return ['maj.json not found at the root']
    try:
        m = json.loads(f.read_text(encoding='utf-8'))
    except ValueError:
        return ['maj.json is not valid JSON']
    if not isinstance(m, dict):
        return ['maj.json is not a JSON object']
    ecarts = []
    version, tache, chargeur = m.get('version'), m.get('tache'), m.get('chargeur')
    if not isinstance(version, str) or not RE_VERSION_RELEASE.fullmatch(version):
        return ['maj.json "version" is not RRA-V<x.y.z>']
    if isinstance(tache, bool) or not isinstance(tache, int) or tache < 1:
        ecarts.append('maj.json "tache" is not an integer >= 1')
    if not isinstance(chargeur, str) or not chargeur:
        ecarts.append('maj.json "chargeur" is not a non-empty string')
    if tag is not None and version != tag:
        ecarts.append(f'maj.json version {version} differs from the release {tag}')

    def lire(chemin):
        try:
            return (racine / chemin).read_text(encoding='utf-8-sig', errors='replace')
        except OSError:
            return None
    inst = lire('envoi/installer_envoi.ps1')
    mi = re.search(r'(?m)^\$RevisionTache\s*=\s*(\d+)\b', inst) if inst is not None else None
    if mi is None:
        ecarts.append('envoi/installer_envoi.ps1 has no $RevisionTache')
    elif isinstance(tache, int) and int(mi.group(1)) != tache:
        ecarts.append(f'task revision: maj.json says {tache}, installer_envoi.ps1 says {mi.group(1)}')
    ldr = lire('readyroom_agent.lua')
    ml = re.search(r'(?m)^local RR_CHARGEUR = "([^"]*)"', ldr) if ldr is not None else None
    if ml is None:
        ecarts.append('readyroom_agent.lua has no RR_CHARGEUR')
    elif ml.group(1) != chargeur:
        ecarts.append(f'loader revision: maj.json says {chargeur!r}, readyroom_agent.lua says {ml.group(1)!r}')
    noy = lire('readyroom_agent_noyau.lua')
    mn = re.search(r'(?m)^local RR_VERSION = "([^"]*)"', noy) if noy is not None else None
    if mn is None:
        ecarts.append('readyroom_agent_noyau.lua has no RR_VERSION')
    elif 'RRA-V' + mn.group(1) != version:
        ecarts.append(f'version: maj.json says {version}, the agent core says {mn.group(1)}')
    if 'noyau' in m and (mn is None or m.get('noyau') != mn.group(1)):
        ecarts.append('maj.json "noyau" differs from RR_VERSION of the agent core')
    ch = lire('CHANGELOG.md')
    if ch is None or not re.search(r'(?m)^## ' + re.escape(version) + r'(?: — \d{4}-\d{2}-\d{2})?\s*$', ch):
        ecarts.append(f'CHANGELOG.md has no section "## {version}"')
    return ecarts


def controle_manifeste(deps, tag):
    ecarts = verifier_manifeste(deps.root, tag)
    if ecarts:
        raise Echec('2 bis', 'maj.json does not match the code: ' + '; '.join(ecarts))


def controle_tag(deps, tag):
    """Controle 3 : ni tag, ni release (meme brouillon) de ce nom."""
    repo = deps.repo
    try:
        statut, objet = deps.api.request('GET', f'/repos/{repo}/git/ref/tags/{tag}')
    except Exception as e:
        raise Echec('3', f'GET request failed: {deps.scrub(e)}')
    if statut == 200:
        raise Echec('3', f'tag {tag} already exists')
    if statut != 404:
        raise Echec('3', f'cannot read tag {tag} ({_msg_api(statut, objet)})')
    page = 1
    while True:
        _, lst = _appel(deps, '3', 'GET', f'/repos/{repo}/releases?per_page=100&page={page}', ok=(200,))
        if not isinstance(lst, list):
            raise Echec('3', 'unexpected answer when listing releases')
        if any(r.get('tag_name') == tag for r in lst):
            raise Echec('3', f'a release (maybe a draft) already carries the tag {tag}')
        if len(lst) < 100:
            break
        page += 1


# ------------------------------------------------------------------ l'archive

def nom_archive(tag):
    return f'{PREFIXE_ARCHIVE}{tag}.zip'


def commande_archive(tag, sortie):
    """Les arguments de git qui fabriquent l'archive de la tete de la branche."""
    return ['archive', '--format=zip', f'--prefix={PREFIXE_ARCHIVE}{tag}/', '-o', str(sortie), 'HEAD']


def sha256(chemin):
    h = hashlib.sha256()
    with open(chemin, 'rb') as f:
        for bloc in iter(lambda: f.read(1 << 20), b''):
            h.update(bloc)
    return h.hexdigest()


def fabriquer_archive(deps, tag):
    """Renvoie (chemin de l'archive, sha256, taille)."""
    sortie = deps.dossier_temp() / nom_archive(tag)
    deps.git.run(*commande_archive(tag, sortie))
    if not sortie.is_file() or sortie.stat().st_size == 0:
        raise Echec('archive', 'git archive produced no file')
    return sortie, sha256(sortie), sortie.stat().st_size


def notes_de_release(deps, tag, section, sha):
    nom = nom_archive(tag)
    url = f'https://github.com/{deps.repo}/releases/download/{tag}/{nom}'
    return f'{section}\n\n---\n\nArchive: [{nom}]({url})  \nSHA-256: `{sha}`\n'


# ------------------------------------------------------------------ la publication

def publier(deps, tag, commit, notes, archive, taille, etat):
    """Cree le brouillon, y pose l'archive, la relit, publie. `etat` : {'brouillon': id, 'publiee': bool}."""
    repo = deps.repo
    nom = archive.name
    _, rel = _appel(deps, 'step 1 (create the release)', 'POST', f'/repos/{repo}/releases',
                    corps={'tag_name': tag, 'target_commitish': commit, 'name': f'Squadron Ready Room Agent {tag}',
                           'body': notes, 'draft': True, 'prerelease': False})
    rid = (rel or {}).get('id')
    if not rid:
        raise Echec('step 1 (create the release)', 'the answer has no release id')
    etat['brouillon'] = rid
    haut = (rel.get('upload_url') or '').split('{')[0] or f'https://uploads.github.com/repos/{repo}/releases/{rid}/assets'
    _appel(deps, f'step 2 (upload {nom})', 'POST', f'{haut}?name={urllib.parse.quote(nom)}', fichier=archive)
    _, lst = _appel(deps, 'step 2 (read back the file)', 'GET', f'/repos/{repo}/releases/{rid}/assets?per_page=100', ok=(200,))
    vus = sorted((x.get('name'), x.get('size')) for x in (lst or []))
    if vus != [(nom, taille)]:
        raise Echec('step 2 (read back the file)', f'files on the release {vus} differ from [{(nom, taille)}]')
    _appel(deps, 'step 3 (publish)', 'PATCH', f'/repos/{repo}/releases/{rid}', corps={'draft': False, 'make_latest': 'true'})
    etat['publiee'] = True
    _, rel = _appel(deps, 'step 4 (read back the release)', 'GET', f'/repos/{repo}/releases/{rid}', ok=(200,))
    if not isinstance(rel, dict) or rel.get('draft') or rel.get('tag_name') != tag:
        raise Echec('step 4 (read back the release)', 'the release is not published under the expected tag')


def run(deps, branche):
    """Code de sortie : 0 ou 1. Le dossier temporaire est supprime a la fin, reussite ou echec."""
    etat = {}
    try:
        tag = controle_branche(branche)
        deps.log(f'1. OK - branch {branche}, tag {tag}')
        section = section_changelog(deps, tag)
        deps.log(f'2. OK - CHANGELOG section of {tag} found')
        controle_manifeste(deps, tag)
        deps.log(f'2 bis. OK - maj.json matches the code ({tag})')
        controle_tag(deps, tag)
        deps.log(f'3. OK - tag {tag} is free')
        commit = deps.git.run('rev-parse', 'HEAD').stdout.strip()
        archive, sha, taille = fabriquer_archive(deps, tag)
        deps.log(f'Archive {archive.name}: {taille} bytes, SHA-256 {sha}')
        publier(deps, tag, commit, notes_de_release(deps, tag, section, sha), archive, taille, etat)
        deps.log(f'Release {tag} published at {commit}.')
        return 0
    except Echec as e:
        deps.log(f'FAILED at {e.quoi}: {deps.scrub(e.message)}')
        if etat.get('brouillon') and not etat.get('publiee'):
            try:
                _appel(deps, 'delete the draft', 'DELETE', f'/repos/{deps.repo}/releases/{etat["brouillon"]}')
                deps.log('The draft release was deleted.')
            except Echec as e2:
                deps.log(f'The draft release could not be deleted: {deps.scrub(e2.message)}')
        elif etat.get('publiee'):
            deps.log('The release was already published and is left as it is.')
        return 1
    finally:
        deps.nettoyer()


def main():
    token = os.environ.get('GITHUB_TOKEN', '')
    repo = os.environ['GITHUB_REPOSITORY']
    branche = os.environ['GITHUB_REF_NAME']
    deps = Deps(Git(os.getcwd()), Api(token, os.environ.get('GITHUB_API_URL', API_DEFAUT)), repo, token)
    return run(deps, branche)


if __name__ == '__main__':
    sys.exit(main())

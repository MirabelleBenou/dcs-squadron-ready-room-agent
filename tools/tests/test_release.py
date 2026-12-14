"""Tests de tools/release.py : aucun reseau (le client GitHub et git sont des doublures), sauf l'archive, fabriquee
par le vrai git sur de vrais fichiers (un faux depot, puis ce depot-ci).

Lancer (depuis la racine du depot) : python3 -B -m unittest discover -s tools/tests -v
"""
import hashlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path

RACINE = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('release', RACINE / 'tools' / 'release.py')
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)

TAG = 'RRA-V1.0.0'
BRANCHE = 'release/' + TAG
COMMIT = 'a' * 40
CHANGELOG = f"""# Changelog

### Version numbers

text

## {TAG} — 2026-12-02

Intro.

**Something**
- a thing
"""


class FauxGit:
    """Enregistre les appels ; `archive` ecrit un fichier, `rev-parse` rend COMMIT."""

    def __init__(self, cwd):
        self.cwd = str(cwd)
        self.appels = []

    def run(self, *args, check=True):
        self.appels.append(list(args))
        if args[0] == 'archive':
            Path(args[args.index('-o') + 1]).write_bytes(b'PK-fake-archive')
        out = COMMIT + '\n' if args[0] == 'rev-parse' else ''
        return type('P', (), {'returncode': 0, 'stdout': out, 'stderr': ''})()


class FausseApi:
    """Reponses scriptees par (methode, debut de chemin) ; garde chaque appel."""

    def __init__(self, tag_existe=False, brouillon_existe=False, echec_envoi=False, taille_lue=None):
        self.appels = []
        self.tag_existe = tag_existe
        self.brouillon_existe = brouillon_existe
        self.echec_envoi = echec_envoi
        self.taille_lue = taille_lue

    def request(self, methode, chemin, corps=None, fichier=None):
        self.appels.append((methode, chemin, corps, fichier))
        if methode == 'GET' and '/git/ref/tags/' in chemin:
            return (200, {}) if self.tag_existe else (404, {'message': 'Not Found'})
        if methode == 'GET' and '/releases?per_page' in chemin:
            return 200, ([{'tag_name': TAG}] if self.brouillon_existe else [])
        if methode == 'POST' and chemin.endswith('/releases'):
            return 201, {'id': 42, 'upload_url': 'https://uploads.example/repos/o/r/releases/42/assets{?name,label}'}
        if methode == 'POST' and '/assets?name=' in chemin:
            return (500, {'message': 'boom'}) if self.echec_envoi else (201, {})
        if methode == 'GET' and chemin.endswith('/assets?per_page=100'):
            return 200, [{'name': f'ReadyRoom-Agent-{TAG}.zip', 'size': self.taille_lue if self.taille_lue is not None else len(b'PK-fake-archive')}]
        if methode == 'PATCH':
            return 200, {}
        if methode == 'GET' and chemin.endswith('/releases/42'):
            return 200, {'draft': False, 'tag_name': TAG}
        if methode == 'DELETE':
            return 204, None
        return 404, None

    def methodes(self):
        return [(a[0], a[1]) for a in self.appels]


def ecrire_paquet_minimal(dossier, tag=TAG, tache=1, chargeur='1', noyau=None, revision_installateur=None, revision_chargeur=None):
    """Les quatre fichiers que controle maj.json, concordants (ou non, selon les arguments)."""
    d = Path(dossier)
    (d / 'envoi').mkdir(exist_ok=True)
    version = noyau or tag.replace('RRA-V', '')
    (d / 'maj.json').write_text(json.dumps({'version': tag, 'tache': tache, 'chargeur': chargeur, 'noyau': version}), encoding='utf-8')
    (d / 'envoi' / 'installer_envoi.ps1').write_text(f'$RevisionTache = {revision_installateur or tache}      # la revision\n', encoding='utf-8')
    (d / 'readyroom_agent.lua').write_text(f'local RR_CHARGEUR = "{revision_chargeur or chargeur}"\n', encoding='utf-8')
    (d / 'readyroom_agent_noyau.lua').write_text(f'local RR_VERSION = "{version}"\n', encoding='utf-8')


def deps_de(dossier, api, changelog=CHANGELOG, paquet=True):
    if changelog is not None:
        (Path(dossier) / 'CHANGELOG.md').write_text(changelog, encoding='utf-8')
    if paquet:
        ecrire_paquet_minimal(dossier)
    return release.Deps(FauxGit(dossier), api, 'o/r', 'sekret')


def jouer(deps, branche):
    sortie = io.StringIO()
    with redirect_stdout(sortie):
        rc = release.run(deps, branche)
    return rc, sortie.getvalue()


class Controles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_nom_de_branche_invalide_refuse(self):
        for b in ('main', 'release/essai-x', 'release/RR-V1.0.0', 'release/RRA-V1.0', 'release/RRA-V1.0.0-rc1', 'release/rra-v1.0.0',
                  'lot/RRA-V1.0.0', 'release/RRA-V1.0.0/x'):
            with self.subTest(branche=b):
                api = FausseApi()
                deps = deps_de(self.tmp.name, api)
                rc, sortie = jouer(deps, b)
                self.assertEqual(rc, 1)
                self.assertIn('FAILED at 1', sortie)
                self.assertEqual(api.appels, [])
                self.assertEqual(deps.git.appels, [])

    def test_section_absente_refuse(self):
        for ch in (None, '# Changelog\n\n## RRA-V0.9.0 — 2026-01-01\n\nx\n', f'## {TAG}\n\nx\n', f'## {TAG} — 2026-12-02\n\n## Other\n\nx\n'):
            with self.subTest(changelog=ch):
                api = FausseApi()
                d = tempfile.TemporaryDirectory()
                self.addCleanup(d.cleanup)
                if ch is None:
                    deps = deps_de(d.name, api, changelog=None)
                else:
                    deps = deps_de(d.name, api, changelog=ch)
                rc, sortie = jouer(deps, BRANCHE)
                self.assertEqual(rc, 1)
                self.assertIn('FAILED at 2', sortie)
                self.assertEqual(api.appels, [])

    def test_manifeste_qui_differe_du_code_refuse(self):
        cas = {
            'maj.json absent': dict(paquet=False),
            'version du manifeste autre que la branche': dict(tag='RRA-V1.0.1', noyau='1.0.1'),
            'revision de la tache autre que l\'installateur': dict(tache=2, revision_installateur=1),
            'revision du chargeur autre que le chargeur': dict(chargeur='2', revision_chargeur='1'),
            'version du noyau autre que le manifeste': dict(noyau='1.0.5'),
        }
        for nom, kw in cas.items():
            with self.subTest(cas=nom):
                d = tempfile.TemporaryDirectory()
                self.addCleanup(d.cleanup)
                api = FausseApi()
                paquet = kw.pop('paquet', True)
                deps = deps_de(d.name, api, paquet=False)
                if paquet:
                    ecrire_paquet_minimal(d.name, **kw)
                rc, sortie = jouer(deps, BRANCHE)
                self.assertEqual(rc, 1)
                self.assertIn('FAILED at 2 bis', sortie)
                self.assertEqual(api.appels, [])        # rien n'est cree ni meme demande
                self.assertEqual(deps.git.appels, [])

    def test_manifeste_qui_concorde_passe_le_controle(self):
        api = FausseApi(tag_existe=True)         # le tag existe : l'echec vient du controle 3, donc 2 et 2 bis sont passes
        rc, sortie = jouer(deps_de(self.tmp.name, api), BRANCHE)
        self.assertEqual(rc, 1)
        self.assertIn('2 bis. OK', sortie)
        self.assertIn('FAILED at 3', sortie)

    def test_tag_existant_refuse(self):
        api = FausseApi(tag_existe=True)
        deps = deps_de(self.tmp.name, api)
        rc, sortie = jouer(deps, BRANCHE)
        self.assertEqual(rc, 1)
        self.assertIn('FAILED at 3: tag RRA-V1.0.0 already exists', sortie)
        self.assertEqual([m for m, _ in api.methodes()], ['GET'])
        self.assertFalse(any(a[0] == 'archive' for a in deps.git.appels))

    def test_release_brouillon_du_meme_tag_refusee(self):
        api = FausseApi(brouillon_existe=True)
        rc, sortie = jouer(deps_de(self.tmp.name, api), BRANCHE)
        self.assertEqual(rc, 1)
        self.assertIn('already carries the tag', sortie)
        self.assertNotIn('POST', [m for m, _ in api.methodes()])


class Publication(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_nominal(self):
        api = FausseApi()
        deps = deps_de(self.tmp.name, api)
        rc, sortie = jouer(deps, BRANCHE)
        self.assertEqual(rc, 0, sortie)
        # la commande de l'archive : prefixe, format, tete de la branche
        archives = [a for a in deps.git.appels if a[0] == 'archive']
        self.assertEqual(len(archives), 1)
        a = archives[0]
        self.assertEqual(a[:3], ['archive', '--format=zip', '--prefix=ReadyRoom-Agent-RRA-V1.0.0/'])
        self.assertEqual(a[3], '-o')
        self.assertEqual(Path(a[4]).name, 'ReadyRoom-Agent-RRA-V1.0.0.zip')
        self.assertEqual(a[5:], ['HEAD'])
        # la publication : creation, envoi du fichier du bon nom, publication ; rien d'autre n'est ecrit
        ecrits = [(m, c) for m, c, *_ in api.appels if m in ('POST', 'PATCH', 'DELETE')]
        self.assertEqual([m for m, _ in ecrits], ['POST', 'POST', 'PATCH'])
        creation = next(x for x in api.appels if x[0] == 'POST' and x[1].endswith('/releases'))
        corps = creation[2]
        self.assertEqual((corps['tag_name'], corps['target_commitish'], corps['draft']), (TAG, COMMIT, True))
        envoi = next(x for x in api.appels if '/assets?name=' in x[1])
        self.assertEqual(envoi[1], f'https://uploads.example/repos/o/r/releases/42/assets?name=ReadyRoom-Agent-{TAG}.zip')
        patch = next(x for x in api.appels if x[0] == 'PATCH')
        self.assertEqual(patch[2], {'draft': False, 'make_latest': 'true'})
        # les notes : la section du CHANGELOG, le lien de l'archive, le sha256
        sha = hashlib.sha256(b'PK-fake-archive').hexdigest()
        self.assertIn(f'## {TAG} — 2026-12-02', corps['body'])
        self.assertIn('- a thing', corps['body'])
        self.assertNotIn('Version numbers', corps['body'])
        self.assertIn(f'https://github.com/o/r/releases/download/{TAG}/ReadyRoom-Agent-{TAG}.zip', corps['body'])
        self.assertIn(f'SHA-256: `{sha}`', corps['body'])
        # le jeton n'est jamais ecrit
        self.assertNotIn('sekret', sortie)
        # le dossier temporaire est supprime
        self.assertIsNone(deps.tmp)

    def test_envoi_en_echec_supprime_le_brouillon(self):
        api = FausseApi(echec_envoi=True)
        rc, sortie = jouer(deps_de(self.tmp.name, api), BRANCHE)
        self.assertEqual(rc, 1)
        self.assertIn('FAILED at step 2 (upload', sortie)
        self.assertIn('The draft release was deleted.', sortie)
        self.assertIn(('DELETE', '/repos/o/r/releases/42'), api.methodes())
        self.assertNotIn('PATCH', [m for m, _ in api.methodes()])

    def test_taille_relue_differente_supprime_le_brouillon(self):
        api = FausseApi(taille_lue=3)
        rc, sortie = jouer(deps_de(self.tmp.name, api), BRANCHE)
        self.assertEqual(rc, 1)
        self.assertIn('FAILED at step 2 (read back the file)', sortie)
        self.assertIn(('DELETE', '/repos/o/r/releases/42'), api.methodes())

    def test_le_jeton_est_masque(self):
        deps = deps_de(self.tmp.name, FausseApi())
        self.assertEqual(deps.scrub('a sekret b'), 'a *** b')


def git(dossier, *args):
    return subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', *args], cwd=dossier,
                          capture_output=True, text=True, check=True)


class ArchiveReelle(unittest.TestCase):
    """L'archive fabriquee par le vrai git, avec la commande de release.py."""

    def fabriquer(self, dossier):
        sortie = Path(tempfile.mkdtemp()) / release.nom_archive(TAG)
        self.addCleanup(lambda: sortie.unlink(missing_ok=True))
        git(dossier, *release.commande_archive(TAG, sortie))
        return zipfile.ZipFile(sortie)

    def test_faux_depot_export_ignore_et_prefixe(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            git(d, 'init', '-q')
            (d / '.gitattributes').write_text('banc/ export-ignore\noutils/ export-ignore\ntools/ export-ignore\n.github/ export-ignore\n'
                                              '.gitattributes export-ignore\n*.cmd eol=crlf\n')
            for chemin, contenu in (('readyroom_agent.lua', b'-- lua\n'), ('envoi/readyroom_envoi.ps1', b'<# ps #>\n'),
                                    ('ReadyRoom_Assistant.cmd', b'@echo off\n'), ('banc/x.py', b'x'), ('outils/y.py', b'y'),
                                    ('tools/release.py', b'z'), ('.github/workflows/release.yml', b'w')):
                (d / chemin).parent.mkdir(parents=True, exist_ok=True)
                (d / chemin).write_bytes(contenu)
            git(d, 'add', '-A')
            git(d, 'commit', '-q', '-m', 'x')
            z = self.fabriquer(d)
            noms = z.namelist()
            self.assertTrue(all(n.startswith('ReadyRoom-Agent-RRA-V1.0.0/') for n in noms), noms)
            self.assertIn('ReadyRoom-Agent-RRA-V1.0.0/readyroom_agent.lua', noms)
            for interdit in ('banc/', 'outils/', 'tools/', '.github/'):
                self.assertFalse(any(('/' + interdit) in n for n in noms), (interdit, noms))

    def test_ce_depot_ce_que_recoit_l_administrateur(self):
        """L'archive de la tete de ce depot : ni banc/, ni outils/, ni tools/, ni .github/ ; l'agent, l'envoi et
        l'assistant y sont a l'octet de l'arbre de travail (le .cmd en fins de ligne CRLF)."""
        if subprocess.run(['git', 'rev-parse', '--verify', '-q', 'HEAD'], cwd=RACINE, capture_output=True).returncode != 0:
            self.skipTest('not a git checkout')
        etat = subprocess.run(['git', 'status', '--porcelain', '--untracked-files=no'], cwd=RACINE, capture_output=True, text=True).stdout
        if etat.strip():
            self.skipTest('uncommitted changes: the archive is made from HEAD')
        z = self.fabriquer(RACINE)
        pref = f'ReadyRoom-Agent-{TAG}/'
        noms = z.namelist()
        for interdit in ('banc/', 'outils/', 'tools/', '.github/'):
            self.assertFalse(any(n.startswith(pref + interdit) for n in noms), interdit)
        suivis = [f for f in ('readyroom_agent.lua', 'readyroom_agent_noyau.lua', 'readyroom_agent_reglages.lua', 'ReadyRoom_Assistant.cmd', 'assistant/assistant.ps1', 'assistant/noyau.ps1',
                              'assistant/textes.ps1', 'envoi/readyroom_envoi.ps1', 'envoi/installer_envoi.ps1',
                              'envoi/readyroom_envoi.exemple.json', 'README.md', 'README.fr.md', 'LICENSE', 'CHANGELOG.md',
                              'README_ADMIN.md', 'README_ADMIN.fr.md', 'FORMAT_RRLOG_v6.md', 'FORMAT_RRLOG_v6.fr.md')]
        for f in suivis:
            self.assertEqual(z.read(pref + f), (RACINE / f).read_bytes(), f)
        self.assertIn(b'\r\n', z.read(pref + 'ReadyRoom_Assistant.cmd'))


if __name__ == '__main__':
    unittest.main()

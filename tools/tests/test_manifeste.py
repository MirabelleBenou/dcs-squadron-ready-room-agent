"""Test de maj.json (M2) sur CE depot : la version, la revision de la tache et celle du chargeur du manifeste egalent les constantes du code
(envoi/installer_envoi.ps1, readyroom_agent.lua, readyroom_agent_noyau.lua) et le CHANGELOG a la section de la version. tools/release.py applique
le meme controle a la release (voir test_release.py).

Lancer (depuis la racine du depot) : python3 -B -m unittest discover -s tools/tests -v
"""
import importlib.util
import unittest
from pathlib import Path

RACINE = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('release', RACINE / 'tools' / 'release.py')
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


class ManifesteDuPaquet(unittest.TestCase):
    def test_maj_json_egale_le_code(self):
        self.assertEqual(release.verifier_manifeste(RACINE), [])

    def test_une_derive_est_vue(self):
        # le meme controle, sur une copie dont une constante a bouge : il parle
        import shutil
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            for f in ('maj.json', 'CHANGELOG.md', 'readyroom_agent.lua', 'readyroom_agent_noyau.lua', 'envoi/installer_envoi.ps1'):
                (Path(d) / f).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(RACINE / f, Path(d) / f)
            self.assertEqual(release.verifier_manifeste(d), [])
            p = Path(d) / 'envoi' / 'installer_envoi.ps1'
            p.write_text(p.read_text(encoding='utf-8-sig').replace('$RevisionTache = 1', '$RevisionTache = 7', 1), encoding='utf-8')
            ecarts = release.verifier_manifeste(d)
            self.assertEqual(len(ecarts), 1)
            self.assertIn('task revision', ecarts[0])


if __name__ == '__main__':
    unittest.main()

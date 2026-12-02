import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from publish_loadout import validate


class DualWieldTests(unittest.TestCase):
    def test_adapter_preserves_reviewed_capability_only(self):
        stage = ROOT / 'staging' / 'bayou-2026-11-13'
        details = json.loads((stage / 'details.json').read_text())['items']
        with tempfile.TemporaryDirectory() as output:
            subprocess.run([sys.executable, ROOT / 'scripts' / 'build_loadout.py', stage, output],
                           check=True, capture_output=True)
            catalog = json.loads((Path(output) / 'catalog.json').read_text())
        for w in catalog['weapons']:
            if details[w['id']].get('dualWield') is True:
                self.assertIs(w['values']['dualWield'], True)
                self.assertEqual(w['fieldReviews']['dualWield']['status'], 'verified')
            else:
                self.assertNotIn('dualWield', w['values'])
        rules = {'schemaVersion': 1, 'weaponPositions': 2, 'equipmentSlots': 8, 'baseWeaponCapacity': 5}
        self.assertTrue(validate(catalog, rules))
        pistol = next(w['values'] for w in catalog['weapons'] if w['values'].get('dualWield'))
        for field, invalid in [('dualWield', 1), ('dualWield', 'true'), ('dualWield', None), ('slots', 3), ('weaponType', 'Rifle')]:
            with self.subTest(field=field, invalid=invalid):
                previous = pistol[field]
                pistol[field] = invalid
                with self.assertRaisesRegex(ValueError, r'\.dualWield'):
                    validate(catalog, rules)
                pistol[field] = previous
        catalog['traits'][0]['values']['dualWield'] = True
        with self.assertRaisesRegex(ValueError, r'\.dualWield'):
            validate(catalog, rules)

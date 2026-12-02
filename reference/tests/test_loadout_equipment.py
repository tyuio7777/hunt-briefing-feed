import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from publish_loadout import validate


class TraitEquipmentTests(unittest.TestCase):
    def test_build_and_validate_equipment_relations(self):
        stage = ROOT / 'staging' / 'bayou-2026-11-13'
        with tempfile.TemporaryDirectory() as output:
            subprocess.run([sys.executable, ROOT / 'scripts' / 'build_loadout.py', stage, output],
                           check=True, capture_output=True)
            catalog = json.loads((Path(output) / 'catalog.json').read_text())
        rules = {'schemaVersion': 1, 'weaponPositions': 2, 'equipmentSlots': 8, 'baseWeaponCapacity': 5}
        traits = {item['id']: item['values'] for item in catalog['traits']}
        self.assertEqual(traits['trait-assailant']['equipmentIds'], ['gear-throwing-axes', 'gear-throwing-knives'])
        frontiersman = traits['trait-frontiersman']['equipmentIds']
        self.assertEqual(len(frontiersman), len(set(frontiersman)))
        self.assertTrue(validate(catalog, rules))
        for target in ('weapon-throwing-axes', catalog['ammo'][0]['id'], 'trait-frontiersman'):
            with self.subTest(target=target):
                traits['trait-assailant']['equipmentIds'] = [target]
                with self.assertRaisesRegex(ValueError, r'trait-assailant\.equipmentIds'):
                    validate(catalog, rules)

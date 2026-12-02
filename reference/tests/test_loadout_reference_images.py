import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from publish_loadout import validate_reference_images


class ReferenceImageTests(unittest.TestCase):
    asset_id = 'ref-8d61ac9a88b2d3b6'
    item_id = 'ammo-lancaster-high-velocity-ammo'
    ids = {item_id: ('ammo', {})}

    def setUp(self):
        self.manifest = {
            'schemaVersion': 1, 'mode': 'public-reference-links', 'observedAt': '2026-12-02',
            'assets': {self.asset_id: {
                'url': 'https://bayouindex.com/icons/8d61ac9a88b2d3b6.webp', 'available': True, 'mimeType': 'image/webp',
                'width': 256, 'height': 64, 'byteSize': 1158, 'sha256': '6' * 64,
                'licenseStatus': 'unverified', 'redistributionApproved': False,
            }},
            'items': {self.item_id: {'assetId': self.asset_id, 'sourceUrl': 'https://bayouindex.com/weapons/lancaster/'}},
        }

    def test_external_reference_metadata(self):
        validate_reference_images(self.manifest, self.ids)
        for key, bad in [('url', 'https://bayouindex.com/icons/8888888888888888.webp'),
                         ('url', 'https://example.com/asset.webp'), ('available', 1), ('mimeType', 'image/png'),
                         ('width', True), ('height', 4097), ('byteSize', 0), ('sha256', 'unverified'),
                         ('redistributionApproved', True), ('licenseStatus', 'approved'), ('base64', 'AA==')]:
            invalid = copy.deepcopy(self.manifest)
            invalid['assets'][self.asset_id][key] = bad
            with self.subTest(key=key, bad=bad), self.assertRaises(ValueError):
                validate_reference_images(invalid, self.ids)

    def test_catalog_asset_and_source_links(self):
        with self.assertRaises(ValueError):
            validate_reference_images(self.manifest, {})
        with self.assertRaises(ValueError):
            validate_reference_images(self.manifest, {self.item_id: ('traits', {})})
        with self.assertRaises(ValueError):
            validate_reference_images(self.manifest, {**self.ids, self.asset_id: ('images', {})})
        for key, bad in [('assetId', 'unknown'), ('sourceUrl', 'https://bayouindex.com/traits/test/'),
                         ('sourceUrl', 'https://bayouindex.com.example/weapons/lancaster/')]:
            invalid = copy.deepcopy(self.manifest)
            invalid['items'][self.item_id][key] = bad
            with self.subTest(key=key, bad=bad), self.assertRaises(ValueError):
                validate_reference_images(invalid, self.ids)

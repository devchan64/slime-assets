"""등록 경로에서 빠진 이력도 Git 과거 객체 없이 검증한다."""
from hashlib import sha256
import json
from pathlib import Path
import unittest

from asset_service.ledger_import import retired_sprite_images, SPRITE_SHEET_TABLE, SPRITE_BINDING_TABLE, TABLE
from asset_service.ledger_yaml import load_yaml
from asset_service.registrations import canonical, read_rows

ASSET_REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
# 855a043d 이관 직전 4b4e6329의 원래 경로에서 계산한 SHA-256이다.
ARCHIVED_SOURCE_DIGESTS = {
    'assets/audio/history/bgm/grove/v1/grove-instrumental.mp3':
        '7136b36148839374d6bd032fb3b88afbed63610ae53590f8b9747209a233196d',
    'assets/audio/history/bgm/grove/v1/grove-vocal.mp3':
        '414a400ee15bacef4d09023198d631f425687aa67dcf2caf3a000e878cd01261',
    'assets/audio/history/bgm/iseulon/v4/iseulon-mr.mp3':
        'de85a7a27f2b17c285f31ce8244d3075de3e96b692010c62b568b338dca59c5e',
    'assets/audio/history/bgm/iseulon/v4/iseulon-vocal.mp3':
        'a4ae8c31c63b83751bce37516a605f728e84a5df97091bef8a28fa095efa0343',
    'assets/audio/history/bgm/meadow/v4/meadow-mr.mp3':
        '3a9b6d3cda3ce1632ce9d0f94b6b804b82486377e0b0326d263e82e0f76e7297',
    'assets/audio/history/bgm/meadow/v4/meadow-vocal.mp3':
        'b7d7cf498f14597626fc47efa331f622d1d7745cd812ec37bd543d62dc8408ff',
    'assets/ui/history/world-map/thumbnails/grainstead-v1.png':
        '5d0cb1210b26d4a4258741d55dc1c46b2798d13e17b7f47fe29b3d7f9c309451',
    'assets/ui/history/world-map/thumbnails/saltford-v1.png':
        '8b1b7d6d09d83cdad3715044701524f30137e23e8acb60664f0b92ac1004bcb4',
}
# fa91f6af 직전 215ed152의 이펙트 원장 세 행을 공백과 키 순서에 무관하게 대조한다.
ARCHIVED_EFFECT_DIGEST = "f8c25710ae592de42ecc06b423444e36297ac1a3d23da604957b324ea5ac4d52"
IMMUTABLE_IMAGE_PATHS = (
    'assets/billboards/orchard-young-tree-variant-1-v3.png',
    'assets/characters/garam/animations/light-leather/idle/idle-v6.png',
)


RETIRED_SLIME_PATH = 'assets/sprites/monsters/standing-v1/down-left-v1/slime-idle-v2.png'
RETIRED_SLIME_VERSION = ('sprite.monster.slime.idle.archive.v2.image', 'v2')
RETIRED_SLIME_HASH = 'e1f502d736925c3230bcc17c692753a1ed569f50ce17264df3d71d1906451aa9'


class PreservedSourceTests(unittest.TestCase):
    def test_archived_image_must_have_no_active_consumers(self):
        key = ('monster.slime.idle', '2.6fps')
        image = RETIRED_SLIME_VERSION
        sheet = [*key, *image, RETIRED_SLIME_PATH, {'status': 'archived'}]
        tables = {SPRITE_SHEET_TABLE: {key: sheet}}
        self.assertEqual(retired_sprite_images(tables), {image})
        binding = ('slime', 'field', 'idle')
        tables[SPRITE_BINDING_TABLE] = {binding: [*binding, *key]}
        self.assertFalse(retired_sprite_images(tables))
        tables.pop(SPRITE_BINDING_TABLE)
        for ref in ({'image': image}, {'sheet': key}):
            tables[TABLE] = {image: [*image, None, {'source': {}, **ref}]}
            self.assertFalse(retired_sprite_images(tables))
        tables.pop(TABLE)
        tables[SPRITE_SHEET_TABLE][('monster.slime.idle', 'main')] = [*sheet[:5], {}]
        self.assertFalse(retired_sprite_images(tables))

    def test_retired_slime_keeps_only_archived_metadata(self):
        actor = load_yaml((ASSET_REPOSITORY_ROOT / 'ledger/actors/monster-slime.yaml').read_bytes())
        self.assertFalse((ASSET_REPOSITORY_ROOT / RETIRED_SLIME_PATH).exists())
        self.assertNotIn(RETIRED_SLIME_VERSION, {(entry['managementId'], entry['version'])
                                                 for entry in actor['registrations']})
        images = {tuple(row[:2]): row for row in actor['image_versions']['rows']}
        self.assertEqual(images[RETIRED_SLIME_VERSION][2:4], [RETIRED_SLIME_PATH, RETIRED_SLIME_HASH])
        sheets = [row for row in actor['sprite_sheet_versions']['rows']
                  if tuple(row[2:4]) == RETIRED_SLIME_VERSION]
        self.assertEqual([row[5]['status'] for row in sheets], ['archived'])

    def test_archived_source_bytes(current_test_case):
        for archived_source_path, expected_source_digest in ARCHIVED_SOURCE_DIGESTS.items():
            with current_test_case.subTest(path=archived_source_path):
                archived_source_bytes = (ASSET_REPOSITORY_ROOT / archived_source_path).read_bytes()
                current_test_case.assertEqual(sha256(archived_source_bytes).hexdigest(), expected_source_digest)

    def test_effect_history_rows(current_test_case):
        effect_history_path = ASSET_REPOSITORY_ROOT / 'assets/sprites/effects/history/phase5.json'
        archived_effect_rows = json.loads(effect_history_path.read_text(encoding='utf-8'))
        normalized_effect_bytes = canonical(sorted(archived_effect_rows))
        current_test_case.assertEqual(sha256(normalized_effect_bytes).hexdigest(), ARCHIVED_EFFECT_DIGEST)

    def test_immutable_image_sources(current_test_case):
        asset_ledger_root = ASSET_REPOSITORY_ROOT / 'ledger'
        published_ledger_manifest = load_yaml((asset_ledger_root / 'manifest.yaml').read_bytes())
        _, registration_source_tables = read_rows(asset_ledger_root, published_ledger_manifest, include_sources=True)
        registered_image_sources = {
            (image_version_row[2], image_version_row[3])
            for image_version_row in registration_source_tables['image_versions'].values()
        }
        for immutable_image_path in IMMUTABLE_IMAGE_PATHS:
            with current_test_case.subTest(path=immutable_image_path):
                immutable_image_bytes = (ASSET_REPOSITORY_ROOT / immutable_image_path).read_bytes()
                current_test_case.assertIn((immutable_image_path, sha256(immutable_image_bytes).hexdigest()),
                                          registered_image_sources)

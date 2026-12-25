"""소유 원장 배정에서 프로필 별칭과 맵 관리 ID를 확인한다."""
import unittest

from asset_service.registrations import split_entries


class RegistrationOwnerTests(unittest.TestCase):
    def resolve_test_owner(current_test_case, relative_asset_path, asset_management_id='test'):
        current_asset_tables = {
            'sprite_profiles': {('garam',): ['garam', 'player'], ('slime',): ['slime', 'monster']},
            'map_documents': {('world-map.yaml',): ['world-map.yaml', 'map.world']},
            'image_versions': {}, 'sprite_sheet_versions': {}, 'effect_assets': {},
        }
        current_asset_entry = dict(managementId=asset_management_id, version='main',
                                   path=relative_asset_path, sha256='0' * 64, source={})
        current_registration_rows = split_entries([current_asset_entry], current_asset_tables)
        return current_registration_rows[asset_management_id, 'main'][2]

    def test_character_alias_and_monster_layouts(current_test_case):
        for relative_asset_path, expected_owner_path in (
            ('assets/characters/default/idle.png', 'actors/player-garam.yaml'),
            ('assets/sprites/monsters/standing-v1/down-left-v1/slime-idle-v2.png', 'actors/monster-slime.yaml'),
            ('assets/sprites/monsters/attack-v1/slime/sheet.png', 'actors/monster-slime.yaml'),
            ('assets/sprites/monsters/attack-v1/unlisted/sheet.png', 'catalog/sprites.yaml'),
        ):
            with current_test_case.subTest(path=relative_asset_path):
                current_test_case.assertEqual(current_test_case.resolve_test_owner(relative_asset_path), expected_owner_path)

    def test_missing_character_path_is_rejected(current_test_case):
        with current_test_case.assertRaisesRegex(ValueError, "캐릭터 경로 누락"):
            current_test_case.resolve_test_owner("assets/characters")

    def test_map_owner_requires_matching_identifier(current_test_case):
        current_map_path = 'assets/maps/world-map.yaml'
        current_test_case.assertEqual(current_test_case.resolve_test_owner(current_map_path, 'map.world'),
                                      'maps/world/world-map.yaml')
        with current_test_case.assertRaisesRegex(ValueError, '맵 관리 ID 불일치'):
            current_test_case.resolve_test_owner(current_map_path, 'map.other')


class SharedOwnerTests(unittest.TestCase):
    def test_conflict_precedes_registration_and_file_changes(self):
        from copy import deepcopy
        from asset_service.registrations import attach_sections

        path = 'actors/player.yaml'
        descriptors = {
            'sprite_profiles': {'files': {path: 'a' * 64}},
            'sprite_frames': {'files': {path: 'b' * 64}},
        }
        before = deepcopy(descriptors)
        files = {path: b'body'}
        with self.assertRaisesRegex(ValueError, 'actors/player.yaml'):
            attach_sections(None, descriptors, files, {})
        self.assertEqual(descriptors, before)
        self.assertEqual(files, {path: b'body'})


class SheetActorTests(unittest.TestCase):
    def test_sheet_owner_uses_directory_except_legacy_standing_layout(self):
        from asset_service.registrations import sheet_actor_id

        for path, animation, expected in (
            ('assets/characters/garam/animations/idle/sheet.animation.json', 'character.default.idle', 'garam'),
            ('assets/sprites/monsters/registered/guard/ready/sheet.animation.json', 'monster.guard.ready', 'guard'),
            ('assets/sprites/monsters/standing-v1/down-left-v1/a.animation.json', 'monster.slime.idle', 'slime'),
        ):
            with self.subTest(path=path):
                self.assertEqual(sheet_actor_id(path, animation), expected)
        with self.assertRaisesRegex(ValueError, '소유자 경로'):
            sheet_actor_id('assets/sprites/monsters/registered/sheet.animation.json', 'monster.guard.ready')

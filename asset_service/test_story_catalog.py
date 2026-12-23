"""스토리 원장의 구간 경계, 버전 유지 및 실제 배정 결과를 검사한다."""
from pathlib import Path
from string import ascii_lowercase
import unittest

from asset_service.ledger_yaml import load_yaml
from asset_service.registrations import (
    TABLE, STORY_CATALOG_RANGES, expand_entries, read_catalog, read_rows,
    split_entries, story_catalog_owner, validate_entries, validate_story_references,
)


class StoryCatalogTests(unittest.TestCase):
    def test_episode_main_requires_matching_filename(self):
        row = dict(managementId='image.backend.story.cs-garam-ep00-art-008', version='main',
                   path='assets/story/illustrations/garam/ep00-prologue/cs-garam-ep00-art-008-main.webp',
                   sha256='a' * 64, source={})
        validate_entries([row])
        for version in ('v2', 'main2', 'r1'):
            with self.assertRaises(ValueError):
                validate_entries([dict(row, version=version)])

    def test_legacy_episode_path_is_read_only(self):
        for version in ('main', 'v1', 'v4'):
            key = ('image.backend.story.cs-garam-ep00-art-071', version)
            path = f'assets/story/illustrations/season-01/ep00-prologue/cs-garam-ep00-art-071-{version}.webp'
            data = dict(path=path, sha256='a' * 64, source={})
            old, = expand_entries({key: [*key, story_catalog_owner(key[0]), data]}, {})
            with self.assertRaisesRegex(ValueError, '에피소드 경로'):
                validate_entries([old])
            validate_entries([dict(old, path=path.replace('season-01', 'garam'))])

    def test_retired_episode_requires_matching_active_reference(self):
        tables = {name: {} for name in ('sprite_profiles', 'sprite_sheet_versions', 'map_documents', 'effect_assets', 'image_versions')}
        prefix = 'assets/story/illustrations/garam/ep00-prologue/'
        target = dict(managementId='image.backend.story.cs-garam-ep00-art-084', version='v1',
                      path=prefix + 'cs-garam-ep00-art-084-v1.webp', width=960, height=640,
                      sha256='a' * 64, source={})
        retired = dict(target, managementId='image.backend.story.cs-garam-ep00-art-071', version='v4',
                       path=prefix + 'cs-garam-ep00-art-071-v4.webp',
                       source=dict(lifecycle_status='retired', canonical_path=target['path']))
        split_entries([retired, target], tables)
        for change in (dict(sha256='b' * 64), dict(width=1), dict(height=1),
                       dict(source=dict(lifecycle_status='retired'))):
            with self.assertRaisesRegex(ValueError, '현행 참조 대상'):
                split_entries([retired, dict(target, **change)], tables)
        with self.assertRaisesRegex(ValueError, '현행 참조 대상'):
            split_entries([retired], tables)
        old = target['path'].replace('garam', 'season-01')
        with self.assertRaisesRegex(ValueError, '현행 참조 경로'):
            validate_entries([dict(retired, source=dict(retired['source'], canonical_path=old))])
        history = dict(retired, source=dict(lifecycle_status='retired', previous_canonical_path=old))
        split_entries([history], tables)

    def test_story_range_coverage(self):
        covered_initial_letters = ''.join(
            ascii_lowercase[ascii_lowercase.index(letter_range_name[0]):
                            ascii_lowercase.index(letter_range_name[-1]) + 1]
            for letter_range_name in STORY_CATALOG_RANGES
        )
        self.assertEqual(covered_initial_letters, ascii_lowercase)
        for invalid_story_identifier in ('image.backend.story.', 'image.backend.story.1.webp',
                                         'image.backend.other.a.webp', 'image.backend.story.a/b'):
            with self.assertRaises(ValueError):
                story_catalog_owner(invalid_story_identifier)

    def test_version_assignment_and_replay(self):
        empty_reference_tables = {table_layout_name: {} for table_layout_name in (
            'sprite_profiles', 'sprite_sheet_versions', 'map_documents', 'effect_assets', 'image_versions')}
        # 경로 첫 글자와 관리번호 첫 글자를 다르게 하여 경로 기반 분할 회귀를 잡는다.
        story_test_entries = [
            dict(managementId='image.backend.story.alpha-v1.webp', version=story_version_name,
                 path=f'assets/story/illustrations/zulu-{story_version_name}.webp',
                 sha256='a' * 64, source={})
            for story_version_name in ('v1', 'v2')]
        first_story_rows = split_entries(story_test_entries, empty_reference_tables)
        self.assertEqual([story_row_values[2] for story_row_values in first_story_rows.values()],
                         ['catalog/story-a-c.yaml'] * 2)
        expanded_story_entries = expand_entries(first_story_rows, empty_reference_tables)
        self.assertEqual(expanded_story_entries, story_test_entries)
        self.assertEqual(split_entries(expanded_story_entries, empty_reference_tables), first_story_rows)
        with self.assertRaises(ValueError):
            split_entries(story_test_entries * 2, empty_reference_tables)

    def test_story_illustration_version_and_owner(self):
        story_asset_versions = [
            dict(managementId='image.backend.story.ms-art-0051', version=story_version_name,
                 path=f'assets/story/illustrations/ms-art-0051-{story_version_name}.webp',
                 sha256='a' * 64, source={})
            for story_version_name in ('v1', 'v2')]
        self.assertEqual(validate_entries(story_asset_versions), story_asset_versions)
        self.assertEqual(story_catalog_owner('image.backend.story.ms-art-0001'), 'catalog/story-d-g.yaml')
        for invalid_story_change in (dict(version='v3'), dict(managementId='image.backend.story.ms-art-0052'),
                                     dict(managementId='image.backend.story.ms-art-0051-v1.webp')):
            with self.assertRaises(ValueError):
                validate_entries([dict(story_asset_versions[0], **invalid_story_change)])

    def test_episode_owner_does_not_change_with_version(self):
        entry = dict(managementId='image.backend.story.cs-garam-ep04-art-003', version='v2',
                     path='assets/story/illustrations/garam/ep04-divided-roads/cs-garam-ep04-art-003-v2.webp',
                     sha256='b' * 64, source={})
        self.assertEqual(story_catalog_owner(entry['managementId']), 'catalog/story-garam-ep04.yaml')
        validate_entries([entry])
        for changes in (dict(version='v1'), dict(path=entry['path'].replace('divided-roads', 'return')),
                        dict(managementId=entry['managementId'].replace('ep04', 'ep03')),
                        dict(managementId=entry['managementId'].replace('003', '000'))):
            with self.assertRaises(ValueError):
                validate_entries([{**entry, **changes}])

    def test_published_story_catalog(self):
        asset_repository_root = Path(__file__).resolve().parents[1]
        current_ledger_root = asset_repository_root / 'ledger'
        current_manifest_record = load_yaml((current_ledger_root / 'manifest.yaml').read_bytes())
        assets = read_catalog(asset_repository_root)['assets']
        validate_entries(assets)
        validate_story_references(assets)
        registered_story_files = {f'catalog/story-{letter_range_name}.yaml'
                                  for letter_range_name in STORY_CATALOG_RANGES}
        registered_story_files.update(
            story_catalog_owner(row['managementId']) for row in assets
            if row['managementId'].startswith('image.backend.story.cs-garam-'))
        self.assertEqual({story_file_path.relative_to(current_ledger_root).as_posix()
                          for story_file_path in (current_ledger_root / 'catalog').glob('story*.yaml')},
                         registered_story_files)
        self.assertEqual({catalog_file_name for catalog_file_name in current_manifest_record['tables'][TABLE]['files']
                          if catalog_file_name.startswith('catalog/story')}, registered_story_files)
        current_registration_rows = read_rows(current_ledger_root, current_manifest_record)[0]
        for current_asset_entry in assets:
            current_asset_key = current_asset_entry['managementId'], current_asset_entry['version']
            actual_owner_path = current_registration_rows[current_asset_key][2]
            if current_asset_entry['path'].startswith('assets/story/'):
                self.assertEqual(actual_owner_path, story_catalog_owner(current_asset_key[0]))
            else:
                self.assertNotIn(actual_owner_path, registered_story_files)

"""YAML 파일 표현과 콘텐츠 해시 계약을 별도로 검증한다."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from asset_service.ledger_yaml import dump_yaml, load_yaml, table_rows, table_yaml
from asset_service.table_ledger import build_table_files, encode_ledger_value, hash_ledger_bytes, read_ledger_manifest


class LedgerYamlTests(unittest.TestCase):
    def test_rows_and_hash(self):
        row = ['yes', '2026-01-01']
        descriptor, files = build_table_files('asset_types', {('yes',): row})
        raw = files['asset_types.yaml']
        self.assertTrue(raw.startswith(b'columns:\n  - asset_type\n'))
        self.assertEqual(load_yaml(raw)['rows'], [row])
        self.assertEqual(descriptor['sha256'], hash_ledger_bytes(encode_ledger_value(row) + b'\n'))
        self.assertEqual(descriptor['files']['asset_types.yaml'], hash_ledger_bytes(raw))

    def test_batch_boundaries_and_nested_values(self):
        rows = [[str(i), {'name': '가' * 50, 'flags': [False, None, 1.25]}] for i in range(2050)]
        columns = ['id', 'metadata']
        raw = table_yaml(columns, rows)
        self.assertEqual(list(table_rows(raw, columns)), rows)
        self.assertEqual(table_yaml(columns, list(table_rows(raw, columns))), raw)
        with self.assertRaises(ValueError):
            list(table_rows(raw, ['id', 'unknown']))

    def test_actor_height_column_contract(self):
        actor_profile_key = ('guest',)
        for actor_height_percent in (True, 0, -1, 1.5, '110', 2147483648):
            with self.subTest(percent=actor_height_percent), self.assertRaises(ValueError):
                build_table_files('sprite_profiles', {actor_profile_key: [
                    'guest', 'companion', '손님', 'down_right', False, actor_height_percent]})
        with self.assertRaises(ValueError):
            build_table_files('sprite_profiles', {('default',): [
                'default', 'player', '가람', 'down_right', False, 110]})

    def test_actor_height_migration_preserves_conflicts(self):
        from asset_service.ledger_import import calculate_record_hashes, merge_table_records, LedgerMergeConflict
        actor_profile_key = ('guest',)
        old_profile_row = ['guest', 'companion', '손님', 'down_right', False]
        previous_profile_hashes = calculate_record_hashes({actor_profile_key: old_profile_row})
        incoming_actor_profiles = {actor_profile_key: old_profile_row + [110]}
        merged_actor_profiles = merge_table_records('sprite_profiles', previous_profile_hashes,
            {actor_profile_key: old_profile_row + [None]}, incoming_actor_profiles)
        self.assertEqual(merged_actor_profiles, incoming_actor_profiles)
        with self.assertRaises(LedgerMergeConflict):
            merge_table_records('sprite_profiles', previous_profile_hashes,
                {actor_profile_key: old_profile_row + [115]}, incoming_actor_profiles)

    def test_duplicate_keys_and_schema(self):
        with self.assertRaises(ValueError):
            load_yaml(b'rows:\n  - name: test\n    name: changed\n')
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for document in [{'schemaVersion': 3}, {'schemaVersion': 3, 'actors': {}, 'tables': {}, 'generation': 'bad'}]:
                (root / 'manifest.yaml').write_bytes(dump_yaml(document))
                with self.assertRaises(ValueError):
                    read_ledger_manifest(root)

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

    def test_duplicate_keys_and_schema(self):
        with self.assertRaises(ValueError):
            load_yaml(b'rows:\n  - name: test\n    name: changed\n')
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for document in [{'schemaVersion': 3}, {'schemaVersion': 3, 'actors': {}, 'tables': {}, 'generation': 'bad'}]:
                (root / 'manifest.yaml').write_bytes(dump_yaml(document))
                with self.assertRaises(ValueError):
                    read_ledger_manifest(root)

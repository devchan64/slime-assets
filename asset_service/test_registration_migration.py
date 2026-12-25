"""구 등록부 이관 전 입력 검사와 원본 변경 감지를 임시 파일에서 검증한다."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from asset_service import migrate_registrations as migration
from asset_service.ledger_yaml import dump_yaml, load_yaml


class RegistrationMigrationTests(TestCase):
    def test_invalid_document_fails_before_asset_lookup(self):
        for raw in (b'null', b'[]', b'schema_version: true\nassets: []', b'schema_version: 1\nassets: {}'):
            with self.subTest(raw=raw), self.assertRaisesRegex(ValueError, '등록부 문서 형식'):
                migration.migrate_entries(None, raw)

    def test_changed_manifest_rejected_before_conversion(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            ledger = root / 'ledger'
            ledger.mkdir()
            manifest = ledger / 'manifest.yaml'
            original = dump_yaml({'tables': {}, 'actors': {}, 'schemaVersion': 2})
            manifest.write_bytes(original)

            def change_after_read(raw):
                manifest.write_bytes(original + b'\n')
                return load_yaml(raw)

            with (
                patch.object(migration, 'load_yaml', side_effect=change_after_read),
                patch.object(migration, 'split_entries', side_effect=AssertionError('입력 변경 감지 누락')),
            ):
                with self.assertRaisesRegex(ValueError, 'manifest.yaml'):
                    migration.prepare_conversion(root, [], {}, root / 'output')

    def test_legacy_actor_files_join_image_descriptor_without_rewriting_input(self):
        from hashlib import sha256

        with TemporaryDirectory() as directory:
            root = Path(directory)
            actor_name = 'actors/player.yaml'
            actor = root / actor_name
            actor.parent.mkdir()
            actor.write_bytes(b'{}')
            actors = {actor_name: sha256(b'{}').hexdigest()}
            original = dump_yaml({'tables': {'image_versions': {'files': {}}}, 'actors': actors})
            manifest = root / 'manifest.yaml'
            manifest.write_bytes(original)
            tables, hashes = migration.read_conversion_baseline(root)
            self.assertEqual(tables['image_versions']['files'], actors)
            self.assertEqual(hashes, {**actors, 'manifest.yaml': sha256(original).hexdigest()})
            self.assertEqual(manifest.read_bytes(), original)

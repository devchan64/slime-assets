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

    def test_active_files_and_projected_versions_use_distinct_hash_sources(self):
        from hashlib import sha256

        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = 'sheet.animation.json'
            (root / path).write_bytes(b'current')
            current = sha256(b'current').hexdigest()
            historical = sha256(b'old').hexdigest()
            active = {'path': path, 'sha256': current, 'source': {}}
            retired = {'path': 'absent', 'source': {'lifecycle_status': 'retired'}}
            migration.verify_active_assets(root, [active, retired], {})
            versions = {path: {historical: 'old', current: 'current'}}
            old = dict(active, sha256=historical)
            migration.verify_active_assets(root, [old], versions)
            with self.assertRaisesRegex(ValueError, '애니메이션 해시'):
                migration.verify_active_assets(root, [active], {path: {historical: 'old'}})
            with self.assertRaisesRegex(ValueError, '활성 에셋 해시'):
                migration.verify_active_assets(root, [old], {})

    def test_catalog_validation_precedes_hash_replacement(self):
        from hashlib import sha256

        with TemporaryDirectory() as directory:
            root = Path(directory)
            catalog = root / 'assets/audio/map-bgm.yaml'
            catalog.parent.mkdir(parents=True)
            track = {
                'path': 'assets/audio/a.mp3',
                'management_id': 'track',
                'version': 'v1',
                'sha256': sha256(b'track').hexdigest(),
            }
            (root / track['path']).write_bytes(b'track')
            entries = [
                dict(
                    path='assets/audio/map-bgm.yaml',
                    managementId='catalog',
                    version='v1',
                    sha256='0' * 64,
                    source={'path': '/home/user/.codex/generated_images/source.png'},
                ),
                dict(
                    path=track['path'], managementId='track', version='v1', sha256=track['sha256'], source={}
                ),
            ]
            raw = dump_yaml({'schema_version': 1, 'assets': entries})
            for maps in (
                None,
                {'town': []},
                {'town': {'a': None}},
                {'town': {'a': dict(track, path='assets/unregistered')}},
                {'town': {'a': dict(track, version='v2')}},
            ):
                catalog.write_bytes(dump_yaml({'maps': maps}))
                with self.subTest(maps=maps), self.assertRaisesRegex(ValueError, '배경음'):
                    migration.migrate_entries(root, raw)
            catalog.write_bytes(dump_yaml({'maps': {'town': {'a': track}}}))
            migrated, _ = migration.migrate_entries(root, raw)
            self.assertEqual(migrated['source']['path'], 'generated_images/source.png')
            self.assertEqual(migrated['source']['previous_catalog_sha256'], '0' * 64)
            self.assertEqual(migrated['sha256'], sha256(catalog.read_bytes()).hexdigest())
            (root / track['path']).write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, '배경음 트랙'):
                migration.migrate_entries(root, raw)

    def test_conflicting_legacy_hashes_fail_before_tree_verification(self):
        path = 'actors/player.yaml'
        images = {'image_versions': {'files': {path: 'a' * 64}}}
        conflicting = {path: 'b' * 64}
        cases = [
            {'tables': images, 'actors': conflicting},
            {'tables': {**images, 'other': {'files': conflicting}}, 'actors': {}},
            {'tables': {'other': {'files': {'manifest.yaml': 'a' * 64}}}, 'actors': {}},
        ]
        with TemporaryDirectory() as directory, patch.object(migration, 'verify_ledger_tree') as verify:
            root = Path(directory)
            for manifest in cases:
                (root / 'manifest.yaml').write_bytes(dump_yaml(manifest))
                with self.subTest(manifest=manifest), self.assertRaisesRegex(ValueError, '해시 충돌'):
                    migration.read_conversion_baseline(root)
            verify.assert_not_called()


class ConversionPublicationTests(TestCase):
    """임시 디렉터리에서 실제 원장 교환과 등록부 삭제 시점을 확인한다."""

    def setUp(self):
        from hashlib import sha256
        from unittest.mock import MagicMock

        from contextlib import ExitStack

        current_resource_stack = ExitStack()
        self.addCleanup(current_resource_stack.close)
        self.root = Path(current_resource_stack.enter_context(TemporaryDirectory()))
        self.registry = self.root / 'registry.yaml'
        self.registry.write_bytes(b'original')
        self.manifest = self.root / 'ledger/manifest.yaml'
        self.manifest.parent.mkdir()
        self.manifest.write_bytes(b'old')
        digest = sha256(b'old').hexdigest()
        self.connect = MagicMock()
        self.connection = self.connect.return_value.__enter__.return_value
        self.connection.execute.return_value.fetchone.return_value = {
            'pending': False,
            'published_hash': digest,
        }

        def stage(root, entries, tables, target):
            (target / 'ledger').mkdir()
            (target / 'ledger/manifest.yaml').write_bytes(b'new')
            return {'manifest.yaml': digest}, {}

        current_resource_stack.enter_context(patch.object(migration, 'migrate_entries', return_value=[]))
        current_resource_stack.enter_context(patch.object(migration, 'prepare_conversion', side_effect=stage))
        current_resource_stack.enter_context(patch.object(migration, 'read_catalog', return_value={'assets': []}))
        current_resource_stack.enter_context(
            patch('asset_service.registration_store.reference_tables', return_value={migration.TABLE: {}})
        )
        current_resource_stack.enter_context(patch('asset_service.ledger_import.apply_table_changes'))
        current_resource_stack.enter_context(patch('asset_service.table_ledger.read_public_table', return_value={}))

    def test_commit_failure_restores_original_ledger(self):
        self.connection.commit.side_effect = RuntimeError('commit failed')
        with self.assertRaisesRegex(RuntimeError, 'commit failed'):
            migration.convert(self.root, self.registry, self.connect)
        self.assertEqual(self.manifest.read_bytes(), b'old')
        self.assertEqual(self.registry.read_bytes(), b'original')

    def test_registry_changed_at_commit_is_preserved_with_published_ledger(self):
        self.connection.commit.side_effect = lambda: self.registry.write_bytes(b'edited')
        with self.assertRaisesRegex(ValueError, '삭제 중단'):
            migration.convert(self.root, self.registry, self.connect)
        self.assertEqual(self.manifest.read_bytes(), b'new')
        self.assertEqual(self.registry.read_bytes(), b'edited')

    def test_success_removes_unchanged_registry_after_commit(self):
        self.connection.commit.side_effect = lambda: self.assertTrue(self.registry.exists())
        migration.convert(self.root, self.registry, self.connect)
        self.connection.commit.assert_called_once_with()
        self.assertEqual(self.manifest.read_bytes(), b'new')
        self.assertFalse(self.registry.exists())

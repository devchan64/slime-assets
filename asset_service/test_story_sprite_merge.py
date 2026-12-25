import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from asset_service.ledger_import import recover_ui_base, recover_story_base, merge_table_records, LedgerMergeConflict
from asset_service.ledger_publisher import ledger_file_hashes, LedgerPublicationConflict
from asset_service.ledger_worker import TableLedgerWorker
from asset_service.registrations import TABLE, attach_sections
from asset_service.table_ledger import PUBLIC_TABLE_LAYOUTS


class StorySpriteMergeTests(unittest.TestCase):
    def test_ui_edit_preserves_pending_sprite_when_manifest_matches(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            descriptors = {name: {"count": 0, "files": {}} for name in PUBLIC_TABLE_LAYOUTS}
            key = ('labels', 'v1')
            old = {key: ['labels', 'v1', 'catalog/ui.yaml', {'path': 'old'}]}
            new = {key: ['labels', 'v1', 'catalog/ui.yaml', {'path': 'new'}]}
            attach_sections(root, descriptors, {}, old)
            published = ledger_file_hashes(descriptors)['manifest.yaml']
            attach_sections(root, descriptors, {}, new)
            name = 'sprite_action_bindings'
            before = {('captain', 'field', 'idle'): ['captain', 'field', 'idle', 'old']}
            after = {('captain', 'field', 'idle'): ['captain', 'field', 'idle', 'new']}
            incoming = {TABLE: new, name: before}
            database = {TABLE: old, name: after}
            base = recover_ui_base(root, descriptors, incoming, database, published)
            self.assertEqual(merge_table_records(TABLE, base[TABLE], old, new), new)
            self.assertEqual(merge_table_records(name, base[name], after, before), after)
            self.assertIsNone(recover_ui_base(root, descriptors, incoming, database, '0' * 64))

    def test_previous_manifest_must_match_exactly(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            descriptors = {name: {"count": 0, "files": {}} for name in PUBLIC_TABLE_LAYOUTS}
            existing = {('old','v1'): ['old','v1','catalog/story-m.yaml',{'path':'old'}]}
            attach_sections(root, descriptors, {}, existing)
            published = ledger_file_hashes(descriptors)['manifest.yaml']
            new = {('new','v1'): ['new','v1','catalog/story-m.yaml',{'path':'new'}]}
            before = {('mire','battle','attack'): ['mire','battle','attack','old']}
            after = {('mire','battle','attack'): ['mire','battle','attack','new']}
            incoming = {TABLE: existing | new, 'sprite_action_bindings': before}
            db = {TABLE: existing, 'sprite_action_bindings': after}
            attach_sections(root, descriptors, {}, incoming[TABLE])
            base = recover_story_base(root, descriptors, incoming, db, published)
            self.assertEqual(merge_table_records(TABLE,base[TABLE],existing,existing|new), existing|new)
            self.assertEqual(merge_table_records('sprite_action_bindings',base['sprite_action_bindings'],after,before),after)
            self.assertIsNone(recover_story_base(root, descriptors, incoming, db, 'wrong'))

    def test_episode_owner_migration_requires_verified_base(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            descriptors = {name: {"count": 0, "files": {}} for name in PUBLIC_TABLE_LAYOUTS}
            key = ('image.backend.story.cs-garam-ep00-art-027', 'v2')
            db = {key: [*key, 'catalog/story-m.yaml', {'path': 'v2'}]}
            canonical = {key: [*key, 'catalog/story-garam-ep00.yaml', {'path': 'v2'}]}
            attach_sections(root, descriptors, {}, canonical)
            published = ledger_file_hashes(descriptors)['manifest.yaml']
            base = recover_story_base(root, descriptors, {TABLE: canonical}, {TABLE: db}, published)
            self.assertEqual(merge_table_records(TABLE, base[TABLE], db, canonical), canonical)
            changed = {key: [*key, 'catalog/story-garam-ep00.yaml', {'path': 'changed'}]}
            self.assertIsNone(recover_story_base(root, descriptors, {TABLE: changed}, {TABLE: db}, published))
            self.assertIsNone(recover_story_base(root, descriptors, {TABLE: canonical}, {TABLE: db}, 'wrong'))

    def test_worker_retries_only_verified_additions(self):
        worker=TableLedgerWorker(None, '/test')
        with patch('asset_service.ledger_worker.export_committed_tables',side_effect=[LedgerPublicationConflict(),True]), patch('asset_service.ledger_import.import_committed_ledger') as merge:
            self.assertTrue(worker.publish_pending())
            merge.assert_called_once_with(None,'/test',allow_worktree=True,story_changes_only=True)
        with patch('asset_service.ledger_worker.export_committed_tables',side_effect=LedgerPublicationConflict()) as publish, patch('asset_service.ledger_import.import_committed_ledger',side_effect=LedgerMergeConflict()):
            with self.assertRaises(LedgerMergeConflict):
                worker.publish_pending()
            publish.assert_called_once()

    def test_story_replacement_requires_commit_and_matching_base(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            descriptors = {name: {"count": 0, "files": {}} for name in PUBLIC_TABLE_LAYOUTS}
            previous = {('old','v1'): ['old','v1','catalog/story-m.yaml',{'path':'old'}]}
            current = {('new','v1'): ['new','v1','catalog/story-m.yaml',{'path':'new'}]}
            attach_sections(root, descriptors, {}, previous)
            published = ledger_file_hashes(descriptors)['manifest.yaml']
            attach_sections(root, descriptors, {}, current)
            args = root, descriptors, {TABLE: current}, {TABLE: previous}
            self.assertIsNone(recover_story_base(*args, published))
            self.assertIsNone(recover_story_base(*args, 'wrong', committed=True))
            base = recover_story_base(*args, published, committed=True)
            self.assertEqual(merge_table_records(TABLE, base[TABLE], previous, current), current)

    def test_pending_png_requires_archive_and_matching_database_version(self):
        from asset_service.ledger_import import use_pending_sprite_hashes
        path = 'assets/characters/mire/animations/attack/attack-v1.png'
        archive = 'assets/versions/old.png'
        incoming = {'sprite_sheet_versions': {}}
        database = {'sprite_sheet_versions': {('attack','v2'): ['attack','v2','image','v2']},
                    'image_versions': {('image','v2'): ['image','v2',path,'new']}}
        for archived, current, expected in [('old','new','new'),('bad','new','old'),('old','other','old')]:
            with self.subTest(archived=archived, current=current):
                inputs = {path:'old',archive:archived}
                use_pending_sprite_hashes(inputs, {path:current}, incoming, database)
                self.assertEqual(inputs[archive], archived)
                self.assertEqual(inputs[path], expected)

    def test_retired_sprite_still_required_when_bound_or_shared(self):
        from asset_service.ledger_import import retired_sprite_images
        image, sheet = ('img', 'v1'), ('actor.field', 'v1')
        source = {'lifecycle_status': 'retired'}
        tables = {TABLE: {image: [*image, 'owner', dict(image='dimensions', source=source)],
                          ('meta', 'v1'): ['meta', 'v1', 'owner', dict(sheet=list(sheet), source=source)]},
                  'sprite_sheet_versions': {sheet: [*sheet, *image]},
                  'sprite_action_bindings': {}}
        self.assertEqual(retired_sprite_images(tables), {image})
        tables['sprite_action_bindings'][1] = ['actor', 'story', 'walk', *sheet]
        self.assertFalse(retired_sprite_images(tables))
        tables['sprite_action_bindings'].clear()
        tables['sprite_sheet_versions']['other', 'v1'] = ['other', 'v1', *image]
        self.assertFalse(retired_sprite_images(tables))

    def test_short_png_header_reports_image_path(self):
        from hashlib import sha256
        from asset_service.ledger_import import collect_source_hashes

        header = b'\x89PNG\r\n\x1a\n'
        path = 'assets/billboards/tree-v1.png'
        key = ('image.scenery.tree-v1', 'v1')
        row = [*key, path, sha256(header).hexdigest(), 8, 8, '/registered-assets/' + path]
        tables = {'image_versions': {key: row}, 'sprite_sheet_versions': {}}
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / path).parent.mkdir(parents=True)
            (root / path).write_bytes(header)
            with self.assertRaisesRegex(ValueError, '이미지 규격 불일치 ' + path):
                collect_source_hashes(root, tables)

    def test_billboard_history_requires_explicit_identical_source(self):
        from hashlib import sha256
        from struct import pack
        from asset_service.ledger_import import collect_source_hashes
        header = b'\x89PNG\r\n\x1a\n' + pack('>I4sII', 13, b'IHDR', 8, 8)
        digest = sha256(header).hexdigest()
        images = {}
        for version in ('v1', 'v2'):
            key = ('image.scenery.tree-' + version, version)
            path = 'assets/billboards/tree-' + version + '.png'
            images[key] = [*key, path, digest, 8, 8, '/registered-assets/' + path]
        active, historical = images
        source = {'previous_image_path': images[historical][2]}
        tables = {'image_versions': images, 'sprite_sheet_versions': {},
                  TABLE: {active: [*active, 'billboard_assets.yaml', {'image': 'dimensions', 'source': source}]}}
        with TemporaryDirectory() as folder:
            root = Path(folder)
            path = images[active][2]
            (root / path).parent.mkdir(parents=True)
            (root / path).write_bytes(header)
            for pending in (False, True):
                self.assertEqual(collect_source_hashes(root, tables, pending_publish=pending), {path: digest})
            images[historical][3] = '0' * 64
            with self.assertRaises(FileNotFoundError):
                collect_source_hashes(root, tables)
            images[historical][3] = digest
            source.clear()
            with self.assertRaises(FileNotFoundError):
                collect_source_hashes(root, tables)

    def test_only_registered_sprite_png_is_required(self):
        from hashlib import sha256
        from struct import pack
        from asset_service.ledger_import import collect_source_hashes
        path = 'assets/characters/mire/animations/attack/attack-v1.png'
        header = b'\x89PNG\r\n\x1a\n' + pack('>I4sII', 13, b'IHDR', 8, 8)
        digest = sha256(header).hexdigest()
        key = ('sprite.mire', 'v2')
        tables = {
            'image_versions': {
                ('sprite.mire', version): ['sprite.mire', version, path, checksum, 8, 8, '/attack.png']
                for version, checksum in [('v1', 'a'*64), ('v2', digest)]},
            'sprite_sheet_versions': {},
            TABLE: {key: [*key, 'actors/companion-mire.yaml', {'image': 'original', 'source': {}}]}}
        with TemporaryDirectory() as folder:
            root = Path(folder)
            current = root / path
            current.parent.mkdir(parents=True)
            current.write_bytes(header)
            self.assertEqual(collect_source_hashes(root, tables), {path: digest})
            # 공개 v1은 이전 v1 행이 아닌 이번 등록 이력의 PNG를 검증한다.
            image = tables['image_versions'].pop(key)
            image[1] = 'v1-edit-job'
            tables['image_versions'][tuple(image[:2])] = image
            registration = tables[TABLE].pop(key)
            registration[1] = 'v1'
            registration[3]['source']['sheetHistoryId'] = 'job'
            tables[TABLE][tuple(registration[:2])] = registration
            self.assertEqual(collect_source_hashes(root, tables), {path: digest})
            archive = root / 'assets/versions' / (digest + '.png')
            archive.parent.mkdir()
            archive.write_bytes(header)
            current.write_bytes(header + b'changed')
            with self.assertRaisesRegex(ValueError, '해시 불일치'):
                collect_source_hashes(root, tables)

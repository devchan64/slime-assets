import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

from asset_service.ledger_import import dev_merge_base, snapshot_hashes, merge_table_records, LedgerMergeConflict
from asset_service.ledger_publisher import export_committed_tables, LedgerPublicationConflict
from asset_service.ledger_worker import TableLedgerWorker


class DevLedgerTests(unittest.TestCase):
    def test_height_migration_keeps_local_edits_in_conflict_detection(self):
        from asset_service.ledger_import import calculate_record_hashes

        for current_actor_id, current_actor_kind, migrated_height_percent in (
            ('garam', 'player', 100), ('guest', 'companion', None),
        ):
            current_profile_key = (current_actor_id,)
            previous_profile_row = [current_actor_id, current_actor_kind, '기존', 'down_right', False]
            previous_row_hashes = calculate_record_hashes({current_profile_key: previous_profile_row})
            incoming_profile_rows = {current_profile_key: [*previous_profile_row[:2], '변경', 'down_right', False, migrated_height_percent]}

            def merge_with_height(local_height_percent):
                return merge_table_records(
                    'sprite_profiles', previous_row_hashes,
                    {current_profile_key: [*previous_profile_row, local_height_percent]}, incoming_profile_rows,
                )

            self.assertEqual(merge_with_height(migrated_height_percent), incoming_profile_rows)
            with self.assertRaises(LedgerMergeConflict):
                merge_with_height(110)

    def test_only_dev_detects_manifest_without_database_notification(self):
        with TemporaryDirectory() as directory:
            ledger = Path(directory) / 'ledger'
            ledger.mkdir()
            (ledger / 'manifest.yaml').write_bytes(b'new')
            factory = MagicMock()
            query = factory.return_value.__enter__.return_value.execute.return_value
            query.fetchone.return_value = {'published_hash': 'previous'}
            for stage in ('local', 'prod', '', 'dev'):
                with self.subTest(stage=stage), patch.dict(os.environ, ASSET_DB_STAGE=stage):
                    if stage == 'dev':
                        with self.assertRaises(LedgerPublicationConflict):
                            export_committed_tables(factory, directory)
                    else:
                        self.assertFalse(export_committed_tables(factory, directory))

    @patch.dict(os.environ, ASSET_DB_STAGE='dev')
    def test_dev_worker_merges_and_retries(self):
        with patch('asset_service.ledger_worker.export_committed_tables',
                   side_effect=[LedgerPublicationConflict(), True]), patch('asset_service.ledger_import.import_committed_ledger') as merge:
            self.assertTrue(TableLedgerWorker(None, '/test').publish_pending())
            merge.assert_called_once_with(None, '/test', allow_worktree=True, story_changes_only=False)

    @patch.dict(os.environ, ASSET_DB_STAGE='dev')
    def test_verified_generation_and_independent_updates(self):
        before = {('a',): ['a', 1], ('b',): ['b', 1]}
        sync = {'published_hash': 'v1', 'base_hashes': snapshot_hashes({'t': before}, 'v1')}
        db = {**before, ('a',): ['a', 2]}
        files = {**before, ('b',): ['b', 2]}
        base = dev_merge_base(sync, {'t': db}, True)
        self.assertEqual(merge_table_records('t', base['t'], db, files), {('a',): ['a', 2], ('b',): ['b', 2]})
        with self.assertRaises(LedgerMergeConflict):
            merge_table_records('t', base['t'], db, {**files, ('a',): ['a', 3]})
        sync['published_hash'] = 'v2'
        with self.assertRaises(LedgerMergeConflict):
            dev_merge_base(sync, {'t': db}, True)
        clean = dev_merge_base(sync, {'t': db}, False)
        self.assertEqual(merge_table_records('t', clean['t'], db, files), files)

    @patch.dict(os.environ, ASSET_DB_STAGE='dev')
    def test_shutdown_preserves_conflicting_file_and_publishes_other_files(self):
        from asset_service.dev_ledger_shutdown import partition_changes, publish_partial
        from asset_service.ledger_publisher import build_changed_files, ledger_file_hashes, verify_ledger_tree
        from asset_service.registrations import attach_sections, TABLE
        from asset_service.table_ledger import PUBLIC_TABLE_LAYOUTS, build_ledger_manifest, read_ledger_manifest, load_ledger_table

        files = {name: {} for name in PUBLIC_TABLE_LAYOUTS}
        files['asset_types'] = {('a',): ['a', 'file'], ('b',): ['b', 'old']}
        database = dict(files, asset_types={('a',): ['a', 'db'], ('b',): ['b', 'new']},
                        effect_assets={('spark',): ['spark', {'name': 'spark'}]})
        base = snapshot_hashes(dict(files, asset_types={('a',): ['a', 'old'], ('b',): ['b', 'old']}), 'before')
        merged, output, excluded = partition_changes(database, files, base, set())
        self.assertEqual(excluded, ['asset_types.yaml'])
        self.assertEqual(merged, database)
        self.assertEqual(output['asset_types'], files['asset_types'])
        with TemporaryDirectory() as folder:
            root = Path(folder)
            ledger = root / 'ledger'
            ledger.mkdir()
            locks = root / 'locks'
            locks.mkdir()
            descriptors, data = build_changed_files({}, set(files), files.__getitem__)
            attach_sections(ledger, descriptors, data, files[TABLE])
            data['manifest.yaml'] = build_ledger_manifest(descriptors)
            for name, raw in data.items():
                (ledger / name).parent.mkdir(parents=True, exist_ok=True)
                (ledger / name).write_bytes(raw)
            connection = MagicMock()
            publish_partial(connection, root, locks, descriptors, files, merged, output, excluded, base)
            after = read_ledger_manifest(ledger)
            verify_ledger_tree(ledger, ledger_file_hashes(after))
            self.assertEqual((ledger / excluded[0]).read_bytes(), data[excluded[0]])
            self.assertEqual(load_ledger_table(ledger, 'effect_assets', after['effect_assets']), database['effect_assets'])
            saved = connection.execute.call_args.args[1][0].obj
            self.assertEqual(saved['_dev_excluded'], excluded)
            self.assertEqual(partition_changes(database, output, saved, {'asset_types'})[2], excluded)

    def test_unknown_base_keeps_pending_and_imports_independent_file(self):
        from asset_service.dev_ledger_shutdown import partition_changes
        files = {'a': {('x',): ['x', 2]}, 'b': {('y',): ['y', 3]}}
        db = {'a': {}, 'b': {}}
        merged, output, excluded = partition_changes(db, files, None, {'a'})
        self.assertEqual(excluded, ['a.yaml'])
        self.assertEqual(merged, {'a': {}, 'b': files['b']})
        self.assertEqual(output, files)

    def test_exit_excludes_only_in_dev(self):
        for stage in ('dev', 'local'):
            worker = TableLedgerWorker(None, '/test')
            worker.worker_thread = MagicMock()
            with patch.dict(os.environ, ASSET_DB_STAGE=stage), patch('asset_service.ledger_worker.lock_registration_files'), \
                    patch('asset_service.ledger_worker.export_committed_tables', side_effect=LedgerPublicationConflict()), \
                    patch('asset_service.ledger_import.import_committed_ledger') as merge:
                if stage == 'dev':
                    merge.return_value = {'excluded': ['asset_types.yaml']}
                    with self.assertLogs(level='WARNING') as logs:
                        worker.__exit__(None, None, None)
                    self.assertIn('asset_types.yaml', logs.output[0])
                    merge.assert_called_once_with(None, '/test', allow_worktree=True, dev_shutdown=True)
                else:
                    merge.side_effect = LedgerMergeConflict()
                    with self.assertRaises(LedgerMergeConflict):
                        worker.__exit__(None, None, None)

    @patch.dict(os.environ, ASSET_DB_STAGE='dev')
    def test_shutdown_retries_once_only_when_merge_has_no_exclusions(self):
        worker = TableLedgerWorker(None, '/test')
        for excluded in ([], ['asset_types.yaml']):
            result = {'excluded': excluded}
            with (
                self.subTest(excluded=excluded),
                patch('asset_service.ledger_worker.export_committed_tables',
                      side_effect=LedgerPublicationConflict()) as publish,
                patch('asset_service.ledger_import.import_committed_ledger', return_value=result) as merge,
            ):
                if excluded:
                    self.assertIs(worker.publish_pending(dev_shutdown=True), result)
                    publish.assert_called_once()
                else:
                    with self.assertRaises(LedgerPublicationConflict):
                        worker.publish_pending(dev_shutdown=True)
                    self.assertEqual(publish.call_count, 2)
                merge.assert_called_once_with(None, '/test', allow_worktree=True, dev_shutdown=True)

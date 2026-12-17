import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from asset_service.ledger_import import recover_story_addition_base, merge_table_records, LedgerMergeConflict
from asset_service.ledger_publisher import ledger_file_hashes, LedgerPublicationConflict
from asset_service.ledger_worker import TableLedgerWorker
from asset_service.registrations import TABLE, attach_sections
from asset_service.table_ledger import PUBLIC_TABLE_LAYOUTS


class StorySpriteMergeTests(unittest.TestCase):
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
            base = recover_story_addition_base(root, descriptors, incoming, db, published)
            self.assertEqual(merge_table_records(TABLE,base[TABLE],existing,existing|new), existing|new)
            self.assertEqual(merge_table_records('sprite_action_bindings',base['sprite_action_bindings'],after,before),after)
            self.assertIsNone(recover_story_addition_base(root, descriptors, incoming, db, 'wrong'))

    def test_worker_retries_only_verified_additions(self):
        worker=TableLedgerWorker(None, '/test')
        with patch('asset_service.ledger_worker.export_committed_tables',side_effect=[LedgerPublicationConflict(),True]), patch('asset_service.ledger_import.import_committed_ledger') as merge:
            self.assertTrue(worker.publish_pending())
            merge.assert_called_once_with(None,'/test',allow_worktree=True,story_additions_only=True)
        with patch('asset_service.ledger_worker.export_committed_tables',side_effect=LedgerPublicationConflict()) as publish, patch('asset_service.ledger_import.import_committed_ledger',side_effect=LedgerMergeConflict()):
            with self.assertRaises(LedgerMergeConflict):
                worker.publish_pending()
            publish.assert_called_once()

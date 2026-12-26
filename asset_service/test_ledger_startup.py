"""발행 복구와 로컬 출력 판정을 실제 DB·원장 변경 없이 검증한다."""

from unittest import TestCase
from unittest.mock import MagicMock, patch

from asset_service import ledger_startup


class LedgerStartupDecisionTests(TestCase):
    def setUp(self):
        self.repository_root_path = MagicMock()
        self.connection_factory_mock = MagicMock()
        self.database_sync_record = dict(published_hash='published', pending=True)
        startup_database_connection = self.connection_factory_mock.return_value.__enter__.return_value
        startup_database_connection.execute.return_value.fetchone.return_value = self.database_sync_record
        self.startup_dependency_mocks = {}
        for dependency_function_name in (
            'resolve_ledger_path', 'read_git_output', 'read_ledger_manifest', 'ledger_file_hashes',
            'verify_ledger_tree', 'publication_transition_path', 'matches_publication_transition',
            'verify_local_output_sources', 'import_committed_ledger',
        ):
            dependency_patch_handle = patch.object(ledger_startup, dependency_function_name)
            self.startup_dependency_mocks[dependency_function_name] = dependency_patch_handle.start()
            self.addCleanup(dependency_patch_handle.stop)
        self.startup_dependency_mocks['ledger_file_hashes'].return_value = {'manifest.yaml': 'published'}
        self.startup_dependency_mocks['matches_publication_transition'].return_value = False
        self.startup_dependency_mocks['read_git_output'].return_value = b''

    def run_startup_check(self, check_only_mode=True):
        return ledger_startup.synchronize_table_startup(
            self.connection_factory_mock, self.repository_root_path, check_only_mode,
        )

    def test_recovery_precedes_local_output_and_import(self):
        self.startup_dependency_mocks['matches_publication_transition'].return_value = True
        self.assertEqual(self.run_startup_check(), {'recovering': True})
        self.startup_dependency_mocks['verify_local_output_sources'].assert_not_called()
        self.startup_dependency_mocks['import_committed_ledger'].assert_not_called()

    def test_untracked_output_is_verified_only_in_check_mode(self):
        for check_only_mode in (False, True):
            self.assertEqual(self.run_startup_check(check_only_mode), {'localOutput': 'published', 'pending': True})
        self.startup_dependency_mocks['verify_local_output_sources'].assert_called_once()
        self.startup_dependency_mocks['import_committed_ledger'].assert_not_called()
        self.assertEqual(self.startup_dependency_mocks['read_git_output'].call_count, 2)

    def test_committed_output_enters_import_with_original_mode(self):
        committed_manifest_bytes = b'committed manifest'
        self.database_sync_record['published_hash'] = ledger_startup.hash_ledger_bytes(committed_manifest_bytes)
        self.startup_dependency_mocks['ledger_file_hashes'].return_value = {
            'manifest.yaml': self.database_sync_record['published_hash'],
        }
        self.startup_dependency_mocks['read_git_output'].side_effect = [b'tracked', committed_manifest_bytes]
        self.run_startup_check(False)
        self.startup_dependency_mocks['import_committed_ledger'].assert_called_once_with(
            self.connection_factory_mock, self.repository_root_path, False, allow_worktree=True,
        )

    def test_git_failure_does_not_fall_through_to_import(self):
        self.startup_dependency_mocks['read_git_output'].side_effect = [b'tracked', OSError()]
        with self.assertRaises(OSError):
            self.run_startup_check()
        self.startup_dependency_mocks['import_committed_ledger'].assert_not_called()

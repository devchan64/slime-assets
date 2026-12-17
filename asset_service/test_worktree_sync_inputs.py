"""로컬 원장 동기화는 입력 변경과 해시 오류를 거절한다."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from asset_service.ledger_import import LedgerMergeConflict, verify_worktree_files
from asset_service.table_ledger import hash_ledger_bytes


class WorktreeSyncInputTests(unittest.TestCase):
    def test_validates_content_and_detects_concurrent_changes(self):
        with tempfile.TemporaryDirectory() as current_directory:
            current_root = Path(current_directory)
            (current_root / 'ledger').mkdir()
            current_file = current_root / 'ledger/example.yaml'
            current_file.write_bytes(b'first')
            current_hashes = {'ledger/example.yaml': hash_ledger_bytes(b'first')}
            with patch('asset_service.ledger_import.read_git_commit', return_value='commit'):
                verify_worktree_files(current_root, 'commit', current_hashes)
                current_file.write_bytes(b'changed')
                with self.assertRaises(LedgerMergeConflict):
                    verify_worktree_files(current_root, 'commit', current_hashes)
            with patch('asset_service.ledger_import.read_git_commit', return_value='other'):
                with self.assertRaises(LedgerMergeConflict):
                    verify_worktree_files(current_root, 'commit', current_hashes)


if __name__ == '__main__':
    unittest.main()

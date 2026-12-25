"""발행 복구는 DB 기준과 디스크 세대가 모두 기록에 맞을 때만 허용한다."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from asset_service.ledger_publisher import matches_publication_transition, record_publication_transition
from asset_service.local_asset_paths import PUBLICATION_TRANSITION_FILE


class PublicationTransitionTests(TestCase):
    def test_first_publication_retry_accepts_only_recorded_generations(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            marker = root / PUBLICATION_TRANSITION_FILE
            before, after, unrelated = 'a' * 64, 'b' * 64, 'c' * 64
            self.assertFalse(matches_publication_transition(marker, None, before))
            record_publication_transition(root, root, None, before, None)
            self.assertTrue(matches_publication_transition(marker, None, before))
            self.assertFalse(matches_publication_transition(marker, before, None))
            record_publication_transition(root, root, before, after, {'published_hash': None})
            self.assertTrue(matches_publication_transition(marker, None, before))
            self.assertTrue(matches_publication_transition(marker, None, after))
            self.assertFalse(matches_publication_transition(marker, None, unrelated))
            self.assertFalse(matches_publication_transition(marker, unrelated, after))
            self.assertFalse(matches_publication_transition(marker, None, None))

    def test_failed_staging_preserves_input_and_allows_retry(self):
        from unittest.mock import patch
        from asset_service import ledger_publisher as publisher

        with TemporaryDirectory() as directory:
            root = Path(directory)
            descriptors, files = publisher.build_changed_files(
                {}, set(publisher.PUBLIC_TABLE_LAYOUTS), lambda name: {}
            )
            publisher.attach_sections(root, descriptors, files, {})
            original = files.copy()
            with publisher.lock_asset_ledger(root) as lock:
                with patch.object(publisher, 'write_ledger_bytes', side_effect=OSError('기록 중단')):
                    with self.assertRaisesRegex(OSError, '기록 중단'):
                        publisher.publish_table_files(root, lock, {}, descriptors, files)
                self.assertEqual(files.keys(), original.keys())
                self.assertFalse((root / 'ledger').exists())
                self.assertFalse((lock / PUBLICATION_TRANSITION_FILE).exists())
                publisher.publish_table_files(root, lock, {}, descriptors, files)
                self.assertEqual(files, original)
                self.assertEqual(publisher.read_ledger_manifest(root / 'ledger'), descriptors)

    def test_ambiguous_transition_never_authorizes_recovery(self):
        with TemporaryDirectory() as directory:
            marker = Path(directory) / PUBLICATION_TRANSITION_FILE
            before, after = 'a' * 64, 'b' * 64
            marker.write_text(
                '{"published":null,"published":"' + before + '",'
                '"beforeExchange":"' + before + '","afterExchange":"' + after + '"}'
            )
            with self.assertRaisesRegex(ValueError, '중복'):
                matches_publication_transition(marker, before, after)

    def test_invalid_baseline_and_missing_destination_are_not_generations(self):
        with TemporaryDirectory() as directory:
            marker = Path(directory) / PUBLICATION_TRANSITION_FILE
            after = 'b' * 64
            marker.write_text('["invalid","' + after + '"]')
            self.assertFalse(matches_publication_transition(marker, 'invalid', after))
            marker.write_text('["' + after + '",null]')
            self.assertFalse(matches_publication_transition(marker, after, None))

    def test_export_rejects_linked_marker_before_opening_database(self):
        from unittest.mock import Mock
        from asset_service import ledger_publisher as publisher

        with TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / 'other.json'
            target.write_bytes(b'[]')
            with publisher.lock_asset_ledger(root) as lock:
                marker = lock / PUBLICATION_TRANSITION_FILE
                marker.symlink_to(target)
            connect = Mock(side_effect=AssertionError('DB 연결 전 경로 확인 누락'))
            with self.assertRaisesRegex(ValueError, '링크'):
                publisher.export_committed_tables(connect, root)
            connect.assert_not_called()
            self.assertTrue(marker.is_symlink())
            self.assertEqual(target.read_bytes(), b'[]')

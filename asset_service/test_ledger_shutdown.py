"""종료 시 시트 접수까지 처리하고 미발행 상태를 숨기지 않는다."""
import unittest
import fcntl
from pathlib import Path
from tempfile import TemporaryDirectory
import signal
from contextlib import contextmanager
from unittest.mock import Mock, patch

from asset_service.ledger_worker import TableLedgerWorker, protect_ledger_synchronization


class LedgerShutdownTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_publication_holds_both_writer_locks_even_without_ready_marker(self):
        worker = TableLedgerWorker(None, self.root)
        directory = self.root / '.local/content-ledger'
        def publish(**kwargs):
            for name in ('sprite-asset-update.lock', 'registration.lock'):
                with (directory / name).open('a+b') as writer:
                    with self.assertRaises(BlockingIOError):
                        fcntl.flock(writer, fcntl.LOCK_EX | fcntl.LOCK_NB)
            raise ValueError('invalid source')
        with patch.object(worker, 'publish_pending', publish):
            with self.assertRaisesRegex(ValueError, 'invalid source'):
                worker.synchronize()
        for name in ('sprite-asset-update.lock', 'registration.lock'):
            with (directory / name).open('a+b') as writer:
                fcntl.flock(writer, fcntl.LOCK_EX | fcntl.LOCK_NB)


    def test_interrupt_is_deferred_until_sync_finishes(self):
        events = []
        with self.assertRaises(KeyboardInterrupt):
            with protect_ledger_synchronization(exit_after_interrupt=True):
                signal.raise_signal(signal.SIGINT)
                events.append('synchronized')
        self.assertEqual(events, ['synchronized'])

    def test_ready_sprite_precedes_pending_export(self):
        events = []
        @contextmanager
        def connect():
            yield Mock()
        worker = TableLedgerWorker(connect, self.root)
        def publish(**kwargs):
            events.append('export')
            worker.stop_requested.set()
        with patch('asset_service.ledger_worker.consume_locked_sprite_delivery',
                   side_effect=lambda *args: events.append('consume')), patch.object(worker, 'publish_pending', publish):
            worker.process_ledger_changes()
        self.assertEqual(events, ['consume', 'export'])

    def test_listener_failure_releases_connection_before_recording_retry(self):
        events = []
        listener = Mock()
        reporter = Mock()

        @contextmanager
        def open_connection():
            if not events:
                events.append('listen')
                try:
                    yield listener
                finally:
                    events.append('closed')
            else:
                events.append('report')
                yield reporter

        worker = TableLedgerWorker(open_connection, self.root)
        with patch.object(worker, 'synchronize', side_effect=ValueError('bad input')), \
                patch.object(worker.stop_requested, 'wait', side_effect=lambda delay: worker.stop_requested.set()), \
                self.assertLogs(level='ERROR'):
            worker.process_ledger_changes()
        self.assertEqual(events, ['listen', 'closed', 'report'])
        self.assertEqual(reporter.execute.call_args.args[1], ('ValueError',))
        listener.notifies.assert_not_called()

    def test_shutdown_drains_sprite_and_database_changes(self):
        events = []
        @contextmanager
        def open_test_connection():
            yield object()
        worker = TableLedgerWorker(open_test_connection, self.root)
        worker.worker_thread = Mock()
        with patch('asset_service.ledger_worker.export_committed_tables', side_effect=lambda *args: events.append('export')), \
             patch('asset_service.ledger_worker.consume_locked_sprite_delivery', side_effect=lambda *args: events.append('consume')), \
             patch('asset_service.ledger_worker.read_table_ledger_status', return_value={'pending_transactions': 0}):
            worker.__exit__(None, None, None)
        worker.worker_thread.join.assert_called_once()
        self.assertEqual(events, ['consume', 'export'])

    def test_shutdown_reports_pending_transaction(self):
        @contextmanager
        def open_test_connection():
            yield object()
        worker = TableLedgerWorker(open_test_connection, self.root)
        worker.worker_thread = Mock()
        with patch('asset_service.ledger_worker.export_committed_tables'), \
             patch('asset_service.ledger_worker.consume_locked_sprite_delivery'), \
             patch('asset_service.ledger_worker.read_table_ledger_status', return_value={'pending_transactions': 1}):
            with self.assertRaisesRegex(RuntimeError, '대기'):
                worker.__exit__(None, None, None)


if __name__ == '__main__':
    unittest.main()

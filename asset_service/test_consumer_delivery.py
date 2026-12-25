"""외부 DB를 바꾸지 않고 소비 파일 전달과 API 수명을 검증한다."""
import json
import os
from contextlib import nullcontext
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from unittest import TestCase
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from asset_service import api, consumer_delivery


class ConsumerDeliveryTests(TestCase):
    def setUp(self):
        temporary_asset_directory = TemporaryDirectory()
        self.addCleanup(temporary_asset_directory.cleanup)
        self.test_asset_root = Path(temporary_asset_directory.name)
        self.current_delivery_worker = consumer_delivery.ConsumerDeliveryWorker(self.test_asset_root)
        self.test_receipt_path = self.current_delivery_worker.delivery_receipt_path
        self.test_receipt_path.parent.mkdir(parents=True)
        self.test_receipt_path.write_text('generation: 710\n')
        self.current_asset_status = dict(generation=719, snapshotGeneration=710, pending=True,
            consumerDelivery=self.current_delivery_worker.read_delivery_status(),
            tableLedger=dict(pending_transactions=0, last_error=None))

    def test_malformed_status_stops_before_sync(self):
        worker = self.current_delivery_worker
        for change in (
            dict(consumerDelivery=None),
            dict(tableLedger=None),
            dict(tableLedger=dict(pending_transactions=False, last_error=None)),
            dict(tableLedger=dict(pending_transactions=0)),
            dict(generation=True),
            dict(snapshotGeneration=-1),
            dict(snapshotGeneration=720),
            dict(pending=0),
        ):
            status = self.current_asset_status | change
            with self.subTest(change=change), patch.object(
                consumer_delivery, 'request_delivery_command', return_value=status
            ) as request:
                with self.assertRaises(RuntimeError):
                    worker.synchronize_consumer_files()
                request.assert_called_once_with(worker.management_gateway_port, 'database-status')

    def test_wrong_gateway_or_pending_ledger_does_not_publish(self):
        for current_status_record in (dict(self.current_asset_status, consumerDelivery={}),
                dict(self.current_asset_status, tableLedger=dict(pending_transactions=1, last_error=None)),
                dict(self.current_asset_status, tableLedger=dict(pending_transactions=0, last_error='conflict'))):
            with patch.object(consumer_delivery, 'request_delivery_command',
                              return_value=current_status_record) as request_delivery_command:
                with self.assertRaises(RuntimeError):
                    self.current_delivery_worker.synchronize_consumer_files()
                request_delivery_command.assert_called_once_with(self.current_delivery_worker.management_gateway_port,
                                                                 'database-status')

    def test_missing_completion_receipt_and_new_generation_require_retry(self):
        completed_delivery_result = dict(generation=719, ledgerSynced=True)
        for current_next_generation in (719, 720):
            updated_asset_status = dict(self.current_asset_status, generation=current_next_generation,
                                       snapshotGeneration=719, pending=current_next_generation > 719)
            if current_next_generation == 720:
                self.test_receipt_path.write_text('generation: 719\n')
            with patch.object(consumer_delivery, 'request_delivery_command',
                              side_effect=[self.current_asset_status, completed_delivery_result, updated_asset_status]):
                with self.assertRaises(RuntimeError):
                    self.current_delivery_worker.synchronize_consumer_files()

    def test_linked_receipt_cannot_confirm_or_trigger_delivery(self):
        worker = self.current_delivery_worker
        other = self.test_asset_root / 'other.yaml'
        self.test_receipt_path.rename(other)
        self.test_receipt_path.symlink_to(other)
        status = dict(self.current_asset_status, generation=710, pending=False)
        for previous in (None, 'previous'):
            worker.delivery_worker_state['lastSuccessAt'] = previous
            with patch.object(consumer_delivery, 'request_delivery_command', return_value=status) as request:
                with self.assertRaisesRegex(ValueError, '링크'):
                    worker.synchronize_consumer_files()
                request.assert_called_once()
        self.assertEqual(other.read_text(), 'generation: 710\n')

    def test_invalid_receipt_requires_verified_replacement(self):
        worker = self.current_delivery_worker
        worker.delivery_worker_state['lastSuccessAt'] = 'previous'
        status = dict(self.current_asset_status, generation=1, snapshotGeneration=1, pending=False)
        for receipt in ('', '[]', '{}', 'generation: [', 'generation: true', 'generation: 1.0', 'generation: 2\ngeneration: 1'):
            with self.subTest(receipt=receipt):
                self.test_receipt_path.write_text(receipt)
                with patch.object(consumer_delivery, 'request_delivery_command', side_effect=[
                    status, dict(generation=1, ledgerSynced=True), status,
                ]) as request:
                    with self.assertRaisesRegex(RuntimeError, '영수증'):
                        worker.synchronize_consumer_files()
                    self.assertEqual([call.args[1] for call in request.call_args_list],
                                     ['database-status', 'database-sync', 'database-status'])

    def test_shutdown_during_delivery_skips_followup_gateway_request(self):
        worker = self.current_delivery_worker

        def finish_delivery_during_shutdown(port, command):
            if command == 'database-status':
                return self.current_asset_status
            worker.delivery_stop_event.set()
            return dict(generation=719, ledgerSynced=True)

        with patch.object(consumer_delivery, 'request_delivery_command',
                          side_effect=finish_delivery_during_shutdown) as request:
            self.assertIsNone(worker.synchronize_consumer_files())
            self.assertEqual([call.args[1] for call in request.call_args_list],
                             ['database-status', 'database-sync'])

    def test_stale_snapshot_requires_delivery_despite_current_receipt(self):
        self.current_delivery_worker.delivery_worker_state['lastSuccessAt'] = 'previous'
        self.test_receipt_path.write_text('generation: 719\n')
        stale_snapshot_status = dict(self.current_asset_status, pending=False)
        completed_delivery_status = dict(stale_snapshot_status, snapshotGeneration=719)
        with patch.object(consumer_delivery, 'request_delivery_command', side_effect=[
            stale_snapshot_status, dict(generation=719, ledgerSynced=True), completed_delivery_status,
        ]) as gateway_command_request:
            self.assertEqual(self.current_delivery_worker.synchronize_consumer_files(), 719)
            self.assertEqual([gateway_request_call.args[1] for gateway_request_call in gateway_command_request.call_args_list],
                             ['database-status', 'database-sync', 'database-status'])

    def test_failed_sync_requires_positive_confirmation_even_if_receipt_appears(self):
        worker = self.current_delivery_worker
        worker.delivery_worker_state.update(lastSuccessAt='previous', generation=710)
        completed = dict(self.current_asset_status, snapshotGeneration=719, pending=False)
        self.test_receipt_path.write_text('generation: 719\n')
        responses = [
            self.current_asset_status, dict(generation=719, ledgerSynced=False), completed,
            completed, dict(generation=719, ledgerSynced=True), completed,
        ]
        with (
            patch.object(consumer_delivery, 'request_delivery_command', side_effect=responses) as request,
            patch.object(worker.delivery_stop_event, 'wait', side_effect=[False, False, True]),
            self.assertLogs(consumer_delivery.DELIVERY_WORKER_LOG, level='WARNING'),
        ):
            worker.run_delivery_loop()
        self.assertEqual(
            [call.args[1] for call in request.call_args_list],
            ['database-status', 'database-sync', 'database-status'] * 2,
        )
        self.assertEqual(worker.delivery_worker_state['generation'], 719)
        self.assertIsNone(worker.delivery_worker_state['lastError'])

    def test_later_edit_triggers_delivery_only_when_needed(self):
        self.current_delivery_worker.delivery_worker_state['lastSuccessAt'] = 'previous'
        previous_asset_status = dict(self.current_asset_status, generation=710, pending=False)
        with patch.object(consumer_delivery, 'request_delivery_command',
                          return_value=previous_asset_status) as request_delivery_command:
            self.assertEqual(self.current_delivery_worker.synchronize_consumer_files(), 710)
            self.assertEqual(request_delivery_command.call_count, 1)
        completed_asset_status = dict(self.current_asset_status, snapshotGeneration=719, pending=False)
        self.test_receipt_path.write_text('generation: 719\n')
        with patch.object(consumer_delivery, 'request_delivery_command', side_effect=[
                self.current_asset_status, dict(generation=719, ledgerSynced=True), completed_asset_status
        ]) as request_delivery_command:
            self.assertEqual(self.current_delivery_worker.synchronize_consumer_files(), 719)
            self.assertEqual([current_command_call.args[1] for current_command_call in request_delivery_command.call_args_list],
                             ['database-status', 'database-sync', 'database-status'])

    def test_api_start_retries_gateway_then_verifies_delivery_and_stops(self):
        observed_gateway_commands = []
        completed_delivery_check = Event()
        temporary_asset_root = self.test_asset_root
        current_asset_status = self.current_asset_status

        class TestGatewayHandler(BaseHTTPRequestHandler):
            def log_message(self, *current_log_arguments):
                pass

            def do_POST(self):
                current_request_body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                if self.path != '/management/command' or current_request_body['service'] != 'map-assets':
                    self.send_error(404)
                    return
                current_command_name = current_request_body['command']
                observed_gateway_commands.append(current_command_name)
                if len(observed_gateway_commands) == 1:
                    self.send_error(503)
                    return
                if current_command_name == 'database-sync':
                    current_asset_status.update(snapshotGeneration=719, pending=False)
                    (temporary_asset_root / '.local/content-ledger/synced.yaml').write_text('generation: 719\n')
                    current_response_body = dict(generation=719, ledgerSynced=True)
                else:
                    current_response_body = current_asset_status
                    if len(observed_gateway_commands) >= 5:
                        completed_delivery_check.set()
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(current_response_body).encode())

        with ThreadingHTTPServer(('127.0.0.1', 0), TestGatewayHandler) as temporary_gateway_server:
            temporary_gateway_thread = Thread(target=temporary_gateway_server.serve_forever, daemon=True)
            temporary_gateway_thread.start()
            try:
                with (patch.dict(os.environ, ASSET_DB_STAGE='local', ASSET_SERVICE_AUTH_MODE='local-loopback',
                                 ASSET_DELIVERY_GATEWAY_PORT=str(temporary_gateway_server.server_port)),
                      patch.object(api, 'open_asset_service_connection', MagicMock()),
                      patch.object(api, 'validate_asset_runtime_connection'),
                      patch.object(api, 'read_content_generation_state'),
                      patch.object(api, 'read_content_snapshot_health', return_value={}),
                      patch.object(api, 'read_table_ledger_status', return_value={}),
                      patch.object(api, 'TableLedgerWorker', return_value=nullcontext()),
                      patch.object(api, 'FileSystemPath', return_value=temporary_asset_root / 'asset_service/api.py'),
                      patch.object(consumer_delivery, 'DELIVERY_INTERVAL_SECONDS', 0.05),
                      patch.object(consumer_delivery, 'DELIVERY_RETRY_SECONDS', 0.05)):
                    current_test_application = api.create_asset_service()
                    with TestClient(current_test_application, base_url='http://localhost',
                                    client=('127.0.0.1', 50000)) as current_test_client:
                        current_delivery_worker = current_test_application.state.consumer_delivery_worker
                        current_asset_status['consumerDelivery'] = current_delivery_worker.read_delivery_status()
                        self.assertTrue(completed_delivery_check.wait(5))
                        current_response_body = current_test_client.get('/internal/v1/content/status').json()
                        current_worker_status = current_response_body['consumerDelivery']
                        self.assertTrue(current_worker_status['running'])
                        self.assertEqual(current_worker_status['generation'], 719)
                        self.assertIsNone(current_worker_status['lastError'])
                    self.assertFalse(current_delivery_worker.delivery_worker_thread.is_alive())
                    self.assertEqual(observed_gateway_commands.count('database-sync'), 1)
            finally:
                temporary_gateway_server.shutdown()
                temporary_gateway_thread.join()


class DeliveryResponseTests(TestCase):
    def test_invalid_response_closes_connection_without_accepting_partial_json(self):
        limit = 4 * 1024 * 1024
        for raw in (b'[]', b'{"generation":1,"generation":2}', b'{}' + b' ' * (limit - 2) + b'x'):
            with self.subTest(size=len(raw)), patch.object(consumer_delivery, 'HTTPConnection') as client:
                response = client.return_value.getresponse.return_value
                response.status = 200
                response.read.side_effect = lambda length: raw[:length]
                with self.assertRaises(ValueError):
                    consumer_delivery.request_delivery_command(8771, 'database-status')
                client.return_value.close.assert_called_once()

    def test_response_at_size_limit_is_accepted(self):
        raw = b'{}'.ljust(4 * 1024 * 1024)
        with patch.object(consumer_delivery, 'HTTPConnection') as client:
            response = client.return_value.getresponse.return_value
            response.status = 200
            response.read.side_effect = lambda length: raw[:length]
            self.assertEqual(consumer_delivery.request_delivery_command(8771, 'database-status'), {})
            client.return_value.close.assert_called_once()

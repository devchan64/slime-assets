"""임시 서버 기동 실패가 원래 예외를 감추거나 수신 소켓을 남기지 않는지 확인한다."""

from unittest import TestCase
from unittest.mock import patch

from asset_service import integration_servers


class IntegrationServerTests(TestCase):
    def test_failed_thread_start_releases_socket_without_join(self) -> None:
        with patch.object(integration_servers.threading, 'Thread') as create_api_thread:
            current_api_thread = create_api_thread.return_value
            current_api_thread.start.side_effect = RuntimeError('시작 거절')
            with self.assertRaisesRegex(RuntimeError, '시작 거절'):
                with integration_servers.run_isolated_api(object()):
                    self.fail('기동 실패 후 주소 반환')
            current_api_thread.join.assert_not_called()
            current_api_socket = create_api_thread.call_args.kwargs['kwargs']['sockets'][0]
            self.assertEqual(current_api_socket.fileno(), -1)

    def test_failed_api_start_joins_started_thread(self) -> None:
        with patch.object(integration_servers.threading, 'Thread') as create_api_thread:
            current_api_thread = create_api_thread.return_value
            current_api_thread.is_alive.return_value = False
            with self.assertRaisesRegex(RuntimeError, 'API 시작 실패'):
                with integration_servers.run_isolated_api(object()):
                    self.fail('기동 실패 후 주소 반환')
            current_api_thread.join.assert_called_once_with(timeout=10)

"""DB에 연결하지 않고 ASGI 요청 본문의 크기 제한과 전달 순서를 확인한다."""

from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from asset_service.api import AssetRequestSizeLimit


class RequestLimitTests(IsolatedAsyncioTestCase):
    async def test_exact_limit_replays_chunks_then_uses_live_connection(self):
        messages = [
            dict(type='http.request', body=b'a', more_body=True),
            dict(type='http.request', body=b'bc', more_body=False),
            dict(type='http.disconnect'),
        ]
        received = []

        async def collect(scope, receive, send):
            for _ in messages:
                received.append(await receive())

        scope = dict(type='http', path='/internal/v1/content/effects')
        with patch('asset_service.api.ASSET_REQUEST_MAXIMUM_BYTES', 3):
            await AssetRequestSizeLimit(collect)(scope, AsyncMock(side_effect=messages), AsyncMock())
        self.assertEqual(received, messages)

    async def test_overflow_or_disconnect_never_reaches_handler(self):
        scope = dict(type='http', path='/internal/v1/content/effects')
        for last in (dict(type='http.request', body=b'bc'), dict(type='http.disconnect')):
            app, send = AsyncMock(), AsyncMock()
            receive = AsyncMock(side_effect=[dict(type='http.request', body=b'a', more_body=True), last])
            with self.subTest(last=last), patch('asset_service.api.ASSET_REQUEST_MAXIMUM_BYTES', 2):
                await AssetRequestSizeLimit(app)(scope, receive, send)
                app.assert_not_awaited()
                if last['type'] == 'http.disconnect':
                    send.assert_not_awaited()
                else:
                    self.assertEqual(send.await_args_list[0].args[0]['status'], 413)

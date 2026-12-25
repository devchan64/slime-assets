"""HTTP 통합 검사의 임시 서버가 점유하는 소켓과 스레드를 같은 범위에서 정리한다."""

from collections.abc import Iterator
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
import socket
import threading
import time

import uvicorn

LOOPBACK_TEST_ADDRESS = ('127.0.0.1', 0)
LOOPBACK_ORIGIN_PREFIX = 'http://127.0.0.1:'


@contextmanager
def run_management_gateway(current_hermes_manager, *, map_request_handler=None) -> Iterator[str]:
    """워크플로 경로가 설정된 동안에만 게이트웨이를 가져와 임시 주소를 제공한다."""
    from workflow.common.management_gateway import ManagementCommandGateway
    from gateway.server import create_gateway_request_handler

    registered_gateway_handlers = {'hermes-agent': current_hermes_manager.handle_hermes_request}
    if map_request_handler is not None:
        registered_gateway_handlers['map-assets'] = map_request_handler
    current_gateway_service = ManagementCommandGateway(registered_gateway_handlers)
    current_request_handler = create_gateway_request_handler(current_gateway_service.handle)
    with ThreadingHTTPServer(LOOPBACK_TEST_ADDRESS, current_request_handler) as current_gateway_server:
        current_gateway_server.emit_gateway_trace = lambda *gateway_trace_values: None
        current_gateway_thread = threading.Thread(target=current_gateway_server.serve_forever, daemon=True)
        current_gateway_thread.start()
        try:
            yield LOOPBACK_ORIGIN_PREFIX + str(current_gateway_server.server_port)
        finally:
            current_gateway_server.shutdown()
            current_gateway_thread.join(timeout=5)
            if current_gateway_thread.is_alive():
                raise RuntimeError('격리 게이트웨이 종료 실패')


@contextmanager
def run_isolated_api(current_api_application) -> Iterator[str]:
    """기동이 완료된 주소만 제공한다. 시작 실패 시에도 시작한 스레드를 정리한 뒤 소켓을 닫는다."""
    with socket.socket() as current_api_socket:
        current_api_socket.bind(LOOPBACK_TEST_ADDRESS)
        current_api_origin = LOOPBACK_ORIGIN_PREFIX + str(current_api_socket.getsockname()[1])
        current_api_server = uvicorn.Server(
            uvicorn.Config(current_api_application, log_level='error', ws='none')
        )
        current_api_thread = threading.Thread(
            target=current_api_server.run, kwargs={'sockets': [current_api_socket]}, daemon=True
        )
        current_api_thread.start()
        try:
            current_start_deadline = time.monotonic() + 10
            while not current_api_server.started:
                if not current_api_thread.is_alive() or time.monotonic() > current_start_deadline:
                    raise RuntimeError('격리 에셋 API 시작 실패')
                time.sleep(0.05)
            yield current_api_origin
        finally:
            current_api_server.should_exit = True
            current_api_thread.join(timeout=10)
            if current_api_thread.is_alive():
                raise RuntimeError('격리 에셋 API 종료 실패')

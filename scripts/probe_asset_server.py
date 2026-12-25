"""시작 전에 포트 상태만 확인한다. 종료 대상 식별과 재시작 결정은 실행기가 맡는다."""

from contextlib import closing
import http.client
import json
import os
import socket
import sys

from asset_service.local_api_contract import (
    ASSET_AUTH_VARIABLE,
    ASSET_SECRET_VARIABLE,
    ASSET_STATUS_ROUTE,
    BEARER_PREFIX,
    LOOPBACK_AUTH_MODE,
    TOKEN_AUTH_MODE,
    is_nonnegative_integer,
)

LOCAL_API_ADDRESS = '127.0.0.1'
LISTEN_PORT_AVAILABLE = 0
INVALID_LISTEN_PORT = 2
ASSET_STATUS_CONFIRMED = 10
LISTENER_STATUS_UNKNOWN = 11


def parse_listen_port(current_port_text: str) -> int:
    if current_port_text.isascii() and current_port_text.isdecimal():
        current_listen_port = int(current_port_text)
        if 1 <= current_listen_port <= 65535:
            return current_listen_port
    raise ValueError('API 포트는 1~65535 정수여야 합니다.')


def read_probe_headers() -> dict[str, str]:
    if os.environ.get(ASSET_AUTH_VARIABLE, TOKEN_AUTH_MODE) == LOOPBACK_AUTH_MODE:
        return {}
    from database.migrate import read_asset_database_secret

    current_service_secret = read_asset_database_secret(os.environ[ASSET_SECRET_VARIABLE])
    return {'Authorization': BEARER_PREFIX + current_service_secret}


def probe_asset_listener(current_listen_port: int) -> int:
    """바인딩 실패 후 인증·통신·응답 검증에 실패한 포트는 점유 상태로 유지한다."""
    with socket.socket() as current_probe_socket:
        # uvicorn과 같은 조건으로 TIME_WAIT 소켓을 구분한다.
        current_probe_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            current_probe_socket.bind((LOCAL_API_ADDRESS, current_listen_port))
        except OSError:
            pass
        else:
            return LISTEN_PORT_AVAILABLE

    try:
        current_request_headers = read_probe_headers()
        with closing(http.client.HTTPConnection(LOCAL_API_ADDRESS, current_listen_port, timeout=3)) as current_http_connection:
            current_http_connection.request('GET', ASSET_STATUS_ROUTE, headers=current_request_headers)
            current_http_response = current_http_connection.getresponse()
            current_status_payload = json.loads(current_http_response.read(65536))
            if (
                current_http_response.status == 200
                and isinstance(current_status_payload, dict)
                and is_nonnegative_integer(current_status_payload.get('generation'))
                and isinstance(current_status_payload.get('pending'), bool)
            ):
                return ASSET_STATUS_CONFIRMED
    except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
        return LISTENER_STATUS_UNKNOWN
    return LISTENER_STATUS_UNKNOWN


if __name__ == '__main__':
    try:
        current_listen_port = parse_listen_port(sys.argv[1])
    except (IndexError, ValueError):
        print('API 포트는 1~65535 정수여야 합니다.', flush=True)
        sys.exit(INVALID_LISTEN_PORT)
    sys.exit(probe_asset_listener(current_listen_port))

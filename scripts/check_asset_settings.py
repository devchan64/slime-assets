"""DB 연결이나 워커 시작 없이 단일 로컬 서버의 실행 설정을 검사한다."""

import os
from pathlib import Path
from types import SimpleNamespace

import uvicorn  # noqa: F401 - 실제 실행기의 의존성도 기동 전에 확인한다.

from asset_service.api import configure_asset_authentication
from asset_service.consumer_delivery import read_delivery_gateway_port
from asset_service.local_api_contract import ASSET_SECRET_VARIABLE, ASSET_AUTH_VARIABLE, TOKEN_AUTH_MODE
from database.migrate import (
    ASSET_LOCAL_STAGE, ASSET_STAGE_VARIABLE, read_asset_configuration, read_asset_database_secret,
)
from scripts.probe_asset_server import parse_listen_port

API_LISTEN_PORT_VARIABLE = 'ASSET_API_LISTEN_PORT'
DATABASE_PASSWORD_FILE_VARIABLE = 'ASSET_DB_PASSWORD_FILE'


def require_absolute_secret_path(current_variable_name: str) -> str:
    current_secret_path = os.environ.get(current_variable_name, '')
    if not Path(current_secret_path).is_absolute():
        raise ValueError(current_variable_name + '에 비밀 파일 절대 경로가 필요합니다.')
    return current_secret_path


def check_asset_settings() -> None:
    """실행기에서 상대 경로를 해석한 뒤 호출한다. 인증 자료는 검사 이후 보관하지 않는다."""
    if os.environ.get(ASSET_STAGE_VARIABLE) != ASSET_LOCAL_STAGE:
        raise ValueError('이 실행기는 단일 개발 서버의 local 단계 전용입니다.')
    read_asset_configuration(os.environ)
    read_asset_database_secret(require_absolute_secret_path(DATABASE_PASSWORD_FILE_VARIABLE))
    if os.environ.get(ASSET_AUTH_VARIABLE, TOKEN_AUTH_MODE) == TOKEN_AUTH_MODE:
        require_absolute_secret_path(ASSET_SECRET_VARIABLE)
    configure_asset_authentication(SimpleNamespace())
    read_delivery_gateway_port()
    parse_listen_port(os.environ[API_LISTEN_PORT_VARIABLE])


if __name__ == '__main__':
    check_asset_settings()

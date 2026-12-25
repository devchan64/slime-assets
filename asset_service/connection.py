"""에셋 전용 접속. 게임 DB 연결과 자동 마이그레이션을 사용하지 않는다."""

import os
import psycopg
from psycopg.rows import dict_row
from database.migrate import (
    ASSET_DATABASE_NAMES,
    ASSET_EDITOR_STAGES,
    ASSET_CONNECTION_TIMEOUT,
    read_asset_configuration,
    read_asset_database_secret,
)

EDITOR_DATABASE_NAMES = frozenset(ASSET_DATABASE_NAMES[stage] for stage in ASSET_EDITOR_STAGES)
EDITOR_CONNECTION_OPTIONS = '-c statement_timeout=20000 -c lock_timeout=5000'


ADMINISTRATIVE_ROLE_FLAGS = (
    'rolsuper',
    'rolcreatedb',
    'rolcreaterole',
    'rolreplication',
    'rolbypassrls',
)


def open_asset_service_connection():
    current_connection_values = read_asset_configuration(os.environ.copy())
    if current_connection_values['NAME'] not in EDITOR_DATABASE_NAMES:
        raise ValueError('편집 API는 local/dev에서만 실행합니다. 운영은 배포된 원장을 사용하세요.')
    return psycopg.connect(
        host=current_connection_values['HOST'],
        port=int(current_connection_values['PORT']),
        dbname=current_connection_values['NAME'],
        user=current_connection_values['USER'],
        password=read_asset_database_secret(current_connection_values['PASSWORD_FILE']),
        sslmode=current_connection_values['SSLMODE'],
        connect_timeout=ASSET_CONNECTION_TIMEOUT,
        row_factory=dict_row,
        options=EDITOR_CONNECTION_OPTIONS,
    )


def validate_runtime_role(current_role_record):
    if not current_role_record or current_role_record.get('database_name') not in EDITOR_DATABASE_NAMES:
        raise ValueError('개발 에셋 DB만 사용할 수 있습니다.')
    if any(current_role_record.get(flag) is not False for flag in ADMINISTRATIVE_ROLE_FLAGS):
        raise ValueError('관리자 DB 역할로 API를 실행할 수 없습니다. 전용 런타임 계정을 사용하세요.')


def validate_asset_runtime_connection(current_database_connection):
    """전용 DB와 최소 권한이 모두 확인된 연결만 허용한다. 조회 결과가 비어 있어도 거부한다."""
    current_role_record = current_database_connection.execute("""SELECT current_database() AS database_name,
        rolsuper,rolcreatedb,rolcreaterole,rolreplication,rolbypassrls FROM pg_roles WHERE rolname=current_user""").fetchone()
    validate_runtime_role(current_role_record)
    if current_database_connection.execute(
        "SELECT nspname FROM pg_namespace WHERE nspname IN ('game','identity')"
    ).fetchone():
        raise ValueError('게임·Identity 스키마가 있는 DB에는 연결할 수 없습니다.')
    current_permission_record = current_database_connection.execute("""SELECT
        has_table_privilege(current_user,'content.generations','UPDATE') AS can_write,
        has_schema_privilege(current_user,'content','CREATE') AS can_create""").fetchone()
    if (
        not current_permission_record
        or current_permission_record.get('can_write') is not True
        or current_permission_record.get('can_create') is not False
    ):
        raise ValueError('에셋 쓰기 역할의 권한 구성을 확인하세요.')

"""서버를 불러오기 전에도 사용할 수 있는 로컬 상태 조회 계약."""

ASSET_AUTH_VARIABLE = 'ASSET_SERVICE_AUTH_MODE'
ASSET_SECRET_VARIABLE = 'SLIME_CONTENT_SERVICE_SECRET_FILE'
TOKEN_AUTH_MODE = 'token'
LOOPBACK_AUTH_MODE = 'local-loopback'
BEARER_PREFIX = 'Bearer '
ASSET_STATUS_ROUTE = '/internal/v1/content/status'

API_LISTEN_PORT_VARIABLE = 'ASSET_API_LISTEN_PORT'
STATUS_GENERATION_FIELD = 'generation'
STATUS_PENDING_FIELD = 'pending'
STATUS_SNAPSHOT_GENERATION_FIELD = 'snapshotGeneration'
STATUS_LEDGER_FIELD = 'tableLedger'
STATUS_DELIVERY_FIELD = 'consumerDelivery'
LEDGER_PENDING_COUNT_FIELD = 'pending_transactions'
LEDGER_LAST_ERROR_FIELD = 'last_error'


def parse_listen_port(current_port_text: str) -> int:
    if current_port_text.isascii() and current_port_text.isdecimal():
        current_listen_port = int(current_port_text)
        if 1 <= current_listen_port <= 65535:
            return current_listen_port
    raise ValueError('API 포트는 1~65535 정수여야 합니다.')


def is_nonnegative_integer(current_json_value: object) -> bool:
    """JSON 불리언은 Python에서 정수의 하위 타입이지만 세대와 대기 건수에는 허용하지 않는다."""
    return type(current_json_value) is int and current_json_value >= 0

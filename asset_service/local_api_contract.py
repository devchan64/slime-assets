"""서버를 불러오기 전에도 사용할 수 있는 로컬 상태 조회 계약."""

ASSET_AUTH_VARIABLE = 'ASSET_SERVICE_AUTH_MODE'
ASSET_SECRET_VARIABLE = 'SLIME_CONTENT_SERVICE_SECRET_FILE'
TOKEN_AUTH_MODE = 'token'
LOOPBACK_AUTH_MODE = 'local-loopback'
BEARER_PREFIX = 'Bearer '
ASSET_STATUS_ROUTE = '/internal/v1/content/status'


def is_nonnegative_integer(current_json_value: object) -> bool:
    """JSON 불리언은 Python에서 정수의 하위 타입이지만 세대와 대기 건수에는 허용하지 않는다."""
    return type(current_json_value) is int and current_json_value >= 0

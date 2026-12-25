"""에셋 API와 함께 실행하며 관리 게이트웨이의 소비 파일 전달 절차를 호출한다."""

from datetime import datetime, timezone
from http.client import HTTPConnection
import json
import logging
import os
from threading import Event, Thread
from uuid import uuid4

from asset_service.ledger_json import load_ledger_json
from asset_service.local_asset_paths import DELIVERY_RECEIPT_PATH
from asset_service.ledger_yaml import load_yaml
from asset_service.local_api_contract import (
    STATUS_GENERATION_FIELD,
    STATUS_PENDING_FIELD,
    STATUS_SNAPSHOT_GENERATION_FIELD,
    STATUS_LEDGER_FIELD,
    STATUS_DELIVERY_FIELD,
    LEDGER_PENDING_COUNT_FIELD,
    LEDGER_LAST_ERROR_FIELD,
    is_nonnegative_integer,
)
from asset_service.table_ledger import resolve_ledger_path


DELIVERY_GATEWAY_HOST = '127.0.0.1'
DELIVERY_DEFAULT_PORT = 8771
DELIVERY_RESPONSE_LIMIT = 4 * 1024 * 1024
DELIVERY_STATUS_TIMEOUT = 5
DELIVERY_SYNC_TIMEOUT = 90
DELIVERY_STATUS_COMMAND = 'database-status'
DELIVERY_SYNC_COMMAND = 'database-sync'
DELIVERY_SERVICE_NAME = 'map-assets'
DELIVERY_COMMAND_PATH = '/management/command'
DELIVERY_STARTING_STATE = 'starting'
DELIVERY_SYNCING_STATE = 'syncing'
DELIVERY_WAITING_STATE = 'waiting'
DELIVERY_RETRY_STATE = 'retry'
DELIVERY_GATEWAY_PORT_KEY = 'ASSET_DELIVERY_GATEWAY_PORT'
DELIVERY_INTERVAL_SECONDS = 60
DELIVERY_RETRY_SECONDS = 10
DELIVERY_WORKER_LOG = logging.getLogger('uvicorn.error')


def read_delivery_response(response, command: str) -> dict:
    """제한을 넘어선 응답의 앞부분만 유효한 JSON으로 해석하지 않도록 한 바이트 더 읽는다."""
    if response.status != 200:
        raise RuntimeError(f'{command} HTTP {response.status}')
    raw = response.read(DELIVERY_RESPONSE_LIMIT + 1)
    if len(raw) > DELIVERY_RESPONSE_LIMIT:
        raise ValueError('소비 파일 전달 응답 크기 초과')
    result = load_ledger_json(raw, '소비 파일 전달 응답')
    if not isinstance(result, dict):
        raise ValueError('소비 파일 전달 응답은 객체여야 합니다.')
    return result


def request_delivery_command(management_gateway_port, management_command_name):
    # 게이트웨이에는 DB 접속 정보나 에셋 API 인증 토큰을 전달하지 않는다.
    management_gateway_origin = f'http://{DELIVERY_GATEWAY_HOST}:{management_gateway_port}'
    management_http_connection = HTTPConnection(
        DELIVERY_GATEWAY_HOST,
        management_gateway_port,
        timeout=DELIVERY_SYNC_TIMEOUT
        if management_command_name == DELIVERY_SYNC_COMMAND
        else DELIVERY_STATUS_TIMEOUT,
    )
    try:
        management_http_connection.request(
            'POST',
            DELIVERY_COMMAND_PATH,
            json.dumps(
                {
                    'service': DELIVERY_SERVICE_NAME,
                    'command': management_command_name,
                    'payload': {},
                }
            ),
            {'Content-Type': 'application/json', 'Origin': management_gateway_origin},
        )
        return read_delivery_response(management_http_connection.getresponse(), management_command_name)
    finally:
        management_http_connection.close()


def validate_delivery_target(status, instance_id):
    """이 API의 원장 발행이 끝나고 DB 세대 범위가 유효한 경우에만 전달을 허용한다."""
    worker = status.get(STATUS_DELIVERY_FIELD)
    if not isinstance(worker, dict) or worker.get('instanceId') != instance_id:
        raise RuntimeError('관리 게이트웨이가 현재 에셋 API에 연결되지 않았습니다.')
    ledger = status.get(STATUS_LEDGER_FIELD)
    if not isinstance(ledger, dict) or not is_nonnegative_integer(ledger.get(LEDGER_PENDING_COUNT_FIELD)):
        raise RuntimeError('테이블 원장 발행 상태 오류')
    if LEDGER_LAST_ERROR_FIELD not in ledger or ledger[LEDGER_PENDING_COUNT_FIELD] or ledger[LEDGER_LAST_ERROR_FIELD] is not None:
        raise RuntimeError('테이블 원장 발행 완료 대기')
    generation = status.get(STATUS_GENERATION_FIELD)
    snapshot = status.get(STATUS_SNAPSHOT_GENERATION_FIELD)
    if (
        not is_nonnegative_integer(generation)
        or not is_nonnegative_integer(snapshot)
        or snapshot > generation
        or not isinstance(status.get(STATUS_PENDING_FIELD), bool)
    ):
        raise RuntimeError('소비 파일 전달 세대 상태 오류')


def read_delivery_gateway_port() -> int:
    """사전 검사와 전달 워커가 같은 기본 포트와 허용 범위를 사용한다."""
    current_port_text = os.environ.get(DELIVERY_GATEWAY_PORT_KEY, str(DELIVERY_DEFAULT_PORT))
    try:
        current_gateway_port = int(current_port_text)
    except ValueError:
        raise ValueError('ASSET_DELIVERY_GATEWAY_PORT는 1~65535 정수여야 합니다.') from None
    if not 1 <= current_gateway_port <= 65535:
        raise ValueError('ASSET_DELIVERY_GATEWAY_PORT는 1~65535 정수여야 합니다.')
    return current_gateway_port


class ConsumerDeliveryWorker:
    def __init__(self, asset_repository_root):
        self.management_gateway_port = read_delivery_gateway_port()
        self.asset_repository_root = asset_repository_root
        self.service_instance_id = str(uuid4())
        self.delivery_stop_event = Event()
        self.sync_confirmation_pending = False
        self.delivery_worker_thread = Thread(
            target=self.run_delivery_loop, name='asset-consumer-delivery', daemon=True
        )
        self.delivery_worker_state = dict(
            instanceId=self.service_instance_id,
            state=DELIVERY_STARTING_STATE,
            lastSuccessAt=None,
            lastError=None,
        )

    def __enter__(self):
        self.delivery_worker_thread.start()
        return self

    def __exit__(self, *current_exit_arguments):
        self.delivery_stop_event.set()
        # 게이트웨이가 종료 중인 API의 응답을 기다릴 수 있으므로 종료를 무한정 막지 않는다.
        self.delivery_worker_thread.join(timeout=6)

    def read_delivery_status(self):
        return dict(self.delivery_worker_state, running=self.delivery_worker_thread.is_alive())

    def read_target_status(self):
        current_asset_status = request_delivery_command(self.management_gateway_port, DELIVERY_STATUS_COMMAND)
        validate_delivery_target(current_asset_status, self.service_instance_id)
        return current_asset_status

    @property
    def delivery_receipt_path(self):
        return resolve_ledger_path(self.asset_repository_root, DELIVERY_RECEIPT_PATH)

    def read_receipt_generation(self):
        """손상된 영수증은 전달 완료 증거가 될 수 없다. 접근 권한 오류는 호출자에게 전달한다."""
        receipt_path = self.delivery_receipt_path
        try:
            receipt_document = load_yaml(receipt_path.read_bytes())
        except (FileNotFoundError, ValueError):
            return None
        if not isinstance(receipt_document, dict):
            return None
        receipt_generation = receipt_document.get(STATUS_GENERATION_FIELD)
        return receipt_generation if is_nonnegative_integer(receipt_generation) else None

    def matches_delivery_receipt(self, current_asset_status):
        """현재 DB와 발행 세대가 모두 영수증과 일치해야 전달을 생략할 수 있다."""
        current_generation_number = current_asset_status[STATUS_GENERATION_FIELD]
        return (
            is_nonnegative_integer(current_generation_number)
            and is_nonnegative_integer(current_asset_status[STATUS_SNAPSHOT_GENERATION_FIELD])
            and current_asset_status[STATUS_PENDING_FIELD] is False
            and current_generation_number == current_asset_status[STATUS_SNAPSHOT_GENERATION_FIELD]
            and current_generation_number == self.read_receipt_generation()
        )

    def synchronize_consumer_files(self):
        current_asset_status = self.read_target_status()
        # 최초 실행과 미확인 동기화는 이전 성공 기록이나 새 영수증만으로 생략하지 않는다.
        if (
            self.delivery_worker_state['lastSuccessAt']
            and not self.sync_confirmation_pending
            and self.matches_delivery_receipt(current_asset_status)
        ):
            return current_asset_status[STATUS_GENERATION_FIELD]
        if self.delivery_stop_event.is_set():
            return None
        # 최초 전달이나 미발행 세대는 영수증을 읽지 않고 동기화하므로 쓰기 대상도 확인한다.
        resolve_ledger_path(self.asset_repository_root, DELIVERY_RECEIPT_PATH)
        self.delivery_worker_state = dict(self.delivery_worker_state, state=DELIVERY_SYNCING_STATE)
        self.sync_confirmation_pending = True
        current_delivery_result = request_delivery_command(
            self.management_gateway_port, DELIVERY_SYNC_COMMAND
        )
        # 종료 중인 API로 추가 요청을 보내지 않는다. 미확인 결과는 다음 시작 때 대조한다.
        if self.delivery_stop_event.is_set():
            return None
        current_delivery_generation = self.verify_delivery_result(current_delivery_result)
        self.sync_confirmation_pending = False
        DELIVERY_WORKER_LOG.info('소비 파일 전달 확인 완료 generation=%s', current_delivery_generation)
        return current_delivery_generation

    def verify_delivery_result(self, current_delivery_result):
        """명령 결과와 전달 후 DB 상태, 로컬 영수증이 같은 세대일 때만 확인을 마친다."""
        current_asset_status = self.read_target_status()
        current_delivery_generation = current_asset_status[STATUS_GENERATION_FIELD]
        if (
            current_delivery_result.get('ledgerSynced') is not True
            or not is_nonnegative_integer(current_delivery_result.get(STATUS_GENERATION_FIELD))
            or current_delivery_generation != current_delivery_result.get(STATUS_GENERATION_FIELD)
            or not self.matches_delivery_receipt(current_asset_status)
        ):
            raise RuntimeError('소비 파일 전달 세대와 DB·로컬 영수증을 다시 확인합니다.')
        return current_delivery_generation

    def run_delivery_loop(self):
        # lifespan 진입 직후에는 아직 Uvicorn의 수신 소켓이 준비되지 않았다.
        current_wait_seconds = 1
        while not self.delivery_stop_event.wait(current_wait_seconds):
            try:
                verified_generation_number = self.synchronize_consumer_files()
                if verified_generation_number is None:
                    break
                self.delivery_worker_state = dict(
                    self.delivery_worker_state,
                    state=DELIVERY_WAITING_STATE,
                    lastError=None,
                    generation=verified_generation_number,
                    lastSuccessAt=datetime.now(timezone.utc).isoformat(),
                )
                current_wait_seconds = DELIVERY_INTERVAL_SECONDS
            except Exception as current_delivery_error:
                current_error_message = str(current_delivery_error)[:250]
                if self.delivery_worker_state['lastError'] != current_error_message:
                    DELIVERY_WORKER_LOG.warning('소비 파일 전달 재시도 대기: %s', current_error_message)
                self.delivery_worker_state = dict(
                    self.delivery_worker_state, state=DELIVERY_RETRY_STATE, lastError=current_error_message
                )
                current_wait_seconds = DELIVERY_RETRY_SECONDS

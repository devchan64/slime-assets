"""에셋 API와 함께 실행하며 관리 게이트웨이의 소비 파일 전달 절차를 호출한다."""
from datetime import datetime, timezone
from http.client import HTTPConnection
import json
import logging
import os
from threading import Event, Thread
from uuid import uuid4

import yaml


DELIVERY_INTERVAL_SECONDS = 60
DELIVERY_RETRY_SECONDS = 10
DELIVERY_WORKER_LOG = logging.getLogger('uvicorn.error')


def request_delivery_command(management_gateway_port, management_command_name):
    # 게이트웨이에는 DB 접속 정보나 에셋 API 인증 토큰을 전달하지 않는다.
    management_gateway_origin = f'http://127.0.0.1:{management_gateway_port}'
    management_http_connection = HTTPConnection('127.0.0.1', management_gateway_port,
        timeout=90 if management_command_name == 'database-sync' else 5)
    try:
        management_http_connection.request('POST', '/management/command', json.dumps({
            'service': 'map-assets', 'command': management_command_name, 'payload': {},
        }), {'Content-Type': 'application/json', 'Origin': management_gateway_origin})
        management_http_response = management_http_connection.getresponse()
        if management_http_response.status != 200:
            raise RuntimeError(f'{management_command_name} HTTP {management_http_response.status}')
        return json.loads(management_http_response.read(4 * 1024 * 1024))
    finally:
        management_http_connection.close()


class ConsumerDeliveryWorker:
    def __init__(self, asset_repository_root):
        self.management_gateway_port = int(os.environ.get('ASSET_DELIVERY_GATEWAY_PORT', '8771'))
        if not 1 <= self.management_gateway_port <= 65535:
            raise ValueError('ASSET_DELIVERY_GATEWAY_PORT는 1~65535 정수여야 합니다.')
        self.delivery_receipt_path = asset_repository_root / '.local/content-ledger/synced.yaml'
        self.service_instance_id = str(uuid4())
        self.delivery_stop_event = Event()
        self.delivery_worker_thread = Thread(target=self.run_delivery_loop, name='asset-consumer-delivery', daemon=True)
        self.delivery_worker_state = dict(instanceId=self.service_instance_id, state='starting',
                                          lastSuccessAt=None, lastError=None)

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
        current_asset_status = request_delivery_command(self.management_gateway_port, 'database-status')
        if current_asset_status.get('consumerDelivery', {}).get('instanceId') != self.service_instance_id:
            raise RuntimeError('관리 게이트웨이가 현재 에셋 API에 연결되지 않았습니다.')
        ledger_publication_status = current_asset_status['tableLedger']
        if ledger_publication_status['pending_transactions'] or ledger_publication_status['last_error']:
            raise RuntimeError('테이블 원장 발행 완료 대기')
        return current_asset_status

    def read_receipt_generation(self):
        try:
            return yaml.safe_load(self.delivery_receipt_path.read_bytes())['generation']
        except FileNotFoundError:
            return None

    def synchronize_consumer_files(self):
        current_asset_status = self.read_target_status()
        # 시작할 때에는 세대가 같아도 기존 워크플로우로 원본과 소비자 잠금을 대조한다.
        if (self.delivery_worker_state['lastSuccessAt'] and not current_asset_status['pending']
                and self.read_receipt_generation() == current_asset_status['generation']):
            return current_asset_status['generation']
        if self.delivery_stop_event.is_set():
            return None
        self.delivery_worker_state = dict(self.delivery_worker_state, state='syncing')
        current_delivery_result = request_delivery_command(self.management_gateway_port, 'database-sync')
        current_asset_status = self.read_target_status()
        current_delivery_generation = current_asset_status['generation']
        if (current_delivery_result.get('ledgerSynced') is not True or current_asset_status['pending']
                or current_delivery_generation != current_delivery_result.get('generation')
                or current_delivery_generation != current_asset_status['snapshotGeneration']
                or current_delivery_generation != self.read_receipt_generation()):
            raise RuntimeError('소비 파일 전달 세대와 DB·로컬 영수증을 다시 확인합니다.')
        DELIVERY_WORKER_LOG.info('소비 파일 전달 확인 완료 generation=%s', current_delivery_generation)
        return current_delivery_generation

    def run_delivery_loop(self):
        # lifespan 진입 직후에는 아직 Uvicorn의 수신 소켓이 준비되지 않았다.
        current_wait_seconds = 1
        while not self.delivery_stop_event.wait(current_wait_seconds):
            try:
                verified_generation_number = self.synchronize_consumer_files()
                if verified_generation_number is None:
                    break
                self.delivery_worker_state = dict(self.delivery_worker_state, state='waiting', lastError=None,
                    generation=verified_generation_number, lastSuccessAt=datetime.now(timezone.utc).isoformat())
                current_wait_seconds = DELIVERY_INTERVAL_SECONDS
            except Exception as current_delivery_error:
                current_error_message = str(current_delivery_error)[:250]
                if self.delivery_worker_state['lastError'] != current_error_message:
                    DELIVERY_WORKER_LOG.warning('소비 파일 전달 재시도 대기: %s', current_error_message)
                self.delivery_worker_state = dict(self.delivery_worker_state, state='retry', lastError=current_error_message)
                current_wait_seconds = DELIVERY_RETRY_SECONDS

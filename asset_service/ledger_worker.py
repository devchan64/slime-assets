"""서비스 수명에 맞춰 커밋 통지와 재시작 시 남은 작업을 처리한다."""
import logging
from threading import Event, Thread

from asset_service.sprite_inbox import consume_sprite_delivery
from asset_service.ledger_publisher import export_committed_tables

LEDGER_RETRY_SECONDS = 2
LEDGER_HEALTH_SECONDS = 5


def read_table_ledger_status(current_database_connection):
    current_status_record = current_database_connection.execute('''SELECT published_hash,base_commit,last_error,
        (SELECT count(DISTINCT transaction_id) FROM content.ledger_changes) AS pending_transactions
        FROM content.ledger_sync_state WHERE singleton''').fetchone()
    return dict(current_status_record)


class TableLedgerWorker:
    def __init__(current_worker_instance, current_connection_factory, current_repository_root):
        current_worker_instance.connection_factory = current_connection_factory
        current_worker_instance.repository_root = current_repository_root
        current_worker_instance.stop_requested = Event()
        current_worker_instance.worker_thread = Thread(target=current_worker_instance.process_ledger_changes,
                                                       name='asset-table-ledger', daemon=True)

    def __enter__(current_worker_instance):
        current_worker_instance.worker_thread.start()
        return current_worker_instance

    def __exit__(current_worker_instance, *current_exit_arguments):
        current_worker_instance.stop_requested.set()
        current_worker_instance.worker_thread.join()

    def process_ledger_changes(current_worker_instance):
        while not current_worker_instance.stop_requested.is_set():
            try:
                with current_worker_instance.connection_factory() as current_listener_connection:
                    current_listener_connection.autocommit = True
                    current_listener_connection.execute('LISTEN asset_ledger_changed')
                    while not current_worker_instance.stop_requested.is_set():
                        export_committed_tables(current_worker_instance.connection_factory, current_worker_instance.repository_root)
                        consume_sprite_delivery(current_worker_instance.connection_factory, current_worker_instance.repository_root)
                        for current_wait_index in range(LEDGER_HEALTH_SECONDS * 4):
                            if current_worker_instance.stop_requested.is_set():
                                return
                            if list(current_listener_connection.notifies(timeout=0.25, stop_after=1)):
                                break
            except Exception as current_export_error:
                logging.exception('에셋 테이블 자동 출력 실패')
                try:
                    with current_worker_instance.connection_factory() as current_database_connection:
                        current_database_connection.execute('UPDATE content.ledger_sync_state SET last_error=%s WHERE singleton',
                            (type(current_export_error).__name__,))
                except Exception:
                    logging.exception('에셋 테이블 출력 상태 기록 실패')
                current_worker_instance.stop_requested.wait(LEDGER_RETRY_SECONDS)


def follow_existing_service():
    """업그레이드 중에는 이전 API가 종료될 때까지만 보조 워커를 실행한다."""
    import argparse
    import os
    from pathlib import Path
    import select
    from dotenv import load_dotenv
    from asset_service.connection import open_asset_service_connection, validate_asset_runtime_connection
    from scripts.stop_asset_server import identify_asset_listener_process

    current_argument_parser = argparse.ArgumentParser()
    current_argument_parser.add_argument('--follow-api', required=True, type=int)
    current_expected_pid = current_argument_parser.parse_args().follow_api
    current_repository_root = Path(__file__).resolve().parents[1]
    load_dotenv(current_repository_root/'.local/asset-service.env')
    current_process_descriptor = os.pidfd_open(current_expected_pid)
    try:
        if os.environ.get('ASSET_DB_STAGE','local')!='local' or identify_asset_listener_process(
                int(os.environ['ASSET_API_LISTEN_PORT']),current_repository_root)!=current_expected_pid:
            raise RuntimeError('기존 로컬 API 실행 상태가 변경되었습니다.')
        with open_asset_service_connection() as current_database_connection:
            validate_asset_runtime_connection(current_database_connection)
        with TableLedgerWorker(open_asset_service_connection,current_repository_root):
            select.select([current_process_descriptor],[],[])
    finally:
        os.close(current_process_descriptor)


if __name__=='__main__':
    follow_existing_service()

"""서비스 수명에 맞춰 커밋 통지와 재시작 시 남은 작업을 처리한다."""
import logging
import signal
import threading
from contextlib import contextmanager
from threading import Event, Thread

from asset_service.sprite_inbox import consume_sprite_delivery
from asset_service.ledger_publisher import export_committed_tables, LedgerPublicationConflict, dev_ledger_enabled

LEDGER_RETRY_SECONDS = 2
LEDGER_HEALTH_SECONDS = 5


@contextmanager
def protect_ledger_synchronization(exit_after_interrupt=False):
    """동기화 중 추가 Ctrl+C는 무시하고 완료 뒤 기존 신호 처리를 복원한다."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    current_interrupt_observed = [False]
    def notify_deferred_interrupt(current_signal_number, current_stack_frame):
        current_interrupt_observed[0] = True
        print('원장 동기화 중입니다. 완료 후 종료합니다.', flush=True)
    previous_signal_handler = signal.signal(signal.SIGINT, notify_deferred_interrupt)
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, previous_signal_handler)
    if exit_after_interrupt and current_interrupt_observed[0]:
        raise KeyboardInterrupt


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
        print('종료 전 DB 변경을 원장에 동기화합니다. 완료까지 기다려 주세요.', flush=True)
        with protect_ledger_synchronization():
            current_worker_instance.stop_requested.set()
            current_worker_instance.worker_thread.join()
            # dev에서는 마지막 시트 접수까지 포함해 종료 시 한 번만 부분 발행한다.
            dev_shutdown = dev_ledger_enabled()
            if not dev_shutdown:
                current_worker_instance.publish_pending()
            consume_sprite_delivery(current_worker_instance.connection_factory, current_worker_instance.repository_root)
            result = current_worker_instance.publish_pending(dev_shutdown=dev_shutdown)
            if dev_shutdown and isinstance(result, dict) and result.get('excluded'):
                logging.warning('dev 종료 · 충돌 원장 제외 · %s · 나머지 저장 완료. 제외한 DB 변경은 발행 대기로 유지합니다.',
                                ', '.join(result['excluded']))
                return
            with current_worker_instance.connection_factory() as current_database_connection:
                current_ledger_status = read_table_ledger_status(current_database_connection)
            if current_ledger_status['pending_transactions']:
                raise RuntimeError('종료 시 원장 발행 대기 작업이 남았습니다.')
        print('종료 전 원장 동기화를 완료했습니다.', flush=True)

    def publish_pending(self, *, dev_shutdown=False):
        try:
            return export_committed_tables(self.connection_factory, self.repository_root)
        except LedgerPublicationConflict:
            # 발행 잠금을 놓고 병합한다. dev 외에는 기존 스토리 전용 정책을 유지한다.
            from asset_service.ledger_import import import_committed_ledger
            if dev_shutdown and dev_ledger_enabled():
                result = import_committed_ledger(self.connection_factory, self.repository_root,
                                                 allow_worktree=True, dev_shutdown=True)
                if result.get('excluded'):
                    return result
                return export_committed_tables(self.connection_factory, self.repository_root)
            import_committed_ledger(self.connection_factory, self.repository_root,
                                    allow_worktree=True, story_changes_only=not dev_ledger_enabled())
            return export_committed_tables(self.connection_factory, self.repository_root)

    def process_ledger_changes(current_worker_instance):
        while not current_worker_instance.stop_requested.is_set():
            try:
                with current_worker_instance.connection_factory() as current_listener_connection:
                    current_listener_connection.autocommit = True
                    current_listener_connection.execute('LISTEN asset_ledger_changed')
                    while not current_worker_instance.stop_requested.is_set():
                        current_worker_instance.publish_pending()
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

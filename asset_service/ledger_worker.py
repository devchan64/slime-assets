"""서비스 수명에 맞춰 커밋 통지와 재시작 시 남은 작업을 처리한다."""

import logging
import signal
import threading
from contextlib import contextmanager
from threading import Event, Thread

from asset_service.ledger_results import EXCLUDED_FILES_FIELD, PartialLedgerPublication
from asset_service.local_api_contract import (
    API_LISTEN_PORT_VARIABLE,
    LEDGER_PENDING_COUNT_FIELD,
    parse_listen_port,
)
from asset_service.local_environment import load_local_environment
from asset_service.sprite_inbox import consume_locked_sprite_delivery, lock_registration_files
from asset_service.ledger_publisher import (
    export_committed_tables,
    LedgerPublicationConflict,
    dev_ledger_enabled,
)

from database.migrate import ASSET_LOCAL_STAGE, ASSET_STAGE_VARIABLE

LEDGER_THREAD_NAME = 'asset-table-ledger'
LEDGER_LISTEN_QUERY = 'LISTEN asset_ledger_changed'
LEDGER_FAILURE_QUERY = 'UPDATE content.ledger_sync_state SET last_error=%s WHERE singleton'
LEDGER_NOTIFICATION_SECONDS = 0.25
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


def read_table_ledger_status(current_database_connection) -> dict:
    """한 트랜잭션의 여러 테이블 변경은 한 건으로 센다. 소비자 전달 대기와 별개다."""
    current_status_record = current_database_connection.execute("""SELECT published_hash,base_commit,last_error,
        (SELECT count(DISTINCT transaction_id) FROM content.ledger_changes) AS pending_transactions
        FROM content.ledger_sync_state WHERE singleton""").fetchone()
    return dict(current_status_record)


class TableLedgerWorker:
    def __init__(current_worker_instance, current_connection_factory, current_repository_root):
        current_worker_instance.connection_factory = current_connection_factory
        current_worker_instance.repository_root = current_repository_root
        current_worker_instance.stop_requested = Event()
        current_worker_instance.worker_thread = Thread(
            target=current_worker_instance.process_ledger_changes, name=LEDGER_THREAD_NAME, daemon=True
        )

    def __enter__(current_worker_instance):
        current_worker_instance.worker_thread.start()
        return current_worker_instance

    def __exit__(current_worker_instance, *current_exit_arguments) -> None:
        """백그라운드 발행을 마친 후 마지막 변경을 확인한다. dev 부분 발행만 대기를 허용한다."""
        print('종료 전 DB 변경을 원장에 동기화합니다. 완료까지 기다려 주세요.', flush=True)
        with protect_ledger_synchronization():
            current_worker_instance.stop_requested.set()
            current_worker_instance.worker_thread.join()
            excluded_ledger_files = current_worker_instance.publish_shutdown_changes()
            if excluded_ledger_files:
                return
            current_worker_instance.verify_shutdown_queue()
        print('종료 전 원장 동기화를 완료했습니다.', flush=True)

    def publish_shutdown_changes(self) -> list[str]:
        """마지막 시트까지 동기화하고 개발 환경에서 충돌로 제외된 파일만 반환한다."""
        is_development_shutdown = dev_ledger_enabled()
        current_publication_result = self.synchronize(dev_shutdown=is_development_shutdown)
        if not is_development_shutdown or not isinstance(current_publication_result, dict):
            return []
        excluded_ledger_files = current_publication_result.get(EXCLUDED_FILES_FIELD) or []
        if excluded_ledger_files:
            logging.warning(
                'dev 종료 · 충돌 원장 제외 · %s · 나머지 저장 완료. 제외한 DB 변경은 발행 대기로 유지합니다.',
                ', '.join(excluded_ledger_files),
            )
        return excluded_ledger_files

    def verify_shutdown_queue(self) -> None:
        """부분 발행으로 남긴 변경이 없을 때만 새 연결로 최종 대기 건수를 확인한다."""
        with self.connection_factory() as current_database_connection:
            current_ledger_status = read_table_ledger_status(current_database_connection)
        if current_ledger_status[LEDGER_PENDING_COUNT_FIELD]:
            raise RuntimeError('종료 시 원장 발행 대기 작업이 남았습니다.')

    def synchronize(self, *, dev_shutdown: bool = False) -> bool | PartialLedgerPublication:
        """등록 잠금을 유지하되 시트 접수는 먼저 커밋한다. 발행 실패 시 다음 주기에 DB 변경을 재발행한다."""
        with lock_registration_files(self.repository_root):
            consume_locked_sprite_delivery(self.connection_factory, self.repository_root)
            return self.publish_pending(dev_shutdown=dev_shutdown)

    def publish_pending(self, *, dev_shutdown: bool = False) -> bool | PartialLedgerPublication:
        """충돌 병합 후 한 번만 재발행한다. 종료 시 제외된 파일은 DB 대기로 남긴다."""
        try:
            return export_committed_tables(self.connection_factory, self.repository_root)
        except LedgerPublicationConflict:
            partial_publication_result = self.merge_publication_conflict(dev_shutdown=dev_shutdown)
            if partial_publication_result is not None:
                return partial_publication_result
        return export_committed_tables(self.connection_factory, self.repository_root)

    def merge_publication_conflict(self, *, dev_shutdown: bool) -> PartialLedgerPublication | None:
        """발행 잠금을 놓은 뒤 병합한다. 개발 환경 외에서는 스토리 변경만 허용한다."""
        from asset_service.ledger_import import import_committed_ledger

        is_development_stage = dev_ledger_enabled()
        if dev_shutdown and is_development_stage:
            current_publication_result = import_committed_ledger(
                self.connection_factory, self.repository_root, allow_worktree=True, dev_shutdown=True
            )
            return (
                current_publication_result if current_publication_result.get(EXCLUDED_FILES_FIELD) else None
            )

        import_committed_ledger(
            self.connection_factory,
            self.repository_root,
            allow_worktree=True,
            story_changes_only=not is_development_stage,
        )
        return None

    def wait_for_ledger_change(self, listener_connection):
        # 통지가 없어도 주기적으로 원장을 대조하고, 종료 요청은 짧은 간격으로 확인한다.
        maximum_notification_polls = int(LEDGER_HEALTH_SECONDS / LEDGER_NOTIFICATION_SECONDS)
        for _ in range(maximum_notification_polls):
            if self.stop_requested.is_set():
                return
            if list(listener_connection.notifies(timeout=LEDGER_NOTIFICATION_SECONDS, stop_after=1)):
                return

    def listen_for_ledger_changes(self) -> None:
        with self.connection_factory() as listener_connection:
            listener_connection.autocommit = True
            listener_connection.execute(LEDGER_LISTEN_QUERY)
            while not self.stop_requested.is_set():
                self.synchronize()
                self.wait_for_ledger_change(listener_connection)

    def record_ledger_failure(self, export_error):
        # 실패한 수신 연결을 재사용하지 않는다. 상태 기록 실패도 재시도를 막지 않는다.
        try:
            with self.connection_factory() as failure_reporting_connection:
                failure_reporting_connection.execute(
                    LEDGER_FAILURE_QUERY,
                    (type(export_error).__name__,),
                )
        except Exception:
            logging.exception('에셋 테이블 출력 상태 기록 실패')

    def process_ledger_changes(current_worker_instance) -> None:
        while not current_worker_instance.stop_requested.is_set():
            try:
                current_worker_instance.listen_for_ledger_changes()
            except Exception as current_export_error:
                logging.exception('에셋 테이블 자동 출력 실패')
                current_worker_instance.record_ledger_failure(current_export_error)
                current_worker_instance.stop_requested.wait(LEDGER_RETRY_SECONDS)


def follow_existing_service() -> None:
    """업그레이드 중에는 이전 API가 종료될 때까지만 보조 워커를 실행한다."""
    import argparse
    import os
    from pathlib import Path
    import select
    from asset_service.connection import open_asset_service_connection, validate_asset_runtime_connection
    from scripts.stop_asset_server import identify_asset_listener_process

    current_argument_parser = argparse.ArgumentParser()
    current_argument_parser.add_argument('--follow-api', required=True, type=int)
    current_expected_pid = current_argument_parser.parse_args().follow_api
    current_repository_root = Path(__file__).resolve().parents[1]
    load_local_environment(current_repository_root)
    current_process_descriptor = os.pidfd_open(current_expected_pid)
    try:
        if (
            os.environ.get(ASSET_STAGE_VARIABLE, ASSET_LOCAL_STAGE) != ASSET_LOCAL_STAGE
            or identify_asset_listener_process(
                parse_listen_port(os.environ[API_LISTEN_PORT_VARIABLE]), current_repository_root
            )
            != current_expected_pid
        ):
            raise RuntimeError('기존 로컬 API 실행 상태가 변경되었습니다.')
        with open_asset_service_connection() as current_database_connection:
            validate_asset_runtime_connection(current_database_connection)
        with TableLedgerWorker(open_asset_service_connection, current_repository_root):
            select.select([current_process_descriptor], [], [])
    finally:
        os.close(current_process_descriptor)


if __name__ == '__main__':
    follow_existing_service()

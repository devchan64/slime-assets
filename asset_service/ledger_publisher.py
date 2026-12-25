"""커밋된 테이블 변경을 읽어 검증된 원장 세대만 게시한다."""

from contextlib import contextmanager
import ctypes
from copy import deepcopy
from database.migrate import ASSET_STAGE_VARIABLE, ASSET_DEVELOPMENT_STAGE
from asset_service.ledger_json import load_ledger_json
from asset_service.local_asset_paths import (
    LEDGER_LOCK_DIRECTORY,
    PUBLICATION_TRANSITION_FILE,
    TABLE_EXPORT_LOCK,
)
from asset_service.registrations import (
    SPRITE_BINDING_TABLE,
    TABLE,
    attach_sections,
    IMAGE_VERSION_TABLE,
    SPRITE_SHEET_TABLE,
    EFFECT_ASSET_TABLE,
)
import fcntl
import os
from pathlib import Path
import tempfile

from asset_service.ledger_yaml import ASSET_MANIFEST_PATH, LEDGER_DIRECTORY, collect_ledger_file_hashes
from asset_service.table_ledger import (
    MAP_TABLE_NAMES,
    build_map_files,
    ACTOR_TABLE_NAMES,
    build_actor_files,
    LEDGER_MANIFEST_NAME,
    PUBLIC_TABLE_LAYOUTS,
    build_ledger_manifest,
    build_table_files,
    encode_ledger_value,
    hash_ledger_bytes,
    is_ledger_digest,
    read_ledger_manifest,
    read_public_table,
    resolve_ledger_path,
)


LEDGER_MANIFEST_PATH = ASSET_MANIFEST_PATH
DEV_EXCLUDED_KEY = '_dev_excluded'
PUBLICATION_TEMP_PREFIX = 'publish-'
STAGED_TRANSITION_NAME = 'transition'
RETRY_BASE = 'published'
RETRY_BEFORE = 'beforeExchange'
RETRY_AFTER = 'afterExchange'
LOCK_PUBLISHED_HASH_QUERY = 'SELECT published_hash FROM content.ledger_sync_state WHERE singleton FOR UPDATE'
SPRITE_SOURCE_TABLES = frozenset(
    (
        IMAGE_VERSION_TABLE,
        EFFECT_ASSET_TABLE,
        SPRITE_SHEET_TABLE,
        'sprite_frames',
        'sprite_clips',
        'sprite_clip_frames',
        'sprite_markers',
    )
)


def read_published_manifest_hash(repository_root) -> str:
    """발행 중 원장 디렉터리가 교체될 수 있어 읽는 시점에 경로를 검사한다."""
    manifest = resolve_ledger_path(repository_root, LEDGER_MANIFEST_PATH)
    return hash_ledger_bytes(manifest.read_bytes())


def lock_published_manifest(connection, repository_root, *, conflict_message):
    """호출자 트랜잭션이 끝날 때까지 발행 상태 행을 잠그고 작업 원장과 일치하는 해시를 반환한다."""
    state = connection.execute(LOCK_PUBLISHED_HASH_QUERY).fetchone()
    if not state or not state['published_hash']:
        raise ValueError(conflict_message)
    digest = read_published_manifest_hash(repository_root)
    if state['published_hash'] != digest:
        raise ValueError(conflict_message)
    return digest


def dev_ledger_enabled():
    return os.environ.get(ASSET_STAGE_VARIABLE) == ASSET_DEVELOPMENT_STAGE


class LedgerPublicationConflict(ValueError):
    """발행 대기 중 작업 원장의 세대가 달라졌다."""


@contextmanager
def lock_asset_ledger(current_repository_root):
    current_lock_directory = resolve_ledger_path(current_repository_root, LEDGER_LOCK_DIRECTORY)
    current_lock_directory.mkdir(parents=True, exist_ok=True)
    with resolve_ledger_path(current_lock_directory, TABLE_EXPORT_LOCK).open('a+b') as current_lock_file:
        fcntl.flock(current_lock_file, fcntl.LOCK_EX)
        yield current_lock_directory


def sync_ledger_directory(current_directory_path):
    current_directory_descriptor = os.open(current_directory_path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(current_directory_descriptor)
    finally:
        os.close(current_directory_descriptor)


def write_ledger_bytes(current_target_path, current_file_bytes):
    current_target_path.parent.mkdir(parents=True, exist_ok=True)
    with current_target_path.open('xb') as current_output_file:
        current_output_file.write(current_file_bytes)
        current_output_file.flush()
        os.fsync(current_output_file.fileno())


def ledger_file_hashes(current_table_descriptors):
    current_file_hashes = collect_ledger_file_hashes(current_table_descriptors, actors={})
    if current_table_descriptors:
        current_file_hashes[LEDGER_MANIFEST_NAME] = hash_ledger_bytes(
            build_ledger_manifest(current_table_descriptors)
        )
    return current_file_hashes


def verify_ledger_tree(current_ledger_root, expected_file_hashes):
    current_file_names = set()
    for current_file_path in current_ledger_root.rglob('*'):
        if current_file_path.is_symlink():
            raise ValueError('원장 심볼릭 링크 거절')
        if current_file_path.is_dir():
            continue
        current_file_name = current_file_path.relative_to(current_ledger_root).as_posix()
        if not current_file_path.is_file() or expected_file_hashes.get(
            current_file_name
        ) != hash_ledger_bytes(current_file_path.read_bytes()):
            raise ValueError('원장 파일 변경 또는 손상 ' + current_file_name)
        current_file_names.add(current_file_name)
    if current_file_names != set(expected_file_hashes):
        raise ValueError('원장 파일 목록 불일치')


def exchange_ledger_directories(current_staging_root, current_ledger_root):
    if not current_ledger_root.exists():
        os.rename(current_staging_root, current_ledger_root)
        return
    # 저장소의 Linux 파일시스템에서 디렉터리 두 개를 원자적으로 교환한다.
    current_system_library = ctypes.CDLL(None, use_errno=True)
    if current_system_library.renameat2(
        -100, os.fsencode(current_staging_root), -100, os.fsencode(current_ledger_root), 2
    ):
        current_error_number = ctypes.get_errno()
        raise OSError(current_error_number, os.strerror(current_error_number))


def publication_transition_path(lock_directory):
    """시작 검사와 발행 모두 잠금 디렉터리 밖의 기록이나 링크를 거부한다."""
    return resolve_ledger_path(lock_directory, PUBLICATION_TRANSITION_FILE)


def record_publication_transition(staging_directory, lock_directory, before, after, recovery_state):
    """재시도 도중 중단되면 DB는 최초 세대에 남고 파일은 교환 전후 어느 쪽일 수도 있다."""
    if recovery_state is None:
        record = [before, after]
    else:
        record = {
            RETRY_BASE: recovery_state['published_hash'],
            RETRY_BEFORE: before,
            RETRY_AFTER: after,
        }
    staged = staging_directory / STAGED_TRANSITION_NAME
    write_ledger_bytes(staged, encode_ledger_value(record))
    os.replace(staged, publication_transition_path(lock_directory))
    sync_ledger_directory(lock_directory)


def stage_publication_files(ledger_root, staging_root, previous_hashes, updated_hashes, files):
    """변경 없는 파일은 하드 링크로 재사용하고 전체 검증 뒤 하위 디렉터리부터 동기화한다."""
    for name, digest in updated_hashes.items():
        output = staging_root / name
        if previous_hashes.get(name) == digest:
            output.parent.mkdir(parents=True, exist_ok=True)
            os.link(ledger_root / name, output)
        else:
            write_ledger_bytes(output, files[name])
    verify_ledger_tree(staging_root, updated_hashes)
    for child in sorted(staging_root.rglob('*'), reverse=True):
        if child.is_dir():
            sync_ledger_directory(child)
    sync_ledger_directory(staging_root)


def publish_table_files(
    current_repository_root,
    current_lock_directory,
    previous_table_descriptors,
    updated_table_descriptors,
    updated_file_bytes,
    *,
    recovery_state=None,
):
    current_ledger_root = resolve_ledger_path(current_repository_root, LEDGER_DIRECTORY)
    previous_file_hashes = ledger_file_hashes(previous_table_descriptors)
    updated_file_hashes = ledger_file_hashes(updated_table_descriptors)
    verify_ledger_tree(current_ledger_root, previous_file_hashes)
    if updated_file_hashes == previous_file_hashes:
        return
    staged_files = {
        **updated_file_bytes,
        LEDGER_MANIFEST_NAME: build_ledger_manifest(updated_table_descriptors),
    }
    with tempfile.TemporaryDirectory(
        dir=current_lock_directory, prefix=PUBLICATION_TEMP_PREFIX
    ) as temporary_directory_name:
        current_staging_root = Path(temporary_directory_name) / LEDGER_DIRECTORY
        stage_publication_files(
            current_ledger_root, current_staging_root, previous_file_hashes, updated_file_hashes, staged_files
        )
        record_publication_transition(
            Path(temporary_directory_name),
            current_lock_directory,
            previous_file_hashes.get(LEDGER_MANIFEST_NAME),
            updated_file_hashes[LEDGER_MANIFEST_NAME],
            recovery_state,
        )
        verify_ledger_tree(current_ledger_root, previous_file_hashes)
        exchange_ledger_directories(current_staging_root, current_ledger_root)
        try:
            verify_ledger_tree(current_staging_root, previous_file_hashes)
        except Exception:
            # 게시 직전 감지하지 못한 외부 편집은 원래 경로로 되돌린다.
            exchange_ledger_directories(current_staging_root, current_ledger_root)
            raise
        sync_ledger_directory(current_repository_root)


def build_changed_files(previous_table_descriptors, current_dirty_tables, read_rows):
    updated_table_descriptors = deepcopy(previous_table_descriptors)
    updated_file_bytes = {}
    if current_dirty_tables & ACTOR_TABLE_NAMES:
        current_actor_descriptors, current_actor_files = build_actor_files(
            {current_table_name: read_rows(current_table_name) for current_table_name in ACTOR_TABLE_NAMES}
        )
        updated_table_descriptors.update(current_actor_descriptors)
        updated_file_bytes.update(current_actor_files)
    if current_dirty_tables & MAP_TABLE_NAMES:
        current_map_descriptors, current_map_files = build_map_files(
            {current_table_name: read_rows(current_table_name) for current_table_name in MAP_TABLE_NAMES}
        )
        updated_table_descriptors.update(current_map_descriptors)
        updated_file_bytes.update(current_map_files)
    for current_table_name in sorted(current_dirty_tables - ACTOR_TABLE_NAMES - MAP_TABLE_NAMES - {TABLE}):
        current_table_records = read_rows(current_table_name)
        current_table_descriptor, current_table_files = build_table_files(
            current_table_name, current_table_records
        )
        updated_table_descriptors[current_table_name] = current_table_descriptor
        updated_file_bytes.update(current_table_files)
    return updated_table_descriptors, updated_file_bytes


def matches_publication_transition(current_transition_path, published_manifest_hash, current_manifest_hash):
    # 파일 교체 직후 중단된 경우에만 DB와 파일의 세대 차이를 허용한다. 순서가 반대면 다른 전환이다.
    if not current_transition_path.exists():
        return False
    if published_manifest_hash is not None and not is_ledger_digest(published_manifest_hash):
        return False
    if not is_ledger_digest(current_manifest_hash):
        return False
    record = load_ledger_json(current_transition_path.read_bytes(), '발행 전환 기록')
    if isinstance(record, list):
        return record == [published_manifest_hash, current_manifest_hash]
    if not isinstance(record, dict) or set(record) != {RETRY_BASE, RETRY_BEFORE, RETRY_AFTER}:
        return False
    if not all(is_ledger_digest(record[key]) for key in (RETRY_BEFORE, RETRY_AFTER)):
        return False
    return record[RETRY_BASE] == published_manifest_hash and current_manifest_hash in (
        record[RETRY_BEFORE],
        record[RETRY_AFTER],
    )


def publication_table_reader(connection):
    """한 발행 트랜잭션에서만 읽기 전용 행을 공유한다. 다음 발행은 새 스냅샷을 사용한다."""
    tables = {}

    def read_rows(name):
        if name not in tables:
            tables[name] = read_public_table(connection, name)
        return tables[name]

    return read_rows


def prepare_publication_files(
    current_database_connection,
    current_repository_root,
    current_ledger_root,
    previous_table_descriptors,
    current_dirty_tables,
    *,
    read_rows=None,
):
    if read_rows is None:
        read_rows = publication_table_reader(current_database_connection)
    if not previous_table_descriptors:
        current_dirty_tables = set(PUBLIC_TABLE_LAYOUTS)
    updated_table_descriptors, updated_file_bytes = build_changed_files(
        previous_table_descriptors,
        current_dirty_tables,
        read_rows,
    )
    registrations = read_rows(TABLE)
    if TABLE in current_dirty_tables and registrations:
        from asset_service.registration_integrity import verify_active_sources
        from asset_service.registration_store import reference_tables
        from asset_service.registrations import expand_entries, split_entries

        references = reference_tables(current_database_connection, read_rows=read_rows)
        entries = expand_entries(registrations, references)
        if split_entries(entries, references) != registrations:
            raise ValueError('등록 정보 소유자 또는 참조 불일치')
        verify_active_sources(current_repository_root, entries, registrations, references, read_rows=read_rows)
    attach_sections(current_ledger_root, updated_table_descriptors, updated_file_bytes, registrations)
    if current_dirty_tables.intersection(SPRITE_SOURCE_TABLES):
        from asset_service.ledger_import import collect_source_hashes, verify_sprite_tables
        from asset_service.table_ledger import IMMUTABLE_TABLE_NAMES

        current_source_tables = {
            current_table_name: read_rows(current_table_name)
            for current_table_name in IMMUTABLE_TABLE_NAMES
            | {EFFECT_ASSET_TABLE, SPRITE_BINDING_TABLE, TABLE}
        }
        collect_source_hashes(current_repository_root, current_source_tables)
        verify_sprite_tables(current_repository_root, current_source_tables)
    return updated_table_descriptors, updated_file_bytes


def lock_pending_publication(current_database_connection) -> tuple[dict, set[str]]:
    """트랜잭션 첫 쿼리부터 같은 스냅샷을 쓴다. 발행 실패 시 롤백으로 대기 행이 복원된다."""
    current_database_connection.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
    current_sync_record = current_database_connection.execute(
        """SELECT published_hash, base_hashes ? %s AS excluded
           FROM content.ledger_sync_state WHERE singleton FOR UPDATE""",
        (DEV_EXCLUDED_KEY,),
    ).fetchone()
    if current_sync_record.get('excluded'):
        raise LedgerPublicationConflict('종료 시 제외한 원장에 미해결 변경이 있습니다.')
    current_dirty_tables = {
        current_change_record['table_name']
        for current_change_record in current_database_connection.execute(
            'DELETE FROM content.ledger_changes RETURNING table_name'
        )
    }
    if current_dirty_tables - PUBLIC_TABLE_LAYOUTS.keys():
        raise ValueError('공개 목록에 없는 테이블입니다.')
    return current_sync_record, current_dirty_tables


def resolve_publication_recovery(
    current_sync_record: dict, previous_table_descriptors: dict, current_transition_path: Path
) -> dict | None:
    """DB와 파일 해시가 다르면 교환 도중 중단된 같은 발행인지 확인한다."""
    previous_manifest_hash = ledger_file_hashes(previous_table_descriptors).get(LEDGER_MANIFEST_NAME)
    if current_sync_record['published_hash'] == previous_manifest_hash:
        return None
    if not matches_publication_transition(
        current_transition_path, current_sync_record['published_hash'], previous_manifest_hash
    ):
        raise LedgerPublicationConflict('Git 원장이 변경되었습니다. DB와 병합한 뒤 출력하세요.')
    return current_sync_record


def export_committed_tables(current_connection_factory, current_repository_root) -> bool:
    """파일 교체 후 DB 커밋까지 성공해야 전환 기록을 지운다. 실패하면 다음 실행에서 세대를 대조한다."""
    current_repository_root = Path(current_repository_root).resolve(strict=True)
    with lock_asset_ledger(current_repository_root) as current_lock_directory:
        current_transition_path = publication_transition_path(current_lock_directory)
        with current_connection_factory() as current_database_connection:
            current_sync_record, current_dirty_tables = lock_pending_publication(current_database_connection)
            if not current_dirty_tables:
                # DB 통지가 없어도 완성된 원장 세대가 바뀌면 잠금을 놓고 가져온다.
                published_manifest_hash = current_sync_record['published_hash']
                if (
                    dev_ledger_enabled()
                    and published_manifest_hash
                    and read_published_manifest_hash(current_repository_root) != published_manifest_hash
                ):
                    raise LedgerPublicationConflict('개발 원장의 새 세대가 확인되었습니다.')
                return False
            current_ledger_root = resolve_ledger_path(current_repository_root, LEDGER_DIRECTORY)
            previous_table_descriptors = (
                read_ledger_manifest(current_ledger_root) if current_ledger_root.exists() else {}
            )
            publication_recovery_state = resolve_publication_recovery(
                current_sync_record, previous_table_descriptors, current_transition_path
            )
            read_snapshot_rows = publication_table_reader(current_database_connection)
            updated_table_descriptors, updated_file_bytes = prepare_publication_files(
                current_database_connection,
                current_repository_root,
                current_ledger_root,
                previous_table_descriptors,
                current_dirty_tables,
                read_rows=read_snapshot_rows,
            )
            updated_manifest_hash = hash_ledger_bytes(build_ledger_manifest(updated_table_descriptors))
            if dev_ledger_enabled():
                # 같은 REPEATABLE READ 스냅샷을 다음 병합의 기준으로 남긴다.
                from asset_service.ledger_import import store_dev_base

                store_dev_base(
                    current_database_connection,
                    {current_table_name: read_snapshot_rows(current_table_name) for current_table_name in PUBLIC_TABLE_LAYOUTS},
                    updated_manifest_hash,
                )
            publish_table_files(
                current_repository_root,
                current_lock_directory,
                previous_table_descriptors,
                updated_table_descriptors,
                updated_file_bytes,
                recovery_state=publication_recovery_state,
            )
            current_database_connection.execute(
                'UPDATE content.ledger_sync_state SET published_hash=%s,last_error=NULL WHERE singleton',
                (updated_manifest_hash,),
            )
        current_transition_path.unlink(missing_ok=True)
        return previous_table_descriptors != updated_table_descriptors

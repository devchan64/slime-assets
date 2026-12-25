"""등록 정보의 정규화와 편집 충돌 검사를 한 트랜잭션에서 수행한다."""
from database.migrate import ASSET_STAGE_VARIABLE, ASSET_LOCAL_STAGE, ASSET_LOCAL_HOST, ASSET_HOST_VARIABLE
from asset_service.ledger_json import load_ledger_json
from asset_service.ledger_yaml import is_ledger_digest
from asset_service.local_environment import load_local_environment
from asset_service.registrations import (
    EFFECT_ASSET_TABLE, IMAGE_VERSION_TABLE, MAP_DOCUMENT_TABLE, SPRITE_PROFILE_TABLE, SPRITE_SHEET_TABLE,
    TABLE, expand_entries, split_entries, validate_entries,
)
from asset_service.table_ledger import PUBLIC_TABLE_LAYOUTS, read_public_table


# 워크플로는 이 코드일 때만 최초 등록을 거절로 확정하고 복구 표식을 제거한다.
REGISTRATION_REJECTED_EXIT_CODE = 3
LOCAL_EDIT_FIELDS = frozenset(('before', 'after'))
VERSIONED_EDIT_FIELDS = LOCAL_EDIT_FIELDS | {'manifest'}
REGISTRATION_REFERENCE_TABLES = (TABLE, IMAGE_VERSION_TABLE, SPRITE_SHEET_TABLE, SPRITE_PROFILE_TABLE, EFFECT_ASSET_TABLE)
LOCK_LEDGER_STATE_QUERY = 'SELECT singleton FROM content.ledger_sync_state WHERE singleton FOR UPDATE'
READ_MAP_IDENTIFIERS_QUERY = 'SELECT document_path, management_id FROM content.map_documents'


def reference_tables(connection, *, read_rows=None):
    """발행 시 같은 스냅샷을 재사용하고 맵은 소유자 판정에 필요한 두 열만 조회한다."""
    current_asset_tables = {current_table_name: {} for current_table_name in PUBLIC_TABLE_LAYOUTS}
    for current_table_name in REGISTRATION_REFERENCE_TABLES:
        current_asset_tables[current_table_name] = (
            read_public_table(connection, current_table_name) if read_rows is None else read_rows(current_table_name)
        )
    current_asset_tables[MAP_DOCUMENT_TABLE] = {
        (current_map_row['document_path'],): [current_map_row['document_path'], current_map_row['management_id']]
        for current_map_row in connection.execute(READ_MAP_IDENTIFIERS_QUERY)
    }
    return current_asset_tables


def merge_registration_edits(current_by_path, original_by_path, requested_by_path):
    """전체 요청이 이미 반영됐으면 재시도를 허용한다. 일부만 반영됐으면 변경 전에 충돌을 알린다."""
    changed_asset_paths = {
        current_asset_path for current_asset_path in original_by_path.keys() | requested_by_path.keys()
        if original_by_path.get(current_asset_path) != requested_by_path.get(current_asset_path)
    }
    if all(current_by_path.get(asset_file_path) == requested_by_path.get(asset_file_path)
           for asset_file_path in changed_asset_paths):
        return list(current_by_path.values())

    conflicting_asset_paths = sorted(
        asset_file_path for asset_file_path in changed_asset_paths
        if current_by_path.get(asset_file_path) != original_by_path.get(asset_file_path)
    )
    if conflicting_asset_paths:
        raise ValueError('다른 편집에서 등록 정보가 변경되었습니다. ' + ', '.join(conflicting_asset_paths))

    merged_by_path = current_by_path.copy()
    for asset_file_path in changed_asset_paths:
        if asset_file_path in requested_by_path:
            merged_by_path[asset_file_path] = requested_by_path[asset_file_path]
        else:
            del merged_by_path[asset_file_path]
    return list(merged_by_path.values())


def index_registration_paths(validated_asset_entries):
    return {current_asset_entry['path']: current_asset_entry for current_asset_entry in validated_asset_entries}


def registration_entry_key(current_asset_entry):
    return current_asset_entry['managementId'], current_asset_entry['version']


def validate_registration_lists(previous, updated):
    # 빈 목록은 삭제 요청이 될 수 있어 다른 빈 자료형과 구분한다.
    if not isinstance(previous, list) or not isinstance(updated, list):
        raise ValueError('등록 편집 요청 오류')


def validate_registration_request(payload, *, require_manifest: bool) -> None:
    """로컬 요청만 세대 생략을 허용한다. 오타가 있는 요청은 생략으로 처리하지 않는다."""
    if not isinstance(payload, dict):
        raise ValueError('등록 편집 요청 오류')
    if payload.keys() == VERSIONED_EDIT_FIELDS:
        if not is_ledger_digest(payload['manifest']):
            raise ValueError('등록 원장 세대 변경 또는 해시 형식 오류')
    elif require_manifest or payload.keys() != LOCAL_EDIT_FIELDS:
        raise ValueError('등록 편집 요청 오류')
    validate_registration_lists(payload['before'], payload['after'])


def update_entries(connection, previous, updated, *, root, previous_tables=None):
    """호출자의 트랜잭션 안에서 충돌과 원본을 검사한 뒤 등록 변경을 적용한다. 커밋은 호출자가 맡는다."""
    from asset_service.ledger_import import apply_table_changes
    from asset_service.registration_integrity import verify_active_sources

    validate_registration_lists(previous, updated)
    original_asset_entries = validate_entries(previous, allow_legacy_story_paths=True)
    requested_asset_entries = validate_entries(updated)

    connection.execute(LOCK_LEDGER_STATE_QUERY)
    current_asset_tables = reference_tables(connection)

    # 이펙트 해시는 편집 본문에서 파생되므로 충돌 판단에는 편집 전 참조를 사용한다.
    baseline_asset_tables = previous_tables if previous_tables is not None else current_asset_tables
    current_asset_entries = expand_entries(baseline_asset_tables[TABLE], baseline_asset_tables)
    merged_asset_entries = merge_registration_edits(
        current_by_path=index_registration_paths(current_asset_entries),
        original_by_path=index_registration_paths(original_asset_entries),
        requested_by_path=index_registration_paths(requested_asset_entries),
    )
    merged_registration_rows = split_entries(merged_asset_entries, current_asset_tables)
    expected_asset_entries = sorted(merged_asset_entries, key=registration_entry_key)
    restored_entries = expand_entries(merged_registration_rows, current_asset_tables)
    if restored_entries != expected_asset_entries:
        raise ValueError('등록 정보 역변환 불일치')

    requested_registration_keys = set(map(registration_entry_key, requested_asset_entries))
    # 요청에서 그대로 둔 항목은 다른 편집에서 삭제됐을 수 있다. 병합 후 남은 항목만 원본과 대조한다.
    verify_active_sources(
        root, restored_entries, merged_registration_rows, current_asset_tables, connection,
        selected_keys=requested_registration_keys,
    )
    apply_table_changes(connection, current_asset_tables, {**current_asset_tables, TABLE: merged_registration_rows})


def apply_registration_request(connection, root, changes: dict) -> None:
    """매니페스트 잠금과 등록 변경을 호출자의 트랜잭션에 남긴다. 발행은 커밋 후에만 가능하다."""
    from asset_service.ledger_publisher import lock_published_manifest

    validate_registration_request(changes, require_manifest=False)
    conflict_message = '등록 원장 세대 변경'
    digest = lock_published_manifest(connection, root, conflict_message=conflict_message)
    if changes.get('manifest', digest) != digest:
        raise ValueError(conflict_message)
    update_entries(connection, changes['before'], changes['after'], root=root)


def parse_registration_request(raw: str | bytes, *, require_manifest: bool) -> dict:
    """등록 정보가 덮어써지기 전에 원문에서 중복 키와 요청 구조를 검사한다."""
    changes = load_ledger_json(raw, '등록 편집 요청')
    validate_registration_request(changes, require_manifest=require_manifest)
    return changes


def save_local_changes() -> None:
    """입력과 DB 검증 거절만 코드 3으로 알린다. 커밋 후 발행 오류는 복구 대상으로 전달한다."""
    import os
    from pathlib import Path
    import sys
    from asset_service.connection import open_asset_service_connection
    from asset_service.ledger_publisher import export_committed_tables

    current_asset_root = Path(__file__).resolve().parents[1]
    if Path.cwd() != current_asset_root:
        raise ValueError('에셋 서비스 작업 경로 오류')
    load_local_environment(current_asset_root)
    if (
        os.environ.get(ASSET_STAGE_VARIABLE, ASSET_LOCAL_STAGE) != ASSET_LOCAL_STAGE
        or os.environ.get(ASSET_HOST_VARIABLE) != ASSET_LOCAL_HOST
    ):
        raise ValueError('로컬 등록 DB 연결을 확인하세요.')
    try:
        requested_registration_changes = parse_registration_request(sys.stdin.read(), require_manifest=False)
    except ValueError as registration_validation_error:
        print(registration_validation_error, file=sys.stderr)
        raise SystemExit(REGISTRATION_REJECTED_EXIT_CODE) from registration_validation_error
    with open_asset_service_connection() as current_database_connection:
        try:
            apply_registration_request(
                current_database_connection, current_asset_root, requested_registration_changes
            )
        except ValueError as registration_validation_error:
            print(registration_validation_error, file=sys.stderr)
            raise SystemExit(REGISTRATION_REJECTED_EXIT_CODE) from registration_validation_error
    export_committed_tables(open_asset_service_connection, current_asset_root)


if __name__ == '__main__':
    save_local_changes()

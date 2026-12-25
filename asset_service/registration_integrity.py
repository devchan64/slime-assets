"""등록 쓰기와 발행에서 같은 원본·논리 경로 계약을 검증한다."""

from hashlib import file_digest, sha256

from asset_service.animation_projection import (
    ANIMATION_DETAIL_LAYOUTS,
    effect_bytes,
    restore_animation,
)
from asset_service.image_dimensions import verify_image_dimensions
from asset_service.registrations import (
    ANIMATION_DOCUMENT_SUFFIX,
    EFFECT_ASSET_TABLE,
    EFFECT_REFERENCE,
    SHEET_REFERENCE,
    SPRITE_SHEET_TABLE,
    expand_entries,
    is_retired_registration,
)
from asset_service.table_ledger import read_public_table, resolve_ledger_path

SHEET_RECONSTRUCTION_TABLES = tuple(ANIMATION_DETAIL_LAYOUTS)


def registration_source_tables(
    registration_database_connection, registration_table_rows, current_asset_tables, *, read_rows=None
):
    """편집 요청에 시트가 있을 때만 같은 트랜잭션에서 복원에 필요한 나머지 표를 읽는다."""
    if (registration_database_connection is None and read_rows is None) or not any(
        SHEET_REFERENCE in current_registration_row[3]
        for current_registration_row in registration_table_rows.values()
    ):
        return current_asset_tables
    source_asset_tables = current_asset_tables.copy()
    for current_table_name in SHEET_RECONSTRUCTION_TABLES:
        source_asset_tables[current_table_name] = (
            read_rows(current_table_name)
            if read_rows is not None
            else read_public_table(registration_database_connection, current_table_name)
        )
    return source_asset_tables


def registration_source_digest(
    asset_repository_root, registered_asset_entry, registration_source_data, source_asset_tables
):
    """시트와 이펙트의 논리 JSON은 파일이 없어도 원장 데이터로 복원할 수 있다."""
    if SHEET_REFERENCE in registration_source_data:
        sprite_sheet_key = tuple(registration_source_data[SHEET_REFERENCE])
        sprite_sheet_record = source_asset_tables[SPRITE_SHEET_TABLE][sprite_sheet_key]
        return sha256(restore_animation(source_asset_tables, sprite_sheet_record)).hexdigest()
    if EFFECT_REFERENCE in registration_source_data:
        effect_asset_key = (registration_source_data[EFFECT_REFERENCE],)
        effect_asset_record = source_asset_tables[EFFECT_ASSET_TABLE][effect_asset_key][1]
        return sha256(effect_bytes(effect_asset_record['animationData'])).hexdigest()

    registered_asset_path = registered_asset_entry['path']
    if registered_asset_path.endswith(ANIMATION_DOCUMENT_SUFFIX):
        raise ValueError('논리 애니메이션 참조 누락 ' + registered_asset_path)
    source_file_path = resolve_ledger_path(asset_repository_root, registered_asset_path)
    if not source_file_path.is_file():
        raise ValueError('등록 원본 누락 ' + registered_asset_path)
    with source_file_path.open('rb') as source_file_stream:
        verify_image_dimensions(source_file_stream, registered_asset_entry)
        return file_digest(source_file_stream, sha256).hexdigest()


def verify_registration_sources(root, rows, tables, connection=None, *, read_rows=None):
    """편집 트랜잭션에서는 요청 행만, 발행 시에는 등록 테이블 전체를 검사한다."""
    entries = expand_entries(rows, tables)
    verify_active_sources(root, entries, rows, tables, connection, read_rows=read_rows)


def verify_active_sources(root, entries, rows, tables, connection=None, *, read_rows=None, selected_keys=None):
    """참조 검증을 마친 등록 항목 중 활성 시트가 있을 때만 복원용 상세 테이블을 조회한다."""
    active = {}
    for entry in entries:
        key = entry['managementId'], entry['version']
        if selected_keys is not None and key not in selected_keys:
            continue
        if not is_retired_registration(entry):
            active[key] = entry
    active_rows = {key: rows[key] for key in active}
    source_asset_tables = registration_source_tables(connection, active_rows, tables, read_rows=read_rows)
    for current_registration_key, registered_asset_entry in active.items():
        registration_source_data = rows[current_registration_key][3]
        actual_source_digest = registration_source_digest(
            root,
            registered_asset_entry,
            registration_source_data,
            source_asset_tables,
        )
        if actual_source_digest != registered_asset_entry['sha256']:
            raise ValueError('등록 원본 SHA-256 불일치 ' + registered_asset_entry['path'])

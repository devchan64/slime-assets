"""등록 정보의 정규화와 편집 충돌 검사를 한 트랜잭션에서 수행한다."""
from asset_service.registrations import TABLE, expand_entries, split_entries, validate_entries
from asset_service.table_ledger import PUBLIC_TABLE_LAYOUTS, read_public_table


def reference_tables(connection):
    tables = {name: {} for name in PUBLIC_TABLE_LAYOUTS}
    for name in (TABLE, 'image_versions', 'sprite_sheet_versions', 'sprite_profiles', 'effect_assets'):
        tables[name] = read_public_table(connection, name)
    tables['map_documents'] = {(row['document_path'],): [row['document_path'], row['management_id']]
        for row in connection.execute('SELECT document_path, management_id FROM content.map_documents')}
    return tables


def update_entries(connection, previous, updated, *, previous_tables=None):
    from asset_service.ledger_import import apply_table_changes
    connection.execute('SELECT singleton FROM content.ledger_sync_state WHERE singleton FOR UPDATE')
    tables = reference_tables(connection)
    original = {entry['path']: entry for entry in validate_entries(previous)}
    desired = {entry['path']: entry for entry in validate_entries(updated)}
    # 이펙트의 해시는 편집한 본문에서 파생되므로 충돌 검사는 편집 전 참조로 한다.
    baseline = previous_tables if previous_tables is not None else tables
    current = {entry['path']: entry for entry in expand_entries(baseline[TABLE], baseline)}
    for path in original.keys() | desired.keys():
        if original.get(path) == desired.get(path) or current.get(path) == desired.get(path):
            continue
        if current.get(path) != original.get(path):
            raise ValueError('다른 편집에서 등록 정보가 변경되었습니다. ' + path)
        if path in desired:
            current[path] = desired[path]
        else:
            del current[path]
    rows = split_entries(list(current.values()), tables)
    if expand_entries(rows, tables) != sorted(current.values(), key=lambda entry: (entry['managementId'], entry['version'])):
        raise ValueError('등록 정보 역변환 불일치')
    apply_table_changes(connection, tables, {**tables, TABLE: rows})


def save_local_changes():
    import json
    import os
    from pathlib import Path
    import sys
    from dotenv import load_dotenv
    from asset_service.connection import open_asset_service_connection
    from asset_service.ledger_publisher import export_committed_tables

    root = Path(__file__).resolve().parents[1]
    if Path.cwd() != root:
        raise ValueError('에셋 서비스 작업 경로 오류')
    load_dotenv(root / '.local/asset-service.env')
    if os.environ.get('ASSET_DB_STAGE','local') != 'local' or os.environ.get('ASSET_DB_HOST') != '127.0.0.1':
        raise ValueError('로컬 등록 DB 연결을 확인하세요.')
    changes = json.load(sys.stdin)
    with open_asset_service_connection() as connection:
        update_entries(connection, changes['before'], changes['after'])
    export_committed_tables(open_asset_service_connection, root)


if __name__ == '__main__':
    save_local_changes()

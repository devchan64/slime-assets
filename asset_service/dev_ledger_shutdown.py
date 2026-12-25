"""dev 종료 시 변경 순서를 확정하지 못한 물리 파일은 양쪽에 각각 보존한다."""
from psycopg.types.json import Jsonb

from asset_service.ledger_yaml import LEDGER_MANIFEST_NAME
from asset_service.ledger_import import (
    LedgerMergeConflict, calculate_record_hashes, merge_table_records, snapshot_hashes,
)
from asset_service.ledger_publisher import (
    DEV_EXCLUDED_KEY, build_changed_files, dev_ledger_enabled, ledger_file_hashes, publish_table_files,
)
from asset_service.map_ledger import MAP_DOCUMENTS_TABLE, map_owner_path
from asset_service.registrations import TABLE, attach_sections
from asset_service.table_ledger import (
    ACTOR_TABLE_NAMES, MAP_TABLE_NAMES, build_actor_files, encode_ledger_value,
)


def owner_index(tables):
    owners = {}
    if ACTOR_TABLE_NAMES <= tables.keys():
        build_actor_files(tables, owners=owners)
    map_document_paths = {map_document_key[0] for map_document_key in tables.get(MAP_DOCUMENTS_TABLE, {})}
    for name in MAP_TABLE_NAMES & tables.keys():
        for key in tables[name]:
            owners[name, key] = map_owner_path(key[0], map_document_paths)
    for key, row in tables.get(TABLE, {}).items():
        owners[TABLE, key] = row[2]
    return owners


def partition_changes(database, files, base, pending):
    indexes = [owner_index(tables) for tables in (database, files)]
    differences = {}
    excluded = set()
    merged = {name: rows.copy() for name, rows in database.items()}
    for name, rows in database.items():
        for key in rows.keys() | files[name].keys():
            if rows.get(key) == files[name].get(key):
                continue
            owners = {index[name, key] for index in indexes if (name, key) in index} or {name + '.yaml'}
            differences[name, key] = owners
            local = {key: rows[key]} if key in rows else {}
            remote = {key: files[name][key]} if key in files[name] else {}
            if base is None and name in pending:
                excluded.update(owners)
                continue
            hashes = calculate_record_hashes(local) if base is None else base.get(name, {})
            try:
                choice = merge_table_records(name, hashes, local, remote)
            except LedgerMergeConflict:
                excluded.update(owners)
                continue
            merged[name].pop(key, None)
            merged[name].update(choice)

    # 소유자 이동은 양쪽 파일을 함께 보류한다.
    while True:
        size = len(excluded)
        for owners in differences.values():
            if owners & excluded:
                excluded.update(owners)
        if size == len(excluded):
            break
    output = {name: rows.copy() for name, rows in merged.items()}
    for (name, key), owners in differences.items():
        if owners & excluded:
            for target, original in ((merged, database), (output, files)):
                target[name].pop(key, None)
                if key in original[name]:
                    target[name][key] = original[name][key]
    return merged, output, sorted(excluded)


def publish_partial(connection, root, lock_dir, descriptors, files, merged, output, excluded, base):
    if not dev_ledger_enabled():
        raise RuntimeError('부분 발행은 dev 종료 시에만 가능합니다.')
    dirty = {name for name in output if output[name] != files[name]}
    updated, data = build_changed_files(descriptors, dirty, output.__getitem__)
    attach_sections(root / 'ledger', updated, data, output[TABLE])
    previous = ledger_file_hashes(descriptors)
    hashes = ledger_file_hashes(updated)
    if any(previous.get(path) != hashes.get(path) for path in excluded):
        raise LedgerMergeConflict('제외한 원장 파일의 변경을 거절합니다.')
    snapshot = snapshot_hashes(output, hashes[LEDGER_MANIFEST_NAME])
    snapshot[DEV_EXCLUDED_KEY] = excluded
    for name in output:
        for key in merged[name].keys() | output[name].keys():
            if merged[name].get(key) == output[name].get(key):
                continue
            # 미해결 행은 새 발행본으로 기준을 갱신하지 않는다.
            token = encode_ledger_value(key).decode()
            snapshot[name].pop(token, None)
            if base is None:
                snapshot[name][token] = 'unknown'
            elif token in base.get(name, {}):
                snapshot[name][token] = base[name][token]
    connection.execute("""UPDATE content.ledger_sync_state SET base_hashes=%s,
        published_hash=%s,last_error='DevLedgerConflict' WHERE singleton""",
        (Jsonb(snapshot), hashes[LEDGER_MANIFEST_NAME]))
    publish_table_files(root, lock_dir, descriptors, updated, data)

"""Git에서 검증한 테이블과 마지막 공유 상태, 로컬 DB를 기본키별로 비교한다."""
from hashlib import new as new_digest
from pathlib import Path
import json
import struct
import subprocess

from psycopg import sql
from psycopg.types.json import Jsonb

from asset_service.content_asset_seed import ContentImageSeed
from asset_service.ledger_publisher import ledger_file_hashes, lock_asset_ledger, verify_ledger_tree
from asset_service.table_ledger import (
    MAP_TABLE_NAMES, load_map_tables, ACTOR_TABLE_NAMES, load_actor_tables, IMMUTABLE_TABLE_NAMES, LEDGER_MANIFEST_NAME, PUBLIC_TABLE_LAYOUTS,
    encode_ledger_value, hash_ledger_bytes, load_ledger_table, read_ledger_manifest,
    read_public_table, resolve_ledger_path,
)

JSON_TABLE_COLUMNS = {'source_metadata','document', 'metadata', 'display_adjustments', 'document_metadata',
                      'grid_formats', 'object_metadata', 'cell_value'}


class LedgerMergeConflict(ValueError):
    """양쪽에서 같은 키를 다른 값으로 편집했다."""


def read_git_output(current_repository_root, *current_git_arguments):
    return subprocess.run(['git', '-c', 'core.fsmonitor=false', *current_git_arguments],
                          cwd=current_repository_root, check=True, capture_output=True).stdout


def read_git_commit(current_repository_root):
    return read_git_output(current_repository_root, 'rev-parse', '--verify', 'HEAD').decode().strip()


def verify_committed_files(current_repository_root, current_commit_id, current_file_hashes):
    current_index_changes = read_git_output(current_repository_root,'diff','--cached','--no-renames','--name-only',
                                             '-z',current_commit_id,'--','ledger','assets')
    for current_index_path in current_index_changes.decode().split('\0'):
        if current_index_path.startswith('ledger/') or current_index_path in current_file_hashes:
            raise LedgerMergeConflict('스테이징된 변경을 먼저 보존하세요. '+current_index_path)
    current_git_files = {}
    for current_tree_item in read_git_output(current_repository_root, 'ls-tree', '-rz', current_commit_id, '--', 'ledger', 'assets').split(b'\0'):
        if current_tree_item:
            current_file_header, current_path_name = current_tree_item.split(b'\t', 1)
            current_file_mode, current_object_type, current_object_id = current_file_header.decode().split()
            if current_file_mode in ('100644', '100755') and current_object_type == 'blob':
                current_git_files[current_path_name.decode()] = current_object_id
    if {current_file_name for current_file_name in current_git_files if current_file_name.startswith('ledger/')} != {
            current_file_name for current_file_name in current_file_hashes if current_file_name.startswith('ledger/')}:
        raise LedgerMergeConflict('커밋의 테이블 파일 목록이 현재 원장과 다릅니다.')
    for current_file_name, current_expected_hash in current_file_hashes.items():
        current_file_bytes = resolve_ledger_path(current_repository_root, current_file_name).read_bytes()
        current_object_hash = new_digest('sha1' if len(current_commit_id) == 40 else 'sha256',
            b'blob %d\0' % len(current_file_bytes) + current_file_bytes).hexdigest()
        if current_git_files.get(current_file_name) != current_object_hash or hash_ledger_bytes(current_file_bytes) != current_expected_hash:
            raise LedgerMergeConflict('미커밋 변경 또는 원본 해시 불일치 ' + current_file_name)
    if read_git_commit(current_repository_root) != current_commit_id:
        raise LedgerMergeConflict('동기화 중 Git 커밋이 바뀌었습니다.')


def verify_worktree_files(current_repository_root, current_commit_id, current_file_hashes):
    """로컬 원장과 참조 원본이 동기화 중 바뀌지 않았는지 확인한다."""
    if read_git_commit(current_repository_root) != current_commit_id:
        raise LedgerMergeConflict('동기화 중 Git 커밋이 바뀌었습니다.')
    for current_file_name, current_expected_hash in current_file_hashes.items():
        current_file_path = resolve_ledger_path(current_repository_root, current_file_name)
        if not current_file_path.is_file() or hash_ledger_bytes(current_file_path.read_bytes()) != current_expected_hash:
            raise LedgerMergeConflict('동기화 중 원본이 변경되었거나 해시가 일치하지 않습니다. ' + current_file_name)


def resolve_version_source(current_repository_root, current_source_path, current_source_hash):
    current_source_file = resolve_ledger_path(current_repository_root,current_source_path)
    if current_source_file.is_file() and hash_ledger_bytes(current_source_file.read_bytes())==current_source_hash:
        return current_source_path
    current_archive_name = 'assets/versions/'+current_source_hash+Path(current_source_path).suffix
    if hash_ledger_bytes(resolve_ledger_path(current_repository_root,current_archive_name).read_bytes())!=current_source_hash:
        raise ValueError('불변 원본 해시 불일치 ' + current_source_path)
    return current_archive_name


def collect_source_hashes(current_repository_root, current_table_records, *, pending_publish=False):
    # 같은 관리 ID와 경로의 이전 버전은 메타데이터만 보존한다.
    images = current_table_records['image_versions']
    registered = {key for key, row in current_table_records.get('asset_registrations', {}).items()
                  if 'image' in row[3] and key in images}
    active_paths = {(key[0], images[key][2]) for key in registered}
    current_source_hashes = {}
    for key, current_image_record in images.items():
        current_image_seed = ContentImageSeed.model_validate(dict(zip(
            ('imageId','version','path','sha256','width','height','publishedPath'), current_image_record, strict=True)))
        if key not in registered and (current_image_seed.imageId, current_image_seed.path) in active_paths:
            continue
        current_version_source = current_image_seed.path
        if pending_publish:
            current_version_source = resolve_version_source(current_repository_root, current_image_seed.path, current_image_seed.sha256)
        elif hash_ledger_bytes(resolve_ledger_path(current_repository_root, current_version_source).read_bytes()) != current_image_seed.sha256:
            raise ValueError('등록 이미지 해시 불일치 ' + current_version_source)
        current_image_path = resolve_ledger_path(current_repository_root, current_version_source)
        with current_image_path.open('rb') as current_image_file:
            current_png_header = current_image_file.read(24)
        if current_png_header[:8] != b'\x89PNG\r\n\x1a\n' or struct.unpack('>II',current_png_header[16:24]) != (current_image_seed.width, current_image_seed.height):
            raise ValueError('이미지 규격 불일치 ' + current_image_seed.path)
        if current_source_hashes.setdefault(current_version_source, current_image_seed.sha256) != current_image_seed.sha256:
            raise ValueError('이미지 불변 버전 경로 충돌')
    for current_sheet_record in current_table_records['sprite_sheet_versions'].values():
        current_asset_path,current_asset_hash = current_sheet_record[4],current_sheet_record[6]
        if not current_asset_path.startswith(('assets/characters/', 'assets/sprites/monsters/registered/', 'assets/sprites/monsters/standing-v1/')):
            raise ValueError('스프라이트 메타데이터 경로 오류')
        if '..' in current_asset_path.split('/') or not current_asset_path.endswith('.animation.json'):
            raise ValueError('애니메이션 논리 경로 오류')
    if current_table_records.get('effect_assets'):
        from asset_service.registrations import TABLE, expand_entries
        current_registry_entries = expand_entries(current_table_records[TABLE], current_table_records)
        for current_asset_id, current_document_record in current_table_records['effect_assets'].values():
            for current_path_field in ('image','animation'):
                if current_path_field not in current_document_record:
                    continue
                current_asset_path = current_document_record[current_path_field]
                if not current_asset_path.startswith('assets/sprites/effects/'):
                    raise ValueError('이펙트 경로 오류')
                current_source_hash, = [current_registry_entry['sha256'] for current_registry_entry in current_registry_entries
                    if current_registry_entry['path']==current_asset_path]
                if current_path_field == 'animation':
                    from asset_service.animation_projection import effect_bytes
                    if hash_ledger_bytes(effect_bytes(current_document_record['animationData'])) != current_source_hash:
                        raise ValueError('이펙트 애니메이션 해시 불일치')
                    continue
                if hash_ledger_bytes(resolve_ledger_path(current_repository_root,current_asset_path).read_bytes())!=current_source_hash:
                    raise ValueError('이펙트 원본 해시 불일치 ' + current_asset_id)
                current_source_hashes[current_asset_path] = current_source_hash
    if 'asset_registrations' in current_table_records:
        from asset_service.registrations import expand_entries
        for entry in expand_entries(current_table_records['asset_registrations'], current_table_records):
            if entry['source'].get('lifecycle_status') == 'retired' or entry['path'].endswith('.animation.json'):
                continue
            current_source_hashes[entry['path']] = entry['sha256']
    return current_source_hashes


def verify_sprite_tables(current_repository_root, current_table_records):
    from asset_service.sprite_ledger import split_sprite_sheet
    current_expected_rows = {current_table_name:{} for current_table_name in PUBLIC_TABLE_LAYOUTS}
    for current_sheet_record in current_table_records['sprite_sheet_versions'].values():
        from asset_service.animation_projection import restore_animation
        current_sheet_data = json.loads(restore_animation(current_table_records, current_sheet_record))
        current_image_record = current_table_records['image_versions'][tuple(current_sheet_record[2:4])]
        split_sprite_sheet(current_expected_rows, current_sheet_data, [
            dict(zip(('managementId','version','path','sha256'),current_image_record[:4],strict=True)),
            {'path':current_sheet_record[4],'sha256':current_sheet_record[6]},
            current_sheet_record[5]])
    for current_table_name in IMMUTABLE_TABLE_NAMES & ACTOR_TABLE_NAMES:
        if current_table_name=='image_versions':
            if any(current_table_records[current_table_name].get(current_record_key)!=current_row_values
                   for current_record_key,current_row_values in current_expected_rows[current_table_name].items()):
                raise ValueError('시트 이미지 규격 오류')
        elif current_expected_rows[current_table_name]!=current_table_records[current_table_name]:
            raise ValueError('시트 원본과 테이블 불일치 ' + current_table_name)



def calculate_record_hashes(current_table_records):
    return {encode_ledger_value(current_record_key).decode(): hash_ledger_bytes(encode_ledger_value(current_row_values))
            for current_record_key, current_row_values in current_table_records.items()}


def use_pending_sprite_hashes(inputs, merged, incoming, database):
    """보관본으로 검증된 이전 PNG와 DB에 등록된 새 PNG를 각각 확인한다."""
    versions = database['image_versions']
    pending = {tuple(sheet[2:4]) for key, sheet in database['sprite_sheet_versions'].items()
               if key not in incoming['sprite_sheet_versions']}
    for key in pending:
        path, digest = versions[key][2:4]
        old = inputs.get(path)
        if not old or old == digest or merged.get(path) != digest:
            continue
        archive = 'assets/versions/' + old + '.png'
        if inputs.get(archive) == old and merged.get(archive) == old:
            inputs[path] = digest


def recover_story_base(root, descriptors, incoming, database, published_hash, *, committed=False):
    """스토리 변경분만 제외해 직전 발행 세대를 정확히 재현할 수 있을 때만 사용한다."""
    from copy import deepcopy
    from asset_service.registrations import TABLE, attach_sections
    current = incoming[TABLE]
    previous = database[TABLE]
    old_story = {key: row for key, row in previous.items() if row[2].startswith('catalog/story')}
    new_story = {key: row for key, row in current.items() if row[2].startswith('catalog/story')}
    if not published_hash or old_story == new_story:
        return None
    # 삭제와 이름 변경은 Git에서 확정된 카탈로그에만 허용한다.
    if not committed and any(new_story.get(key) != row for key, row in old_story.items()):
        return None
    registrations = {key: row for key, row in current.items() if key not in new_story}
    if registrations.keys() & old_story.keys():
        return None
    registrations.update(old_story)
    candidate = deepcopy(descriptors)
    attach_sections(root, candidate, {}, registrations)
    if ledger_file_hashes(candidate)[LEDGER_MANIFEST_NAME] != published_hash:
        return None
    return {name: calculate_record_hashes(registrations if name == TABLE else rows)
            for name, rows in incoming.items()}


def merge_table_records(current_table_name, previous_row_hashes, current_database_rows, incoming_file_rows):
    current_merged_rows = {}
    for current_record_key in current_database_rows.keys() | incoming_file_rows.keys():
        current_local_record = current_database_rows.get(current_record_key)
        current_remote_record = incoming_file_rows.get(current_record_key)
        current_chosen_record = current_local_record
        if current_local_record != current_remote_record:
            current_baseline_hash = previous_row_hashes.get(encode_ledger_value(current_record_key).decode())
            current_database_hash = hash_ledger_bytes(encode_ledger_value(current_local_record)) if current_local_record else None
            current_remote_hash = hash_ledger_bytes(encode_ledger_value(current_remote_record)) if current_remote_record else None
            if current_database_hash == current_baseline_hash:
                current_chosen_record = current_remote_record
            elif current_remote_hash != current_baseline_hash:
                raise LedgerMergeConflict(f'동일 행 변경 충돌 {current_table_name} {current_record_key}')
        if current_chosen_record is not None:
            current_merged_rows[current_record_key] = current_chosen_record
    return current_merged_rows


def apply_table_changes(current_database_connection, previous_database_tables, merged_table_records):
    # 자식부터 제거한 뒤 부모부터 삽입한다. 배치 순서의 UNIQUE 키 교환도 처리한다.
    current_changed_tables = set()
    for current_table_name in reversed(PUBLIC_TABLE_LAYOUTS):
        previous_table_rows = previous_database_tables[current_table_name]
        updated_table_rows = merged_table_records[current_table_name]
        if previous_table_rows == updated_table_rows:
            continue
        current_changed_tables.add(current_table_name)
        current_key_length, current_column_text = PUBLIC_TABLE_LAYOUTS[current_table_name]
        current_deleted_keys = previous_table_rows.keys() - updated_table_rows.keys()
        if current_table_name in IMMUTABLE_TABLE_NAMES and any(
                updated_table_rows.get(current_row_key) != current_row_values for current_row_key, current_row_values in previous_table_rows.items()):
            raise LedgerMergeConflict('불변 행 제거 또는 수정 거절 ' + current_table_name)
        if current_table_name == 'map_object_records':
            current_deleted_keys.update(current_row_key for current_row_key in previous_table_rows
                                        if previous_table_rows[current_row_key] != updated_table_rows.get(current_row_key))
        if current_deleted_keys:
            current_filter_clause = sql.SQL(' AND ').join(sql.SQL('{}=%s').format(sql.Identifier(current_column_name))
                for current_column_name in current_column_text.split()[:current_key_length])
            with current_database_connection.cursor() as current_delete_cursor:
                current_delete_cursor.executemany(sql.SQL('DELETE FROM content.{} WHERE {}').format(
                    sql.Identifier(current_table_name), current_filter_clause), sorted(current_deleted_keys))
    for current_table_name in PUBLIC_TABLE_LAYOUTS:
        if current_table_name not in current_changed_tables:
            continue
        current_key_length, current_column_text = PUBLIC_TABLE_LAYOUTS[current_table_name]
        current_column_names = current_column_text.split()
        current_insert_query = sql.SQL('INSERT INTO content.{} ({}) VALUES ({})').format(
            sql.Identifier(current_table_name), sql.SQL(',').join(map(sql.Identifier,current_column_names)),
            sql.SQL(',').join(sql.Placeholder() for current_column_name in current_column_names))
        if current_table_name not in IMMUTABLE_TABLE_NAMES:
            current_insert_query += sql.SQL(' ON CONFLICT ({}) DO UPDATE SET {}').format(
                sql.SQL(',').join(map(sql.Identifier,current_column_names[:current_key_length])),
                sql.SQL(',').join(sql.SQL('{0}=EXCLUDED.{0}').format(sql.Identifier(current_column_name))
                                  for current_column_name in current_column_names[current_key_length:]))
        current_changed_rows = ([Jsonb(current_column_value) if current_column_name in JSON_TABLE_COLUMNS else current_column_value
                                 for current_column_name, current_column_value in zip(current_column_names, current_row_values, strict=True)]
                                for current_row_key, current_row_values in merged_table_records[current_table_name].items()
                                if previous_database_tables[current_table_name].get(current_row_key) != current_row_values)
        with current_database_connection.cursor() as current_update_cursor:
            current_update_cursor.executemany(current_insert_query, current_changed_rows)
    return current_changed_tables


def import_committed_ledger(current_connection_factory, current_repository_root, check_only_mode=False, allow_worktree=False, *, story_changes_only=False):
    current_repository_root = Path(current_repository_root).resolve(strict=True)
    with lock_asset_ledger(current_repository_root), current_connection_factory() as current_database_connection:
        current_ledger_root = resolve_ledger_path(current_repository_root, 'ledger')
        incoming_table_descriptors = read_ledger_manifest(current_ledger_root)
        current_manifest_hashes = ledger_file_hashes(incoming_table_descriptors)
        verify_ledger_tree(current_ledger_root, current_manifest_hashes)
        current_commit_id = read_git_commit(current_repository_root)
        incoming_file_tables = {current_table_name: load_ledger_table(current_ledger_root, current_table_name, current_table_descriptor)
            for current_table_name, current_table_descriptor in incoming_table_descriptors.items() if current_table_name not in ACTOR_TABLE_NAMES | MAP_TABLE_NAMES}
        incoming_file_tables.update(load_map_tables(current_ledger_root, incoming_table_descriptors))
        incoming_file_tables.update(load_actor_tables(current_ledger_root,incoming_table_descriptors))
        from asset_service.registrations import TABLE, expand_entries, split_entries
        entries = expand_entries(incoming_file_tables[TABLE], incoming_file_tables)
        if split_entries(entries, incoming_file_tables) != incoming_file_tables[TABLE]:
            raise ValueError('등록 정보 소유자 또는 참조 오류')
        current_input_hashes = {'ledger/'+current_file_name: current_file_hash for current_file_name,current_file_hash in current_manifest_hashes.items()}
        current_input_hashes.update(collect_source_hashes(current_repository_root, incoming_file_tables, pending_publish=allow_worktree))
        current_verify_inputs = verify_worktree_files if allow_worktree else verify_committed_files
        if not allow_worktree:
            current_verify_inputs(current_repository_root, current_commit_id, current_input_hashes)
        verify_sprite_tables(current_repository_root,incoming_file_tables)
        current_database_connection.execute('SET TRANSACTION ISOLATION LEVEL SERIALIZABLE')
        current_generation_record = current_database_connection.execute(
            'SELECT * FROM content.generations WHERE singleton FOR UPDATE').fetchone()
        current_sync_record = current_database_connection.execute(
            'SELECT * FROM content.ledger_sync_state WHERE singleton FOR UPDATE').fetchone()
        current_database_connection.execute(sql.SQL('LOCK TABLE {} IN SHARE ROW EXCLUSIVE MODE').format(
            sql.SQL(',').join(sql.Identifier('content',current_table_name) for current_table_name in PUBLIC_TABLE_LAYOUTS if current_table_name not in IMMUTABLE_TABLE_NAMES)))
        previous_database_tables = {current_table_name: read_public_table(current_database_connection, current_table_name)
                                    for current_table_name in PUBLIC_TABLE_LAYOUTS}
        previous_row_hashes = current_sync_record['base_hashes']
        if not current_sync_record['base_commit']:
            from asset_service.ledger_sync import is_initial_migration_state
            if is_initial_migration_state(current_database_connection, current_generation_record):
                previous_row_hashes = {'building_properties': calculate_record_hashes(previous_database_tables['building_properties'])}
            elif current_sync_record['published_hash']==current_manifest_hashes[LEDGER_MANIFEST_NAME]:
                previous_row_hashes = {current_table_name:calculate_record_hashes(current_table_rows)
                    for current_table_name,current_table_rows in incoming_file_tables.items()}
            elif previous_database_tables != incoming_file_tables:
                raise LedgerMergeConflict('공통 기준이 없는 기존 DB입니다. 로컬 원장을 먼저 보존하고 기준을 확인하세요.')
        if story_changes_only and (not allow_worktree or not current_sync_record['published_hash']):
            raise LedgerMergeConflict('스토리 병합 기준이 없습니다.')
        if allow_worktree and current_sync_record['published_hash']:
            # 발행 후 Git 기준 행 해시가 이전 세대에 머물러 있을 수 있다.
            if current_sync_record['published_hash'] == current_manifest_hashes[LEDGER_MANIFEST_NAME]:
                previous_row_hashes = {name: calculate_record_hashes(rows) for name, rows in incoming_file_tables.items()}
            else:
                recovered = recover_story_base(current_ledger_root, incoming_table_descriptors,
                    incoming_file_tables, previous_database_tables, current_sync_record['published_hash'],
                    committed=not read_git_output(current_repository_root, 'diff', '--name-only', current_commit_id, '--', 'ledger/catalog'))
                if recovered is None and story_changes_only:
                    raise LedgerMergeConflict('스토리 외 원장 변경이 있습니다. 작업 원장과 DB를 검토하세요.')
                if recovered is not None:
                    previous_row_hashes = recovered
        merged_table_records = {current_table_name: merge_table_records(current_table_name,
            previous_row_hashes.get(current_table_name, {}), previous_database_tables[current_table_name], incoming_file_tables[current_table_name])
            for current_table_name in PUBLIC_TABLE_LAYOUTS}
        if merged_table_records!=incoming_file_tables:
            merged_hashes = collect_source_hashes(current_repository_root,merged_table_records)
            if allow_worktree:
                use_pending_sprite_hashes(current_input_hashes, merged_hashes, incoming_file_tables, previous_database_tables)
            verify_sprite_tables(current_repository_root,merged_table_records)
        if allow_worktree:
            current_verify_inputs(current_repository_root, current_commit_id, current_input_hashes)
        if current_sync_record['base_commit']==current_commit_id and previous_database_tables==incoming_file_tables:
            current_database_connection.execute('DELETE FROM content.ledger_changes')
            current_database_connection.execute('UPDATE content.ledger_sync_state SET published_hash=%s,last_error=NULL WHERE singleton',
                (current_manifest_hashes[LEDGER_MANIFEST_NAME],))
            if check_only_mode:
                current_database_connection.rollback()
            return {'commit':current_commit_id,'changes':[],'pending':[],'checkOnly':check_only_mode}
        current_changed_tables = apply_table_changes(current_database_connection, previous_database_tables, merged_table_records)
        current_database_connection.execute('SET CONSTRAINTS ALL IMMEDIATE')
        if merged_table_records['map_palette_documents']:
            from asset_service.palette_store import verify_published_palette_documents
            verify_published_palette_documents(current_database_connection)
        for current_table_name in current_changed_tables:
            if read_public_table(current_database_connection, current_table_name) != merged_table_records[current_table_name]:
                raise ValueError('DB 재조회 결과 불일치 ' + current_table_name)
        current_verify_inputs(current_repository_root, current_commit_id, current_input_hashes)
        verify_ledger_tree(current_ledger_root,current_manifest_hashes)
        current_database_connection.execute('DELETE FROM content.ledger_changes')
        current_dirty_tables = sorted(current_table_name for current_table_name in PUBLIC_TABLE_LAYOUTS
                                      if merged_table_records[current_table_name] != incoming_file_tables[current_table_name])
        if current_dirty_tables:
            current_database_connection.execute('INSERT INTO content.ledger_changes(table_name) SELECT unnest(%s::text[])', (current_dirty_tables,))
            current_database_connection.execute("NOTIFY asset_ledger_changed")
        if current_changed_tables:
            current_database_connection.execute('UPDATE content.generations SET current_generation=current_generation+1 WHERE singleton')
        current_database_connection.execute('''UPDATE content.ledger_sync_state SET base_commit=%s, base_hashes=%s,
            published_hash=%s,last_error=NULL WHERE singleton''', (current_commit_id, Jsonb({
                current_table_name: calculate_record_hashes(current_table_rows)
                for current_table_name, current_table_rows in incoming_file_tables.items()}), current_manifest_hashes[LEDGER_MANIFEST_NAME]))
        if check_only_mode:
            current_database_connection.rollback()
        return {'commit':current_commit_id, 'changes':sorted(current_changed_tables), 'pending':current_dirty_tables, 'checkOnly':check_only_mode}

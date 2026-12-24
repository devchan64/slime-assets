"""편집기의 원자적 저장 완료 기록을 DB에서 한 번만 적용한다."""
from contextlib import contextmanager, ExitStack
import fcntl
import json

from asset_service.ledger_import import apply_table_changes, collect_source_hashes, LedgerMergeConflict
from asset_service.sprite_ledger import split_sprite_sheet, decimal_sprite_value
from asset_service.table_ledger import COMPANION_ID_PATTERN, PUBLIC_TABLE_LAYOUTS, hash_ledger_bytes, read_public_table, resolve_ledger_path


def read_sprite_delivery(current_repository_root, current_delivery_path):
    current_delivery_record = json.loads(current_delivery_path.read_bytes())
    current_metadata_path = current_delivery_record['metadata']
    if not current_metadata_path.startswith(('assets/characters/', 'assets/sprites/monsters/registered/', 'assets/sprites/monsters/standing-v1/', 'assets/sprites/effects/')) or not current_metadata_path.endswith('.animation.json'):
        raise ValueError('편집 시트 경로 오류')
    from asset_service.registrations import validate_entries
    current_registry_document = {'assets': validate_entries(current_delivery_record['registrations'])}
    current_sheet_prefix = current_metadata_path.removesuffix('.animation.json')
    current_sheet_paths = [current_sheet_prefix+'.png', current_metadata_path]
    if ({entry['path'] for entry in current_registry_document['assets']} != set(current_sheet_paths)
            or any(entry['path'] not in current_sheet_paths for entry in validate_entries(current_delivery_record['previousRegistrations']))):
        raise ValueError('편집 시트 외 등록 변경을 거절합니다.')
    current_sheet_entries = []
    current_sheet_bytes = []
    for current_sheet_path in current_sheet_paths:
        current_file_entry, = [current_asset_record for current_asset_record in current_registry_document['assets']
                               if current_asset_record['path']==current_sheet_path]
        current_file_bytes = (current_delivery_record['animationText'].encode() if current_sheet_path == current_metadata_path and 'animationText' in current_delivery_record else resolve_ledger_path(current_repository_root,current_sheet_path).read_bytes())
        if (hash_ledger_bytes(current_file_bytes)!=current_file_entry['sha256'] or
                current_file_entry['source'].get('lifecycle_status')=='retired'):
            raise ValueError('편집 시트 등록부 불일치')
        current_sheet_entries.append(current_file_entry)
        current_sheet_bytes.append(current_file_bytes)
    if current_sheet_entries[1]['sha256']!=current_delivery_record['after']:
        raise LedgerMergeConflict('편집 완료 후 시트 변경')
    current_sheet_data = json.loads(current_sheet_bytes[1])
    if current_metadata_path.startswith('assets/sprites/effects/'):
        from asset_service.animation_projection import effect_bytes
        if effect_bytes(current_sheet_data) != current_sheet_bytes[1]:
            raise ValueError('이펙트 애니메이션 형식 불일치')
        return current_delivery_record, None, current_sheet_data, None
    current_source_data = current_delivery_record['sourceMetadata']
    if not isinstance(current_source_data,dict):
        raise ValueError('편집 시트 출처는 객체여야 합니다.')
    current_sheet_entries.append(current_source_data)
    current_table_rows = {current_table_name:{} for current_table_name in PUBLIC_TABLE_LAYOUTS}
    split_sprite_sheet(current_table_rows, current_sheet_data, current_sheet_entries)
    from asset_service.table_ledger import build_table_files
    build_table_files('sprite_sheet_versions',current_table_rows['sprite_sheet_versions'])
    from asset_service.ledger_import import verify_sprite_tables
    verify_sprite_tables(current_repository_root, current_table_rows)
    collect_source_hashes(current_repository_root, current_table_rows)
    return current_delivery_record, current_table_rows, current_sheet_data, current_source_data


def apply_sprite_delivery(current_database_connection, current_delivery_data):
    current_delivery_record, current_table_rows, current_sheet_data, current_source_data = current_delivery_data
    if current_table_rows is None:
        from asset_service.animation_projection import effect_bytes
        from psycopg.types.json import Jsonb
        record, = current_database_connection.execute(
            "SELECT asset_id,document FROM content.effect_assets WHERE document->>'animation'=%s FOR UPDATE",
            (current_delivery_record['metadata'],)).fetchall()
        document = record['document']
        previous = hash_ledger_bytes(effect_bytes(document['animationData']))
        if previous == current_delivery_record['after']:
            return
        if previous != current_delivery_record['before'] or len(current_sheet_data['frames']) != document['frames']:
            raise LedgerMergeConflict('이펙트 편집 충돌')
        document['animationData'] = current_sheet_data
        current_database_connection.execute('UPDATE content.effect_assets SET document=%s WHERE asset_id=%s',
                                            (Jsonb(document), record['asset_id']))
        return
    previous_database_tables = {current_table_name:read_public_table(current_database_connection,current_table_name)
        if current_table_name.startswith('sprite_') or current_table_name=='image_versions' else {}
        for current_table_name in PUBLIC_TABLE_LAYOUTS}
    current_sheet_key, = current_table_rows['sprite_sheet_versions']
    current_existing_sheets = previous_database_tables['sprite_sheet_versions']
    if current_sheet_key in current_existing_sheets:
        if current_existing_sheets[current_sheet_key]!=current_table_rows['sprite_sheet_versions'][current_sheet_key]:
            raise LedgerMergeConflict('편집 버전 재사용')
        return
    current_bindings_table = previous_database_tables['sprite_action_bindings']
    current_metadata_path = current_delivery_record['metadata']
    # 재확정은 기존 원본의 출처와 검토 당시 동작 연결을 모두 대조한다.
    reconfirm = current_delivery_record.get('reconfirmCompanion') is True
    if reconfirm:
        if (not current_metadata_path.startswith('assets/characters/')
                or not current_sheet_key[1].startswith(('v1.edit-', 'main.edit-'))
                or 'newProfileName' in current_source_data or not current_delivery_record['before']):
            raise ValueError('동료 재확정 경로 또는 버전 오류')
        matches = [row for row in current_existing_sheets.values()
                   if row[4] == current_metadata_path and row[6] == current_delivery_record['before']]
        if (len(matches) != 1 or matches[0][0] != current_sheet_key[0]
                or matches[0][7] != current_delivery_record['beforeSource']):
            raise LedgerMergeConflict('동료 재확정 이전 시트 또는 출처 불일치')
    if current_delivery_record['before'] is None or reconfirm:
        player_action = {
            f'assets/characters/garam/animations/light-leather/{action}/{action}-main.animation.json': action
            for action in ('push-kick', 'heavy-slash', 'rising-slash', 'thrust', 'strong-strike')
        }.get(current_metadata_path)
        if player_action:
            binding = ('garam', 'battle', player_action)
            profile = previous_database_tables['sprite_profiles'].get(('garam',))
            if (not profile or profile[1] != 'player' or profile[3:5] != ['down_right', False]
                    or current_source_data.get('replaceBinding') != list(binding)
                    or current_source_data.get('expectedBinding', False) is not None
                    or binding in current_bindings_table or reconfirm):
                raise LedgerMergeConflict(f'가람 {player_action} 연결 충돌')
            clip, = current_sheet_data['clips']
            height = current_source_data.get('referenceBodyHeight')
            if (current_sheet_key[0] != f'character.default.light-leather.{player_action}'
                    or current_sheet_data['version'] != 'main' or current_sheet_data['fps'] != 6
                    or clip['action'] != player_action or clip['direction'] != profile[3]
                    or clip['clipId'] != f'{player_action}.down_right' or clip['loop'] is not False
                    or type(height) not in (int, float) or not height > 0):
                raise ValueError(f'{player_action} 시트의 동작 또는 신체 기준 오류')
            current_table_rows['sprite_action_bindings'][binding] = [
                *binding, *current_sheet_key, clip['clipId'], 6, decimal_sprite_value(height), '1', None]
        elif current_metadata_path.startswith('assets/characters/'):
            parts = current_metadata_path.split('/')
            if (len(parts) != 6 or parts[3] != 'animations' or
                    not parts[2] or parts[4] not in ('idle', 'walk', 'ready', 'attack', 'hurt')):
                raise ValueError('신규 동료 시트 등록 경로 오류')
            current_actor_id = parts[2]
            if not COMPANION_ID_PATTERN.fullmatch(current_actor_id):
                raise ValueError('동료 ID 형식 오류')
            current_profile = previous_database_tables['sprite_profiles'].get((current_actor_id,))
            creating = 'newProfileName' in current_source_data
            if creating:
                display = current_source_data['newProfileName']
                if current_profile is not None:
                    raise LedgerMergeConflict('동료 프로필 ID 충돌')
                if (parts[4] != 'idle' or current_source_data.get('expectedBinding') is not None
                        or not isinstance(display, str) or not 1 <= len(display) <= 64
                        or not display.isprintable() or display.strip() != display):
                    raise ValueError('최초 동료 대기 프로필 오류')
                current_profile = [current_actor_id, 'companion', display, 'down_right', False, 100]
                current_table_rows['sprite_profiles'][(current_actor_id,)] = current_profile
            if not current_profile or current_profile[1] != 'companion':
                raise ValueError('등록된 동료 프로필을 확인할 수 없습니다.')
            if current_profile[4] is not False:
                raise ValueError('퇴역한 동료의 동작은 변경할 수 없습니다.')
            current_clip_record, = current_sheet_data['clips']
            current_action_name = current_clip_record['action']
            if current_action_name != parts[4] or current_sheet_key[0] != f'character.{current_actor_id}.{current_action_name}':
                raise ValueError('동료 애니메이션 ID 또는 동작 불일치')
            current_binding_key = (current_actor_id, 'battle' if current_action_name in ('ready', 'attack', 'hurt') else 'story', current_action_name)
            previous_binding = current_bindings_table.get(current_binding_key)
            # 키만 등록된 프로필의 첫 전달도 대기부터 시작한다.
            if current_action_name != 'idle' and not any(key[0] == current_actor_id for key in current_bindings_table):
                raise ValueError('동료 최초 등록은 대기 시트가 필요합니다.')
            if current_source_data.get('replaceBinding') != list(current_binding_key):
                raise ValueError('교체할 동료 동작 바인딩을 명시해야 합니다.')
            # 최초 대기·걷기·공격은 기존 바인딩이 없음을 명시적으로 검토한 경우에만 허용한다.
            if 'expectedBinding' not in current_source_data:
                raise ValueError('검토한 동료 바인딩 정보(expectedBinding)가 필요합니다.')
            if current_source_data['expectedBinding'] != previous_binding:
                raise LedgerMergeConflict('검토한 동료 동작 바인딩이 변경됐습니다.')
            current_body_height = current_source_data.get('referenceBodyHeight')
            import math
            if not isinstance(current_body_height, (int, float)) or isinstance(current_body_height, bool) or not math.isfinite(current_body_height) or current_body_height <= 0:
                raise ValueError('동료 신체 기준 높이가 필요합니다.')
            if previous_binding:
                current_binding_row = previous_binding.copy()
                current_binding_row[3:6] = [*current_sheet_key, current_clip_record['clipId']]
                current_binding_row[6] = 6
                current_binding_row[7] = decimal_sprite_value(current_body_height)
                current_binding_row[9] = None
            else:
                current_binding_row = [*current_binding_key, *current_sheet_key, current_clip_record['clipId'], 6, decimal_sprite_value(current_body_height), '1', None]
            current_table_rows['sprite_action_bindings'][current_binding_key] = current_binding_row
        elif not current_metadata_path.startswith('assets/sprites/monsters/registered/'):
            raise ValueError('신규 시트 등록 경로 오류')
        else:
            current_actor_id = current_metadata_path.split('/')[4]
            current_clip_record, = current_sheet_data['clips']
            current_action_name = current_clip_record['action']
            current_actor_context = 'field' if current_action_name in ('idle','walk') else 'battle'
            current_profile_key = (current_actor_id,)
            if current_profile_key not in previous_database_tables['sprite_profiles']:
                current_table_rows['sprite_profiles'][current_profile_key] = [
                    current_actor_id,'monster',current_actor_id,current_clip_record['direction'],False,None]
            elif previous_database_tables['sprite_profiles'][current_profile_key][1]!='monster':
                raise LedgerMergeConflict('몬스터 프로필 ID 충돌')
            current_binding_key = (current_actor_id,current_actor_context,current_action_name)
            if current_binding_key not in current_bindings_table:
                current_table_rows['sprite_action_bindings'][current_binding_key] = [
                    *current_binding_key,*current_sheet_key,current_clip_record['clipId'],6 if current_actor_context=='field' else None,
                    decimal_sprite_value(current_sheet_data['frames'][0]['rect']['height']*0.75),'1',None]
    else:
        previous_sheet_key, = [current_record_key for current_record_key,current_sheet_record in current_existing_sheets.items()
            if current_sheet_record[4]==current_metadata_path and current_sheet_record[6]==current_delivery_record['before']]
        if current_existing_sheets[previous_sheet_key][7]!=current_delivery_record['beforeSource']:
            raise LedgerMergeConflict('시트 출처 편집 충돌')
        if previous_sheet_key[0]!=current_sheet_key[0]:
            raise LedgerMergeConflict('편집 대상 애니메이션 변경')
        for current_binding_key, previous_binding_row in current_bindings_table.items():
            if tuple(previous_binding_row[3:5])!=previous_sheet_key:
                continue
            current_binding_row = previous_binding_row.copy()
            current_binding_row[3:5] = current_sheet_key
            if current_delivery_record.get('faceEnemyLeft'):
                actor = current_binding_key[0]
                profile = previous_database_tables['sprite_profiles'][(actor,)].copy()
                clip, = current_sheet_data['clips']
                if (profile[1] != 'monster' or profile[3:5] != ['down_right', False]
                        or current_binding_key != (actor, 'battle', 'ready')
                        or previous_binding_row[5] != 'ready.down_right'
                        or current_sheet_key[0] != f'monster.{actor}.ready'
                        or clip['direction'] != 'down_left' or clip['clipId'] != 'ready.down_left'
                        or clip['action'] != 'ready' or any(k[0] == actor and k != current_binding_key for k in current_bindings_table)):
                    raise LedgerMergeConflict('단독 적 준비 시트 방향 보정 충돌')
                profile[3] = clip['direction']
                current_table_rows['sprite_profiles'][(actor,)] = profile
                current_binding_row[5] = clip['clipId']
            current_body_height = current_source_data.get('referenceBodyHeight')
            if current_metadata_path.startswith('assets/sprites/'):
                current_body_height = current_sheet_data['frames'][0]['rect']['height']*0.75
            if current_body_height:
                current_binding_row[7] = decimal_sprite_value(current_body_height)
            current_table_rows['sprite_action_bindings'][current_binding_key] = current_binding_row
    apply_table_changes(current_database_connection, previous_database_tables, {
        current_table_name:previous_database_tables[current_table_name] | current_table_rows[current_table_name]
        for current_table_name in PUBLIC_TABLE_LAYOUTS})


@contextmanager
def lock_registration_files(root):
    """편집기와 같은 순서로 잠그고 DB 접수부터 원장 교체까지 원본을 고정한다."""
    directory = resolve_ledger_path(root, '.local/content-ledger')
    directory.mkdir(parents=True, exist_ok=True)
    with ExitStack() as locks:
        for name in ('sprite-asset-update.lock', 'registration.lock'):
            stream = locks.enter_context(resolve_ledger_path(directory, name).open('a+b'))
            fcntl.flock(stream, fcntl.LOCK_EX)
        yield


def consume_sprite_delivery(current_connection_factory, current_repository_root):
    with lock_registration_files(current_repository_root):
        consume_locked_sprite_delivery(current_connection_factory, current_repository_root)


def consume_locked_sprite_delivery(current_connection_factory, current_repository_root):
    current_delivery_path = resolve_ledger_path(current_repository_root, '.local/content-ledger/sprite-ready.json')
    if current_delivery_path.is_file():
        current_delivery_data = read_sprite_delivery(current_repository_root, current_delivery_path)
        with current_connection_factory() as current_database_connection:
            from asset_service.registration_store import update_entries, reference_tables
            current_database_connection.execute('SET TRANSACTION ISOLATION LEVEL SERIALIZABLE')
            current_database_connection.execute('SELECT singleton FROM content.generations FOR UPDATE')
            current_database_connection.execute('SELECT singleton FROM content.ledger_sync_state WHERE singleton FOR UPDATE')
            previous_tables = reference_tables(current_database_connection) if current_delivery_data[1] is None else None
            delivery = current_delivery_data[0]
            apply_sprite_delivery(current_database_connection, current_delivery_data)
            update_entries(current_database_connection, delivery['previousRegistrations'], delivery['registrations'], root=current_repository_root, previous_tables=previous_tables)
        current_delivery_path.unlink()

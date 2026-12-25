"""캐릭터 프로필의 신장만 변경하고 기존 에셋 원장 발행 경로를 사용한다."""
import argparse
import re
from pathlib import Path

from asset_service.ledger_yaml import ASSET_MANIFEST_PATH
from asset_service.connection import open_asset_service_connection, validate_asset_runtime_connection
from asset_service.ledger_publisher import export_committed_tables, lock_asset_ledger
from asset_service.table_ledger import hash_ledger_bytes, validate_table_record


def edit_actor_height(database_connection_handle, actor_profile_id, actor_height_percent,
                      expected_height_percent, new_companion_name=None):
    if not re.fullmatch('[a-z][a-z0-9_-]*', actor_profile_id):
        raise ValueError('캐릭터 ID 형식 오류')
    if new_companion_name is not None:
        if (len(actor_profile_id) > 64 or not 1 <= len(new_companion_name) <= 64
                or not new_companion_name.isprintable() or new_companion_name.strip() != new_companion_name):
            raise ValueError('신규 동료 ID 또는 이름 오류')
        actor_profile_row = [actor_profile_id, 'companion', new_companion_name, 'down_right', False, actor_height_percent]
        validate_table_record('sprite_profiles', actor_profile_row)
        database_connection_handle.execute(
            'INSERT INTO content.sprite_profiles (profile_id,actor_kind,display_name,artwork_direction,retired,height_percent) '
            'VALUES (%s,%s,%s,%s,%s,%s)', actor_profile_row)
    else:
        current_actor_profile = database_connection_handle.execute(
            'SELECT actor_kind,display_name,artwork_direction,retired,height_percent FROM content.sprite_profiles '
            'WHERE profile_id=%s FOR UPDATE', (actor_profile_id,)).fetchone()
        if not current_actor_profile or current_actor_profile['retired']:
            raise ValueError('활성 캐릭터 프로필이 없습니다.')
        if current_actor_profile['height_percent'] != expected_height_percent:
            raise ValueError('검토 이후 키 비율이 변경되었습니다.')
        validate_table_record('sprite_profiles', [actor_profile_id, current_actor_profile['actor_kind'],
            current_actor_profile['display_name'], current_actor_profile['artwork_direction'], False, actor_height_percent])
        if expected_height_percent == actor_height_percent:
            return False
        database_connection_handle.execute('UPDATE content.sprite_profiles SET height_percent=%s WHERE profile_id=%s',
                                           (actor_height_percent, actor_profile_id))
    database_connection_handle.execute('UPDATE content.generations SET current_generation=current_generation+1 WHERE singleton')
    return True


def run_height_editor():
    height_argument_parser = argparse.ArgumentParser(description=__doc__)
    height_argument_parser.add_argument('profile_id')
    height_argument_parser.add_argument('height_percent', type=int)
    profile_edit_mode = height_argument_parser.add_mutually_exclusive_group(required=True)
    profile_edit_mode.add_argument('--expected', help='현재 키 비율 또는 null')
    profile_edit_mode.add_argument('--new-companion', help='시트 없는 신규 동료의 표시 이름')
    height_edit_options = height_argument_parser.parse_args()
    expected_height_percent = None if height_edit_options.expected in (None, 'null') else int(height_edit_options.expected)
    asset_repository_root = Path(__file__).resolve().parents[1]
    with lock_asset_ledger(asset_repository_root), open_asset_service_connection() as current_asset_connection:
        validate_asset_runtime_connection(current_asset_connection)
        published_ledger_state = current_asset_connection.execute(
            'SELECT published_hash FROM content.ledger_sync_state WHERE singleton FOR UPDATE').fetchone()
        if published_ledger_state['published_hash'] != hash_ledger_bytes((asset_repository_root / ASSET_MANIFEST_PATH).read_bytes()):
            raise ValueError('에셋 DB와 작업 원장을 먼저 동기화하세요.')
        edit_actor_height(current_asset_connection, height_edit_options.profile_id, height_edit_options.height_percent,
                          expected_height_percent, height_edit_options.new_companion)
    export_committed_tables(open_asset_service_connection, asset_repository_root)
    print(height_edit_options.profile_id, str(height_edit_options.height_percent) + '%')


if __name__ == '__main__':
    run_height_editor()

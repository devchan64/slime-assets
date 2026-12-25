"""편집기의 원자적 저장 완료 기록을 DB에서 한 번만 적용한다."""

from contextlib import contextmanager, ExitStack
import fcntl
from typing import NamedTuple
from asset_service.image_dimensions import PNG_FILE_EXTENSION

from asset_service.ledger_json import load_ledger_json
from asset_service.local_asset_paths import (
    LEDGER_LOCK_DIRECTORY,
    REGISTRATION_LOCK_ORDER,
    SPRITE_DELIVERY_PATH,
)
from asset_service.animation_projection import SHEET_EDIT_PREFIXES
from asset_service.ledger_import import apply_table_changes, collect_source_hashes, LedgerMergeConflict
from asset_service.sprite_ledger import (
    COMPANION_PROFILE_KIND,
    LEFT_FACING_DIRECTION,
    RIGHT_FACING_DIRECTION,
    split_sprite_sheet,
    decimal_sprite_value,
)
from asset_service.table_ledger import (
    COMPANION_ID_PATTERN,
    PUBLIC_TABLE_LAYOUTS,
    hash_ledger_bytes,
    is_ledger_digest,
    read_public_table,
    resolve_ledger_path,
)

from dataclasses import dataclass
from asset_service.registrations import (
    ANIMATION_DOCUMENT_SUFFIX,
    SPRITE_PROFILE_TABLE,
    SPRITE_SHEET_TABLE,
    IMAGE_VERSION_TABLE,
    PLAYER_PROFILE_IDENTIFIER,
    EFFECT_SPRITE_PREFIX,
    is_retired_registration,
    validate_entries,
)


FACE_ENEMY_LEFT = 'faceEnemyLeft'
RECONFIRM_COMPANION = 'reconfirmCompanion'
PREVIOUS_SOURCE_HASH = 'beforeSource'
CHARACTER_ASSET_PREFIX = 'assets/characters/'
REGISTERED_MONSTER_PREFIX = 'assets/sprites/monsters/registered/'
STANDING_MONSTER_PREFIX = 'assets/sprites/monsters/standing-v1/'
SPRITE_ASSET_PREFIX = 'assets/sprites/'
SPRITE_BINDING_TABLE = 'sprite_action_bindings'
PLAYER_PROFILE_KIND = 'player'
MONSTER_PROFILE_KIND = 'monster'
ADOPTED_SHEET_VERSION = 'main'
BATTLE_ACTION_CONTEXT = 'battle'
FIELD_ACTION_CONTEXT = 'field'
STORY_ACTION_CONTEXT = 'story'
IDLE_ACTION_NAME = 'idle'
WALK_ACTION_NAME = 'walk'
READY_ACTION_NAME = 'ready'
ATTACK_ACTION_NAME = 'attack'
HURT_ACTION_NAME = 'hurt'
ACTOR_ANIMATION_DIRECTORY = 'animations'
PLAYER_BATTLE_ACTIONS = ('push-kick', 'heavy-slash', 'rising-slash', 'thrust', 'strong-strike')
PLAYER_ACTION_BY_PATH = {
    f'assets/characters/garam/animations/light-leather/{battle_action_name}/{battle_action_name}-main.animation.json': battle_action_name
    for battle_action_name in PLAYER_BATTLE_ACTIONS
}
COMPANION_BATTLE_ACTIONS = (READY_ACTION_NAME, ATTACK_ACTION_NAME, HURT_ACTION_NAME)
FIELD_MOVEMENT_ACTIONS = (IDLE_ACTION_NAME, WALK_ACTION_NAME)
COMPANION_SHEET_ACTIONS = FIELD_MOVEMENT_ACTIONS + COMPANION_BATTLE_ACTIONS


@dataclass
class SpriteBindingEdit:
    """검토 시점의 원본과 새 연결을 함께 전달한다. 변경은 current_table_rows에만 모은다."""

    current_delivery_record: dict
    current_table_rows: dict
    current_sheet_data: dict
    current_source_data: dict
    previous_database_tables: dict
    current_sheet_key: tuple

    @property
    def current_metadata_path(self):
        return self.current_delivery_record['metadata']

    @property
    def current_bindings_table(self):
        return self.previous_database_tables[SPRITE_BINDING_TABLE]

    @property
    def reconfirm_companion_sheet(self):
        return self.current_delivery_record.get(RECONFIRM_COMPANION) is True


def validate_sprite_delivery_record(record):
    if not isinstance(record, dict) or not {'before', 'after', 'metadata'} <= record.keys():
        raise ValueError('편집 시트 접수 필드 오류')
    path = record['metadata']
    if (
        not isinstance(path, str)
        or not path.startswith(
            (CHARACTER_ASSET_PREFIX, REGISTERED_MONSTER_PREFIX, STANDING_MONSTER_PREFIX, EFFECT_SPRITE_PREFIX)
        )
        or not path.endswith(ANIMATION_DOCUMENT_SUFFIX)
    ):
        raise ValueError('편집 시트 경로 오류')
    if not is_ledger_digest(record['after']) or (
        record['before'] is not None and not is_ledger_digest(record['before'])
    ):
        raise ValueError('편집 시트 변경 전후 해시 오류')
    if not isinstance(record.get('registrations'), list) or not isinstance(
        record.get('previousRegistrations'), list
    ):
        raise ValueError('편집 시트 등록 목록 오류')
    if 'animationText' in record and not isinstance(record['animationText'], str):
        raise ValueError('편집 시트 애니메이션 본문 오류')
    for option in (FACE_ENEMY_LEFT, RECONFIRM_COMPANION):
        if option in record and not isinstance(record[option], bool):
            raise ValueError('편집 시트 옵션은 불리언이어야 합니다. ' + option)
    if path.startswith(EFFECT_SPRITE_PREFIX):
        return
    if record['before'] is not None and not is_ledger_digest(record.get(PREVIOUS_SOURCE_HASH)):
        raise ValueError('편집 시트 변경 전 출처 해시 오류')
    if not isinstance(record.get('sourceMetadata'), dict):
        raise ValueError('편집 시트 출처는 객체여야 합니다.')


class VerifiedSpriteDelivery(NamedTuple):
    """효과 편집은 기존 DB 문서를 갱신하므로 시트 행과 출처가 없다."""

    record: dict
    sheet_rows: dict | None
    animation: dict
    source_metadata: dict | None


def read_registered_sprite_bytes(root, entry, inline_text=None):
    raw = (
        inline_text.encode()
        if inline_text is not None
        else resolve_ledger_path(root, entry['path']).read_bytes()
    )
    if hash_ledger_bytes(raw) != entry['sha256'] or is_retired_registration(entry):
        raise ValueError('편집 시트 등록부 불일치')
    return raw


def read_sprite_delivery(current_repository_root, current_delivery_path) -> VerifiedSpriteDelivery:
    return parse_sprite_delivery(current_repository_root, current_delivery_path.read_bytes())


def parse_sprite_delivery(current_repository_root, raw: bytes) -> VerifiedSpriteDelivery:
    current_delivery_record = load_ledger_json(raw, '편집 시트 접수')
    validate_sprite_delivery_record(current_delivery_record)
    current_metadata_path = current_delivery_record['metadata']
    image_path = current_metadata_path.removesuffix(ANIMATION_DOCUMENT_SUFFIX) + PNG_FILE_EXTENSION
    registrations = validate_entries(current_delivery_record['registrations'])
    previous = validate_entries(current_delivery_record['previousRegistrations'])
    entries = {entry['path']: entry for entry in registrations}
    if entries.keys() != {image_path, current_metadata_path} or any(
        entry['path'] not in entries for entry in previous
    ):
        raise ValueError('편집 시트 외 등록 변경을 거절합니다.')
    image_entry = entries[image_path]
    metadata_entry = entries[current_metadata_path]
    read_registered_sprite_bytes(current_repository_root, image_entry)
    animation_bytes = read_registered_sprite_bytes(
        current_repository_root, metadata_entry, current_delivery_record.get('animationText')
    )
    if metadata_entry['sha256'] != current_delivery_record['after']:
        raise LedgerMergeConflict('편집 완료 후 시트 변경')
    current_sheet_data = load_ledger_json(animation_bytes, '편집 애니메이션')
    if not isinstance(current_sheet_data, dict):
        raise ValueError('편집 애니메이션은 객체여야 합니다.')
    if current_metadata_path.startswith(EFFECT_SPRITE_PREFIX):
        from asset_service.animation_projection import effect_bytes

        if effect_bytes(current_sheet_data) != animation_bytes:
            raise ValueError('이펙트 애니메이션 형식 불일치')
        return VerifiedSpriteDelivery(current_delivery_record, None, current_sheet_data, None)
    current_source_data = current_delivery_record['sourceMetadata']
    current_sheet_entries = (image_entry, metadata_entry, current_source_data)
    current_table_rows = {current_table_name: {} for current_table_name in PUBLIC_TABLE_LAYOUTS}
    split_sprite_sheet(current_table_rows, current_sheet_data, current_sheet_entries)
    from asset_service.table_ledger import build_table_files

    build_table_files(SPRITE_SHEET_TABLE, current_table_rows[SPRITE_SHEET_TABLE])
    from asset_service.ledger_import import verify_sprite_tables

    verify_sprite_tables(current_repository_root, current_table_rows)
    collect_source_hashes(current_repository_root, current_table_rows)
    return VerifiedSpriteDelivery(
        current_delivery_record, current_table_rows, current_sheet_data, current_source_data
    )


def apply_effect_delivery(current_database_connection, current_delivery_record, current_sheet_data):
    from asset_service.animation_projection import effect_bytes
    from psycopg.types.json import Jsonb

    (record,) = current_database_connection.execute(
        "SELECT asset_id,document FROM content.effect_assets WHERE document->>'animation'=%s FOR UPDATE",
        (current_delivery_record['metadata'],),
    ).fetchall()
    document = record['document']
    previous = hash_ledger_bytes(effect_bytes(document['animationData']))
    if previous == current_delivery_record['after']:
        return
    if (
        previous != current_delivery_record['before']
        or len(current_sheet_data['frames']) != document['frames']
    ):
        raise LedgerMergeConflict('이펙트 편집 충돌')
    document['animationData'] = current_sheet_data
    current_database_connection.execute(
        'UPDATE content.effect_assets SET document=%s WHERE asset_id=%s',
        (Jsonb(document), record['asset_id']),
    )


def validate_companion_reconfirmation(sprite_binding_edit):
    if (
        not sprite_binding_edit.current_metadata_path.startswith(CHARACTER_ASSET_PREFIX)
        or not sprite_binding_edit.current_sheet_key[1].startswith(SHEET_EDIT_PREFIXES)
        or 'newProfileName' in sprite_binding_edit.current_source_data
        or not sprite_binding_edit.current_delivery_record['before']
    ):
        raise ValueError('동료 재확정 경로 또는 버전 오류')
    matching_sheet_rows = [
        row
        for row in sprite_binding_edit.previous_database_tables[SPRITE_SHEET_TABLE].values()
        if row[4] == sprite_binding_edit.current_metadata_path
        and row[6] == sprite_binding_edit.current_delivery_record['before']
    ]
    if (
        len(matching_sheet_rows) != 1
        or matching_sheet_rows[0][0] != sprite_binding_edit.current_sheet_key[0]
        or matching_sheet_rows[0][7] != sprite_binding_edit.current_delivery_record[PREVIOUS_SOURCE_HASH]
    ):
        raise LedgerMergeConflict('동료 재확정 이전 시트 또는 출처 불일치')


def prepare_player_binding(sprite_binding_edit, player_battle_action):
    current_binding_key = (PLAYER_PROFILE_IDENTIFIER, BATTLE_ACTION_CONTEXT, player_battle_action)
    current_actor_profile = sprite_binding_edit.previous_database_tables[SPRITE_PROFILE_TABLE].get(
        (PLAYER_PROFILE_IDENTIFIER,)
    )
    if (
        not current_actor_profile
        or current_actor_profile[1] != PLAYER_PROFILE_KIND
        or current_actor_profile[3:5] != [RIGHT_FACING_DIRECTION, False]
        or sprite_binding_edit.current_source_data.get('replaceBinding') != list(current_binding_key)
        or sprite_binding_edit.current_source_data.get('expectedBinding', False) is not None
        or current_binding_key in sprite_binding_edit.current_bindings_table
        or sprite_binding_edit.reconfirm_companion_sheet
    ):
        raise LedgerMergeConflict(f'가람 {player_battle_action} 연결 충돌')
    (current_clip_record,) = sprite_binding_edit.current_sheet_data['clips']
    reference_body_height = sprite_binding_edit.current_source_data.get('referenceBodyHeight')
    if (
        sprite_binding_edit.current_sheet_key[0] != f'character.default.light-leather.{player_battle_action}'
        or sprite_binding_edit.current_sheet_data['version'] != ADOPTED_SHEET_VERSION
        or sprite_binding_edit.current_sheet_data['fps'] != 6
        or current_clip_record['action'] != player_battle_action
        or current_clip_record['direction'] != current_actor_profile[3]
        or current_clip_record['clipId'] != f'{player_battle_action}.down_right'
        or current_clip_record['loop'] is not False
        or type(reference_body_height) not in (int, float)
        or not reference_body_height > 0
    ):
        raise ValueError(f'{player_battle_action} 시트의 동작 또는 신체 기준 오류')
    sprite_binding_edit.current_table_rows[SPRITE_BINDING_TABLE][current_binding_key] = [
        *current_binding_key,
        *sprite_binding_edit.current_sheet_key,
        current_clip_record['clipId'],
        6,
        decimal_sprite_value(reference_body_height),
        '1',
        None,
    ]


def prepare_companion_binding(sprite_binding_edit):
    metadata_path_parts = sprite_binding_edit.current_metadata_path.split('/')
    if (
        len(metadata_path_parts) != 6
        or metadata_path_parts[3] != ACTOR_ANIMATION_DIRECTORY
        or not metadata_path_parts[2]
        or metadata_path_parts[4] not in COMPANION_SHEET_ACTIONS
    ):
        raise ValueError('신규 동료 시트 등록 경로 오류')
    current_actor_id = metadata_path_parts[2]
    if not COMPANION_ID_PATTERN.fullmatch(current_actor_id):
        raise ValueError('동료 ID 형식 오류')
    current_profile = sprite_binding_edit.previous_database_tables[SPRITE_PROFILE_TABLE].get(
        (current_actor_id,)
    )
    creating_new_profile = 'newProfileName' in sprite_binding_edit.current_source_data
    if creating_new_profile:
        companion_display_name = sprite_binding_edit.current_source_data['newProfileName']
        if current_profile is not None:
            raise LedgerMergeConflict('동료 프로필 ID 충돌')
        if (
            metadata_path_parts[4] != IDLE_ACTION_NAME
            or sprite_binding_edit.current_source_data.get('expectedBinding') is not None
            or not isinstance(companion_display_name, str)
            or not 1 <= len(companion_display_name) <= 64
            or not companion_display_name.isprintable()
            or companion_display_name.strip() != companion_display_name
        ):
            raise ValueError('최초 동료 대기 프로필 오류')
        current_profile = [
            current_actor_id,
            COMPANION_PROFILE_KIND,
            companion_display_name,
            RIGHT_FACING_DIRECTION,
            False,
            100,
        ]
        sprite_binding_edit.current_table_rows[SPRITE_PROFILE_TABLE][(current_actor_id,)] = current_profile
    if not current_profile or current_profile[1] != COMPANION_PROFILE_KIND:
        raise ValueError('등록된 동료 프로필을 확인할 수 없습니다.')
    if current_profile[4] is not False:
        raise ValueError('퇴역한 동료의 동작은 변경할 수 없습니다.')
    (current_clip_record,) = sprite_binding_edit.current_sheet_data['clips']
    current_action_name = current_clip_record['action']
    if (
        current_action_name != metadata_path_parts[4]
        or sprite_binding_edit.current_sheet_key[0] != f'character.{current_actor_id}.{current_action_name}'
    ):
        raise ValueError('동료 애니메이션 ID 또는 동작 불일치')
    current_binding_key = (
        current_actor_id,
        BATTLE_ACTION_CONTEXT if current_action_name in COMPANION_BATTLE_ACTIONS else STORY_ACTION_CONTEXT,
        current_action_name,
    )
    previous_binding_row = sprite_binding_edit.current_bindings_table.get(current_binding_key)
    # 키만 등록된 프로필의 첫 전달도 대기부터 시작한다.
    if current_action_name != IDLE_ACTION_NAME and not any(
        key[0] == current_actor_id for key in sprite_binding_edit.current_bindings_table
    ):
        raise ValueError('동료 최초 등록은 대기 시트가 필요합니다.')
    if sprite_binding_edit.current_source_data.get('replaceBinding') != list(current_binding_key):
        raise ValueError('교체할 동료 동작 바인딩을 명시해야 합니다.')
    # 최초 대기·걷기·공격은 기존 바인딩이 없음을 명시적으로 검토한 경우에만 허용한다.
    if 'expectedBinding' not in sprite_binding_edit.current_source_data:
        raise ValueError('검토한 동료 바인딩 정보(expectedBinding)가 필요합니다.')
    if sprite_binding_edit.current_source_data['expectedBinding'] != previous_binding_row:
        raise LedgerMergeConflict('검토한 동료 동작 바인딩이 변경됐습니다.')
    current_body_height = sprite_binding_edit.current_source_data.get('referenceBodyHeight')
    import math

    if (
        not isinstance(current_body_height, (int, float))
        or isinstance(current_body_height, bool)
        or not math.isfinite(current_body_height)
        or current_body_height <= 0
    ):
        raise ValueError('동료 신체 기준 높이가 필요합니다.')
    if previous_binding_row:
        current_binding_row = previous_binding_row.copy()
        current_binding_row[3:6] = [*sprite_binding_edit.current_sheet_key, current_clip_record['clipId']]
        current_binding_row[6] = 6
        current_binding_row[7] = decimal_sprite_value(current_body_height)
        current_binding_row[9] = None
    else:
        current_binding_row = [
            *current_binding_key,
            *sprite_binding_edit.current_sheet_key,
            current_clip_record['clipId'],
            6,
            decimal_sprite_value(current_body_height),
            '1',
            None,
        ]
    sprite_binding_edit.current_table_rows[SPRITE_BINDING_TABLE][current_binding_key] = current_binding_row


def prepare_monster_binding(sprite_binding_edit):
    current_actor_id = sprite_binding_edit.current_metadata_path.split('/')[4]
    (current_clip_record,) = sprite_binding_edit.current_sheet_data['clips']
    current_action_name = current_clip_record['action']
    current_actor_context = (
        FIELD_ACTION_CONTEXT if current_action_name in FIELD_MOVEMENT_ACTIONS else BATTLE_ACTION_CONTEXT
    )
    current_profile_key = (current_actor_id,)
    if current_profile_key not in sprite_binding_edit.previous_database_tables[SPRITE_PROFILE_TABLE]:
        sprite_binding_edit.current_table_rows[SPRITE_PROFILE_TABLE][current_profile_key] = [
            current_actor_id,
            MONSTER_PROFILE_KIND,
            current_actor_id,
            current_clip_record['direction'],
            False,
            None,
        ]
    elif (
        sprite_binding_edit.previous_database_tables[SPRITE_PROFILE_TABLE][current_profile_key][1]
        != MONSTER_PROFILE_KIND
    ):
        raise LedgerMergeConflict('몬스터 프로필 ID 충돌')
    current_binding_key = (current_actor_id, current_actor_context, current_action_name)
    if current_binding_key not in sprite_binding_edit.current_bindings_table:
        sprite_binding_edit.current_table_rows[SPRITE_BINDING_TABLE][current_binding_key] = [
            *current_binding_key,
            *sprite_binding_edit.current_sheet_key,
            current_clip_record['clipId'],
            6 if current_actor_context == FIELD_ACTION_CONTEXT else None,
            decimal_sprite_value(
                sprite_binding_edit.current_sheet_data['frames'][0]['rect']['height'] * 0.75
            ),
            '1',
            None,
        ]


def replace_sheet_bindings(sprite_binding_edit):
    (previous_sheet_key,) = [
        current_record_key
        for current_record_key, current_sheet_record in sprite_binding_edit.previous_database_tables[
            SPRITE_SHEET_TABLE
        ].items()
        if current_sheet_record[4] == sprite_binding_edit.current_metadata_path
        and current_sheet_record[6] == sprite_binding_edit.current_delivery_record['before']
    ]
    if (
        sprite_binding_edit.previous_database_tables[SPRITE_SHEET_TABLE][previous_sheet_key][7]
        != sprite_binding_edit.current_delivery_record[PREVIOUS_SOURCE_HASH]
    ):
        raise LedgerMergeConflict('시트 출처 편집 충돌')
    if previous_sheet_key[0] != sprite_binding_edit.current_sheet_key[0]:
        raise LedgerMergeConflict('편집 대상 애니메이션 변경')
    for current_binding_key, previous_binding_row in sprite_binding_edit.current_bindings_table.items():
        if tuple(previous_binding_row[3:5]) != previous_sheet_key:
            continue
        current_binding_row = previous_binding_row.copy()
        current_binding_row[3:5] = sprite_binding_edit.current_sheet_key
        if sprite_binding_edit.current_delivery_record.get(FACE_ENEMY_LEFT):
            current_actor_id = current_binding_key[0]
            current_actor_profile = sprite_binding_edit.previous_database_tables[SPRITE_PROFILE_TABLE][
                (current_actor_id,)
            ].copy()
            (current_clip_record,) = sprite_binding_edit.current_sheet_data['clips']
            if (
                current_actor_profile[1] != MONSTER_PROFILE_KIND
                or current_actor_profile[3:5] != [RIGHT_FACING_DIRECTION, False]
                or current_binding_key != (current_actor_id, BATTLE_ACTION_CONTEXT, READY_ACTION_NAME)
                or previous_binding_row[5] != 'ready.down_right'
                or sprite_binding_edit.current_sheet_key[0] != f'monster.{current_actor_id}.ready'
                or current_clip_record['direction'] != LEFT_FACING_DIRECTION
                or current_clip_record['clipId'] != 'ready.down_left'
                or current_clip_record['action'] != READY_ACTION_NAME
                or any(
                    k[0] == current_actor_id and k != current_binding_key
                    for k in sprite_binding_edit.current_bindings_table
                )
            ):
                raise LedgerMergeConflict('단독 적 준비 시트 방향 보정 충돌')
            current_actor_profile[3] = current_clip_record['direction']
            sprite_binding_edit.current_table_rows[SPRITE_PROFILE_TABLE][(current_actor_id,)] = (
                current_actor_profile
            )
            current_binding_row[5] = current_clip_record['clipId']
        current_body_height = sprite_binding_edit.current_source_data.get('referenceBodyHeight')
        if sprite_binding_edit.current_metadata_path.startswith(SPRITE_ASSET_PREFIX):
            current_body_height = sprite_binding_edit.current_sheet_data['frames'][0]['rect']['height'] * 0.75
        if current_body_height:
            current_binding_row[7] = decimal_sprite_value(current_body_height)
        sprite_binding_edit.current_table_rows[SPRITE_BINDING_TABLE][current_binding_key] = (
            current_binding_row
        )


def apply_sprite_delivery(current_database_connection, current_delivery_data):
    current_delivery_record, current_table_rows, current_sheet_data, current_source_data = (
        current_delivery_data
    )
    if current_table_rows is None:
        return apply_effect_delivery(current_database_connection, current_delivery_record, current_sheet_data)
    previous_database_tables = {
        current_table_name: read_public_table(current_database_connection, current_table_name)
        if current_table_name.startswith('sprite_') or current_table_name == IMAGE_VERSION_TABLE
        else {}
        for current_table_name in PUBLIC_TABLE_LAYOUTS
    }
    (current_sheet_key,) = current_table_rows[SPRITE_SHEET_TABLE]
    current_existing_sheets = previous_database_tables[SPRITE_SHEET_TABLE]
    if current_sheet_key in current_existing_sheets:
        if (
            current_existing_sheets[current_sheet_key]
            != current_table_rows[SPRITE_SHEET_TABLE][current_sheet_key]
        ):
            raise LedgerMergeConflict('편집 버전 재사용')
        return
    sprite_binding_edit = SpriteBindingEdit(
        current_delivery_record,
        current_table_rows,
        current_sheet_data,
        current_source_data,
        previous_database_tables,
        current_sheet_key,
    )
    current_metadata_path = sprite_binding_edit.current_metadata_path
    if sprite_binding_edit.reconfirm_companion_sheet:
        validate_companion_reconfirmation(sprite_binding_edit)

    if current_delivery_record['before'] is not None and not sprite_binding_edit.reconfirm_companion_sheet:
        replace_sheet_bindings(sprite_binding_edit)
    elif current_metadata_path in PLAYER_ACTION_BY_PATH:
        prepare_player_binding(sprite_binding_edit, PLAYER_ACTION_BY_PATH[current_metadata_path])
    elif current_metadata_path.startswith(CHARACTER_ASSET_PREFIX):
        prepare_companion_binding(sprite_binding_edit)
    elif current_metadata_path.startswith(REGISTERED_MONSTER_PREFIX):
        prepare_monster_binding(sprite_binding_edit)
    else:
        raise ValueError('신규 시트 등록 경로 오류')
    apply_table_changes(
        current_database_connection,
        previous_database_tables,
        {
            current_table_name: previous_database_tables[current_table_name]
            | current_table_rows[current_table_name]
            for current_table_name in PUBLIC_TABLE_LAYOUTS
        },
    )


@contextmanager
def lock_registration_files(root):
    """편집기와 같은 순서로 잠그고 DB 접수부터 원장 교체까지 원본을 고정한다."""
    directory = resolve_ledger_path(root, LEDGER_LOCK_DIRECTORY)
    directory.mkdir(parents=True, exist_ok=True)
    with ExitStack() as locks:
        for name in REGISTRATION_LOCK_ORDER:
            stream = locks.enter_context(resolve_ledger_path(directory, name).open('a+b'))
            fcntl.flock(stream, fcntl.LOCK_EX)
        yield


def consume_sprite_delivery(current_connection_factory, current_repository_root):
    with lock_registration_files(current_repository_root):
        consume_locked_sprite_delivery(current_connection_factory, current_repository_root)


def apply_delivery_and_registrations(connection, root, delivery: VerifiedSpriteDelivery):
    """시트와 등록부를 호출자의 한 트랜잭션에서 갱신한다. 효과는 변경 전 참조를 먼저 확보한다."""
    from asset_service.registration_store import update_entries, reference_tables

    connection.execute('SELECT singleton FROM content.generations FOR UPDATE')
    connection.execute('SELECT singleton FROM content.ledger_sync_state WHERE singleton FOR UPDATE')
    previous_tables = reference_tables(connection) if delivery.sheet_rows is None else None
    apply_sprite_delivery(connection, delivery)
    update_entries(
        connection,
        delivery.record['previousRegistrations'],
        delivery.record['registrations'],
        root=root,
        previous_tables=previous_tables,
    )


def consume_locked_sprite_delivery(current_connection_factory, current_repository_root):
    """편집기 잠금을 유지한 상태에서 커밋한 요청만 지우고 교체된 요청은 다음 접수에 남긴다."""
    marker = resolve_ledger_path(current_repository_root, SPRITE_DELIVERY_PATH)
    if not marker.is_file():
        return
    raw = marker.read_bytes()
    delivery = parse_sprite_delivery(current_repository_root, raw)
    with current_connection_factory() as connection:
        connection.execute('SET TRANSACTION ISOLATION LEVEL SERIALIZABLE')
        apply_delivery_and_registrations(connection, current_repository_root, delivery)

    marker = resolve_ledger_path(current_repository_root, SPRITE_DELIVERY_PATH)
    if marker.is_file() and marker.read_bytes() == raw:
        marker.unlink()

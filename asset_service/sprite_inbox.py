"""편집기의 원자적 저장 완료 기록을 DB에서 한 번만 적용한다."""

from contextlib import contextmanager, ExitStack
import fcntl
import math
from typing import NamedTuple
from asset_service.sprite_row_columns import (
    SpriteProfileColumn,
    SpriteBindingColumn,
    SpriteSheetColumn,
    BINDING_SHEET_COLUMNS,
    PROFILE_DIRECTION_AND_RETIREMENT,
)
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
    ACTOR_TABLE_NAMES,
    COMPANION_ID_PATTERN,
    PUBLIC_TABLE_LAYOUTS,
    hash_ledger_bytes,
    is_ledger_digest,
    read_public_table,
    resolve_ledger_path,
)

from dataclasses import dataclass
from asset_service.registrations import (
    SPRITE_BINDING_TABLE,
    PLAYER_PROFILE_KIND,
    ANIMATION_DOCUMENT_SUFFIX,
    CHARACTER_ASSET_PREFIX,
    REGISTERED_MONSTER_PREFIX,
    SPRITE_METADATA_PREFIXES,
    sheet_actor_id,
    SPRITE_PROFILE_TABLE,
    SPRITE_SHEET_TABLE,
    PLAYER_PROFILE_IDENTIFIER,
    EFFECT_SPRITE_PREFIX,
    is_retired_registration,
    validate_entries,
)


MONSTER_BODY_HEIGHT_RATIO = 0.75
NEW_PLAYER_HEIGHT = 'newPlayerHeightPercent'
PLAYER_FIELD_FPS = 6
NEW_PROFILE_NAME = 'newProfileName'
REPLACEMENT_BINDING_FIELD = 'replaceBinding'
EXPECTED_BINDING_FIELD = 'expectedBinding'
CHARACTER_ANIMATION_TEMPLATE = 'character.{}.{}'
REFERENCE_BODY_HEIGHT = 'referenceBodyHeight'
FACE_ENEMY_LEFT = 'faceEnemyLeft'
RECONFIRM_COMPANION = 'reconfirmCompanion'
PREVIOUS_SOURCE_HASH = 'beforeSource'
EDIT_OPTION_PREFIXES = {
    FACE_ENEMY_LEFT: REGISTERED_MONSTER_PREFIX,
    RECONFIRM_COMPANION: CHARACTER_ASSET_PREFIX,
}
SPRITE_ASSET_PREFIX = 'assets/sprites/'
MONSTER_PROFILE_KIND = 'monster'
ADOPTED_SHEET_VERSION = 'main'
BATTLE_ACTION_CONTEXT = 'battle'
FIELD_ACTION_CONTEXT = 'field'
STORY_ACTION_CONTEXT = 'story'
IDLE_ACTION_NAME = 'idle'
WALK_ACTION_NAME = 'walk'
REST_ACTION_NAME = 'rest'
READY_ACTION_NAME = 'ready'
RIGHT_READY_CLIP = f'{READY_ACTION_NAME}.{RIGHT_FACING_DIRECTION}'
LEFT_READY_CLIP = f'{READY_ACTION_NAME}.{LEFT_FACING_DIRECTION}'
ATTACK_ACTION_NAME = 'attack'
HURT_ACTION_NAME = 'hurt'
ACTOR_ANIMATION_DIRECTORY = 'animations'
PLAYER_IDLE_PATH = (
    f'{CHARACTER_ASSET_PREFIX}{{}}/{ACTOR_ANIMATION_DIRECTORY}/{IDLE_ACTION_NAME}/'
    f'{IDLE_ACTION_NAME}-{ADOPTED_SHEET_VERSION}{ANIMATION_DOCUMENT_SUFFIX}'
)
PLAYER_BATTLE_ACTIONS = ('push-kick', 'heavy-slash', 'rising-slash', 'thrust', 'strong-strike', 'parry', HURT_ACTION_NAME)
PLAYER_ACTION_BY_PATH = {
    f'assets/characters/garam/animations/light-leather/{battle_action_name}/{battle_action_name}-main.animation.json': battle_action_name
    for battle_action_name in PLAYER_BATTLE_ACTIONS
}
COMPANION_BATTLE_ACTIONS = (READY_ACTION_NAME, ATTACK_ACTION_NAME, HURT_ACTION_NAME)
PLAYER_FIELD_LOOPS = {WALK_ACTION_NAME: True, REST_ACTION_NAME: False}
FIELD_MOVEMENT_ACTIONS = (IDLE_ACTION_NAME, WALK_ACTION_NAME)
COMPANION_SHEET_ACTIONS = FIELD_MOVEMENT_ACTIONS + (REST_ACTION_NAME,) + COMPANION_BATTLE_ACTIONS


@dataclass
class SpriteBindingEdit:
    """검토 시점의 원본과 새 연결을 함께 전달한다. 변경은 current_table_rows에만 모은다."""

    current_delivery_record: dict
    current_table_rows: dict
    current_sheet_data: dict
    current_source_data: dict
    previous_database_tables: dict
    current_sheet_key: tuple[str, str]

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
        or not path.startswith((*SPRITE_METADATA_PREFIXES, EFFECT_SPRITE_PREFIX))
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
    for option, prefix in EDIT_OPTION_PREFIXES.items():
        if option in record and not isinstance(record[option], bool):
            raise ValueError('편집 시트 옵션은 불리언이어야 합니다. ' + option)
        if record.get(option) and (record['before'] is None or not path.startswith(prefix)):
            raise ValueError('편집 시트 옵션 대상 오류 ' + option)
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
        or NEW_PROFILE_NAME in sprite_binding_edit.current_source_data
        or not sprite_binding_edit.current_delivery_record['before']
    ):
        raise ValueError('동료 재확정 경로 또는 버전 오류')
    resolve_previous_sheet_key(sprite_binding_edit)


def resolve_previous_sheet_key(edit: SpriteBindingEdit) -> tuple:
    """검수한 경로와 해시가 한 버전을 가리키고 출처와 애니메이션 ID가 유지될 때만 연결한다."""
    record = edit.current_delivery_record
    matches = [
        (key, row)
        for key, row in edit.previous_database_tables[SPRITE_SHEET_TABLE].items()
        if row[SpriteSheetColumn.METADATA_PATH] == edit.current_metadata_path
        and row[SpriteSheetColumn.METADATA_SHA256] == record['before']
    ]
    if len(matches) != 1:
        raise LedgerMergeConflict('이전 시트가 없거나 여러 버전이 일치합니다.')
    previous_key, previous_row = matches[0]
    if previous_row[SpriteSheetColumn.SOURCE_SHA256] != record[PREVIOUS_SOURCE_HASH]:
        raise LedgerMergeConflict('시트 출처 편집 충돌')
    if previous_key[0] != edit.current_sheet_key[0]:
        raise LedgerMergeConflict('편집 대상 애니메이션 변경')
    return previous_key


def character_body_height(edit: SpriteBindingEdit):
    height = edit.current_source_data.get(REFERENCE_BODY_HEIGHT)
    if (
        type(height) not in (int, float)
        or height <= 0
        or (isinstance(height, float) and not math.isfinite(height))
    ):
        raise ValueError('캐릭터 신체 기준 높이는 유한한 양수여야 합니다.')
    return decimal_sprite_value(height)


def monster_body_height(edit: SpriteBindingEdit):
    frame_height = edit.current_sheet_data['frames'][0]['rect']['height']
    return decimal_sprite_value(frame_height * MONSTER_BODY_HEIGHT_RATIO)


def prepare_player_binding(sprite_binding_edit, player_battle_action):
    current_binding_key = (PLAYER_PROFILE_IDENTIFIER, BATTLE_ACTION_CONTEXT, player_battle_action)
    current_actor_profile = sprite_binding_edit.previous_database_tables[SPRITE_PROFILE_TABLE].get(
        (PLAYER_PROFILE_IDENTIFIER,)
    )
    if (
        not current_actor_profile
        or current_actor_profile[SpriteProfileColumn.ACTOR_KIND] != PLAYER_PROFILE_KIND
        or current_actor_profile[PROFILE_DIRECTION_AND_RETIREMENT] != [RIGHT_FACING_DIRECTION, False]
        or sprite_binding_edit.current_source_data.get(REPLACEMENT_BINDING_FIELD) != list(current_binding_key)
        or sprite_binding_edit.current_source_data.get(EXPECTED_BINDING_FIELD, False) is not None
        or current_binding_key in sprite_binding_edit.current_bindings_table
        or sprite_binding_edit.reconfirm_companion_sheet
    ):
        raise LedgerMergeConflict(f'가람 {player_battle_action} 연결 충돌')
    (current_clip_record,) = sprite_binding_edit.current_sheet_data['clips']
    reference_body_height = character_body_height(sprite_binding_edit)
    if (
        sprite_binding_edit.current_sheet_key[0] != f'character.default.light-leather.{player_battle_action}'
        or sprite_binding_edit.current_sheet_data['version'] != ADOPTED_SHEET_VERSION
        or sprite_binding_edit.current_sheet_data['fps'] != 6
        or current_clip_record['action'] != player_battle_action
        or current_clip_record['direction'] != current_actor_profile[SpriteProfileColumn.ARTWORK_DIRECTION]
        or current_clip_record['clipId'] != f'{player_battle_action}.down_right'
        or current_clip_record['loop'] is not False
    ):
        raise ValueError(f'{player_battle_action} 시트의 동작 또는 신체 기준 오류')
    sprite_binding_edit.current_table_rows[SPRITE_BINDING_TABLE][current_binding_key] = [
        *current_binding_key,
        *sprite_binding_edit.current_sheet_key,
        current_clip_record['clipId'],
        6,
        reference_body_height,
        '1',
        None,
    ]


def valid_new_profile_name(name: object) -> bool:
    """첫 시트에서 한국어 동작 라벨을 만들 수 있는 표시명만 허용한다."""
    return (isinstance(name, str) and 1 <= len(name) <= 64
            and name.isprintable() and name.strip() == name
            and any('가' <= char <= '힣' for char in name))


def prepare_first_player_idle(edit: SpriteBindingEdit):
    """첫 야외 대기 시트에 한해 별도 플레이어를 만든다. 기존 프로필은 재사용하지 않는다."""
    source = edit.current_source_data
    actor_id = sheet_actor_id(edit.current_metadata_path, edit.current_sheet_key[0])
    key = (actor_id, FIELD_ACTION_CONTEXT, IDLE_ACTION_NAME)
    if (actor_id,) in edit.previous_database_tables[SPRITE_PROFILE_TABLE] or key in edit.current_bindings_table:
        raise LedgerMergeConflict('플레이어 프로필 또는 대기 동작이 이미 등록됐습니다.')
    name = source.get(NEW_PROFILE_NAME)
    height = source[NEW_PLAYER_HEIGHT]
    sheet = edit.current_sheet_data
    (clip,) = sheet['clips']
    if (
        not valid_new_profile_name(name)
        or type(height) is not int or not 0 < height <= 2147483647
        or source.get(REPLACEMENT_BINDING_FIELD) != list(key)
        or source.get(EXPECTED_BINDING_FIELD, False) is not None
        or edit.current_metadata_path != PLAYER_IDLE_PATH.format(actor_id)
        or sheet['animationId'] != CHARACTER_ANIMATION_TEMPLATE.format(actor_id, IDLE_ACTION_NAME)
        or sheet['version'] != ADOPTED_SHEET_VERSION or sheet.get('fps') != PLAYER_FIELD_FPS
        or clip['action'] != IDLE_ACTION_NAME or clip['direction'] != RIGHT_FACING_DIRECTION
        or clip['clipId'] != f'{IDLE_ACTION_NAME}.{RIGHT_FACING_DIRECTION}'
    ):
        raise ValueError('최초 플레이어 대기 시트의 프로필 또는 동작 오류')
    body_height = character_body_height(edit)
    edit.current_table_rows[SPRITE_PROFILE_TABLE][(actor_id,)] = [
        actor_id, PLAYER_PROFILE_KIND, name, RIGHT_FACING_DIRECTION, False, height,
    ]
    edit.current_table_rows[SPRITE_BINDING_TABLE][key] = [
        *key, *edit.current_sheet_key, clip['clipId'], PLAYER_FIELD_FPS, body_height, '1', None,
    ]


def prepare_player_field_action(edit: SpriteBindingEdit, actor_id: str, action: str) -> None:
    """이미 대기 중인 추가 플레이어에게 걷기 또는 단발 휴식을 연결한다. 기존 키와 대기는 유지한다."""
    key = (actor_id, FIELD_ACTION_CONTEXT, action)
    profile = edit.previous_database_tables[SPRITE_PROFILE_TABLE][(actor_id,)]
    source = edit.current_source_data
    sheet = edit.current_sheet_data
    (clip,) = sheet['clips']
    expected_path = (
        f'{CHARACTER_ASSET_PREFIX}{actor_id}/{ACTOR_ANIMATION_DIRECTORY}/{action}/'
        f'{action}-{ADOPTED_SHEET_VERSION}{ANIMATION_DOCUMENT_SUFFIX}'
    )
    if (
        actor_id == PLAYER_PROFILE_IDENTIFIER or key in edit.current_bindings_table
        or (actor_id, FIELD_ACTION_CONTEXT, IDLE_ACTION_NAME) not in edit.current_bindings_table
        or profile[PROFILE_DIRECTION_AND_RETIREMENT] != [RIGHT_FACING_DIRECTION, False]
        or source.get(REPLACEMENT_BINDING_FIELD) != list(key)
        or source.get(EXPECTED_BINDING_FIELD, False) is not None or NEW_PROFILE_NAME in source
    ):
        raise LedgerMergeConflict('플레이어 필드 동작 등록 기준이 변경되었습니다.')
    if (
        edit.current_metadata_path != expected_path
        or edit.current_sheet_key != (CHARACTER_ANIMATION_TEMPLATE.format(actor_id, action), ADOPTED_SHEET_VERSION)
        or sheet['fps'] != PLAYER_FIELD_FPS or clip['loop'] is not PLAYER_FIELD_LOOPS[action]
        or clip['action'] != action or clip['direction'] != RIGHT_FACING_DIRECTION
        or clip['clipId'] != f'{action}.{RIGHT_FACING_DIRECTION}'
    ):
        raise ValueError('플레이어 필드 동작 시트의 경로 또는 동작 오류')
    edit.current_table_rows[SPRITE_BINDING_TABLE][key] = [
        *key, *edit.current_sheet_key, clip['clipId'], PLAYER_FIELD_FPS, character_body_height(edit), '1', None,
    ]


def read_companion_target(sprite_binding_edit: SpriteBindingEdit) -> tuple[str, str]:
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
    return current_actor_id, metadata_path_parts[4]


def prepare_companion_profile(
    sprite_binding_edit: SpriteBindingEdit, current_actor_id: str, requested_action_name: str
) -> None:
    """첫 대기 동작만 신규 프로필을 준비할 수 있다. 기존 프로필의 신장은 유지한다."""
    current_profile_row = sprite_binding_edit.previous_database_tables[SPRITE_PROFILE_TABLE].get(
        (current_actor_id,)
    )
    creating_new_profile = NEW_PROFILE_NAME in sprite_binding_edit.current_source_data
    if creating_new_profile:
        companion_display_name = sprite_binding_edit.current_source_data[NEW_PROFILE_NAME]
        if current_profile_row is not None:
            raise LedgerMergeConflict('동료 프로필 ID 충돌')
        if (
            requested_action_name != IDLE_ACTION_NAME
            or sprite_binding_edit.current_source_data.get(EXPECTED_BINDING_FIELD) is not None
            or not valid_new_profile_name(companion_display_name)
        ):
            raise ValueError('최초 동료 대기 프로필 오류')
        # 첫 대기 원화가 왼쪽을 향하는 경우에도 등록본을 반전하지 않는다.
        (idle_clip,) = sprite_binding_edit.current_sheet_data['clips']
        artwork_direction = idle_clip.get('direction', RIGHT_FACING_DIRECTION)
        if artwork_direction not in (LEFT_FACING_DIRECTION, RIGHT_FACING_DIRECTION):
            raise ValueError('동료 최초 대기 시트는 앞 사선이어야 합니다.')
        current_profile_row = [
            current_actor_id,
            COMPANION_PROFILE_KIND,
            companion_display_name,
            artwork_direction,
            False,
            100,
        ]
        sprite_binding_edit.current_table_rows[SPRITE_PROFILE_TABLE][(current_actor_id,)] = current_profile_row
    if not current_profile_row or current_profile_row[SpriteProfileColumn.ACTOR_KIND] != COMPANION_PROFILE_KIND:
        raise ValueError('등록된 동료 프로필을 확인할 수 없습니다.')
    if current_profile_row[SpriteProfileColumn.RETIRED] is not False:
        raise ValueError('퇴역한 동료의 동작은 변경할 수 없습니다.')


def prepare_companion_binding(sprite_binding_edit: SpriteBindingEdit) -> None:
    """프로필과 연결 행을 같은 변경 묶음에 준비한다. 검증이 실패하면 호출자가 묶음을 버린다."""
    current_actor_id, requested_action_name = read_companion_target(sprite_binding_edit)
    prepare_companion_profile(sprite_binding_edit, current_actor_id, requested_action_name)
    (current_clip_record,) = sprite_binding_edit.current_sheet_data['clips']
    current_action_name = current_clip_record['action']
    if (
        current_action_name != requested_action_name
        or sprite_binding_edit.current_sheet_key[0] != CHARACTER_ANIMATION_TEMPLATE.format(current_actor_id, current_action_name)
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
        existing_binding_key[0] == current_actor_id for existing_binding_key in sprite_binding_edit.current_bindings_table
    ):
        raise ValueError('동료 최초 등록은 대기 시트가 필요합니다.')
    if sprite_binding_edit.current_source_data.get(REPLACEMENT_BINDING_FIELD) != list(current_binding_key):
        raise ValueError('교체할 동료 동작 바인딩을 명시해야 합니다.')
    # 최초 대기·걷기·공격은 기존 바인딩이 없음을 명시적으로 검토한 경우에만 허용한다.
    if EXPECTED_BINDING_FIELD not in sprite_binding_edit.current_source_data:
        raise ValueError('검토한 동료 바인딩 정보(expectedBinding)가 필요합니다.')
    if sprite_binding_edit.current_source_data[EXPECTED_BINDING_FIELD] != previous_binding_row:
        raise LedgerMergeConflict('검토한 동료 동작 바인딩이 변경됐습니다.')
    current_body_height = character_body_height(sprite_binding_edit)
    if previous_binding_row:
        current_binding_row = previous_binding_row.copy()
        current_binding_row[BINDING_SHEET_COLUMNS] = sprite_binding_edit.current_sheet_key
        current_binding_row[SpriteBindingColumn.CLIP_ID] = current_clip_record['clipId']
        current_binding_row[SpriteBindingColumn.PLAYBACK_FPS] = 6
        current_binding_row[SpriteBindingColumn.BODY_HEIGHT] = current_body_height
        current_binding_row[SpriteBindingColumn.FIXED_FRAME_INDEX] = None
    else:
        current_binding_row = [
            *current_binding_key,
            *sprite_binding_edit.current_sheet_key,
            current_clip_record['clipId'],
            6,
            current_body_height,
            '1',
            None,
        ]
    sprite_binding_edit.current_table_rows[SPRITE_BINDING_TABLE][current_binding_key] = current_binding_row


def prepare_monster_binding(sprite_binding_edit):
    current_actor_id = sheet_actor_id(
        sprite_binding_edit.current_metadata_path, sprite_binding_edit.current_sheet_key[0]
    )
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
        sprite_binding_edit.previous_database_tables[SPRITE_PROFILE_TABLE][current_profile_key][SpriteProfileColumn.ACTOR_KIND]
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
            monster_body_height(sprite_binding_edit),
            '1',
            None,
        ]


def prepare_enemy_ready_mirror(edit: SpriteBindingEdit, bindings):
    """편집 중 연결이 바뀌면 프로필과 클립을 모두 그대로 둔다."""
    clips = edit.current_sheet_data['clips']
    if len(bindings) != 1 or len(clips) != 1:
        raise LedgerMergeConflict('단독 적 준비 시트 방향 보정 충돌')
    binding_key, binding = bindings[0]
    actor_id = binding_key[0]
    profile_key = (actor_id,)
    profile = edit.previous_database_tables[SPRITE_PROFILE_TABLE].get(profile_key)
    clip = clips[0]
    if (
        not profile
        or profile[SpriteProfileColumn.ACTOR_KIND] != MONSTER_PROFILE_KIND
        or profile[PROFILE_DIRECTION_AND_RETIREMENT] != [RIGHT_FACING_DIRECTION, False]
        or binding_key != (actor_id, BATTLE_ACTION_CONTEXT, READY_ACTION_NAME)
        or binding[SpriteBindingColumn.CLIP_ID] != RIGHT_READY_CLIP
        or edit.current_sheet_key[0] != f'monster.{actor_id}.{READY_ACTION_NAME}'
        or clip['direction'] != LEFT_FACING_DIRECTION
        or edit.current_sheet_data.get('markers')
        or clip.get('nextClipId')
        or clip['clipId'] != LEFT_READY_CLIP
        or clip['action'] != READY_ACTION_NAME
        or any(key[0] == actor_id and key != binding_key for key in edit.current_bindings_table)
    ):
        raise LedgerMergeConflict('단독 적 준비 시트 방향 보정 충돌')
    updated_profile = profile.copy()
    updated_profile[SpriteProfileColumn.ARTWORK_DIRECTION] = LEFT_FACING_DIRECTION
    edit.current_table_rows[SPRITE_PROFILE_TABLE][profile_key] = updated_profile


def replace_sheet_bindings(sprite_binding_edit: SpriteBindingEdit) -> None:
    previous_sheet_key = resolve_previous_sheet_key(sprite_binding_edit)
    bindings = [
        (key, row)
        for key, row in sprite_binding_edit.current_bindings_table.items()
        if tuple(row[BINDING_SHEET_COLUMNS]) == previous_sheet_key
    ]
    mirror = sprite_binding_edit.current_delivery_record.get(FACE_ENEMY_LEFT)
    if mirror:
        prepare_enemy_ready_mirror(sprite_binding_edit, bindings)
    if not bindings:
        return
    body_height = None
    if sprite_binding_edit.current_metadata_path.startswith(SPRITE_ASSET_PREFIX):
        body_height = monster_body_height(sprite_binding_edit)
    elif sprite_binding_edit.current_source_data.get(REFERENCE_BODY_HEIGHT) is not None:
        body_height = character_body_height(sprite_binding_edit)
    for current_binding_key, previous_binding_row in bindings:
        current_binding_row = previous_binding_row.copy()
        current_binding_row[BINDING_SHEET_COLUMNS] = sprite_binding_edit.current_sheet_key
        if mirror:
            current_binding_row[SpriteBindingColumn.CLIP_ID] = LEFT_READY_CLIP
        if body_height is not None:
            current_binding_row[SpriteBindingColumn.BODY_HEIGHT] = body_height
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
        if current_table_name in ACTOR_TABLE_NAMES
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
    elif NEW_PLAYER_HEIGHT in current_source_data:
        prepare_first_player_idle(sprite_binding_edit)
    elif current_metadata_path in PLAYER_ACTION_BY_PATH:
        prepare_player_binding(sprite_binding_edit, PLAYER_ACTION_BY_PATH[current_metadata_path])
    elif current_metadata_path.startswith(CHARACTER_ASSET_PREFIX):
        actor_id, action = read_companion_target(sprite_binding_edit)
        profile = previous_database_tables[SPRITE_PROFILE_TABLE].get((actor_id,))
        if action in PLAYER_FIELD_LOOPS and profile and profile[SpriteProfileColumn.ACTOR_KIND] == PLAYER_PROFILE_KIND:
            prepare_player_field_action(sprite_binding_edit, actor_id, action)
        else:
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

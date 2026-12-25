"""시트 좌표와 출처 정보를 캐릭터 원장의 불변 버전으로 분해한다."""

from collections import defaultdict
from decimal import Decimal
from asset_service.asset_edit_contracts import REGISTERED_ASSET_PREFIX
from asset_service.animation_projection import (
    IMAGE_VERSION_TABLE,
    SPRITE_SHEET_TABLE,
    sheet_history_versions,
    SPRITE_FRAME_TABLE,
    SPRITE_CLIP_TABLE,
    CLIP_FRAME_TABLE,
    SPRITE_MARKER_TABLE,
)
from asset_service.table_ledger import (
    PUBLIC_TABLE_LAYOUTS,
    normalize_table_value,
    hash_ledger_bytes,
    encode_ledger_value,
)


COMPANION_PROFILE_KIND = 'companion'
RIGHT_FACING_DIRECTION = 'down_right'
LEFT_FACING_DIRECTION = 'down_left'
SPRITE_CLIP_DIRECTIONS = (RIGHT_FACING_DIRECTION, LEFT_FACING_DIRECTION, 'up_left', 'up_right')
SPRITE_MARKER_TYPES = ('hit', 'hurtStart')
FRAME_AXIS_FIELDS = (('x', 'width'), ('y', 'height'))
MAXIMUM_SHEET_FPS = 1000
MAXIMUM_FRAME_MILLISECONDS = 2147483647


def decimal_sprite_value(current_numeric_value):
    if type(current_numeric_value) not in (int, float):
        raise ValueError('스프라이트 좌표 또는 배율은 숫자여야 합니다.')
    return normalize_table_value(Decimal(str(current_numeric_value)))


def insert_sprite_record(current_table_rows, current_table_name, current_row_values):
    current_record_key = tuple(current_row_values[: PUBLIC_TABLE_LAYOUTS[current_table_name][0]])
    if (
        current_table_rows[current_table_name].setdefault(current_record_key, current_row_values)
        != current_row_values
    ):
        raise ValueError(f'스프라이트 등록 키 중복 {current_table_name} {current_record_key}')


def validate_sprite_geometry(sheet_size, frame_rect):
    for axis, dimension in FRAME_AXIS_FIELDS:
        offset = frame_rect.get(axis)
        length = frame_rect.get(dimension)
        limit = sheet_size.get(dimension)
        if (
            type(offset) is not int
            or offset < 0
            or type(length) is not int
            or length <= 0
            or type(limit) is not int
            or offset + length > limit
        ):
            raise ValueError('스프라이트 프레임이 시트 범위를 벗어났습니다.')


def validate_sheet_records(records, required_fields, label):
    if not isinstance(records, list):
        raise ValueError(f'{label} 목록 오류')
    for index, record in enumerate(records):
        if not isinstance(record, dict) or not required_fields <= record.keys():
            raise ValueError(f'{label} 필수 필드 오류 (인덱스 {index})')


def validate_sheet_structure(sheet_data):
    if (
        not isinstance(sheet_data, dict)
        or not {'animationId', 'version', 'sheet', 'frames', 'clips'} <= sheet_data.keys()
    ):
        raise ValueError('시트 필수 필드 오류')
    if any(not isinstance(sheet_data[field], str) for field in ('animationId', 'version')):
        raise ValueError('시트 ID 또는 버전 오류')
    size = sheet_data['sheet']
    if not isinstance(size, dict) or any(
        type(size.get(axis)) is not int or size[axis] <= 0 for axis in ('width', 'height')
    ):
        raise ValueError('시트 크기 오류')
    validate_sheet_records(sheet_data['frames'], {'frameId', 'rect', 'anchor'}, '시트 프레임')
    for frame in sheet_data['frames']:
        anchor = frame['anchor']
        if (
            not isinstance(frame['rect'], dict)
            or not isinstance(anchor, dict)
            or not {'x', 'y'} <= anchor.keys()
        ):
            raise ValueError('시트 프레임 영역 또는 앵커 오류')
    validate_sheet_records(
        sheet_data['clips'], {'clipId', 'action', 'direction', 'loop', 'nextClipId', 'frames'}, '클립'
    )
    for clip in sheet_data['clips']:
        validate_sheet_records(clip['frames'], {'frameId', 'durationMs'}, '클립 프레임')
    validate_sheet_records(sheet_data.get('markers', []), {'clipId', 'frameIndex', 'type'}, '마커')


def index_sheet_clips(clips):
    # 다음 클립은 뒤에 선언될 수 있으므로 전체 길이를 먼저 수집한다.
    lengths = {}
    action_directions = set()
    for clip in clips:
        clip_id = clip['clipId']
        action = clip['action']
        direction = clip['direction']
        if not isinstance(clip_id, str) or clip_id in lengths:
            raise ValueError('시트 클립 ID 오류')
        if (
            not isinstance(action, str)
            or direction not in SPRITE_CLIP_DIRECTIONS
            or type(clip['loop']) is not bool
        ):
            raise ValueError('클립 동작·방향·반복 설정 오류')
        if (action, direction) in action_directions:
            raise ValueError('클립 동작·방향 중복')
        action_directions.add((action, direction))
        lengths[clip_id] = len(clip['frames'])
    return lengths


def validate_sheet_playback(sheet_data):
    fps = sheet_data.get('fps')
    if fps is not None and (type(fps) is not int or not 1 <= fps <= MAXIMUM_SHEET_FPS):
        raise ValueError('시트 FPS는 1~1000 정수여야 합니다.')
    if any(not isinstance(frame['frameId'], str) for frame in sheet_data['frames']):
        raise ValueError('시트 프레임 ID 오류')
    frame_ids = {frame['frameId'] for frame in sheet_data['frames']}
    clip_lengths = index_sheet_clips(sheet_data['clips'])
    for clip in sheet_data['clips']:
        next_clip = clip['nextClipId']
        if next_clip is not None and (
            clip['loop'] or not isinstance(next_clip, str) or next_clip not in clip_lengths
        ):
            raise ValueError('다음 클립 참조 오류')
        for frame in clip['frames']:
            if not isinstance(frame.get('frameId'), str) or frame['frameId'] not in frame_ids:
                raise ValueError('클립 프레임 참조 오류')
            duration = frame.get('durationMs')
            if type(duration) is not int or not 1 <= duration <= MAXIMUM_FRAME_MILLISECONDS:
                raise ValueError('프레임 재생 시간은 양의 정수 밀리초여야 합니다.')
    for marker in sheet_data.get('markers', []):
        if marker['type'] not in SPRITE_MARKER_TYPES:
            raise ValueError('지원하지 않는 마커 종류')
        index = marker['frameIndex']
        clip_id = marker.get('clipId')
        if (
            not isinstance(clip_id, str)
            or type(index) is not int
            or not 0 <= index < clip_lengths.get(clip_id, 0)
        ):
            raise ValueError('마커의 클립 프레임 참조 오류')


def split_sprite_sheet(current_table_rows, current_sheet_data, current_registry_entries):
    """시트 하나를 검증하고 병합한다. 분해 오류나 기존 키 충돌 시 호출자의 행을 그대로 둔다."""
    validate_sheet_structure(current_sheet_data)
    validate_sheet_playback(current_sheet_data)
    pending_rows = defaultdict(dict)
    sheet_key = stage_sheet_versions(pending_rows, current_sheet_data, current_registry_entries)
    stage_sprite_frames(pending_rows, current_sheet_data, sheet_key)
    stage_clip_sequences(pending_rows, current_sheet_data, sheet_key)
    merge_sprite_rows(current_table_rows, pending_rows)


def merge_sprite_rows(current_table_rows, pending_rows):
    # 같은 키와 내용은 이미 반영한 시트다. 마지막 테이블까지 대조한 뒤 누락 행만 추가한다.
    for table_name, rows in pending_rows.items():
        existing_rows = current_table_rows[table_name]
        for key, row in rows.items():
            if key in existing_rows and existing_rows[key] != row:
                raise ValueError(f'스프라이트 등록 키 중복 {table_name} {key}')
    for table_name, rows in pending_rows.items():
        for key, row in rows.items():
            current_table_rows[table_name].setdefault(key, row)


def stage_sheet_versions(current_table_rows, current_sheet_data, current_registry_entries):
    current_image_entry, current_metadata_entry, current_source_entry = current_registry_entries
    current_sheet_key = [current_sheet_data['animationId'], current_sheet_data['version']]
    current_image_key = [current_image_entry['managementId'], current_image_entry['version']]
    if 'historyId' in current_sheet_data or 'sheetHistoryId' in current_source_entry:
        from asset_service.registrations import image_history_key

        history = current_sheet_data.get('historyId')
        sheet_version, image_version = sheet_history_versions(current_sheet_key[1], history)
        if current_source_entry.get('sheetHistoryId') != history:
            raise ValueError('시트 이력과 확정본 불일치')
        # 원장 재검증은 내부 키를 제공하고 편집기 전달은 공개 등록 쌍을 제공한다.
        if 'source' in current_image_entry:
            if any(
                entry['version'] != current_sheet_key[1] or entry['source'].get('sheetHistoryId') != history
                for entry in (current_image_entry, current_metadata_entry)
            ):
                raise ValueError('등록 쌍 이력 불일치')
            current_image_key = list(image_history_key(current_image_key, current_image_entry['source']))
        if current_image_key[1] != image_version:
            raise ValueError('이미지 이력 불일치')
        current_sheet_key[1] = sheet_version
    current_image_path = current_image_entry['path']
    current_sheet_size = current_sheet_data['sheet']
    insert_sprite_record(
        current_table_rows,
        IMAGE_VERSION_TABLE,
        current_image_key
        + [
            current_image_path,
            current_image_entry['sha256'],
            current_sheet_size['width'],
            current_sheet_size['height'],
            REGISTERED_ASSET_PREFIX + current_image_path,
        ],
    )
    insert_sprite_record(
        current_table_rows,
        SPRITE_SHEET_TABLE,
        current_sheet_key
        + current_image_key
        + [
            current_metadata_entry['path'],
            current_source_entry,
            current_metadata_entry['sha256'],
            hash_ledger_bytes(encode_ledger_value(current_source_entry)),
            current_sheet_data.get('fps'),
            'markers' in current_sheet_data,
        ],
    )
    return current_sheet_key


def stage_sprite_frames(current_table_rows, current_sheet_data, current_sheet_key):
    current_sheet_size = current_sheet_data['sheet']
    for current_frame_index, current_frame_record in enumerate(current_sheet_data['frames']):
        current_frame_rect = current_frame_record['rect']
        validate_sprite_geometry(current_sheet_size, current_frame_rect)
        insert_sprite_record(
            current_table_rows,
            SPRITE_FRAME_TABLE,
            current_sheet_key
            + [
                current_frame_record['frameId'],
                current_frame_index,
                current_frame_rect['x'],
                current_frame_rect['y'],
                current_frame_rect['width'],
                current_frame_rect['height'],
                decimal_sprite_value(current_frame_record['anchor']['x']),
                decimal_sprite_value(current_frame_record['anchor']['y']),
            ],
        )


def stage_clip_sequences(current_table_rows, current_sheet_data, current_sheet_key):
    for current_clip_index, current_clip_record in enumerate(current_sheet_data['clips']):
        current_clip_key = current_sheet_key + [current_clip_record['clipId']]
        insert_sprite_record(
            current_table_rows,
            SPRITE_CLIP_TABLE,
            current_clip_key
            + [
                current_clip_index,
                current_clip_record['action'],
                current_clip_record['direction'],
                current_clip_record['loop'],
                current_clip_record['nextClipId'],
            ],
        )
        for current_frame_index, current_frame_record in enumerate(current_clip_record['frames']):
            insert_sprite_record(
                current_table_rows,
                CLIP_FRAME_TABLE,
                current_clip_key
                + [current_frame_index, current_frame_record['frameId'], current_frame_record['durationMs']],
            )
    for current_marker_index, current_marker_record in enumerate(current_sheet_data.get('markers', [])):
        insert_sprite_record(
            current_table_rows,
            SPRITE_MARKER_TABLE,
            current_sheet_key
            + [
                current_marker_record['clipId'],
                current_marker_record['frameIndex'],
                current_marker_record['type'],
                current_marker_index,
            ],
        )

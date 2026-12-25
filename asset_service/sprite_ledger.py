"""시트 좌표와 출처 정보를 캐릭터 원장의 불변 버전으로 분해한다."""

from decimal import Decimal
from asset_service.table_ledger import (
    PUBLIC_TABLE_LAYOUTS,
    normalize_table_value,
    hash_ledger_bytes,
    encode_ledger_value,
)


COMPANION_PROFILE_KIND = 'companion'
RIGHT_FACING_DIRECTION = 'down_right'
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


def validate_sheet_playback(sheet_data):
    fps = sheet_data.get('fps')
    if fps is not None and (type(fps) is not int or not 1 <= fps <= MAXIMUM_SHEET_FPS):
        raise ValueError('시트 FPS는 1~1000 정수여야 합니다.')
    for clip in sheet_data['clips']:
        for frame in clip['frames']:
            duration = frame.get('durationMs')
            if type(duration) is not int or not 1 <= duration <= MAXIMUM_FRAME_MILLISECONDS:
                raise ValueError('프레임 재생 시간은 양의 정수 밀리초여야 합니다.')


def split_sprite_sheet(current_table_rows, current_sheet_data, current_registry_entries):
    validate_sheet_playback(current_sheet_data)
    current_image_entry, current_metadata_entry, current_source_entry = current_registry_entries
    current_sheet_key = [current_sheet_data['animationId'], current_sheet_data['version']]
    current_image_key = [current_image_entry['managementId'], current_image_entry['version']]
    if 'historyId' in current_sheet_data or 'sheetHistoryId' in current_source_entry:
        from asset_service.registrations import image_history_key

        history = current_sheet_data.get('historyId')
        if (
            not history
            or current_sheet_key[1] not in ('main', 'v1')
            or current_source_entry.get('sheetHistoryId') != history
        ):
            raise ValueError('시트 이력과 확정본 불일치')
        # 원장 재검증은 내부 키를 제공하고 편집기 전달은 공개 등록 쌍을 제공한다.
        if 'source' in current_image_entry:
            if any(
                entry['version'] != current_sheet_key[1] or entry['source'].get('sheetHistoryId') != history
                for entry in (current_image_entry, current_metadata_entry)
            ):
                raise ValueError('등록 쌍 이력 불일치')
            current_image_key = list(image_history_key(current_image_key, current_image_entry['source']))
        if current_image_key[1] != current_sheet_key[1] + '-edit-' + history:
            raise ValueError('이미지 이력 불일치')
        current_sheet_key[1] = current_sheet_key[1] + '.edit-' + history
    current_image_path = current_image_entry['path']
    current_sheet_size = current_sheet_data['sheet']
    insert_sprite_record(
        current_table_rows,
        'image_versions',
        current_image_key
        + [
            current_image_path,
            current_image_entry['sha256'],
            current_sheet_size['width'],
            current_sheet_size['height'],
            '/registered-assets/' + current_image_path,
        ],
    )
    insert_sprite_record(
        current_table_rows,
        'sprite_sheet_versions',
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
    for current_frame_index, current_frame_record in enumerate(current_sheet_data['frames']):
        current_frame_rect = current_frame_record['rect']
        validate_sprite_geometry(current_sheet_size, current_frame_rect)
        insert_sprite_record(
            current_table_rows,
            'sprite_frames',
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
    for current_clip_index, current_clip_record in enumerate(current_sheet_data['clips']):
        current_clip_key = current_sheet_key + [current_clip_record['clipId']]
        insert_sprite_record(
            current_table_rows,
            'sprite_clips',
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
                'sprite_clip_frames',
                current_clip_key
                + [current_frame_index, current_frame_record['frameId'], current_frame_record['durationMs']],
            )
    for current_marker_index, current_marker_record in enumerate(current_sheet_data.get('markers', [])):
        insert_sprite_record(
            current_table_rows,
            'sprite_markers',
            current_sheet_key
            + [
                current_marker_record['clipId'],
                current_marker_record['frameIndex'],
                current_marker_record['type'],
                current_marker_index,
            ],
        )

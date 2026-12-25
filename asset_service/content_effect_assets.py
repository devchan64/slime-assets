"""빌보드 점유·그림자 속성과 분리된 전용 애니메이션 이펙트 원장."""

from dataclasses import dataclass
from uuid import UUID
import hashlib
import json
from pathlib import PurePosixPath
import re

from psycopg.types.json import Jsonb
from asset_service.content_asset_store import ContentRevisionConflict
from asset_service.registrations import EFFECT_SPRITE_PREFIX
from asset_service.asset_edit_contracts import MANAGEMENT_GATEWAY_EDITOR, PENDING_SNAPSHOT_STATE


EFFECT_SIZE_FIELDS = ('columns', 'rows', 'frames')
ALIGNMENT_LINK_FIELDS = ('texture', 'key')
BILLBOARD_GLOW_RENDERER = 'billboard-glow'
WAYPOINT_ANIMATION_RENDERER = 'waypoint-animation'
ALIGNED_EFFECT_RENDERERS = ('swarm', BILLBOARD_GLOW_RENDERER, 'fog')
UNALIGNED_EFFECT_RENDERERS = ('safe-barrier-aura', WAYPOINT_ANIMATION_RENDERER)
SUPPORTED_EFFECT_RENDERERS = ALIGNED_EFFECT_RENDERERS + UNALIGNED_EFFECT_RENDERERS
WAYPOINT_SHEET_DIMENSIONS = (4, 2, 8)
ALIGNED_SHEET_DIMENSIONS = (4, 2, 8)


def validate_effect_document(current_effect_record):
    """시드와 신규 편집이 공유하는 필드, 원본 경로, 시트 규격을 검사한다."""
    current_required_fields = {'id', 'name', 'image', 'renderer', 'columns', 'rows', 'frames'}
    if (
        not isinstance(current_effect_record, dict)
        or not current_required_fields <= set(current_effect_record)
        or set(current_effect_record) - current_required_fields - {'animation', 'animationData', 'alignment'}
    ):
        raise ValueError('이펙트 필드 오류')
    current_asset_identifier = current_effect_record['id']
    if not isinstance(current_asset_identifier, str) or not current_asset_identifier:
        raise ValueError('이펙트 ID 중복·형식 오류')
    for current_path_field in ('image', 'animation'):
        if current_path_field in current_effect_record:
            current_path_value = current_effect_record[current_path_field]
            if (
                not isinstance(current_path_value, str)
                or not current_path_value.startswith(EFFECT_SPRITE_PREFIX)
                or '\\' in current_path_value
                or '..' in current_path_value.split('/')
                or str(PurePosixPath(current_path_value)) != current_path_value
            ):
                raise ValueError('이펙트 원본 경로 오류')
    if (
        any(
            type(current_effect_record[current_size_field]) is not int
            or current_effect_record[current_size_field] < 1
            for current_size_field in EFFECT_SIZE_FIELDS
        )
        or current_effect_record['frames'] > current_effect_record['columns'] * current_effect_record['rows']
    ):
        raise ValueError('이펙트 프레임 규격 오류')
    if 'alignment' in current_effect_record:
        if (
            current_effect_record['columns'],
            current_effect_record['rows'],
            current_effect_record['frames'],
        ) != ALIGNED_SHEET_DIMENSIONS:
            raise ValueError('빌보드 발광 정렬은 4×2, 8프레임 시트입니다.')
        validate_effect_alignment_values(current_effect_record['alignment'], current_effect_record['frames'])


def index_effect_records(current_effect_records):
    if not isinstance(current_effect_records, list):
        raise ValueError('이펙트 시드는 목록이어야 합니다.')
    effects = {}
    for current_effect_record in current_effect_records:
        validate_effect_document(current_effect_record)
        identifier = current_effect_record['id']
        if identifier in effects:
            raise ValueError('이펙트 ID 중복·형식 오류')
        effects[identifier] = current_effect_record
    return effects


def read_existing_effects(connection, identifiers):
    if not identifiers:
        return {}
    rows = connection.execute(
        'SELECT asset_id,document FROM content.effect_assets WHERE asset_id=ANY(%s)', (list(identifiers),)
    ).fetchall()
    return {row['asset_id']: row['document'] for row in rows}


def insert_effect_record(connection, document):
    connection.execute(
        'INSERT INTO content.effect_assets(asset_id,document) VALUES(%s,%s)',
        (document['id'], Jsonb(document)),
    )


def seed_effect_asset_records(current_database_connection, current_effect_records):
    """전체 입력과 기존 문서가 일치하는지 확인한 뒤 누락된 이펙트만 추가한다."""
    effects = index_effect_records(current_effect_records)
    existing = read_existing_effects(current_database_connection, effects.keys())
    if any(effects[key] != document for key, document in existing.items()):
        raise ValueError('기존 이펙트 원장과 시드가 다릅니다.')
    for identifier, document in effects.items():
        if identifier not in existing:
            insert_effect_record(current_database_connection, document)


def is_unit_interval_value(value) -> bool:
    return type(value) in (int, float) and 0 <= value <= 1


def validate_effect_alignment_values(current_alignment_values, current_frame_count):

    if not isinstance(current_alignment_values, dict) or set(current_alignment_values) != {
        'texture',
        'key',
        'alpha',
        'target',
        'frames',
    }:
        raise ValueError('발광 정렬 필드 오류')
    for current_field_name in ALIGNMENT_LINK_FIELDS:
        if not isinstance(current_alignment_values[current_field_name], str) or not re.fullmatch(
            r'[a-z][a-z0-9-]{0,95}', current_alignment_values[current_field_name]
        ):
            raise ValueError('발광 연결 식별자 오류')
    if not is_unit_interval_value(current_alignment_values['alpha']):
        raise ValueError('발광 밝기는 0~1입니다.')
    if (
        not isinstance(current_alignment_values['frames'], list)
        or len(current_alignment_values['frames']) != current_frame_count
    ):
        raise ValueError('발광 프레임 수가 일치하지 않습니다.')
    for current_rectangle_values in [current_alignment_values['target'], *current_alignment_values['frames']]:
        if (
            not isinstance(current_rectangle_values, list)
            or len(current_rectangle_values) != 4
            or not all(is_unit_interval_value(value) for value in current_rectangle_values)
        ):
            raise ValueError('정렬 사각형은 0~1의 좌·상·우·하 좌표입니다.')
        if (
            current_rectangle_values[0] >= current_rectangle_values[2]
            or current_rectangle_values[1] >= current_rectangle_values[3]
        ):
            raise ValueError('정렬 사각형의 폭·높이는 양수여야 합니다.')
    return current_alignment_values


def hash_effect_asset_document(current_effect_document):

    return hashlib.sha256(
        json.dumps(current_effect_document, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    ).hexdigest()


def validate_new_effect_asset(current_effect_record):
    """신규 원장에 기록할 렌더러별 계약을 확인한다."""

    validate_effect_document(current_effect_record)
    if not isinstance(current_effect_record['id'], str) or not re.fullmatch(
        r'[a-z][a-z0-9-]{0,95}', current_effect_record['id']
    ):
        raise ValueError('이펙트 ID 오류')
    if (
        not isinstance(current_effect_record['name'], str)
        or not 1 <= len(current_effect_record['name']) <= 200
    ):
        raise ValueError('이펙트 이름 오류')
    current_renderer_name = current_effect_record['renderer']
    if current_renderer_name not in SUPPORTED_EFFECT_RENDERERS:
        raise ValueError('지원하지 않는 이펙트 렌더러입니다.')
    if any(current_effect_record[field] > 256 for field in EFFECT_SIZE_FIELDS):
        raise ValueError('이펙트 프레임 규격 오류')
    if current_renderer_name in ALIGNED_EFFECT_RENDERERS and 'alignment' not in current_effect_record:
        raise ValueError('이 렌더러에는 발광 정렬이 필요합니다.')
    if 'animationData' in current_effect_record:
        data = current_effect_record['animationData']
        if (
            current_renderer_name != WAYPOINT_ANIMATION_RENDERER
            or not isinstance(data, dict)
            or not isinstance(data.get('frames'), list)
            or len(data['frames']) != current_effect_record['frames']
        ):
            raise ValueError('이펙트 애니메이션 데이터 오류')
    if current_renderer_name != WAYPOINT_ANIMATION_RENDERER and 'animation' in current_effect_record:
        raise ValueError('애니메이션 원본은 웨이포인트에만 사용할 수 있습니다.')
    if current_renderer_name in UNALIGNED_EFFECT_RENDERERS and 'alignment' in current_effect_record:
        raise ValueError('이 렌더러는 발광 정렬을 사용하지 않습니다.')
    if current_renderer_name == WAYPOINT_ANIMATION_RENDERER and (
        'animation' not in current_effect_record
        or (current_effect_record['columns'], current_effect_record['rows'], current_effect_record['frames'])
        != WAYPOINT_SHEET_DIMENSIONS
    ):
        raise ValueError('웨이포인트는 애니메이션 원본이 있는 4×2 8프레임이어야 합니다.')


def register_content_effect_asset(
    current_database_connection, current_effect_record, current_expected_billboard_revision=None
):
    """기존 이펙트를 덮어쓰지 않고 신규 원장 세대를 기록한다."""
    validate_new_effect_asset(current_effect_record)
    if current_expected_billboard_revision is not None and (
        current_effect_record['renderer'] != BILLBOARD_GLOW_RENDERER
        or type(current_expected_billboard_revision) is not int
        or current_expected_billboard_revision < 1
    ):
        raise ValueError('빌보드 대상 리비전 오류')
    current_generation_record = current_database_connection.execute(
        'SELECT current_generation FROM content.generations WHERE singleton=true FOR UPDATE'
    ).fetchone()
    if current_expected_billboard_revision is not None:
        current_billboard_record = current_database_connection.execute(
            'SELECT asset_revision,retired FROM content.billboard_assets WHERE asset_id=%s FOR UPDATE',
            (current_effect_record['alignment']['texture'],),
        ).fetchone()
        if (
            current_billboard_record is None
            or current_billboard_record['retired']
            or current_billboard_record['asset_revision'] != current_expected_billboard_revision
        ):
            raise ContentRevisionConflict('빌보드 대상이 변경되었습니다. 다시 검토하세요.')
    current_existing_record = current_database_connection.execute(
        'SELECT document FROM content.effect_assets WHERE asset_id=%s', (current_effect_record['id'],)
    ).fetchone()
    if current_existing_record is not None:
        raise ValueError('이미 등록된 이펙트입니다. 신규 등록으로 덮어쓸 수 없습니다.')
    if 'alignment' in current_effect_record:
        current_alignment_values = current_effect_record['alignment']
        for current_existing_row in current_database_connection.execute(
            'SELECT document FROM content.effect_assets'
        ):
            current_existing_alignment = current_existing_row['document'].get('alignment')
            if current_existing_alignment is not None:
                if not isinstance(current_existing_alignment, dict) or not all(
                    isinstance(current_existing_alignment.get(current_field_name), str)
                    for current_field_name in ALIGNMENT_LINK_FIELDS
                ):
                    raise ValueError('기존 발광 연결 정보를 확인할 수 없습니다.')
                if any(
                    current_existing_alignment[current_field_name]
                    == current_alignment_values[current_field_name]
                    for current_field_name in ALIGNMENT_LINK_FIELDS
                ):
                    raise ValueError('이미 사용 중인 발광 텍스처 또는 연결 키입니다.')
    insert_effect_record(current_database_connection, current_effect_record)
    current_next_generation = current_generation_record['current_generation'] + 1
    current_database_connection.execute(
        'UPDATE content.generations SET current_generation=%s WHERE singleton=true',
        (current_next_generation,),
    )
    return {
        'created': True,
        'id': current_effect_record['id'],
        'generation': current_next_generation,
        'snapshot': PENDING_SNAPSHOT_STATE,
    }


WAYPOINT_EDIT_FIELDS = frozenset(('expectedRevision', 'requestId', 'effect'))
ALIGNMENT_EDIT_FIELDS = frozenset(('expectedRevision', 'requestId', 'alignment'))


@dataclass(frozen=True)
class EffectEdit:
    request_id: str
    request_hash: str
    next_generation: int
    previous_response: dict | None


def parse_effect_request_id(payload: dict) -> str:
    if not isinstance(payload['requestId'], str) or not isinstance(payload['expectedRevision'], str):
        raise ValueError('요청 ID와 revision은 문자열이어야 합니다.')
    return str(UUID(payload['requestId']))


def lock_effect_edit(connection, asset_id: str, payload: dict, request_id: str) -> EffectEdit:
    """교체 후 기존 ID가 사라져도 재시도할 수 있도록 대상 조회 전에 세대를 잠그고 영수증을 확인한다."""
    request_hash = hash_effect_asset_document({'asset': asset_id, **payload})
    generation = connection.execute(
        'SELECT current_generation FROM content.generations WHERE singleton=true FOR UPDATE'
    ).fetchone()
    if generation is None:
        raise ValueError('콘텐츠 세대가 초기화되지 않았습니다.')
    receipt = connection.execute(
        'SELECT request_sha256,response_values FROM content.change_receipts WHERE request_id=%s',
        (request_id,),
    ).fetchone()
    if receipt and receipt['request_sha256'] != request_hash:
        raise ContentRevisionConflict('요청 ID의 입력이 변경되었습니다.')
    return EffectEdit(
        request_id,
        request_hash,
        generation['current_generation'] + 1,
        receipt['response_values'] if receipt else None,
    )


def record_effect_edit(connection, edit: EffectEdit, before: dict, after: dict, result: dict) -> dict:
    """호출자의 이펙트 변경과 같은 트랜잭션에서 세대와 재시도 응답을 기록한다."""
    response = {
        'saved': True,
        **result,
        'generation': edit.next_generation,
        'snapshot': PENDING_SNAPSHOT_STATE,
    }
    connection.execute(
        'UPDATE content.generations SET current_generation=%s WHERE singleton=true',
        (edit.next_generation,),
    )
    connection.execute(
        'INSERT INTO content.change_receipts(request_id,request_sha256,content_generation,'
        'changed_by,before_values,after_values,response_values) VALUES(%s,%s,%s,%s,%s,%s,%s)',
        (
            edit.request_id,
            edit.request_hash,
            edit.next_generation,
            MANAGEMENT_GATEWAY_EDITOR,
            Jsonb(before),
            Jsonb(after),
            Jsonb(response),
        ),
    )
    return response


def replace_waypoint_effect_asset(
    current_database_connection, current_asset_identifier, current_request_payload
):
    """리비전과 요청 영수증을 확인하여 웨이포인트 원장을 교체한다."""
    if not isinstance(current_request_payload, dict) or set(current_request_payload) != WAYPOINT_EDIT_FIELDS:
        raise ValueError('기존 리비전·요청 ID·새 이펙트가 필요합니다.')
    request_id = parse_effect_request_id(current_request_payload)
    current_next_effect = current_request_payload['effect']
    validate_new_effect_asset(current_next_effect)
    if current_next_effect['renderer'] != WAYPOINT_ANIMATION_RENDERER:
        raise ValueError('웨이포인트는 4×2 8프레임이어야 합니다.')
    edit = lock_effect_edit(
        current_database_connection, current_asset_identifier, current_request_payload, request_id
    )
    if edit.previous_response is not None:
        return edit.previous_response
    current_before_record = current_database_connection.execute(
        'SELECT document FROM content.effect_assets WHERE asset_id=%s FOR UPDATE', (current_asset_identifier,)
    ).fetchone()
    if (
        not current_before_record
        or current_before_record['document'].get('renderer') != WAYPOINT_ANIMATION_RENDERER
    ):
        raise ValueError('기존 웨이포인트 이펙트가 없습니다.')
    current_before_values = current_before_record['document']
    if hash_effect_asset_document(current_before_values) != current_request_payload['expectedRevision']:
        raise ContentRevisionConflict('이펙트가 변경되었습니다. 다시 확인하세요.')
    if current_database_connection.execute(
        'SELECT 1 FROM content.effect_assets WHERE asset_id=%s', (current_next_effect.get('id'),)
    ).fetchone():
        raise ValueError('새 이펙트 ID가 이미 있습니다.')
    insert_effect_record(current_database_connection, current_next_effect)
    current_database_connection.execute(
        'DELETE FROM content.effect_assets WHERE asset_id=%s', (current_asset_identifier,)
    )
    return record_effect_edit(
        current_database_connection,
        edit,
        current_before_values,
        current_next_effect,
        {'id': current_next_effect['id'], 'replaced': current_asset_identifier},
    )


def save_effect_alignment_values(
    current_database_connection, current_asset_identifier, current_request_payload
):
    """기존 연결을 유지하며 검수 좌표를 저장하고 동일 요청에는 최초 결과를 반환한다."""
    if not isinstance(current_request_payload, dict) or set(current_request_payload) != ALIGNMENT_EDIT_FIELDS:
        raise ValueError('expectedRevision·requestId·alignment가 필요합니다.')
    request_id = parse_effect_request_id(current_request_payload)
    edit = lock_effect_edit(
        current_database_connection, current_asset_identifier, current_request_payload, request_id
    )
    if edit.previous_response is not None:
        return edit.previous_response
    current_asset_record = current_database_connection.execute(
        'SELECT document FROM content.effect_assets WHERE asset_id=%s FOR UPDATE', (current_asset_identifier,)
    ).fetchone()
    if not current_asset_record:
        raise ValueError('등록된 이펙트가 아닙니다.')
    current_before_values = current_asset_record['document']
    if hash_effect_asset_document(current_before_values) != current_request_payload['expectedRevision']:
        raise ContentRevisionConflict('이펙트가 변경되었습니다. 다시 조회하세요.')
    if 'alignment' not in current_before_values:
        raise ValueError('좌표 검수용으로 등록되지 않은 이펙트입니다.')
    current_alignment_values = validate_effect_alignment_values(
        current_request_payload['alignment'], current_before_values['frames']
    )
    if any(
        current_alignment_values[current_field_name] != current_before_values['alignment'][current_field_name]
        for current_field_name in ALIGNMENT_LINK_FIELDS
    ):
        raise ValueError('연결 에셋·텍스처 변경은 별도 등록이 필요합니다.')
    current_after_values = {**current_before_values, 'alignment': current_alignment_values}
    revision = hash_effect_asset_document(current_after_values)
    current_database_connection.execute(
        'UPDATE content.effect_assets SET document=%s WHERE asset_id=%s',
        (Jsonb(current_after_values), current_asset_identifier),
    )
    return record_effect_edit(
        current_database_connection, edit, current_before_values, current_after_values, {'revision': revision}
    )

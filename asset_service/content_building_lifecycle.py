"""건물 공용 속성의 조건부 등록과 사용 중 폐기 차단."""


from psycopg.types.json import Jsonb
from asset_service.asset_edit_contracts import MANAGEMENT_GATEWAY_EDITOR, PENDING_SNAPSHOT_STATE
from asset_service.edit_receipts import hash_building_request, lock_generation_edit, record_asset_edit
from asset_service.content_building_properties import (
    BUILDING_ANCHOR_FIELDS,
    is_town_building_id,
    decode_building_property_record,
    has_valid_building_anchors,
)
from asset_service.content_map_documents import (
    CITY_LAYOUT_INDEX,
    CITY_LAYOUT_PREFIX,
    city_layout_identifiers,
    read_map_document_records,
)


REGISTER_BUILDING_ACTION = 'register'
RETIRE_BUILDING_ACTION = 'retire'


def validate_building_lifecycle_request(
    current_asset_identifier, current_request_payload, current_action_name
):
    if current_action_name not in (
        REGISTER_BUILDING_ACTION,
        RETIRE_BUILDING_ACTION,
    ) or not is_town_building_id(current_asset_identifier):
        raise ValueError('건물 ID 또는 명령 오류. 공용 결계탑은 등록·폐기할 수 없습니다.')
    current_required_fields = {'requestId', 'expectedGeneration'} | (
        {'properties'} if current_action_name == REGISTER_BUILDING_ACTION else set()
    )
    if (
        not isinstance(current_request_payload, dict)
        or set(current_request_payload) != current_required_fields
    ):
        raise ValueError('건물 명령 필드 오류')
    current_request_identifier = current_request_payload['requestId']
    if (
        not isinstance(current_request_identifier, str)
        or not 1 <= len(current_request_identifier) <= 128
        or type(current_request_payload['expectedGeneration']) is not int
        or current_request_payload['expectedGeneration'] < 0
    ):
        raise ValueError('요청 ID 또는 세대 오류')
    current_property_values = current_request_payload.get('properties')
    if current_action_name == REGISTER_BUILDING_ACTION and (
        not isinstance(current_property_values, dict)
        or set(current_property_values) != BUILDING_ANCHOR_FIELDS
        or not has_valid_building_anchors(current_property_values)
    ):
        raise ValueError('건물 앵커는 0~16 범위여야 합니다.')
    return current_request_identifier, current_property_values


def ensure_building_is_unused(current_database_connection, current_asset_identifier):
    current_city_index = read_map_document_records(current_database_connection, CITY_LAYOUT_INDEX)
    current_city_identifiers = city_layout_identifiers(current_city_index)
    current_usage_records = [
        current_record['document_path']
        for current_record in current_database_connection.execute(
            'SELECT DISTINCT document_path FROM content.map_object_records WHERE asset_id=%s',
            (current_asset_identifier,),
        ).fetchall()
    ]
    for current_map_identifier in current_city_identifiers:
        current_map_values = read_map_document_records(
            current_database_connection, CITY_LAYOUT_PREFIX + current_map_identifier + '.yaml'
        )['data']
        current_building_values = current_map_values.get('buildings')
        if not isinstance(current_building_values, list):
            raise ValueError('도시 건물 목록 형식 오류')
        if any(
            not isinstance(current_entry_value, dict)
            or not isinstance(current_entry_value.get('sprite'), dict)
            for current_entry_value in current_building_values
        ):
            raise ValueError('도시 건물 배치 형식 오류')
        if any(
            current_entry_value['sprite'].get('textureKey') == current_asset_identifier
            for current_entry_value in current_building_values
        ):
            current_usage_records.append(current_map_identifier)
    if current_usage_records:
        raise ValueError('사용 중인 건물은 삭제할 수 없습니다: ' + ', '.join(current_usage_records))


def register_locked_building(
    current_database_connection, current_asset_identifier, current_building_record, current_property_values
) -> dict:
    """세대 잠금 안에서 건물과 빌보드의 ID 충돌을 확인하고 등록 후 영수증 값을 반환한다."""
    if current_building_record is not None:
        raise ValueError('이미 등록된 건물입니다.')
    if current_database_connection.execute(
        'SELECT 1 FROM content.billboard_assets WHERE asset_id=%s', (current_asset_identifier,)
    ).fetchone():
        raise ValueError('이미 빌보드에 사용 중인 ID입니다.')
    current_database_connection.execute(
        'INSERT INTO content.building_properties (asset_id,anchor_x,anchor_y,display_adjustments) VALUES (%s,%s,%s,%s)',
        (
            current_asset_identifier,
            current_property_values['anchorX'],
            current_property_values['anchorY'],
            Jsonb({}),
        ),
    )
    return {'asset': current_asset_identifier, 'properties': current_property_values}


def retire_locked_building(current_database_connection, current_asset_identifier, current_building_record) -> dict:
    """사용 중인 건물은 유지한다. 폐기한 경우 영수증에 남길 이전 속성을 반환한다."""
    if current_building_record is None:
        raise ValueError('등록되지 않은 건물입니다.')
    ensure_building_is_unused(current_database_connection, current_asset_identifier)
    current_before_values = {
        'asset': current_asset_identifier,
        'properties': decode_building_property_record(current_building_record),
    }
    current_database_connection.execute(
        'DELETE FROM content.building_properties WHERE asset_id=%s', (current_asset_identifier,)
    )
    return current_before_values


def change_asset_building_lifecycle(
    current_database_connection, current_asset_identifier, current_request_payload, current_action_name
):
    """건물 상태와 영수증은 세대 잠금 안에서 함께 바꾼다. 재전송은 기존 영수증을 우선한다."""
    current_request_identifier, current_property_values = validate_building_lifecycle_request(
        current_asset_identifier, current_request_payload, current_action_name
    )
    current_request_hash = hash_building_request(
        current_asset_identifier, current_request_payload, current_action_name=current_action_name
    )
    locked_asset_edit = lock_generation_edit(
        current_database_connection,
        current_request_identifier,
        current_request_hash,
        current_request_payload['expectedGeneration'],
        stale_message='콘텐츠가 변경되었습니다. 새로고침하세요.',
    )
    if locked_asset_edit.previous_response is not None:
        return locked_asset_edit.previous_response
    current_building_record = current_database_connection.execute(
        'SELECT * FROM content.building_properties WHERE asset_id=%s FOR UPDATE', (current_asset_identifier,)
    ).fetchone()
    if current_action_name == REGISTER_BUILDING_ACTION:
        current_before_values = {}
        current_after_values = register_locked_building(
            current_database_connection, current_asset_identifier, current_building_record, current_property_values
        )
    else:
        current_before_values = retire_locked_building(
            current_database_connection, current_asset_identifier, current_building_record
        )
        current_after_values = {}
    current_result_record = {
        'saved': True,
        'asset': current_asset_identifier,
        'action': current_action_name,
        'generation': locked_asset_edit.next_generation,
        'snapshot': PENDING_SNAPSHOT_STATE,
    }
    record_asset_edit(
        current_database_connection,
        locked_asset_edit,
        editor=MANAGEMENT_GATEWAY_EDITOR,
        before=current_before_values,
        after=current_after_values,
        response=current_result_record,
    )
    return current_result_record

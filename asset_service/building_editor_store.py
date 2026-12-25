"""건물 공용 앵커의 동시 편집 보호와 원장 세대 기록."""

from psycopg.types.json import Jsonb
from asset_service.asset_edit_contracts import MANAGEMENT_GATEWAY_EDITOR, PENDING_SNAPSHOT_STATE
from asset_service.content_building_properties import (
    BUILDING_DISPLAY_ADJUSTMENT_FIELDS,
    WARD_TOWER_ID,
    is_town_building_id,
    validate_building_edit_properties,
    validate_building_property_values,
    BUILDING_SHADOW_PROPERTY_FIELDS,
)
from asset_service.edit_receipts import hash_building_request, ContentRevisionConflict, lock_asset_edit, record_asset_edit


def validate_building_edit_request(current_asset_identifier, current_request_payload) -> str:
    if current_asset_identifier != WARD_TOWER_ID and not is_town_building_id(current_asset_identifier):
        raise ValueError('건물 ID 오류')
    if not isinstance(current_request_payload, dict) or set(current_request_payload) != {
        'requestId',
        'expectedGeneration',
        'expected',
        'properties',
    }:
        raise ValueError('requestId·expectedGeneration·expected·properties가 필요합니다.')
    current_request_identifier = current_request_payload['requestId']
    if (
        not isinstance(current_request_identifier, str)
        or not 1 <= len(current_request_identifier) <= 128
        or type(current_request_payload['expectedGeneration']) is not int
    ):
        raise ValueError('요청 ID 또는 세대 오류')
    validate_building_edit_properties(current_request_payload['expected'])
    validate_building_edit_properties(current_request_payload['properties'])
    if current_asset_identifier == WARD_TOWER_ID and any(
        current_request_payload['properties'].get(field, 0) < -138
        for field in BUILDING_DISPLAY_ADJUSTMENT_FIELDS
    ):
        raise ValueError('결계탑 크기 보정은 -138px 이상이어야 합니다.')
    return current_request_identifier


def verify_expected_properties(current_property_record, expected_property_values: dict) -> dict:
    """이전 클라이언트가 보내지 않은 크기·그림자 필드는 충돌 판정에서 제외한다."""
    previous_property_values = {
        'anchorX': float(current_property_record['anchor_x']),
        'anchorY': float(current_property_record['anchor_y']),
    }
    if 'displayWidthAdjustment' in expected_property_values:
        previous_property_values.update(
            {
                'displayWidthAdjustment': current_property_record['display_width_adjustment'],
                'displayHeightAdjustment': current_property_record['display_height_adjustment'],
            }
        )
    previous_property_values.update(
        {
            current_field_name: current_property_record.get('display_adjustments', {}).get(current_field_name)
            for current_field_name in BUILDING_SHADOW_PROPERTY_FIELDS
            if current_field_name in expected_property_values
        }
    )
    if previous_property_values != expected_property_values:
        raise ContentRevisionConflict('건물 앵커가 변경되었습니다. 새로고침하세요.')
    return previous_property_values


def prepare_locked_anchor_change(
    current_database_connection, current_asset_identifier: str, current_request_payload: dict
) -> tuple[dict, dict]:
    """검토한 필드는 현재 값과 대조하고, 편집 대상에서 빠진 표시 속성은 잠근 행에서 유지한다."""
    current_property_record = current_database_connection.execute(
        """SELECT anchor_x,anchor_y,display_adjustments,
                  COALESCE((display_adjustments->>'displayWidthAdjustment')::integer,0) AS display_width_adjustment,
                  COALESCE((display_adjustments->>'displayHeightAdjustment')::integer,0) AS display_height_adjustment
           FROM content.building_properties WHERE asset_id=%s FOR UPDATE""",
        (current_asset_identifier,),
    ).fetchone()
    if current_property_record is None:
        raise ValueError('등록되지 않은 건물입니다.')
    previous_property_values = verify_expected_properties(
        current_property_record, current_request_payload['expected']
    )
    updated_property_values = {
        **current_property_record.get('display_adjustments', {}),
        'displayWidthAdjustment': current_property_record['display_width_adjustment'],
        'displayHeightAdjustment': current_property_record['display_height_adjustment'],
        **current_request_payload['properties'],
    }
    return previous_property_values, updated_property_values


def save_building_anchor_values(
    current_database_connection, current_asset_identifier, current_request_payload
):
    """세대 잠금 후 기존 영수증을 먼저 확인해 재시도 시 중복 저장을 막는다."""
    current_request_identifier = validate_building_edit_request(
        current_asset_identifier, current_request_payload
    )
    current_request_hash = hash_building_request(
        current_asset_identifier, current_request_payload
    )
    locked_asset_edit = lock_asset_edit(
        current_database_connection,
        current_request_identifier,
        current_request_hash,
        conflict_message='동일 요청 ID의 입력 불일치',
    )
    if locked_asset_edit.previous_response is not None:
        return locked_asset_edit.previous_response
    locked_asset_edit.require_generation(
        current_request_payload['expectedGeneration'], '콘텐츠가 변경되었습니다. 새로고침하세요.'
    )
    previous_property_values, updated_property_values = prepare_locked_anchor_change(
        current_database_connection, current_asset_identifier, current_request_payload
    )
    current_database_connection.execute(
        'UPDATE content.building_properties SET anchor_x=%s,anchor_y=%s,display_adjustments=%s WHERE asset_id=%s',
        (
            updated_property_values['anchorX'],
            updated_property_values['anchorY'],
            Jsonb(validate_building_property_values(updated_property_values)),
            current_asset_identifier,
        ),
    )
    current_response_record = {
        'saved': True,
        'asset': current_asset_identifier,
        'generation': locked_asset_edit.next_generation,
        'properties': updated_property_values,
        'snapshot': PENDING_SNAPSHOT_STATE,
    }
    record_asset_edit(
        current_database_connection,
        locked_asset_edit,
        editor=MANAGEMENT_GATEWAY_EDITOR,
        before={'asset': current_asset_identifier, 'properties': previous_property_values},
        after={'asset': current_asset_identifier, 'properties': updated_property_values},
        response=current_response_record,
    )
    return current_response_record

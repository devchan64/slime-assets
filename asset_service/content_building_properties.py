"""건물 앵커와 선택적 표시 크기 보정의 원장 계약."""

from decimal import Decimal
import re
from sys import float_info

WARD_TOWER_ID = 'ward-tower-v1'
MIGRATION_TOWER_ANCHOR_X = Decimal('0.5')
MIGRATION_TOWER_ANCHOR_Y = Decimal('0.8203125')
TOWN_BUILDING_PATTERN = re.compile(r'town-[a-z0-9-]+-v[1-9][0-9]*')

BUILDING_ANCHOR_FIELDS = frozenset(('anchorX', 'anchorY'))

SHADOW_SHAPE_FIELD = 'shadowShape'
DEFAULT_SHADOW_SHAPE = 'circle'
SUPPORTED_SHADOW_SHAPES = (DEFAULT_SHADOW_SHAPE, 'rectangle')
BUILDING_SHADOW_DEFAULT_VALUES = {
    SHADOW_SHAPE_FIELD: DEFAULT_SHADOW_SHAPE,
    'shadowOffsetColumn': 0,
    'shadowOffsetRow': 0,
    'shadowScaleX': 1,
    'shadowScaleY': 1,
}
BUILDING_GRADIENT_LIMITS = {'shadowGradientStart': 1.5, 'shadowLength': 256, 'shadowOpacity': 1}
BUILDING_SHADOW_PROPERTY_FIELDS = frozenset(BUILDING_SHADOW_DEFAULT_VALUES) | frozenset(
    BUILDING_GRADIENT_LIMITS
)

BUILDING_DISPLAY_ADJUSTMENT_FIELDS = frozenset(('displayWidthAdjustment', 'displayHeightAdjustment'))


def is_town_building_id(asset_id: object) -> bool:
    return isinstance(asset_id, str) and TOWN_BUILDING_PATTERN.fullmatch(asset_id) is not None


def validate_building_edit_properties(properties: dict) -> None:
    """편집에서는 표시 크기를 생략해 기존 값을 유지하거나 너비와 높이를 함께 보낸다."""
    validate_building_property_values(properties)
    if not has_valid_building_anchors(properties):
        raise ValueError('건물 앵커는 0~16 범위의 X·Y여야 합니다.')
    supplied = BUILDING_DISPLAY_ADJUSTMENT_FIELDS.intersection(properties)
    if supplied and supplied != BUILDING_DISPLAY_ADJUSTMENT_FIELDS:
        raise ValueError('표시 너비와 높이 보정을 함께 지정하세요.')
    for field in supplied:
        value = properties[field]
        if type(value) is not int or not -2048 <= value <= 2048:
            raise ValueError('표시 크기 보정은 -2048~2048 범위의 정수여야 합니다.')


def is_finite_building_number(value: object) -> bool:
    """큰 JSON 정수는 float 변환 과정에서 예외가 나므로 원래 값으로 비교한다."""
    return type(value) in (int, float) and -float_info.max <= value <= float_info.max


def has_valid_building_anchors(properties: dict) -> bool:
    return all(
        is_finite_building_number(properties.get(field)) and 0 <= properties[field] <= 16
        for field in BUILDING_ANCHOR_FIELDS
    )


def validate_building_property_values(current_property_values):
    if (
        not isinstance(current_property_values, dict)
        or not BUILDING_ANCHOR_FIELDS <= current_property_values.keys()
        or set(current_property_values)
        - BUILDING_ANCHOR_FIELDS
        - BUILDING_DISPLAY_ADJUSTMENT_FIELDS
        - BUILDING_SHADOW_PROPERTY_FIELDS
        or any(
            not is_finite_building_number(current_numeric_value)
            for current_field_name, current_numeric_value in current_property_values.items()
            if current_field_name != SHADOW_SHAPE_FIELD
        )
    ):
        raise ValueError('건물 공용 앵커·표시 크기 보정 형식 오류')
    if current_property_values.get(SHADOW_SHAPE_FIELD, DEFAULT_SHADOW_SHAPE) not in SUPPORTED_SHADOW_SHAPES:
        raise ValueError('그림자 형태는 circle 또는 rectangle이어야 합니다.')
    if set(
        current_property_values
    ) & BUILDING_SHADOW_PROPERTY_FIELDS and not BUILDING_SHADOW_DEFAULT_VALUES.keys() <= set(
        current_property_values
    ):
        raise ValueError('그림자 형태·위치·크기를 함께 지정하세요.')
    for key, maximum in BUILDING_GRADIENT_LIMITS.items():
        if key in current_property_values and not 0 <= current_property_values[key] <= maximum:
            raise ValueError('건물 그림자 그라데이션 범위 오류')
    for current_field_name in ('shadowOffsetColumn', 'shadowOffsetRow'):
        if (
            current_field_name in current_property_values
            and not -4 <= current_property_values[current_field_name] <= 4
        ):
            raise ValueError('그림자 이동은 -4~4타일이어야 합니다.')
    for current_field_name in ('shadowScaleX', 'shadowScaleY'):
        if (
            current_field_name in current_property_values
            and not 0.1 <= current_property_values[current_field_name] <= 4
        ):
            raise ValueError('그림자 크기는 0.1~4배여야 합니다.')
    return {
        current_field_name: current_property_values[current_field_name]
        for current_field_name in BUILDING_DISPLAY_ADJUSTMENT_FIELDS | BUILDING_SHADOW_PROPERTY_FIELDS
        if current_field_name in current_property_values
    }


def decode_building_property_record(current_building_record):
    return {
        'anchorX': float(current_building_record['anchor_x']),
        'anchorY': float(current_building_record['anchor_y']),
        **current_building_record['display_adjustments'],
    }

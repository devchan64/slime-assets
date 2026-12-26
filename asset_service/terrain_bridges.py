"""높은 교량의 독립 보행면. 아래 지면은 보존하지만 상하 동시 통행은 지원하지 않는다."""

from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator

# 기존 편집·복원 호출 경로를 유지하고 직선 교량 계산은 설치된 엔진과 공유한다.
from slime_engine.terrain import (
    bridge_deck_positions as engine_deck_positions,
    enumerate_bridge_cells as enumerate_bridge_cells,
    find_bridge_surface as find_bridge_surface,
    ELEVATIONS, elevation_value, is_bridge_span, validate_elevation_shape,
    resolve_bridge_step as resolve_bridge_step,
    validate_bridge_clearance,
)

BRIDGE_MAXIMUM_ELEVATION = 20


class BridgeCellPosition(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    column: Annotated[int, Field(ge=0)]
    row: Annotated[int, Field(ge=0)]


class TerrainBridgeDefinition(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    id: Annotated[str, Field(pattern=r'^[a-z][a-z0-9-]*$')]
    start: BridgeCellPosition
    end: BridgeCellPosition
    elevation: Annotated[int, Field(ge=1, le=BRIDGE_MAXIMUM_ELEVATION)]
    material: Literal['timber', 'stone', 'farm-timber']

    @model_validator(mode='after')
    def validate_bridge_span(current_bridge_record):
        validate_straight_span(current_bridge_record.start, current_bridge_record.end)
        return current_bridge_record


def validate_straight_span(start, end):
    bridge_start_point = (start.column, start.row)
    bridge_end_point = (end.column, end.row)
    if not is_bridge_span(bridge_start_point, bridge_end_point, require_deck=True):
        raise ValueError('교량은 중간 상판이 있는 직선 구간이어야 합니다.')


def bridge_deck_positions(bridge, columns, rows):
    """조우 원장은 외형 속성 없이 양 끝 좌표만 있어도 진입점을 제외한 상판을 판정한다."""
    start = BridgeCellPosition.model_validate(bridge['start'])
    end = BridgeCellPosition.model_validate(bridge['end'])
    validate_straight_span(start, end)
    validate_bridge_bounds(start, end, columns, rows)
    yield from engine_deck_positions(bridge)


def validate_bridge_bounds(start, end, column_count, row_count):
    """직선 교량은 양 끝이 맵 안이면 중간 상판도 모두 맵 안이다. 셀 목록 생성 전에 확인한다."""
    if any(type(size) is not int or size <= 0 for size in (column_count, row_count)):
        raise ValueError('교량 맵 크기 오류')
    for cell in (start, end):
        if cell.column >= column_count or cell.row >= row_count:
            raise ValueError('교량 좌표가 맵 범위를 벗어났습니다.')


def validate_map_bridges(surface):
    bridge_values = surface.get('bridges', [])
    if not isinstance(bridge_values, list):
        raise ValueError('교량은 목록이어야 합니다.')
    if not bridge_values:
        return
    bridges = [TerrainBridgeDefinition.model_validate(value) for value in bridge_values]
    validate_bridge_geometry(bridges, surface.get(ELEVATIONS), surface.get('columns'), surface.get('rows'))


def validate_bridge_height_grid(height_rows, columns, rows):
    try:
        validate_elevation_shape(height_rows, columns, rows)
    except ValueError as error:
        raise ValueError('교량 지면 높이 격자와 맵 크기가 다릅니다.') from error


def validate_bridge_geometry(
    current_bridge_records, current_height_rows, current_column_count, current_row_count
):
    if current_bridge_records:
        validate_bridge_height_grid(current_height_rows, current_column_count, current_row_count)
    current_used_identifiers = set()
    current_used_positions = set()
    for current_bridge_record in current_bridge_records:
        if current_bridge_record.id in current_used_identifiers:
            raise ValueError('교량 ID가 중복되었습니다.')
        current_used_identifiers.add(current_bridge_record.id)
        validate_bridge_bounds(
            current_bridge_record.start, current_bridge_record.end, current_column_count, current_row_count
        )
        current_bridge_cells = enumerate_bridge_cells(current_bridge_record.model_dump())
        for current_cell_index, current_cell_position in enumerate(current_bridge_cells):
            current_column_index, current_row_index = (
                current_cell_position['column'],
                current_cell_position['row'],
            )
            current_position_pair = (current_column_index, current_row_index)
            if current_position_pair in current_used_positions:
                raise ValueError('교량 구간이나 진입점이 겹칩니다.')
            current_used_positions.add(current_position_pair)
            height_value = current_height_rows[current_row_index][current_column_index]
            try:
                current_ground_height = elevation_value(height_value)
            except ValueError as error:
                raise ValueError('교량 지면 높이는 정수여야 합니다.') from error
            validate_bridge_clearance(
                current_ground_height,
                current_bridge_record.elevation,
                endpoint=current_cell_index in (0, len(current_bridge_cells) - 1),
            )

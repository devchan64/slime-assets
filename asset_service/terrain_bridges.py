"""높은 교량의 독립 보행면. 아래 지면은 보존하지만 상하 동시 통행은 지원하지 않는다."""

from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator

# 기존 편집·복원 호출 경로를 유지하고 직선 교량 계산은 설치된 엔진과 공유한다.
from slime_engine.bridges import (
    validate_bridge_bounds as engine_bridge_bounds,
    validate_bridge_height_grid as engine_height_grid,
    validate_field_bridges,
)
from slime_engine.geometry import COLUMNS, END, ROWS, START
from slime_engine.terrain import (
    bridge_deck_positions as engine_deck_positions,
    enumerate_bridge_cells as enumerate_bridge_cells,
    find_bridge_surface as find_bridge_surface,
    BRIDGES, ELEVATIONS, MAX_MAP_ELEVATION as BRIDGE_MAXIMUM_ELEVATION, is_bridge_span,
    resolve_bridge_step as resolve_bridge_step,
)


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
    start = BridgeCellPosition.model_validate(bridge[START])
    end = BridgeCellPosition.model_validate(bridge[END])
    validate_straight_span(start, end)
    validate_bridge_bounds(start, end, columns, rows)
    yield from engine_deck_positions(bridge)


def validate_bridge_bounds(start, end, column_count, row_count):
    """직선 교량은 양 끝이 맵 안이면 중간 상판도 모두 맵 안이다. 셀 목록 생성 전에 확인한다."""
    engine_bridge_bounds(start.model_dump(), end.model_dump(), column_count, row_count)


def validate_map_bridges(surface):
    """발행 ID·재질과 허용 필드를 확인한 뒤 교량 전체의 점유와 높이를 대조한다."""
    bridge_values = surface.get(BRIDGES, [])
    if isinstance(bridge_values, list):
        for value in bridge_values:
            TerrainBridgeDefinition.model_validate(value)
    validate_field_bridges(surface)


def validate_bridge_height_grid(height_rows, columns, rows):
    engine_height_grid(height_rows, columns, rows)


def validate_bridge_geometry(
    current_bridge_records, current_height_rows, current_column_count, current_row_count
):
    """이미 형식 검사를 마친 교량 모델을 원본 좌표와 같은 기준으로 검사한다."""
    validate_field_bridges({
        BRIDGES: [bridge.model_dump() for bridge in current_bridge_records],
        ELEVATIONS: current_height_rows,
        COLUMNS: current_column_count,
        ROWS: current_row_count,
    })

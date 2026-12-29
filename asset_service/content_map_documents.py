"""맵 문서를 셀·배치 테이블로 분해하고 기존 API 계약으로 복원한다."""

from copy import deepcopy
import re
from asset_service.content_asset_contracts import BILLBOARD_SHAPE_FIELD
from pathlib import PurePosixPath
from psycopg.types.json import Jsonb
from slime_engine.battlefield import (
    BLOCKED_CELLS, OBSTACLE as BATTLEFIELD_OBSTACLE_ROLE, ROLE, SCENERY as BATTLEFIELD_SCENERY_ROLE,
    EXPLICIT_BLOCKED_CODES as BLOCKED_TERRAIN_CODES, EXPLICIT_LAYOUT as EXPLICIT_OBSTACLE_LAYOUT,
    EXPLICIT_TERRAIN_CODES as BATTLEFIELD_TERRAIN_CODES, OBSTACLE_LAYOUT,
    ObstacleCoverage, PlacementIssue, explicit_grid, is_blocked_cell, placement_issue, explicit_movement_grid,
    validate_ground_overrides as validate_engine_ground_overrides, validate_spawns,
)
from slime_engine.city import CITY_ID, TERRAIN_ROWS, city_grid
from slime_engine.geometry import COLUMN, COLUMNS, ROW, ROWS, point, rectangle_cells
from slime_engine.spawn import SPAWNS
from slime_engine.terrain import ELEVATIONS, HEIGHT_MOVEMENT, MOVEMENT_VERSION, elevation_grid, field_elevations
from slime_engine.billboard import ANCHOR_MODE, ANCHOR_X, ANCHOR_Y, MOVEMENT_FIELDS, PLACEMENT_ANCHOR, POSITION
from slime_engine.field import WARD_TOWER as WARD_TOWER_KIND
from asset_service.terrain_bridges import validate_map_bridges

FOOTPRINT_WIDTH_COLUMN = 'footprint_columns'
FOOTPRINT_HEIGHT_COLUMN = 'footprint_rows'
MOVEMENT_BLOCK_COLUMN = 'blocks_movement'
BATTLEFIELD_DOCUMENT_PREFIX = 'terrain/battlefields/'
TERRAIN_DOCUMENT_PREFIX = 'terrain/maps/'
FIELD_TILE_PREFIX = 'field_tiles/'
FIELD_TILE_INDEX = FIELD_TILE_PREFIX + 'index.yaml'
TERRAIN_CODE_DOCUMENT = FIELD_TILE_PREFIX + 'codes.yaml'
FIELD_TILE_METADATA = frozenset((FIELD_TILE_INDEX, TERRAIN_CODE_DOCUMENT))
MAP_NAME_DIRECTORY = 'map_names'
MAP_SPAWN_DIRECTORY = 'map_spawns'
FIELD_WAYPOINT_DIRECTORY = 'field_waypoints'
CITY_LAYOUT_DIRECTORY = 'city_layouts'
CITY_LAYOUT_PREFIX = CITY_LAYOUT_DIRECTORY + '/'
CITY_LAYOUT_INDEX = CITY_LAYOUT_PREFIX + 'index.yaml'
SHARED_PROPERTY_DOCUMENT = 'sprite-display-properties.yaml'
STRING_GRID_FORMAT = 'string'
LIST_GRID_FORMAT = 'list'
MAP_GRID_FIELD_NAMES = (TERRAIN_ROWS, 'terrain', ELEVATIONS)
MAP_PLACEMENT_KINDS = (WARD_TOWER_KIND, 'decoration', 'billboard')
MAP_ANCHOR_VALUES = ('back', 'center', 'front')
MAP_PLACEMENT_PATTERN = re.compile(r'[a-z][a-z0-9-]*')
MAP_REQUIRED_PLACEMENT_FIELDS = frozenset(('id', 'kind', 'position'))
MAP_PLACEMENT_FIELDS = MAP_REQUIRED_PLACEMENT_FIELDS | {'textureKey', 'tileAnchor', 'frameSize'}
BATTLEFIELD_PLACEMENT_FIELDS = MAP_PLACEMENT_FIELDS | {ROLE, BLOCKED_CELLS}
MAP_PLACEMENT_COLUMNS = frozenset(('id', 'position', 'textureKey'))
MAP_SHARED_PROPERTY_FIELDS = frozenset(
    (
        ANCHOR_X,
        ANCHOR_Y,
        *MOVEMENT_FIELDS,
        'displayHeight',
        PLACEMENT_ANCHOR,
        ANCHOR_MODE,
        BILLBOARD_SHAPE_FIELD,
        'shadowOffsetColumn',
        'shadowOffsetRow',
        'shadowScaleX',
        'shadowScaleY',
        'shadowCoordinateVersion',
        'shadowSizeVersion',
        'shadowGradientStart',
        'shadowLengthRatio',
        'shadowOpacity',
    )
)


PUBLIC_MAP_ROOT_DOCUMENTS = frozenset(('world-map.yaml', 'battlefield_encounters.yaml'))
PUBLIC_MAP_DOCUMENT_ROOTS = frozenset(
    ('map_names', 'field_tiles', 'map_spawns', 'city_layouts', 'field_waypoints', 'terrain')
)


BATTLEFIELD_SPAWN_FIELDS = tuple(SPAWNS.values())
# BattlefieldGroundOverride와 동일한 육지 외형만 발행한다. 빌보드 이름에는 이 제한을 적용하지 않는다.
BATTLEFIELD_GROUND_TEXTURES = frozenset(
    {
        'salt-flat-crust-v2',
        'salt-flat-mixed-soil-v1',
        'dry-creek-eroded-sand-v1',
        'quartz-dust-road-v1',
        'cinder-ash-trail-v1',
        'pebble-natural-rounded-v1',
        'pebble-coarse-0-v1',
        'pebble-coarse-1-v1',
        'pebble-coarse-2-v1',
        'pebble-sand-scattered-v1',
        'pebble-sand-medium-v1',
        'grass',
        'ash',
        'dirt-road',
        'silver-marsh-muddy-grass-v1',
    }
)


def battlefield_grid(current_field_data: dict) -> tuple[int, int, set[tuple[int, int]]]:
    """등록과 복원에서 같은 명시적 전투필드 형식을 요구한다."""
    return explicit_grid(current_field_data)


def validate_ground_overrides(current_field_data, current_column_count, current_row_count):
    """개별 검증 호출에도 발행용 육지 외형 목록을 적용한다."""
    validate_engine_ground_overrides(
        current_field_data, current_column_count, current_row_count, allowed_textures=BATTLEFIELD_GROUND_TEXTURES,
    )


def validate_battlefield_spawns(current_field_data, current_column_count, current_row_count, blocked):
    """지면 외형 검사 뒤 후보를 확인해 기존 문서 오류의 보고 순서를 유지한다."""
    validate_spawns(current_field_data, current_column_count, current_row_count, blocked)


def battlefield_obstacle_cells(
    current_object_record, current_registered_properties, current_column_count, current_row_count, blocked
):
    """구조 검사를 마친 배치의 실제 점유 범위를 대조한다. 통행 장식은 차단 칸을 소유하지 않는다."""
    current_texture_key = current_object_record.get('textureKey')
    current_properties = current_registered_properties.get(current_texture_key)
    if (
        not current_properties
        or current_properties['retired']
        or current_properties[FOOTPRINT_WIDTH_COLUMN] is None
    ):
        raise ValueError('전투필드에 활성 등록 빌보드와 공용 속성이 필요합니다: ' + str(current_texture_key))
    position = current_object_record[POSITION]
    width, height = current_properties[FOOTPRINT_WIDTH_COLUMN], current_properties[FOOTPRINT_HEIGHT_COLUMN]
    if position[COLUMN] + width > current_column_count or position[ROW] + height > current_row_count:
        raise ValueError('전투필드 빌보드 점유 범위가 필드를 벗어났습니다: ' + current_texture_key)

    footprint = set(rectangle_cells(position, width, height))
    is_scenery = current_object_record.get(ROLE, BATTLEFIELD_SCENERY_ROLE) == BATTLEFIELD_SCENERY_ROLE
    issue = placement_issue(
        current_object_record, footprint, blocked,
        blocks_movement=current_properties[MOVEMENT_BLOCK_COLUMN] if is_scenery else False,
    )
    if issue is PlacementIssue.SCENERY_BLOCKS:
        raise ValueError('전투필드 통행 장식은 이동 차단 빌보드를 사용할 수 없습니다: ' + current_texture_key)
    if issue is PlacementIssue.SCENERY_OVERLAP:
        raise ValueError('통행 장식이 전투필드 차단 칸과 겹칩니다.')
    if issue is not None:
        raise ValueError('잘못된 차단 좌표 또는 중복된 장애물 표시입니다.')
    return {tuple(cell) for cell in current_object_record.get(BLOCKED_CELLS, [])}


def validate_battlefield_registered_objects(current_document_record, current_registered_properties):
    """등록된 장애물과 지형의 차단 칸이 중복이나 누락 없이 일치해야 한다."""
    data = current_document_record['data']
    columns, rows, blocked, _ = explicit_movement_grid(data, allowed_textures=BATTLEFIELD_GROUND_TEXTURES)
    coverage = ObstacleCoverage()
    for placement in data.get('objects', []):
        cells = battlefield_obstacle_cells(placement, current_registered_properties, columns, rows, blocked)
        if coverage.add(cells):
            raise ValueError('잘못된 차단 좌표 또는 중복된 장애물 표시입니다.')
    if coverage.missing(blocked):
        raise ValueError('장애물 표시가 없는 전투필드 차단 칸이 있습니다.')


def city_layout_identifiers(index_document) -> tuple[str, ...]:
    """현행 파일명 사전과 이전 ID 목록을 모두 읽고 색인 손상을 빈 도시 목록과 구분한다."""
    data = index_document.get('data') if isinstance(index_document, dict) else None
    includes = data.get('includes') if isinstance(data, dict) else None
    layouts = includes.get('layouts') if isinstance(includes, dict) else None
    if not isinstance(layouts, (dict, list)) or any(
        not isinstance(identifier, str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,95}', identifier)
        for identifier in layouts
    ):
        raise ValueError('도시 맵 목록 형식 오류')
    return tuple(layouts)


def validate_public_map_path(current_document_path):
    if not isinstance(current_document_path, str) or not current_document_path:
        raise ValueError('맵 문서 경로는 문자열이어야 합니다.')
    current_relative_path = PurePosixPath(current_document_path)
    if (
        current_relative_path.is_absolute()
        or '..' in current_relative_path.parts
        or str(current_relative_path) != current_document_path
        or '\\' in current_document_path
        or current_relative_path.suffix != '.yaml'
        or (
            current_document_path not in PUBLIC_MAP_ROOT_DOCUMENTS
            and (
                len(current_relative_path.parts) < 2
                or current_relative_path.parts[0] not in PUBLIC_MAP_DOCUMENT_ROOTS
            )
        )
    ):
        raise ValueError('공개 맵 문서 허용 경로가 아닙니다: ' + current_document_path)


def validate_battlefield_object_cells(
    current_object_record,
    current_document_data,
    current_grid_formats,
    current_object_context,
    current_footprint_sizes,
):
    # 지형의 실제 통행 판정은 게임 서버가 담당한다. 여기서는 표시 범위와 좌표 형식을 검증한다.
    current_object_role = current_object_record.get(ROLE, BATTLEFIELD_SCENERY_ROLE)
    current_blocked_cells = current_object_record.get(BLOCKED_CELLS, [])
    current_object_position = current_object_record[POSITION]
    current_origin_cell = point(current_object_position)
    current_seen_cells = set()
    if current_object_role not in (BATTLEFIELD_OBSTACLE_ROLE, BATTLEFIELD_SCENERY_ROLE) or not isinstance(
        current_blocked_cells, list
    ):
        raise ValueError(f'{current_object_context} 장애물 역할 또는 차단 목록 오류')
    if current_object_role == BATTLEFIELD_SCENERY_ROLE:
        if current_blocked_cells:
            raise ValueError(f'{current_object_context} 장식에 차단 좌표 지정 불가')
        return
    if (
        current_document_data.get(OBSTACLE_LAYOUT) != EXPLICIT_OBSTACLE_LAYOUT
        or 'terrain' not in current_grid_formats
    ):
        raise ValueError(f'{current_object_context} 명시적 장애물에는 explicit 설정과 지형이 필요합니다.')
    # DB 저장 시 등록 점유 크기를 적용한다. 구조 검사만 할 때는 스키마의 최대 크기를 사용한다.
    current_footprint_size = (
        (8, 8)
        if current_footprint_sizes is None
        else current_footprint_sizes.get(current_object_record.get('textureKey'))
    )
    if not current_footprint_size:
        raise ValueError(f'{current_object_context} 장애물 점유 정보 누락')
    for current_blocked_cell in current_blocked_cells:
        if (
            not is_blocked_cell(current_blocked_cell)
            or tuple(current_blocked_cell) in current_seen_cells
            or any(
                not 0 <= current_axis_value - current_origin_value < current_axis_extent
                for current_axis_value, current_origin_value, current_axis_extent in zip(
                    current_blocked_cell, current_origin_cell, current_footprint_size
                )
            )
            or any(
                current_blocked_cell[0] >= current_grid_format['columns']
                or current_blocked_cell[1] >= current_grid_format['rows']
                for current_grid_format in current_grid_formats.values()
            )
        ):
            raise ValueError(f'{current_object_context} 잘못된 차단 좌표 {current_blocked_cell!r}')
        current_seen_cells.add(tuple(current_blocked_cell))
    if current_origin_cell not in current_seen_cells:
        raise ValueError(f'{current_object_context} 차단 좌표에 배치 위치 누락')


def validate_map_identifier(identifier, document_path):
    if not isinstance(identifier, str) or not identifier:
        raise ValueError('맵 문서 식별자 오류 ' + document_path)


def validate_map_identifiers(documents):
    """여러 경로가 같은 관리 ID를 사용하면 DB 잠금 전에 두 경로를 함께 알린다."""
    if not isinstance(documents, dict):
        raise ValueError('맵 문서 목록 형식 오류')
    owners = {}
    for path, document in documents.items():
        if not isinstance(path, str) or not isinstance(document, dict):
            raise ValueError('맵 문서 형식 오류')
        identifier = document.get('managementId')
        validate_map_identifier(identifier, path)
        if identifier in owners:
            raise ValueError(f'맵 관리 ID 중복 {identifier} ({owners[identifier]}, {path})')
        owners[identifier] = path


def extract_map_grids(current_document_path, current_document_data):
    """문서 사본에서 격자만 꺼낸다. 지형의 숫자 rows는 행 수이므로 메타데이터에 남긴다."""
    current_grid_records = []
    current_grid_formats = {}
    for current_grid_name in (*MAP_GRID_FIELD_NAMES, 'rows'):
        current_grid_values = current_document_data.get(current_grid_name)
        if not isinstance(current_grid_values, list):
            continue
        if not current_grid_values or not all(
            isinstance(current_row_values, (str, list)) for current_row_values in current_grid_values
        ):
            raise ValueError('맵 격자 형식 오류: ' + current_document_path + ':' + current_grid_name)
        current_row_format = (
            STRING_GRID_FORMAT if isinstance(current_grid_values[0], str) else LIST_GRID_FORMAT
        )
        current_grid_width = len(current_grid_values[0])
        if not current_grid_width:
            raise ValueError('빈 맵 격자')
        for current_row_index, current_row_values in enumerate(current_grid_values):
            if len(current_row_values) != current_grid_width or isinstance(current_row_values, str) != (
                current_row_format == STRING_GRID_FORMAT
            ):
                raise ValueError('맵 격자의 행 형식·폭 불일치')
            for current_column_index, current_cell_value in enumerate(current_row_values):
                if type(current_cell_value) not in (str, int):
                    raise ValueError('맵 셀은 문자열 또는 정수여야 합니다.')
                current_grid_records.append(
                    (current_grid_name, current_column_index, current_row_index, current_cell_value)
                )
        current_grid_formats[current_grid_name] = {
            'format': current_row_format,
            'columns': current_grid_width,
            'rows': len(current_grid_values),
        }
        del current_document_data[current_grid_name]
    return current_grid_formats, current_grid_records


def validate_placement_fields(record, allowed_fields, context):
    if not isinstance(record, dict) or MAP_SHARED_PROPERTY_FIELDS.intersection(record):
        raise ValueError('맵별 공용 속성 재정의 금지')
    invalid = (MAP_REQUIRED_PLACEMENT_FIELDS - record.keys()) | (record.keys() - allowed_fields)
    if invalid:
        raise ValueError(
            f'{context} 맵 배치 필수 필드 누락 또는 허용되지 않은 필드 {sorted(invalid, key=str)}'
        )
    if record['kind'] not in MAP_PLACEMENT_KINDS:
        raise ValueError('맵 배치 kind 오류')
    if 'tileAnchor' in record and record['tileAnchor'] not in MAP_ANCHOR_VALUES:
        raise ValueError('맵 배치 tileAnchor 오류')
    if record['kind'] != WARD_TOWER_KIND or 'textureKey' in record:
        texture = record.get('textureKey')
        if not isinstance(texture, str) or not MAP_PLACEMENT_PATTERN.fullmatch(texture):
            raise ValueError('맵 배치 textureKey 오류')
    if not isinstance(record['id'], str) or not MAP_PLACEMENT_PATTERN.fullmatch(record['id']):
        raise ValueError('맵 배치 ID 오류')


def validate_placement_position(current_position_record, current_grid_formats):
    if (
        not isinstance(current_position_record, dict)
        or set(current_position_record) != {'column', 'row'}
        or any(
            type(current_position_value) is not int or current_position_value < 0
            for current_position_value in current_position_record.values()
        )
    ):
        raise ValueError('맵 배치 좌표 오류')
    for current_grid_format in current_grid_formats.values():
        if (
            current_position_record['column'] >= current_grid_format['columns']
            or current_position_record['row'] >= current_grid_format['rows']
        ):
            raise ValueError('맵 배치 좌표가 격자 범위를 벗어났습니다.')


def extract_map_placements(
    current_document_path, current_document_data, current_grid_formats, current_footprint_sizes
):
    allowed_fields = (
        BATTLEFIELD_PLACEMENT_FIELDS
        if current_document_path.startswith(BATTLEFIELD_DOCUMENT_PREFIX)
        else MAP_PLACEMENT_FIELDS
    )
    current_object_present = 'objects' in current_document_data
    current_object_values = current_document_data.pop('objects', [])
    if not isinstance(current_object_values, list):
        raise ValueError('맵 objects는 목록이어야 합니다.')
    current_object_records = []
    current_object_identifiers = set()
    coverage = ObstacleCoverage()
    for current_object_index, current_object_record in enumerate(current_object_values):
        current_object_context = f'{current_document_path} objects[{current_object_index}]'
        validate_placement_fields(current_object_record, allowed_fields, current_object_context)
        current_object_identifier = current_object_record['id']
        if current_object_identifier in current_object_identifiers:
            raise ValueError('맵 오브젝트 ID 중복')
        current_object_identifiers.add(current_object_identifier)
        current_position_record = current_object_record[POSITION]
        validate_placement_position(current_position_record, current_grid_formats)
        if ROLE in current_object_record or BLOCKED_CELLS in current_object_record:
            validate_battlefield_object_cells(
                current_object_record,
                current_document_data,
                current_grid_formats,
                current_object_context,
                current_footprint_sizes,
            )
            if current_object_record.get(ROLE) == BATTLEFIELD_OBSTACLE_ROLE:
                current_object_blocked_cells = {
                    tuple(current_cell) for current_cell in current_object_record[BLOCKED_CELLS]
                }
                if coverage.add(current_object_blocked_cells):
                    raise ValueError(f'{current_object_context} 다른 장애물과 차단 좌표 중복')
        current_object_metadata = {
            current_field_name: current_field_value
            for current_field_name, current_field_value in current_object_record.items()
            if current_field_name not in MAP_PLACEMENT_COLUMNS
        }
        current_object_records.append(
            (
                current_object_identifier,
                current_object_index,
                current_object_record.get('textureKey'),
                current_position_record['column'],
                current_position_record['row'],
                current_object_metadata,
            )
        )
    return current_object_present, current_object_records


def validate_field_heights(data: dict) -> None:
    """검사 결과를 저장하지 않아 문자열 행과 숫자 행의 원본 표현을 보존한다."""
    if data.get(MOVEMENT_VERSION) == HEIGHT_MOVEMENT:
        field_elevations(data)
    elif ELEVATIONS in data:
        elevation_grid(data, data.get(COLUMNS), data.get(ROWS))


def validate_city_surface(data: dict) -> None:
    """도시 원본과 크기를 선언한 격자를 검사한다. 배치만 담은 부분 문서에는 지형을 요구하지 않는다."""
    if CITY_ID in data or (TERRAIN_ROWS in data and (COLUMNS in data or ROWS in data)):
        city_grid(data)
    elif data.get(ELEVATIONS) is not None:
        elevation_grid(data, data.get(COLUMNS), data.get(ROWS))


def split_map_document_records(current_document_path, current_document_record, current_footprint_sizes=None):
    validate_public_map_path(current_document_path)
    if not isinstance(current_document_record, dict) or set(current_document_record) != {
        'managementId',
        'data',
    }:
        raise ValueError('맵 문서는 managementId·data만 허용합니다.')
    validate_map_identifier(current_document_record['managementId'], current_document_path)
    current_document_data = deepcopy(current_document_record['data'])
    if not isinstance(current_document_data, dict):
        raise ValueError('맵 문서 data는 객체여야 합니다.')
    if current_document_path.startswith(TERRAIN_DOCUMENT_PREFIX):
        validate_field_heights(current_document_data)
        # 이전 조우 원장에는 양 끝만 있는 교량도 남아 있다.
        if current_document_data.get(MOVEMENT_VERSION) == HEIGHT_MOVEMENT:
            validate_map_bridges(current_document_data)
    elif current_document_path.startswith(CITY_LAYOUT_PREFIX):
        validate_city_surface(current_document_data)
    current_grid_formats, current_grid_records = extract_map_grids(
        current_document_path, current_document_data
    )
    current_object_present, current_object_records = extract_map_placements(
        current_document_path, current_document_data, current_grid_formats, current_footprint_sizes
    )
    return (
        current_document_data,
        current_grid_formats,
        current_grid_records,
        current_object_present,
        current_object_records,
    )


def delete_map_document_records(connection, path):
    """호출자의 트랜잭션에서 하위 행부터 제거한다. 같은 경로의 팔레트는 재삽입 후에도 유지한다."""
    connection.execute('DELETE FROM content.map_grid_cells WHERE document_path=%s', (path,))
    connection.execute('DELETE FROM content.map_object_records WHERE document_path=%s', (path,))
    connection.execute('DELETE FROM content.map_documents WHERE document_path=%s', (path,))


def reject_retired_placements(connection, placements):
    """같은 텍스처는 한 번만 조회하고 오류는 문서의 배치 순서대로 보고한다."""
    keys = list(dict.fromkeys(texture for _, _, texture, *_ in placements if texture))
    if not keys:
        return
    rows = connection.execute(
        'SELECT asset_id FROM content.billboard_assets WHERE retired AND asset_id=ANY(%s)', (keys,)
    ).fetchall()
    retired = {row['asset_id'] for row in rows}
    for key in keys:
        if key in retired:
            raise ValueError('폐기된 빌보드는 배치할 수 없습니다: ' + key)


def insert_map_document_records(
    current_database_connection, current_document_path, current_document_record, *, revision=1
):
    current_footprint_sizes = {}
    if current_document_path.startswith(BATTLEFIELD_DOCUMENT_PREFIX):
        current_footprint_sizes = {
            current_asset_row['asset_id']: (
                current_asset_row[FOOTPRINT_WIDTH_COLUMN],
                current_asset_row[FOOTPRINT_HEIGHT_COLUMN],
            )
            for current_asset_row in current_database_connection.execute(
                'SELECT asset_id,footprint_columns,footprint_rows FROM content.billboard_properties'
            )
        }
    (
        current_metadata_record,
        current_grid_formats,
        current_grid_records,
        current_object_present,
        current_object_records,
    ) = split_map_document_records(current_document_path, current_document_record, current_footprint_sizes)
    reject_retired_placements(current_database_connection, current_object_records)
    current_database_connection.execute(
        'INSERT INTO content.map_documents VALUES(%s,%s,%s,%s,%s,%s)',
        (
            current_document_path,
            current_document_record['managementId'],
            revision,
            Jsonb(current_metadata_record),
            Jsonb(current_grid_formats),
            current_object_present,
        ),
    )
    with current_database_connection.cursor() as current_database_cursor:
        current_database_cursor.executemany(
            'INSERT INTO content.map_grid_cells VALUES(%s,%s,%s,%s,%s)',
            [
                (
                    current_document_path,
                    current_grid_name,
                    current_column_index,
                    current_row_index,
                    Jsonb(current_cell_value),
                )
                for current_grid_name, current_column_index, current_row_index, current_cell_value in current_grid_records
            ],
        )
        current_database_cursor.executemany(
            'INSERT INTO content.map_object_records VALUES(%s,%s,%s,%s,%s,%s,%s)',
            [
                (current_document_path, *current_object_record[:-1], Jsonb(current_object_record[-1]))
                for current_object_record in current_object_records
            ],
        )


def restore_map_placement(
    document_path, expected_order, *, identifier, order, texture, column, row, metadata
):
    """순서와 전용 열을 검증해 DB와 원장 모두 같은 배치 객체를 복원한다."""
    if type(order) is not int or order != expected_order:
        raise ValueError('배치 순서 오류 ' + document_path)
    if not isinstance(metadata, dict) or MAP_PLACEMENT_COLUMNS.intersection(metadata):
        raise ValueError('맵 배치 메타데이터 오류 ' + document_path)
    placement = dict(id=identifier, position=dict(column=column, row=row), **metadata)
    if texture is not None:
        placement['textureKey'] = texture
    return placement


def restore_map_grid(document_path, grid_name, grid_format, read_cell):
    """행·열 순으로 각 좌표를 한 번 조회한다. 없는 셀은 조회 함수가 KeyError로 알린다."""
    context = f'{document_path} {grid_name}'
    if not isinstance(grid_format, dict):
        raise ValueError('맵 격자 형식 오류 ' + context)
    rows = grid_format.get('rows')
    columns = grid_format.get('columns')
    encoding = grid_format.get('format')
    if encoding not in (STRING_GRID_FORMAT, LIST_GRID_FORMAT) or any(
        type(size) is not int or size <= 0 for size in (rows, columns)
    ):
        raise ValueError('맵 격자 형식 오류 ' + context)
    restored_rows = []
    for row in range(rows):
        values = []
        for column in range(columns):
            try:
                value = read_cell(row, column)
            except KeyError as error:
                raise ValueError(f'맵 격자 셀 누락 {context} ({column}, {row})') from error
            if type(value) not in (str, int) or (
                encoding == STRING_GRID_FORMAT and (not isinstance(value, str) or len(value) != 1)
            ):
                raise ValueError(f'맵 격자 셀 형식 오류 {context} ({column}, {row})')
            values.append(value)
        restored_rows.append(''.join(values) if encoding == STRING_GRID_FORMAT else values)
    return restored_rows


def read_map_document_records(current_database_connection, current_document_path):
    validate_public_map_path(current_document_path)
    current_document_record = current_database_connection.execute(
        'SELECT * FROM content.map_documents WHERE document_path=%s', (current_document_path,)
    ).fetchone()
    if current_document_record is None:
        raise ValueError('DB 맵 문서가 없습니다: ' + current_document_path)
    current_document_data = deepcopy(current_document_record['document_metadata'])
    for current_grid_name, current_grid_format in current_document_record['grid_formats'].items():
        current_cell_records = current_database_connection.execute(
            'SELECT * FROM content.map_grid_cells WHERE document_path=%s AND grid_field=%s ORDER BY tile_row,tile_column',
            (current_document_path, current_grid_name),
        ).fetchall()
        cells = {(cell['tile_row'], cell['tile_column']): cell['cell_value'] for cell in current_cell_records}
        current_document_data[current_grid_name] = restore_map_grid(
            current_document_path,
            current_grid_name,
            current_grid_format,
            lambda row, column: cells[row, column],
        )
        if len(current_cell_records) != current_grid_format['columns'] * current_grid_format['rows']:
            raise ValueError('DB 맵 격자 셀 수 불일치')
    if current_document_record['object_field_present']:
        current_object_records = current_database_connection.execute(
            'SELECT * FROM content.map_object_records WHERE document_path=%s ORDER BY object_order',
            (current_document_path,),
        ).fetchall()
        current_document_data['objects'] = [
            restore_map_placement(
                current_document_path,
                index,
                identifier=record['object_id'],
                order=record['object_order'],
                texture=record['asset_id'],
                column=record['tile_column'],
                row=record['tile_row'],
                metadata=record['object_metadata'],
            )
            for index, record in enumerate(current_object_records)
        ]
    return {'managementId': current_document_record['management_id'], 'data': current_document_data}

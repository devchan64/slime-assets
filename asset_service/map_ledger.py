"""맵별 YAML과 DB 행 사이에서 문서 경로·수정 번호·배치 순서를 보존한다."""

import re
from collections import defaultdict
from copy import deepcopy

from asset_service.asset_edit_contracts import MAP_DOCUMENTS_TABLE
from asset_service.content_map_documents import (
    CITY_LAYOUT_DIRECTORY,
    MAP_NAME_DIRECTORY,
    MAP_SPAWN_DIRECTORY,
    FIELD_WAYPOINT_DIRECTORY,
    split_map_document_records,
    validate_map_identifiers,
    restore_map_grid,
    restore_map_placement,
    BATTLEFIELD_DOCUMENT_PREFIX,
    TERRAIN_DOCUMENT_PREFIX,
    FIELD_TILE_PREFIX,
    TERRAIN_CODE_DOCUMENT,
)
from asset_service.terrain_bridges import bridge_deck_positions
from slime_engine.terrain import resolve_field_obstacles
from asset_service.ledger_yaml import dump_yaml, load_yaml

MAP_GRID_CELLS_TABLE = 'map_grid_cells'
MAP_OBJECT_RECORDS_TABLE = 'map_object_records'
MAP_TABLE_NAMES = frozenset((MAP_DOCUMENTS_TABLE, MAP_GRID_CELLS_TABLE, MAP_OBJECT_RECORDS_TABLE))
ENCOUNTER_DOCUMENT_PATH = 'battlefield_encounters.yaml'
ENCOUNTER_FILE_PREFIX = 'maps/encounters/'
MAP_FILE_SUFFIX = '.yaml'
BLOCKED_REGION_CODE = '.'
REGION_BATTLEFIELD_COUNT = 2
ENCOUNTER_FIELD_NAMES = ('maps', 'mapBattlefields', 'mapRegions')
MAP_IDENTIFIER_PATTERN = re.compile(r'[a-z][a-z0-9_-]*')
MAP_FILE_PATTERN = re.compile(
    r'maps/(outdoor|cities|battlefields|world|shared|encounters)/[a-z][a-z0-9_-]*\.yaml'
)


FIXED_MAP_OWNER_PATHS = {
    'world-map.yaml': 'maps/world/world-map.yaml',
    ENCOUNTER_DOCUMENT_PATH: 'maps/shared/encounters.yaml',
    TERRAIN_CODE_DOCUMENT: 'maps/shared/terrain-codes.yaml',
}
TERRAIN_INDEX_DIRECTORY = 'terrain'
TERRAIN_INDEX_DOCUMENT = TERRAIN_INDEX_DIRECTORY + '/index.yaml'
MAP_INDEX_FILENAME = 'index.yaml'
OUTDOOR_MAP_DIRECTORIES = (
    FIELD_TILE_PREFIX.rstrip('/'),
    MAP_NAME_DIRECTORY,
    MAP_SPAWN_DIRECTORY,
    FIELD_WAYPOINT_DIRECTORY,
    TERRAIN_DOCUMENT_PREFIX.rstrip('/'),
)


def map_owner_path(current_document_path, current_document_paths):
    if current_document_path in FIXED_MAP_OWNER_PATHS:
        return FIXED_MAP_OWNER_PATHS[current_document_path]
    current_directory_name, _, current_file_name = current_document_path.rpartition('/')
    if current_file_name == MAP_INDEX_FILENAME:
        return f'maps/shared/{current_directory_name}-index.yaml'
    if current_directory_name == BATTLEFIELD_DOCUMENT_PREFIX.rstrip('/'):
        return 'maps/battlefields/' + current_file_name
    if current_directory_name == CITY_LAYOUT_DIRECTORY or (
        current_directory_name == MAP_NAME_DIRECTORY
        and CITY_LAYOUT_DIRECTORY + '/' + current_file_name in current_document_paths
    ):
        return 'maps/cities/' + current_file_name
    if current_directory_name in OUTDOOR_MAP_DIRECTORIES:
        return 'maps/outdoor/' + current_file_name
    raise ValueError('맵 원장 소유자 없음 ' + current_document_path)


def restore_ordered_placements(current_document_path: str, current_object_rows: list) -> list:
    """저장 순서로 정렬한 뒤 복원 위치와 기록된 순번의 일치 여부를 검사한다."""
    current_object_list = []
    for current_object_row in sorted(
        current_object_rows, key=lambda current_object_row: current_object_row[2]
    ):
        (
            _,
            current_object_id,
            current_object_order,
            current_texture_key,
            current_tile_column,
            current_tile_row,
            current_object_metadata,
        ) = current_object_row
        current_object_list.append(
            restore_map_placement(
                current_document_path,
                len(current_object_list),
                identifier=current_object_id,
                order=current_object_order,
                texture=current_texture_key,
                column=current_tile_column,
                row=current_tile_row,
                metadata=current_object_metadata,
            )
        )
    return current_object_list


def assemble_map_documents(current_map_tables: dict) -> dict:
    """문서별 격자와 배치를 복원한다. 어느 문서에도 속하지 않는 행이 남으면 결과를 버린다."""
    current_map_documents = {}
    current_grid_cells = current_map_tables[MAP_GRID_CELLS_TABLE]
    current_sorted_objects = defaultdict(list)
    for current_object_row in current_map_tables[MAP_OBJECT_RECORDS_TABLE].values():
        current_sorted_objects[current_object_row[0]].append(current_object_row)
    current_cell_count = 0
    for current_document_row in current_map_tables[MAP_DOCUMENTS_TABLE].values():
        (
            current_document_path,
            current_management_id,
            current_revision_number,
            current_document_metadata,
            current_grid_formats,
            current_objects_present,
        ) = current_document_row
        current_document_data = deepcopy(current_document_metadata)
        for current_grid_name, current_grid_format in current_grid_formats.items():
            current_document_data[current_grid_name] = restore_map_grid(
                current_document_path,
                current_grid_name,
                current_grid_format,
                lambda row, column: current_grid_cells[current_document_path, current_grid_name, row, column][
                    -1
                ],
            )
            current_cell_count += current_grid_format['rows'] * current_grid_format['columns']
        if current_objects_present:
            current_document_data['objects'] = restore_ordered_placements(
                current_document_path, current_sorted_objects.pop(current_document_path, [])
            )
        current_map_documents[current_document_path] = {
            'revision': current_revision_number,
            'managementId': current_management_id,
            'data': current_document_data,
        }
    if current_sorted_objects or current_cell_count != len(current_grid_cells):
        raise ValueError('소속 문서가 없는 맵 배치 또는 셀')
    return current_map_documents


def split_map_tables(current_map_documents):
    validate_map_identifiers(current_map_documents)
    current_map_tables = {current_table_name: {} for current_table_name in MAP_TABLE_NAMES}
    for current_document_path, current_document_record in current_map_documents.items():
        if not isinstance(current_document_record, dict) or set(current_document_record) != {
            'revision',
            'managementId',
            'data',
        }:
            raise ValueError('맵 원장 문서 구조 오류 ' + current_document_path)
        current_revision_number = current_document_record['revision']
        current_management_id = current_document_record['managementId']
        if type(current_revision_number) is not int or current_revision_number < 1:
            raise ValueError('맵 문서 식별자 또는 수정 번호 오류 ' + current_document_path)
        (
            current_document_metadata,
            current_grid_formats,
            current_cell_rows,
            current_objects_present,
            current_object_rows,
        ) = split_map_document_records(
            current_document_path,
            {'managementId': current_management_id, 'data': current_document_record['data']},
        )
        current_map_tables[MAP_DOCUMENTS_TABLE][(current_document_path,)] = [
            current_document_path,
            current_management_id,
            current_revision_number,
            current_document_metadata,
            current_grid_formats,
            current_objects_present,
        ]
        for current_grid_name, current_tile_column, current_tile_row, current_cell_value in current_cell_rows:
            current_cell_key = (
                current_document_path,
                current_grid_name,
                current_tile_row,
                current_tile_column,
            )
            current_map_tables[MAP_GRID_CELLS_TABLE][current_cell_key] = [*current_cell_key, current_cell_value]
        for current_object_row in current_object_rows:
            current_map_tables[MAP_OBJECT_RECORDS_TABLE][current_document_path, current_object_row[0]] = [
                current_document_path,
                *current_object_row,
            ]
    return current_map_tables


def encounter_blocked_cells(surface, map_id):
    columns, rows = surface['columns'], surface['rows']
    blocked = surface.get('blocked', [])
    if not isinstance(blocked, list):
        raise ValueError('야외 필드 차단 좌표 오류 ' + map_id)
    positions = set()
    for cell in blocked:
        if (
            not isinstance(cell, list)
            or len(cell) != 2
            or any(type(value) is not int for value in cell)
            or not 0 <= cell[0] < columns
            or not 0 <= cell[1] < rows
        ):
            raise ValueError('야외 필드 차단 좌표 오류 ' + map_id)
        positions.add(tuple(cell))
    bridges = surface.get('bridges', [])
    if not isinstance(bridges, list):
        raise ValueError('야외 필드 교량 좌표 오류 ' + map_id)
    # 조우 구역은 지면과 상판을 기준으로 검증한다. 배치물과 간선은 실제 이동 시 반영한다.
    validated_deck_positions = set()
    for bridge in bridges:
        try:
            validated_deck_positions.update(bridge_deck_positions(bridge, columns, rows))
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError('야외 필드 교량 좌표 오류 ' + map_id) from error
    return resolve_field_obstacles(positions, validated_deck_positions)


def validate_encounter_grid(map_id, surface, region_data):
    if not isinstance(surface, dict) or any(
        type(surface.get(axis)) is not int or surface[axis] <= 0 for axis in ('rows', 'columns')
    ):
        raise ValueError('조우 구역 격자 크기 오류 ' + map_id)
    if (
        not isinstance(region_data, dict)
        or set(region_data) != {'rows', 'regions'}
        or not isinstance(region_data['regions'], dict)
        or not isinstance(region_data['rows'], list)
        or len(region_data['rows']) != surface.get('rows')
        or any(
            not isinstance(current_region_row, str) or len(current_region_row) != surface.get('columns')
            for current_region_row in region_data['rows']
        )
    ):
        raise ValueError('조우 구역 격자 형식 오류 ' + map_id)
    current_region_codes = set(''.join(region_data['rows'])) - {BLOCKED_REGION_CODE}
    if current_region_codes != region_data['regions'].keys():
        raise ValueError('조우 구역 코드 불일치 ' + map_id)
    current_blocked_cells = encounter_blocked_cells(surface, map_id)
    for current_row_index, current_region_row in enumerate(region_data['rows']):
        for current_column_index, current_region_code in enumerate(current_region_row):
            if ((current_column_index, current_row_index) in current_blocked_cells) != (
                current_region_code == BLOCKED_REGION_CODE
            ):
                raise ValueError('조우 구역과 통행 가능 셀 불일치 ' + map_id)


def collect_region_battlefields(map_id, regions):
    current_region_fields = set()
    for current_region_record in regions.values():
        if (
            not isinstance(current_region_record, dict)
            or set(current_region_record) != {'name', 'battlefields'}
            or not isinstance(current_region_record['name'], str)
            or not current_region_record['name']
            or not isinstance(current_region_record['battlefields'], list)
            or len(current_region_record['battlefields']) != REGION_BATTLEFIELD_COUNT
            or not all(
                isinstance(current_field_id, str)
                for current_field_id in current_region_record['battlefields']
            )
            or len(set(current_region_record['battlefields'])) != len(current_region_record['battlefields'])
        ):
            raise ValueError('조우 구역 전투 필드 목록 오류 ' + map_id)
        current_region_fields.update(current_region_record['battlefields'])
    return current_region_fields


def validate_encounter_regions(current_map_documents, current_encounter_data):
    for current_map_id, current_region_data in current_encounter_data.get('mapRegions', {}).items():
        current_map_surface = current_map_documents[f'{TERRAIN_DOCUMENT_PREFIX}{current_map_id}.yaml']['data']
        validate_encounter_grid(current_map_id, current_map_surface, current_region_data)
        current_region_fields = collect_region_battlefields(current_map_id, current_region_data['regions'])
        if current_region_fields != set(current_encounter_data['mapBattlefields'][current_map_id]):
            raise ValueError('조우 구역과 야외 전투 필드 불일치 ' + current_map_id)


def validate_map_indexes(current_map_documents):
    # 파일 보유 여부와 인덱스 등록 여부를 분리한다. 미등록 문서는 보존하되 조우 대상으로 선택하지 않는다.
    for current_document_path, current_document_record in current_map_documents.items():
        if not current_document_path.endswith('/' + MAP_INDEX_FILENAME):
            continue
        current_index_directory = current_document_path.split('/')[0]
        current_index_groups = current_document_record['data'].get('includes', {})
        if not isinstance(current_index_groups, dict):
            raise ValueError('맵 인덱스 형식 오류')
        for current_group_name, current_group_entries in current_index_groups.items():
            if not isinstance(current_group_name, str) or not isinstance(current_group_entries, dict):
                raise ValueError('맵 인덱스 항목 형식 오류')
            for current_map_id, current_relative_path in current_group_entries.items():
                if not isinstance(current_map_id, str):
                    raise ValueError(f'맵 인덱스 참조 오류 {current_document_path} {current_map_id}')
                current_expected_path = (
                    (current_group_name + '/' if current_index_directory == TERRAIN_INDEX_DIRECTORY else '')
                    + current_map_id
                    + '.yaml'
                )
                if (
                    not MAP_IDENTIFIER_PATTERN.fullmatch(current_map_id)
                    or current_relative_path != current_expected_path
                    or current_index_directory + '/' + current_expected_path not in current_map_documents
                ):
                    raise ValueError(f'맵 인덱스 참조 오류 {current_document_path} {current_map_id}')


def validate_map_references(current_map_documents):
    validate_map_indexes(current_map_documents)
    if ENCOUNTER_DOCUMENT_PATH not in current_map_documents:
        return
    current_encounter_data = current_map_documents[ENCOUNTER_DOCUMENT_PATH]['data']
    if (
        set(current_encounter_data) - {'version', 'terrains', *ENCOUNTER_FIELD_NAMES}
        or type(current_encounter_data.get('version')) is not int
        or current_encounter_data['version'] != 1
        or not all(
            isinstance(current_encounter_data.get(current_field_name), dict)
            for current_field_name in ('maps', 'terrains', 'mapBattlefields', 'mapRegions')
        )
    ):
        raise ValueError('조우 문서 형식 오류')
    current_terrain_index = (
        current_map_documents.get(TERRAIN_INDEX_DOCUMENT, {}).get('data', {}).get('includes', {})
    )
    current_outdoor_ids = set(current_encounter_data['maps'])
    if (
        current_outdoor_ids != set(current_terrain_index.get('maps', {}))
        or current_outdoor_ids != set(current_encounter_data['mapBattlefields'])
        or current_outdoor_ids != set(current_encounter_data['mapRegions'])
    ):
        raise ValueError('조우 야외 필드 목록 불일치')
    for current_terrain_name in current_encounter_data['maps'].values():
        if (
            not isinstance(current_terrain_name, str)
            or current_terrain_name not in current_encounter_data['terrains']
        ):
            raise ValueError('조우 지형 참조 오류')
    current_battlefield_lists = list(current_encounter_data['mapBattlefields'].values())
    for current_terrain_record in current_encounter_data['terrains'].values():
        if not isinstance(current_terrain_record, dict):
            raise ValueError('공용 조우 지형 형식 오류')
        current_battlefield_lists.append(current_terrain_record.get('battlefields'))
    for current_battlefield_ids in current_battlefield_lists:
        if not isinstance(current_battlefield_ids, list) or any(
            not isinstance(current_battlefield_id, str)
            or current_battlefield_id not in current_terrain_index.get('battlefields', {})
            for current_battlefield_id in current_battlefield_ids
        ):
            raise ValueError('조우 전투 필드 참조 오류')
        if len(set(current_battlefield_ids)) != len(current_battlefield_ids):
            raise ValueError('조우 전투 필드 중복')
    validate_encounter_regions(current_map_documents, current_encounter_data)


def encode_map_files(current_map_tables):
    current_map_documents = assemble_map_documents(current_map_tables)
    validate_map_references(current_map_documents)
    current_owner_files = defaultdict(dict)
    if split_map_tables(current_map_documents) != current_map_tables:
        raise ValueError('맵 문서 변환 중 데이터 변경')
    for current_document_path, current_document_record in current_map_documents.items():
        current_owner_name = map_owner_path(current_document_path, current_map_documents)
        if not MAP_FILE_PATTERN.fullmatch(current_owner_name):
            raise ValueError('맵 원장 경로 오류 ' + current_owner_name)
        current_owner_files[current_owner_name][current_document_path] = current_document_record
        if current_document_path == ENCOUNTER_DOCUMENT_PATH:
            # 공용 지형 목록과 빈 사전은 원본에 남겨 선택 필드의 존재 여부를 보존한다.
            for current_field_name in ENCOUNTER_FIELD_NAMES:
                current_field_values = current_document_record['data'].get(current_field_name, {})
                for current_map_id in list(current_field_values):
                    if not MAP_IDENTIFIER_PATTERN.fullmatch(current_map_id):
                        raise ValueError('조우 맵 ID 오류')
                    current_owner_files[f'{ENCOUNTER_FILE_PREFIX}{current_map_id}{MAP_FILE_SUFFIX}'][
                        current_field_name
                    ] = current_field_values.pop(current_map_id)
    return {
        current_file_name: dump_yaml(current_file_data)
        for current_file_name, current_file_data in current_owner_files.items()
    }


def merge_encounter_files(documents, encounters):
    """맵별 조우 항목은 공용 문서에 선언된 필드에만 추가하며 기존 값을 덮어쓰지 않는다."""
    if not encounters:
        return
    shared = documents.get(ENCOUNTER_DOCUMENT_PATH)
    if not isinstance(shared, dict) or not isinstance(shared.get('data'), dict):
        raise ValueError('공용 조우 문서 형식 오류')
    for map_id, record in encounters.items():
        for field, value in record.items():
            entries = shared['data'].get(field)
            if not isinstance(entries, dict) or map_id in entries:
                raise ValueError('공용 조우 문서 누락 또는 중복')
            entries[map_id] = value


def decode_map_files(current_file_contents):
    current_map_documents = {}
    current_encounter_records = {}
    for current_file_name, current_file_bytes in current_file_contents.items():
        if not MAP_FILE_PATTERN.fullmatch(current_file_name):
            raise ValueError('맵 원장 경로 오류')
        current_file_data = load_yaml(current_file_bytes)
        if not isinstance(current_file_data, dict) or not current_file_data:
            raise ValueError('맵 원장 구조 오류')
        if current_file_name.startswith(ENCOUNTER_FILE_PREFIX):
            if set(current_file_data) - set(ENCOUNTER_FIELD_NAMES):
                raise ValueError('조우 원장 필드 오류')
            map_id = current_file_name.removeprefix(ENCOUNTER_FILE_PREFIX).removesuffix(MAP_FILE_SUFFIX)
            current_encounter_records[map_id] = current_file_data
        else:
            if current_map_documents.keys() & current_file_data.keys():
                raise ValueError('맵 문서 경로 중복')
            current_map_documents.update(current_file_data)
    merge_encounter_files(current_map_documents, current_encounter_records)
    current_map_tables = split_map_tables(current_map_documents)
    if encode_map_files(current_map_tables) != current_file_contents:
        raise ValueError('맵 원장 소유자 또는 직렬화 불일치')
    return current_map_tables

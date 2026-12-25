"""맵별 YAML과 DB 행 사이에서 문서 경로·수정 번호·배치 순서를 보존한다."""

import re
from collections import defaultdict
from copy import deepcopy

from asset_service.content_map_documents import (
    split_map_document_records,
    BATTLEFIELD_DOCUMENT_PREFIX,
    TERRAIN_DOCUMENT_PREFIX,
    FIELD_TILE_PREFIX,
)
from asset_service.ledger_yaml import dump_yaml, load_yaml

MAP_TABLE_NAMES = frozenset(('map_documents', 'map_grid_cells', 'map_object_records'))
ENCOUNTER_DOCUMENT_PATH = 'battlefield_encounters.yaml'
ENCOUNTER_FIELD_NAMES = ('maps', 'mapBattlefields', 'mapRegions')
MAP_IDENTIFIER_PATTERN = re.compile(r'[a-z][a-z0-9_-]*')
MAP_FILE_PATTERN = re.compile(
    r'maps/(outdoor|cities|battlefields|world|shared|encounters)/[a-z][a-z0-9_-]*\.yaml'
)


FIXED_MAP_OWNER_PATHS = {
    'world-map.yaml': 'maps/world/world-map.yaml',
    ENCOUNTER_DOCUMENT_PATH: 'maps/shared/encounters.yaml',
    'field_tiles/codes.yaml': 'maps/shared/terrain-codes.yaml',
}
CITY_LAYOUT_DIRECTORY = 'city_layouts'
MAP_NAME_DIRECTORY = 'map_names'
TERRAIN_INDEX_DIRECTORY = 'terrain'
MAP_INDEX_FILENAME = 'index.yaml'
OUTDOOR_MAP_DIRECTORIES = (
    FIELD_TILE_PREFIX.rstrip('/'),
    MAP_NAME_DIRECTORY,
    'map_spawns',
    'field_waypoints',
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


def assemble_map_documents(current_map_tables):
    current_map_documents = {}
    current_grid_cells = current_map_tables['map_grid_cells']
    current_sorted_objects = defaultdict(list)
    for current_object_row in current_map_tables['map_object_records'].values():
        current_sorted_objects[current_object_row[0]].append(current_object_row)
    current_cell_count = 0
    for current_document_row in current_map_tables['map_documents'].values():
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
            current_grid_rows = []
            for current_row_index in range(current_grid_format['rows']):
                current_row_cells = []
                for current_column_index in range(current_grid_format['columns']):
                    current_cell_key = (
                        current_document_path,
                        current_grid_name,
                        current_row_index,
                        current_column_index,
                    )
                    if current_cell_key not in current_grid_cells:
                        raise ValueError(f'맵 격자 셀 누락 {current_cell_key}')
                    current_row_cells.append(current_grid_cells[current_cell_key][-1])
                current_cell_count += len(current_row_cells)
                current_grid_rows.append(
                    ''.join(current_row_cells)
                    if current_grid_format['format'] == 'string'
                    else current_row_cells
                )
            current_document_data[current_grid_name] = current_grid_rows
        if current_objects_present:
            current_object_list = []
            for current_object_row in sorted(
                current_sorted_objects.pop(current_document_path, []), key=lambda row: row[2]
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
                if current_object_order != len(current_object_list):
                    raise ValueError('배치 순서 오류 ' + current_document_path)
                current_object_data = dict(
                    current_object_metadata,
                    id=current_object_id,
                    position={'column': current_tile_column, 'row': current_tile_row},
                )
                if current_texture_key is not None:
                    current_object_data['textureKey'] = current_texture_key
                current_object_list.append(current_object_data)
            current_document_data['objects'] = current_object_list
        current_map_documents[current_document_path] = {
            'revision': current_revision_number,
            'managementId': current_management_id,
            'data': current_document_data,
        }
    if current_sorted_objects or current_cell_count != len(current_grid_cells):
        raise ValueError('소속 문서가 없는 맵 배치 또는 셀')
    return current_map_documents


def split_map_tables(current_map_documents):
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
        if (
            type(current_revision_number) is not int
            or current_revision_number < 1
            or not isinstance(current_management_id, str)
            or not current_management_id
        ):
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
        current_map_tables['map_documents'][(current_document_path,)] = [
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
            current_map_tables['map_grid_cells'][current_cell_key] = [*current_cell_key, current_cell_value]
        for current_object_row in current_object_rows:
            current_map_tables['map_object_records'][current_document_path, current_object_row[0]] = [
                current_document_path,
                *current_object_row,
            ]
    return current_map_tables


def validate_encounter_regions(current_map_documents, current_encounter_data):
    for current_map_id, current_region_data in current_encounter_data.get('mapRegions', {}).items():
        current_map_surface = current_map_documents[f'{TERRAIN_DOCUMENT_PREFIX}{current_map_id}.yaml']['data']
        if (
            not isinstance(current_region_data, dict)
            or set(current_region_data) != {'rows', 'regions'}
            or not isinstance(current_region_data['regions'], dict)
            or not isinstance(current_region_data['rows'], list)
            or len(current_region_data['rows']) != current_map_surface.get('rows')
            or any(
                not isinstance(current_region_row, str)
                or len(current_region_row) != current_map_surface.get('columns')
                for current_region_row in current_region_data['rows']
            )
        ):
            raise ValueError('조우 구역 격자 형식 오류 ' + current_map_id)
        current_region_codes = set(''.join(current_region_data['rows'])) - {'.'}
        if current_region_codes != current_region_data['regions'].keys():
            raise ValueError('조우 구역 코드 불일치 ' + current_map_id)
        current_blocked_cells = set()
        for current_cell_record in current_map_surface.get('blocked', []):
            if (
                not isinstance(current_cell_record, list)
                or len(current_cell_record) != 2
                or any(
                    type(current_axis_value) is not int or current_axis_value < 0
                    for current_axis_value in current_cell_record
                )
            ):
                raise ValueError('야외 필드 차단 좌표 오류 ' + current_map_id)
            current_blocked_cells.add(tuple(current_cell_record))
        # 교량 상판은 지면의 차단 목록에 남지만 실제 이동과 조우는 허용한다.
        for current_bridge_record in current_map_surface.get('bridges', []):
            try:
                current_start_cell = current_bridge_record['start']
                current_end_cell = current_bridge_record['end']
                current_start_column, current_start_row = (
                    current_start_cell['column'],
                    current_start_cell['row'],
                )
                current_column_delta = current_end_cell['column'] - current_start_column
                current_row_delta = current_end_cell['row'] - current_start_row
                if (
                    any(
                        type(current_coordinate_value) is not int
                        for current_coordinate_value in (
                            current_start_column,
                            current_start_row,
                            current_end_cell['column'],
                            current_end_cell['row'],
                        )
                    )
                    or (current_column_delta == 0) == (current_row_delta == 0)
                    or abs(current_column_delta) + abs(current_row_delta) < 2
                ):
                    raise ValueError('교량 구간 오류')
                current_column_step = (current_column_delta > 0) - (current_column_delta < 0)
                current_row_step = (current_row_delta > 0) - (current_row_delta < 0)
                for current_step_index in range(1, abs(current_column_delta) + abs(current_row_delta)):
                    current_blocked_cells.discard(
                        (
                            current_start_column + current_column_step * current_step_index,
                            current_start_row + current_row_step * current_step_index,
                        )
                    )
            except (KeyError, TypeError, ValueError) as current_bridge_error:
                raise ValueError('야외 필드 교량 좌표 오류 ' + current_map_id) from current_bridge_error
        for current_row_index, current_region_row in enumerate(current_region_data['rows']):
            for current_column_index, current_region_code in enumerate(current_region_row):
                if ((current_column_index, current_row_index) in current_blocked_cells) != (
                    current_region_code == '.'
                ):
                    raise ValueError('조우 구역과 통행 가능 셀 불일치 ' + current_map_id)
        current_region_fields = set()
        for current_region_record in current_region_data['regions'].values():
            if (
                not isinstance(current_region_record, dict)
                or set(current_region_record) != {'name', 'battlefields'}
                or not isinstance(current_region_record['name'], str)
                or not current_region_record['name']
                or not isinstance(current_region_record['battlefields'], list)
                or len(current_region_record['battlefields']) != 2
                or not all(
                    isinstance(current_field_id, str)
                    for current_field_id in current_region_record['battlefields']
                )
                or len(set(current_region_record['battlefields']))
                != len(current_region_record['battlefields'])
            ):
                raise ValueError('조우 구역 전투 필드 목록 오류 ' + current_map_id)
            current_region_fields.update(current_region_record['battlefields'])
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
        current_map_documents.get('terrain/index.yaml', {}).get('data', {}).get('includes', {})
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
                    current_owner_files[f'maps/encounters/{current_map_id}.yaml'][current_field_name] = (
                        current_field_values.pop(current_map_id)
                    )
    return {
        current_file_name: dump_yaml(current_file_data)
        for current_file_name, current_file_data in current_owner_files.items()
    }


def decode_map_files(current_file_contents):
    current_map_documents = {}
    current_encounter_records = {}
    for current_file_name, current_file_bytes in current_file_contents.items():
        if not MAP_FILE_PATTERN.fullmatch(current_file_name):
            raise ValueError('맵 원장 경로 오류')
        current_file_data = load_yaml(current_file_bytes)
        if not isinstance(current_file_data, dict) or not current_file_data:
            raise ValueError('맵 원장 구조 오류')
        if current_file_name.startswith('maps/encounters/'):
            if set(current_file_data) - set(ENCOUNTER_FIELD_NAMES):
                raise ValueError('조우 원장 필드 오류')
            current_encounter_records[current_file_name.split('/')[-1][:-5]] = current_file_data
        else:
            if current_map_documents.keys() & current_file_data.keys():
                raise ValueError('맵 문서 경로 중복')
            current_map_documents.update(current_file_data)
    for current_map_id, current_encounter_record in current_encounter_records.items():
        for current_field_name, current_field_value in current_encounter_record.items():
            current_field_values = (
                current_map_documents.get(ENCOUNTER_DOCUMENT_PATH, {}).get('data', {}).get(current_field_name)
            )
            if not isinstance(current_field_values, dict) or current_map_id in current_field_values:
                raise ValueError('공용 조우 문서 누락 또는 중복')
            current_field_values[current_map_id] = current_field_value
    current_map_tables = split_map_tables(current_map_documents)
    if encode_map_files(current_map_tables) != current_file_contents:
        raise ValueError('맵 원장 소유자 또는 직렬화 불일치')
    return current_map_tables

"""현재 실행 문서를 보존하면서 팔레트 적용 요청을 만든다."""

from pathlib import PurePosixPath
from asset_service.content_map_documents import CITY_LAYOUT_INDEX, FIELD_TILE_INDEX, read_map_document_records
from asset_service.map_palettes import (
    MAP_GRID_BY_KIND,
    iterate_map_texture_slots,
    encode_map_palette_document,
)
from asset_service.palette_store import (
    MAP_KIND_BY_DIRECTORY,
    read_palette_terrain_codes,
    read_palette_registration_layers,
)
from asset_service.map_palettes import (
    validate_palette_version_record,
    TILE_PALETTE_KIND,
    BILLBOARD_PALETTE_KIND,
    TERRAIN_LAYER_NAME,
    CLIFF_LAYER_NAME,
)

# 인덱스 경로, includes 그룹, 인덱스 위치를 기준으로 한 하위 폴더.
PALETTE_MAP_INDEXES = (
    (CITY_LAYOUT_INDEX, 'layouts', ''),
    (FIELD_TILE_INDEX, 'maps', ''),
    ('terrain/index.yaml', 'battlefields', 'battlefields/'),
)
OUTDOOR_TILE_ALIAS = 'outdoor-tile'
WATER_ASSET_MARKER = 'water'


def select_palette_alias(current_layer_name, current_asset_key):
    if current_layer_name == BILLBOARD_PALETTE_KIND:
        return BILLBOARD_PALETTE_KIND, BILLBOARD_PALETTE_KIND
    if current_layer_name == CLIFF_LAYER_NAME or WATER_ASSET_MARKER in current_asset_key:
        return TILE_PALETTE_KIND, OUTDOOR_TILE_ALIAS
    return TILE_PALETTE_KIND, TILE_PALETTE_KIND


def prepare_palette_migration(current_database_connection, current_document_paths, current_group_name):
    """동일한 재료는 한 번만 정의하고 사용하지 않는 팔레트는 맵에 연결하지 않는다."""
    current_palette_records = {}
    current_entry_lookup = {}
    current_map_changes = []
    current_registered_layers = read_palette_registration_layers(current_database_connection)
    for current_document_path in sorted(current_document_paths):
        current_map_kind = MAP_KIND_BY_DIRECTORY[str(PurePosixPath(current_document_path).parent)]
        current_terrain_codes = read_palette_terrain_codes(current_database_connection, current_map_kind)
        current_map_document = read_map_document_records(current_database_connection, current_document_path)
        current_map_data = current_map_document['data']
        current_grid_rows = current_map_data[MAP_GRID_BY_KIND[current_map_kind]]
        current_source_entries = [
            (TERRAIN_LAYER_NAME, current_terrain_codes[current_code_value])
            for current_code_value in sorted(set(''.join(current_grid_rows)))
        ]
        current_source_entries.extend(
            (current_layer_name, current_placement_record[current_texture_field])
            for current_placement_record, current_texture_field, _, current_layer_name in iterate_map_texture_slots(
                current_map_data
            )
        )
        for current_layer_name, current_asset_key in current_source_entries:
            current_palette_kind, current_palette_alias = select_palette_alias(
                current_layer_name, current_asset_key
            )
            current_palette_id = current_group_name + '-' + current_palette_alias
            current_entry_name = current_layer_name + '-' + current_asset_key
            current_palette_record = current_palette_records.setdefault(
                current_palette_id,
                dict(id=current_palette_id, kind=current_palette_kind, version=1, entries={}),
            )
            current_entry_record = (
                dict(terrainId=current_asset_key)
                if current_layer_name == TERRAIN_LAYER_NAME
                else dict(textureKey=current_asset_key)
            )
            if current_palette_kind == TILE_PALETTE_KIND:
                current_entry_record['layer'] = current_layer_name
            current_palette_record['entries'][current_entry_name] = current_entry_record
            current_entry_lookup[current_layer_name, current_asset_key] = (
                current_palette_alias,
                dict(id=current_palette_id, version=1),
                current_entry_name,
            )
        current_edit_document = encode_map_palette_document(
            current_map_document, current_map_kind, current_terrain_codes, current_entry_lookup
        )
        current_revision_row = current_database_connection.execute(
            'SELECT document_revision FROM content.map_documents WHERE document_path=%s',
            (current_document_path,),
        ).fetchone()
        current_map_changes.append(
            dict(
                path=current_document_path,
                revision=current_revision_row['document_revision'],
                document=current_map_document,
                paletteDocument=current_edit_document,
            )
        )
    for current_palette_record in current_palette_records.values():
        validate_palette_version_record(current_palette_record, current_registered_layers)
    return list(current_palette_records.values()), current_map_changes


def list_registered_palette_paths(current_database_connection):
    """이관 대상은 파일 목록이 아닌 각 실행 인덱스에서 가져온다."""
    current_registered_paths = []
    for index_path, current_index_group, current_prefix_path in PALETTE_MAP_INDEXES:
        current_directory_name = PurePosixPath(index_path).parent.as_posix()
        current_index_record = read_map_document_records(current_database_connection, index_path)
        current_index_entries = current_index_record['data']['includes'][current_index_group]
        for current_map_identifier, current_relative_path in current_index_entries.items():
            if current_relative_path != current_prefix_path + current_map_identifier + '.yaml':
                raise ValueError('맵 인덱스와 문서 경로 불일치: ' + current_map_identifier)
            current_registered_paths.append(current_directory_name + '/' + current_relative_path)
    return sorted(current_registered_paths)


def migrate_registered_map_palettes(
    current_database_connection, current_expected_generation, current_group_name
):
    """호출자의 단일 트랜잭션에서 기존 배치를 그대로 이관한다. 부분 이관은 덮어쓰지 않는다."""
    from asset_service.content_asset_store import ContentRevisionConflict
    from asset_service.content_map_store import save_content_map_documents
    from asset_service.palette_store import register_map_palette_version, verify_published_palette_documents

    current_generation_number = current_database_connection.execute(
        'SELECT current_generation FROM content.generations WHERE singleton FOR UPDATE'
    ).fetchone()['current_generation']
    if current_generation_number != current_expected_generation:
        raise ContentRevisionConflict('팔레트 이관 전 콘텐츠 세대가 변경되었습니다.')
    current_document_paths = list_registered_palette_paths(current_database_connection)
    current_existing_paths = {
        current_record['document_path']
        for current_record in current_database_connection.execute(
            'SELECT document_path FROM content.map_palette_documents'
        )
    }
    if current_existing_paths:
        if current_existing_paths != set(current_document_paths):
            raise ContentRevisionConflict('기존 팔레트 적용 범위와 등록 맵 목록이 다릅니다.')
        verify_published_palette_documents(current_database_connection)
        return dict(generation=current_generation_number, migrated=0)
    current_palette_records, current_map_changes = prepare_palette_migration(
        current_database_connection, current_document_paths, current_group_name
    )
    for current_palette_record in current_palette_records:
        current_registration_result = register_map_palette_version(
            current_database_connection,
            dict(expectedGeneration=current_generation_number, palette=current_palette_record),
        )
        current_generation_number = current_registration_result['generation']
    # 맵 저장 계약은 한 요청에 최대 10개다. 마지막 묶음까지 성공한 뒤에만 커밋한다.
    for current_batch_offset in range(0, len(current_map_changes), 10):
        current_save_result = save_content_map_documents(
            current_database_connection,
            dict(
                expectedGeneration=current_generation_number,
                documents=current_map_changes[current_batch_offset : current_batch_offset + 10],
                requestId=f'palette-migration-{current_group_name}-{current_expected_generation}-{current_batch_offset}',
            ),
        )
        current_generation_number = current_save_result['generation']
    verify_published_palette_documents(current_database_connection)
    return dict(generation=current_generation_number, migrated=len(current_map_changes))

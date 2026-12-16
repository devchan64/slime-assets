"""현재 실행 문서를 보존하면서 팔레트 적용 요청을 만든다."""
from pathlib import PurePosixPath
from asset_service.content_map_documents import read_map_document_records
from asset_service.map_palettes import MAP_GRID_BY_KIND, iterate_map_texture_slots, encode_map_palette_document
from asset_service.palette_store import MAP_KIND_BY_DIRECTORY, read_palette_terrain_codes, read_palette_registration_layers
from asset_service.map_palettes import validate_palette_version_record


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
        current_source_entries = [('terrain', current_terrain_codes[current_code_value])
                                  for current_code_value in sorted(set(''.join(current_grid_rows)))]
        current_source_entries.extend((current_layer_name, current_placement_record[current_texture_field])
            for current_placement_record, current_texture_field, _, current_layer_name in iterate_map_texture_slots(current_map_data))
        for current_layer_name, current_asset_key in current_source_entries:
            current_palette_kind = 'billboard' if current_layer_name == 'billboard' else 'tile'
            current_palette_alias = current_palette_kind
            if current_layer_name == 'cliff' or 'water' in current_asset_key and current_layer_name != 'billboard':
                current_palette_alias = 'outdoor-tile'
            current_palette_id = current_group_name + '-' + current_palette_alias
            current_entry_name = current_layer_name + '-' + current_asset_key
            current_palette_record = current_palette_records.setdefault(current_palette_id,
                dict(id=current_palette_id, kind=current_palette_kind, version=1, entries={}))
            current_entry_record = dict(terrainId=current_asset_key) if current_layer_name == 'terrain' else dict(textureKey=current_asset_key)
            if current_palette_kind == 'tile':
                current_entry_record['layer'] = current_layer_name
            current_palette_record['entries'][current_entry_name] = current_entry_record
            current_entry_lookup[current_layer_name, current_asset_key] = (
                current_palette_alias, dict(id=current_palette_id, version=1), current_entry_name)
        current_edit_document = encode_map_palette_document(current_map_document, current_map_kind, current_terrain_codes, current_entry_lookup)
        current_revision_row = current_database_connection.execute(
            'SELECT document_revision FROM content.map_documents WHERE document_path=%s', (current_document_path,)).fetchone()
        current_map_changes.append(dict(path=current_document_path, revision=current_revision_row['document_revision'],
                                        document=current_map_document, paletteDocument=current_edit_document))
    for current_palette_record in current_palette_records.values():
        validate_palette_version_record(current_palette_record, current_registered_layers)
    return list(current_palette_records.values()), current_map_changes

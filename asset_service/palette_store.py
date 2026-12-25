"""버전별 팔레트 등록과 실제 맵 참조 조회."""

from pathlib import PurePosixPath
from psycopg.types.json import Jsonb
from asset_service.content_asset_store import ContentRevisionConflict
from asset_service.content_asset_queries import read_content_generation_state
from asset_service.content_map_documents import (
    TERRAIN_CODE_DOCUMENT,
    read_map_document_records,
)
from asset_service.map_palettes import (
    CITY_MAP_KIND,
    MAP_GRID_BY_KIND,
    FIELD_MAP_KIND,
    BATTLE_MAP_KIND,
    BILLBOARD_PALETTE_KIND,
    TERRAIN_LAYER_NAME,
    collect_palette_entry_usage,
    validate_palette_version_record,
)

# 기존 맵의 지면 키는 원본 파일을 v1으로 정리한 뒤에도 팔레트에 남는다.
GROUND_TEXTURE_ALIASES = {
    'assets/tiles/terrain/non-road/salt-flat-crust-v1.png': 'salt-flat-crust-v2',
    'assets/tiles/terrain/blocked/mist-lake-silver-water-v1.png': 'mist-lake-silver-water-v2',
}

# 실행 엔진에서 직접 제공하는 지면 키와 야외 코드표에 없는 지형 명칭이다.
ENGINE_GROUND_TEXTURES = frozenset(('grass', 'ash', 'dirt-road'))
ADDITIONAL_TERRAIN_NAMES = frozenset(('rock', 'tree-base', 'thicket'))
MAP_KIND_BY_DIRECTORY = {
    'city_layouts': CITY_MAP_KIND,
    'field_tiles': FIELD_MAP_KIND,
    'terrain/battlefields': BATTLE_MAP_KIND,
}


def read_palette_registration_layers(current_database_connection):
    current_billboard_keys = {
        current_record['asset_id']
        for current_record in current_database_connection.execute(
            'SELECT asset_id FROM content.billboard_assets JOIN content.billboard_properties USING(asset_id) WHERE NOT retired'
        )
    }
    current_terrain_names = set(
        read_map_document_records(current_database_connection, TERRAIN_CODE_DOCUMENT)['data'].values()
    )
    current_layer_keys = dict(
        terrain=current_terrain_names | ADDITIONAL_TERRAIN_NAMES,
        billboard=current_billboard_keys,
        ground=set(ENGINE_GROUND_TEXTURES),
        cliff=set(),
        decal=set(),
    )
    for current_asset_row in current_database_connection.execute(
        """SELECT management_id,document FROM content.asset_registrations
               WHERE owner_file='catalog/tiles.yaml' AND management_id LIKE 'image.%'"""
    ):
        current_asset_document = current_asset_row['document']
        if current_asset_document['source'].get('lifecycle_status') == 'retired':
            continue
        current_texture_path = PurePosixPath(current_asset_document['path'])
        current_texture_name = current_texture_path.stem
        if current_texture_path.parts[:3] == ('assets', 'tiles', 'decals'):
            current_layer_keys['decal'].add(current_texture_name)
        elif current_texture_path.parts[:3] == ('assets', 'tiles', 'terrain'):
            current_layer_keys['ground'].add(current_texture_name)
            alias = GROUND_TEXTURE_ALIASES.get(current_asset_document['path'])
            if alias and current_asset_row['management_id'] == 'image.terrain.' + alias:
                current_layer_keys['ground'].add(alias)
            if current_texture_path.parent.name == 'blocked':
                current_layer_keys['cliff'].add(current_texture_name)
    return current_layer_keys


def register_map_palette_version(current_database_connection, current_request_payload):
    if (
        set(current_request_payload) != {'expectedGeneration', 'palette'}
        or type(current_request_payload['expectedGeneration']) is not int
    ):
        raise ValueError('팔레트와 예상 세대가 필요합니다.')
    current_generation_number = current_database_connection.execute(
        'SELECT current_generation FROM content.generations WHERE singleton FOR UPDATE'
    ).fetchone()['current_generation']
    current_palette_record = current_request_payload['palette']
    validate_palette_version_record(
        current_palette_record, read_palette_registration_layers(current_database_connection)
    )
    current_latest_record = current_database_connection.execute(
        'SELECT palette_version,document FROM content.palette_versions WHERE palette_id=%s ORDER BY palette_version DESC LIMIT 1',
        (current_palette_record['id'],),
    ).fetchone()
    if current_latest_record and current_latest_record['document'] == current_palette_record:
        return dict(generation=current_generation_number, created=False)
    current_next_version = current_latest_record['palette_version'] + 1 if current_latest_record else 1
    if (
        current_generation_number != current_request_payload['expectedGeneration']
        or current_next_version != current_palette_record['version']
    ):
        raise ContentRevisionConflict('팔레트 버전 또는 콘텐츠 세대가 변경되었습니다.')
    if current_latest_record and current_latest_record['document']['kind'] != current_palette_record['kind']:
        raise ValueError('팔레트 종류는 변경할 수 없습니다.')
    current_database_connection.execute(
        'INSERT INTO content.palette_versions (palette_id,palette_version,document) VALUES (%s,%s,%s)',
        (current_palette_record['id'], current_next_version, Jsonb(current_palette_record)),
    )
    current_database_connection.execute(
        'UPDATE content.generations SET current_generation=current_generation+1 WHERE singleton'
    )
    return dict(generation=current_generation_number + 1, created=True)


def read_map_palette_catalog(
    current_database_connection, current_palette_identifier=None, current_palette_version=None
):
    if (current_palette_identifier is None) != (current_palette_version is None):
        raise ValueError('영향 조회에는 팔레트 ID와 버전이 모두 필요합니다.')
    current_generation_number = read_content_generation_state(current_database_connection)['generation']
    current_palette_records = [
        current_record['document']
        for current_record in current_database_connection.execute(
            'SELECT document FROM content.palette_versions ORDER BY palette_id,palette_version'
        )
    ]
    current_map_usage = {}
    if current_palette_identifier is not None:
        current_binding_target = dict(id=current_palette_identifier, version=current_palette_version)
        for current_map_row in current_database_connection.execute(
            'SELECT document_path,document FROM content.map_palette_documents'
        ):
            current_edit_record = current_map_row['document']
            current_alias_names = {
                current_alias_name
                for current_alias_name, current_binding_record in current_edit_record['bindings'].items()
                if current_binding_record == current_binding_target
            }
            if current_alias_names:
                current_document_path = current_map_row['document_path']
                current_map_kind = MAP_KIND_BY_DIRECTORY[str(PurePosixPath(current_document_path).parent)]
                current_map_usage[current_document_path] = {
                    current_entry_reference: current_usage_records
                    for current_entry_reference, current_usage_records in collect_palette_entry_usage(
                        current_edit_record, current_map_kind
                    ).items()
                    if current_entry_reference.split('.')[0] in current_alias_names
                }
    if read_content_generation_state(current_database_connection)['generation'] != current_generation_number:
        raise ContentRevisionConflict('팔레트 조회 중 콘텐츠 세대가 변경되었습니다.')
    return dict(
        generation=current_generation_number, palettes=current_palette_records, usage=current_map_usage
    )


def validate_palette_map_change(
    current_database_connection, current_change_record, *, current_validation_cache=None
):
    """기존 관리도구가 검증한 실행 문서와 DB 팔레트로 복원한 문서가 같아야 한다."""
    import re
    from asset_service.map_palettes import expand_map_palette_document

    current_document_path = current_change_record['path']
    current_map_kind = MAP_KIND_BY_DIRECTORY.get(str(PurePosixPath(current_document_path).parent))
    current_edit_record = current_change_record['paletteDocument']
    if (
        not current_map_kind
        or not isinstance(current_edit_record, dict)
        or not isinstance(current_edit_record.get('bindings'), dict)
    ):
        raise ValueError('팔레트 적용 대상 또는 참조 형식 오류')
    if current_validation_cache is None:
        current_validation_cache = {}
    if 'layers' not in current_validation_cache:
        current_validation_cache['layers'] = read_palette_registration_layers(current_database_connection)
    current_registered_layers = current_validation_cache['layers']
    current_palette_versions = {}
    for current_alias_name, current_binding_record in current_edit_record['bindings'].items():
        if (
            not isinstance(current_alias_name, str)
            or not re.fullmatch(r'[a-z][a-z0-9_-]*', current_alias_name)
            or not isinstance(current_binding_record, dict)
            or set(current_binding_record) != {'id', 'version'}
            or not isinstance(current_binding_record['id'], str)
            or type(current_binding_record['version']) is not int
        ):
            raise ValueError('팔레트 별칭 또는 버전 오류')
        current_version_key = (current_binding_record['id'], current_binding_record['version'])
        if current_version_key in current_validation_cache:
            current_palette_versions[current_version_key] = current_validation_cache[current_version_key]
            continue
        current_version_row = current_database_connection.execute(
            'SELECT document FROM content.palette_versions WHERE palette_id=%s AND palette_version=%s',
            current_version_key,
        ).fetchone()
        if not current_version_row:
            raise ValueError('등록되지 않은 팔레트 버전')
        validate_palette_version_record(current_version_row['document'], current_registered_layers)
        current_palette_versions[current_version_key] = current_version_row['document']
        current_validation_cache[current_version_key] = current_version_row['document']
    current_terrain_codes = read_palette_terrain_codes(current_database_connection, current_map_kind)
    try:
        current_expanded_document = expand_map_palette_document(
            current_edit_record, current_map_kind, current_terrain_codes, current_palette_versions
        )
    except (KeyError, TypeError, AttributeError) as current_input_error:
        raise ValueError('팔레트 편집 문서 구조 오류') from current_input_error
    from asset_service.registrations import canonical

    if canonical(current_expanded_document) != canonical(current_change_record['document']):
        raise ValueError('팔레트 복원 결과와 실행 맵이 다릅니다.')


def verify_published_palette_documents(current_database_connection):
    # 원장 병합은 맵과 팔레트가 서로 다른 커밋에서 올 수 있으므로 최종 조합을 다시 검사한다.
    current_validation_cache = {}
    for current_edit_row in current_database_connection.execute(
        'SELECT document_path,document FROM content.map_palette_documents'
    ):
        current_document_path = current_edit_row['document_path']
        current_runtime_document = read_map_document_records(
            current_database_connection, current_document_path
        )
        validate_palette_map_change(
            current_database_connection,
            dict(
                path=current_document_path,
                document=current_runtime_document,
                paletteDocument=current_edit_row['document'],
            ),
            current_validation_cache=current_validation_cache,
        )


def read_palette_terrain_codes(current_database_connection, current_map_kind):
    # 편집 범례의 의미만 확인한다. 실제 통행·비용은 게임 서버가 판정한다.
    current_terrain_codes = read_map_document_records(current_database_connection, TERRAIN_CODE_DOCUMENT)[
        'data'
    ]
    if current_map_kind == CITY_MAP_KIND:
        current_terrain_codes = dict(
            d='dry-soil-branches',
            s='stone',
            g='grass',
            p='paving',
            w='water',
            h='shallow-water',
            q='deep-water',
            r='reed-bed',
            v='gravel',
            b='boulder',
        )
    elif current_map_kind == BATTLE_MAP_KIND:
        current_terrain_codes = dict(
            current_terrain_codes, r='rock', t='thicket', e='reed-bed', y='tree-base', R='dry-soil-branches'
        )
    return current_terrain_codes


def validate_palette_grid(path: str, document: dict) -> None:
    """문서 구조를 검사한 뒤 팔레트 복원에 필요한 문자열 격자가 있는지 확인한다."""
    kind = MAP_KIND_BY_DIRECTORY.get(str(PurePosixPath(path).parent))
    if kind is None:
        raise ValueError(f'팔레트를 지원하지 않는 맵입니다: {path}')
    rows = document['data'].get(MAP_GRID_BY_KIND[kind])
    if not isinstance(rows, list) or not rows or not all(isinstance(row, str) for row in rows):
        raise ValueError(f'팔레트 지형 격자 오류: {path}')


def reconcile_palette_edit(current_database_connection, current_document_path, current_map_document):
    """배치 ID와 좌표를 기준으로 기존 별칭을 보존하고 새 재료는 유일한 후보만 연결한다."""
    from copy import deepcopy
    from asset_service.map_palettes import iterate_map_texture_slots

    current_saved_row = current_database_connection.execute(
        'SELECT document FROM content.map_palette_documents WHERE document_path=%s', (current_document_path,)
    ).fetchone()
    if not current_saved_row:
        raise ContentRevisionConflict('편집할 팔레트 문서가 없습니다.')
    current_previous_edit = current_saved_row['document']
    current_map_kind = MAP_KIND_BY_DIRECTORY[str(PurePosixPath(current_document_path).parent)]
    current_terrain_codes = read_palette_terrain_codes(current_database_connection, current_map_kind)
    current_reference_choices = {}
    for current_alias_name, current_binding_record in current_previous_edit['bindings'].items():
        current_palette_row = current_database_connection.execute(
            'SELECT document FROM content.palette_versions WHERE palette_id=%s AND palette_version=%s',
            (current_binding_record['id'], current_binding_record['version']),
        ).fetchone()
        if not current_palette_row:
            raise ValueError('연결된 팔레트 버전이 없습니다.')
        for current_entry_name, current_entry_data in current_palette_row['document']['entries'].items():
            current_layer_name = current_entry_data.get('layer', BILLBOARD_PALETTE_KIND)
            current_asset_key = current_entry_data.get('terrainId', current_entry_data.get('textureKey'))
            current_reference_choices.setdefault((current_layer_name, current_asset_key), []).append(
                current_alias_name + '.' + current_entry_name
            )

    def resolve_existing_reference(current_layer_name, current_asset_key, current_previous_reference):
        current_matching_entries = current_reference_choices.get((current_layer_name, current_asset_key), [])
        if current_previous_reference in current_matching_entries:
            return current_previous_reference
        if len(current_matching_entries) != 1:
            raise ValueError('연결된 팔레트에서 항목을 하나로 결정할 수 없습니다: ' + str(current_asset_key))
        return current_matching_entries[0]

    def identify_texture_slot(current_layer_name, current_target_record):
        if 'id' in current_target_record:
            return current_layer_name, current_target_record['id']
        current_cell_position = current_target_record.get('position', {})
        return current_layer_name, current_cell_position.get('column'), current_cell_position.get('row')

    current_previous_slots = {
        identify_texture_slot(current_layer_name, current_target_record): current_target_record[
            current_reference_field
        ]
        for current_target_record, _, current_reference_field, current_layer_name in iterate_map_texture_slots(
            current_previous_edit['document']['data']
        )
    }
    current_edit_document = deepcopy(current_map_document)
    current_map_data = current_edit_document['data']
    current_terrain_legend = {}
    for current_grid_code in sorted(set(''.join(current_map_data[MAP_GRID_BY_KIND[current_map_kind]]))):
        current_terrain_legend[current_grid_code] = resolve_existing_reference(
            TERRAIN_LAYER_NAME,
            current_terrain_codes.get(current_grid_code),
            current_previous_edit['terrainLegend'].get(current_grid_code),
        )
    for (
        current_target_record,
        current_texture_field,
        current_reference_field,
        current_layer_name,
    ) in iterate_map_texture_slots(current_map_data):
        current_slot_key = identify_texture_slot(current_layer_name, current_target_record)
        current_target_record[current_reference_field] = resolve_existing_reference(
            current_layer_name,
            current_target_record.pop(current_texture_field, None),
            current_previous_slots.get(current_slot_key),
        )
    return dict(
        schemaVersion=2,
        bindings=current_previous_edit['bindings'],
        terrainLegend=current_terrain_legend,
        document=current_edit_document,
    )

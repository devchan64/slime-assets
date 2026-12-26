"""편집용 팔레트와 실행 맵 사이의 변환. 지형 코드표는 소비자가 문맥별로 제공한다."""

from copy import deepcopy
from functools import partial
from slime_engine.city import TERRAIN_ROWS
from asset_service.asset_edit_contracts import WARD_TOWER_KIND

TEXTURE_KEY_FIELD = 'textureKey'
TERRAIN_ID_FIELD = 'terrainId'
GROUND_LAYER_NAME = 'ground'
DECAL_LAYER_NAME = 'decal'
CITY_MAP_KIND = 'city'
FIELD_MAP_KIND = 'field'
BATTLE_MAP_KIND = 'battle'
TILE_PALETTE_KIND = 'tile'
BILLBOARD_PALETTE_KIND = 'billboard'
TERRAIN_LAYER_NAME = 'terrain'
CLIFF_LAYER_NAME = 'cliff'
MAP_GRID_BY_KIND = {CITY_MAP_KIND: TERRAIN_ROWS, FIELD_MAP_KIND: 'rows', BATTLE_MAP_KIND: 'terrain'}
MAP_TEXTURE_COLLECTIONS = {
    'objects': BILLBOARD_PALETTE_KIND,
    'groundOverrides': GROUND_LAYER_NAME,
    'cliffOverrides': CLIFF_LAYER_NAME,
    'groundDecals': DECAL_LAYER_NAME,
}


def iterate_map_texture_slots(current_map_data):
    """구조물과 배치 순서를 유지한 채 외형 참조가 있는 위치만 반환한다."""
    if 'cliffTextureKey' in current_map_data or 'cliffEntryRef' in current_map_data:
        yield current_map_data, 'cliffTextureKey', 'cliffEntryRef', CLIFF_LAYER_NAME
    for current_collection_name, current_layer_name in MAP_TEXTURE_COLLECTIONS.items():
        placements = current_map_data.get(current_collection_name, [])
        if not isinstance(placements, list):
            raise ValueError(f'팔레트 배치 목록 오류: {current_collection_name}')
        for current_placement_record in placements:
            if not isinstance(current_placement_record, dict):
                raise ValueError(f'팔레트 배치 형식 오류: {current_collection_name}')
            if current_placement_record.get('kind') == WARD_TOWER_KIND:
                continue
            yield current_placement_record, TEXTURE_KEY_FIELD, 'entryRef', current_layer_name


def encode_map_palette_document(
    current_source_document, current_map_kind, current_terrain_codes, current_entry_lookup
):
    """이관 시에만 (레이어, 원본 ID)로 별칭을 선택한다. 편집 중에는 기존 별칭을 보존한다."""
    current_map_document = deepcopy(current_source_document)
    current_map_data = current_map_document['data']
    current_grid_rows = current_map_data[MAP_GRID_BY_KIND[current_map_kind]]
    current_map_bindings = {}

    def bind_palette_entry(current_layer_name, current_asset_identifier):
        current_palette_alias, current_palette_version, current_entry_name = current_entry_lookup[
            current_layer_name, current_asset_identifier
        ]
        if (
            current_map_bindings.setdefault(current_palette_alias, current_palette_version)
            != current_palette_version
        ):
            raise ValueError('팔레트 별칭 충돌')
        return current_palette_alias + '.' + current_entry_name

    current_terrain_legend = {
        current_grid_code: bind_palette_entry(TERRAIN_LAYER_NAME, current_terrain_codes[current_grid_code])
        for current_grid_code in sorted(set(''.join(current_grid_rows)))
    }
    for (
        current_target_record,
        current_texture_field,
        current_reference_field,
        current_layer_name,
    ) in iterate_map_texture_slots(current_map_data):
        if current_reference_field in current_target_record:
            raise ValueError('이미 팔레트 참조가 있는 맵입니다.')
        current_target_record[current_reference_field] = bind_palette_entry(
            current_layer_name, current_target_record.pop(current_texture_field)
        )
    return dict(
        schemaVersion=2,
        bindings=deepcopy(current_map_bindings),
        terrainLegend=current_terrain_legend,
        document=current_map_document,
    )


def palette_asset_field(current_layer_name: str) -> str:
    return TERRAIN_ID_FIELD if current_layer_name == TERRAIN_LAYER_NAME else TEXTURE_KEY_FIELD


def resolve_palette_entry(
    current_map_bindings: dict, current_palette_versions: dict, current_reference_value, current_layer_name: str
) -> str:
    """별칭에 고정된 버전에서 현재 레이어와 일치하는 항목만 읽는다."""
    if not isinstance(current_reference_value, str) or current_reference_value.count('.') != 1:
        raise ValueError('팔레트 항목 참조 오류')
    current_palette_alias, current_entry_name = current_reference_value.split('.')
    try:
        current_binding_record = current_map_bindings[current_palette_alias]
        current_palette_identifier = current_binding_record['id']
        current_version_number = current_binding_record['version']
        if type(current_version_number) is not int or current_version_number < 1:
            raise ValueError('팔레트 버전 오류')
        current_palette_record = current_palette_versions[
            current_palette_identifier, current_version_number
        ]
        current_entry_record = current_palette_record['entries'][current_entry_name]
        if current_layer_name == BILLBOARD_PALETTE_KIND:
            if current_palette_record['kind'] != BILLBOARD_PALETTE_KIND or set(current_entry_record) != {
                TEXTURE_KEY_FIELD
            }:
                raise ValueError('빌보드 팔레트 항목 오류')
        elif (
            current_palette_record['kind'] != TILE_PALETTE_KIND
            or current_entry_record['layer'] != current_layer_name
        ):
            raise ValueError('타일 팔레트 레이어 오류')
        return current_entry_record[
            palette_asset_field(current_layer_name)
        ]
    except (KeyError, TypeError) as current_lookup_error:
        raise ValueError('팔레트 참조 누락: ' + current_reference_value) from current_lookup_error


def expand_map_palette_document(
    current_edit_record, current_map_kind, current_terrain_codes, current_palette_versions
):
    """버전이 고정된 팔레트를 기존 게임 문서로 복원한다. 외형 변경으로 지형 판정을 바꾸지 않는다."""
    if (
        set(current_edit_record) != {'schemaVersion', 'bindings', 'terrainLegend', 'document'}
        or current_edit_record['schemaVersion'] != 2
    ):
        raise ValueError('맵 팔레트 문서 형식 오류')
    current_map_document = deepcopy(current_edit_record['document'])
    current_map_data = current_map_document['data']
    current_map_bindings = current_edit_record['bindings']
    current_terrain_legend = current_edit_record['terrainLegend']
    current_grid_rows = current_map_data[MAP_GRID_BY_KIND[current_map_kind]]

    resolve_bound_entry = partial(resolve_palette_entry, current_map_bindings, current_palette_versions)
    if set(current_terrain_legend) != set(''.join(current_grid_rows)):
        raise ValueError('지형 범례와 격자 불일치')
    for current_grid_code, current_entry_reference in current_terrain_legend.items():
        if resolve_bound_entry(current_entry_reference, TERRAIN_LAYER_NAME) != current_terrain_codes.get(
            current_grid_code
        ):
            raise ValueError('지형 코드 의미 변경: ' + current_grid_code)
    for (
        current_target_record,
        current_texture_field,
        current_reference_field,
        current_layer_name,
    ) in iterate_map_texture_slots(current_map_data):
        if current_texture_field in current_target_record:
            raise ValueError('외형 직접 지정과 팔레트 참조 혼용 금지')
        current_target_record[current_texture_field] = resolve_bound_entry(
            current_target_record.pop(current_reference_field, None), current_layer_name
        )
    return current_map_document


def validate_palette_version_record(current_palette_record, current_registered_layers):
    """등록부에서 만든 레이어별 허용 ID 집합을 기준으로 미사용 항목도 검사한다."""
    import re

    if not isinstance(current_palette_record, dict) or set(current_palette_record) != {
        'id',
        'version',
        'kind',
        'entries',
    }:
        raise ValueError('팔레트 필드 오류')
    current_identifier_pattern = re.compile(r'[a-z][a-z0-9_-]*')
    current_palette_kind = current_palette_record['kind']
    current_palette_entries = current_palette_record['entries']
    if (
        not isinstance(current_palette_record['id'], str)
        or not current_identifier_pattern.fullmatch(current_palette_record['id'])
        or type(current_palette_record['version']) is not int
        or current_palette_record['version'] < 1
        or current_palette_kind not in (TILE_PALETTE_KIND, BILLBOARD_PALETTE_KIND)
        or not isinstance(current_palette_entries, dict)
        or not current_palette_entries
    ):
        raise ValueError('팔레트 ID·버전·종류·항목 오류')
    for current_entry_name, current_entry_record in current_palette_entries.items():
        if (
            not isinstance(current_entry_name, str)
            or not current_identifier_pattern.fullmatch(current_entry_name)
            or not isinstance(current_entry_record, dict)
        ):
            raise ValueError('팔레트 항목 이름 또는 형식 오류')
        current_layer_name = (
            BILLBOARD_PALETTE_KIND
            if current_palette_kind == BILLBOARD_PALETTE_KIND
            else current_entry_record.get('layer')
        )
        if current_palette_kind == TILE_PALETTE_KIND and current_layer_name not in (
            TERRAIN_LAYER_NAME,
            GROUND_LAYER_NAME,
            CLIFF_LAYER_NAME,
            DECAL_LAYER_NAME,
        ):
            raise ValueError('타일 팔레트 레이어 오류')
        current_asset_field = palette_asset_field(current_layer_name)
        current_allowed_fields = (
            {current_asset_field}
            if current_layer_name == BILLBOARD_PALETTE_KIND
            else {'layer', current_asset_field}
        )
        if (
            set(current_entry_record) != current_allowed_fields
            or not isinstance(current_entry_record[current_asset_field], str)
            or current_entry_record[current_asset_field]
            not in current_registered_layers.get(current_layer_name, ())
        ):
            raise ValueError('등록되지 않은 팔레트 항목 또는 속성 재정의: ' + current_entry_name)


def collect_palette_entry_usage(current_edit_record, current_map_kind):
    """독립 버전 교체 전에 각 항목이 실제로 쓰인 좌표와 배치 ID를 집계한다."""
    current_map_data = current_edit_record['document']['data']
    current_usage_records = {}
    for current_row_index, current_grid_row in enumerate(
        current_map_data[MAP_GRID_BY_KIND[current_map_kind]]
    ):
        for current_column_index, current_grid_code in enumerate(current_grid_row):
            current_entry_reference = current_edit_record['terrainLegend'][current_grid_code]
            current_usage_records.setdefault(current_entry_reference, []).append(
                dict(
                    layer=TERRAIN_LAYER_NAME,
                    position=dict(column=current_column_index, row=current_row_index),
                )
            )
    for current_target_record, _, current_reference_field, current_layer_name in iterate_map_texture_slots(
        current_map_data
    ):
        current_usage_record = dict(layer=current_layer_name)
        if current_target_record is current_map_data:
            current_usage_record['scope'] = 'map'
        else:
            current_usage_record['position'] = deepcopy(current_target_record['position'])
            if 'id' in current_target_record:
                current_usage_record['id'] = current_target_record['id']
        current_usage_records.setdefault(current_target_record[current_reference_field], []).append(
            current_usage_record
        )
    return current_usage_records


def select_palette_reference(choices, layer, asset_key, previous):
    """기존 별칭이 유효하면 유지하고 새로 연결할 때는 후보가 하나여야 한다."""
    if not isinstance(asset_key, str):
        raise ValueError(f'팔레트 재료 키 오류: {layer}')
    matches = choices.get((layer, asset_key), [])
    if previous in matches:
        return previous
    if len(matches) != 1:
        raise ValueError(f'연결된 팔레트에서 항목을 하나로 결정할 수 없습니다: {asset_key}')
    return matches[0]


def texture_slot_key(layer, target):
    """이동할 수 있는 배치는 ID, 고정 외형은 좌표로 이전 선택을 찾는다."""
    if 'id' in target:
        if not isinstance(target['id'], str):
            raise ValueError('팔레트 배치 ID 오류')
        return layer, target['id']
    if 'position' not in target:
        return layer, None, None
    position = target['position']
    if not isinstance(position, dict) or any(
        type(position.get(axis)) is not int for axis in ('column', 'row')
    ):
        raise ValueError('팔레트 배치 좌표 오류')
    return layer, position['column'], position['row']


def restore_palette_references(document, previous, kind, terrain_codes, choices):
    """실행 문서 사본만 바꿔 모호한 참조가 있어도 요청과 기존 문서를 그대로 둔다."""
    previous_slots = {
        texture_slot_key(layer, target): target[reference]
        for target, _, reference, layer in iterate_map_texture_slots(previous['document']['data'])
    }
    edited = deepcopy(document)
    data = edited['data']
    codes = sorted(set(''.join(data[MAP_GRID_BY_KIND[kind]])))
    legend = {
        code: select_palette_reference(
            choices, TERRAIN_LAYER_NAME, terrain_codes.get(code), previous['terrainLegend'].get(code)
        )
        for code in codes
    }
    for target, texture, reference, layer in iterate_map_texture_slots(data):
        slot = texture_slot_key(layer, target)
        target[reference] = select_palette_reference(
            choices, layer, target.pop(texture, None), previous_slots.get(slot)
        )
    return dict(schemaVersion=2, bindings=previous['bindings'], terrainLegend=legend, document=edited)

"""공개 테이블의 결정적 직렬화. 실행 상태와 감사 데이터는 열거하지 않는다."""

from decimal import Decimal
from hashlib import sha256
import json
import re
from textwrap import indent

from psycopg import sql
from asset_service.sprite_row_columns import (
    SpriteProfileColumn,
    SpriteSheetColumn,
    SHEET_IMAGE_COLUMNS,
)
from asset_service.animation_projection import (
    ANIMATION_DETAIL_LAYOUTS,
    EFFECT_ASSET_TABLE,
    IMAGE_VERSION_TABLE,
    REGISTRATION_SOURCE_LAYOUTS,
    SPRITE_SHEET_TABLE,
)
from asset_service.registrations import (
    SPRITE_BINDING_TABLE,
    GARAM_PLAYER_PROFILE,
    IMAGE_LEDGER_FILENAME,
    SPRITE_PROFILE_TABLE,
    CATALOG, TABLE, read_rows, sheet_actor_id, split_file,
)
from asset_service.map_ledger import (
    MAP_DOCUMENTS_TABLE,
    MAP_FILE_PATTERN,
    MAP_GRID_CELLS_TABLE,
    MAP_OBJECT_RECORDS_TABLE,
    MAP_TABLE_NAMES,
    decode_map_files,
    encode_map_files,
)
from asset_service.ledger_yaml import (
    LEDGER_MANIFEST_NAME,
    LEDGER_SCHEMA_VERSION,
    load_manifest_document,
    read_verified_ledger_bytes,
    resolve_ledger_path,
    is_ledger_digest,
    dump_yaml,
    load_yaml,
    table_yaml,
    table_rows,
)

from asset_service.content_asset_contracts import BILLBOARD_PROPERTY_COLUMN_NAMES, BILLBOARD_SHAPE_COLUMN
from asset_service.content_map_documents import validate_public_map_path
from asset_service.content_snapshots import PUBLIC_ASSET_METADATA_FIELDS

LEGACY_MAP_DOCUMENTS_FILE = f'{MAP_DOCUMENTS_TABLE}.yaml'
BILLBOARD_ASSETS_TABLE = 'billboard_assets'
BILLBOARD_PROPERTIES_TABLE = 'billboard_properties'
ASSET_TYPES_TABLE = 'asset_types'
BUILDING_PROPERTIES_TABLE = 'building_properties'
PALETTE_VERSIONS_TABLE = 'palette_versions'
MAP_PALETTE_DOCUMENTS_TABLE = 'map_palette_documents'

# 앞쪽 열이 기본키이고 테이블 순서는 부모 → 자식이다. 새 DB 열은 검토 전까지 공개하지 않는다.
PUBLIC_TABLE_LAYOUTS = {
    TABLE: (2, 'management_id version owner_file document'),
    ASSET_TYPES_TABLE: (1, 'asset_type display_name'),
    IMAGE_VERSION_TABLE: REGISTRATION_SOURCE_LAYOUTS[IMAGE_VERSION_TABLE],
    BILLBOARD_ASSETS_TABLE: (
        1,
        'asset_id asset_type display_name image_id image_version asset_revision retired metadata',
    ),
    BILLBOARD_PROPERTIES_TABLE: (1, 'asset_id ' + ' '.join(BILLBOARD_PROPERTY_COLUMN_NAMES.values())),
    BUILDING_PROPERTIES_TABLE: (1, 'asset_id anchor_x anchor_y display_adjustments'),
    EFFECT_ASSET_TABLE: REGISTRATION_SOURCE_LAYOUTS[EFFECT_ASSET_TABLE],
    MAP_DOCUMENTS_TABLE: (
        1,
        'document_path management_id document_revision document_metadata grid_formats object_field_present',
    ),
    PALETTE_VERSIONS_TABLE: (2, 'palette_id palette_version document'),
    MAP_PALETTE_DOCUMENTS_TABLE: (1, 'document_path document'),
    MAP_GRID_CELLS_TABLE: (4, 'document_path grid_field tile_row tile_column cell_value'),
    MAP_OBJECT_RECORDS_TABLE: (
        2,
        'document_path object_id object_order asset_id tile_column tile_row object_metadata',
    ),
    SPRITE_PROFILE_TABLE: (1, 'profile_id actor_kind display_name artwork_direction retired height_percent'),
    SPRITE_SHEET_TABLE: REGISTRATION_SOURCE_LAYOUTS[SPRITE_SHEET_TABLE],
    **ANIMATION_DETAIL_LAYOUTS,
    SPRITE_BINDING_TABLE: (
        3,
        'profile_id context action animation_id sheet_version clip_id playback_fps body_height scale_ratio fixed_frame_index',
    ),
}
PALETTE_LEDGER_TABLE_NAMES = frozenset((PALETTE_VERSIONS_TABLE, MAP_PALETTE_DOCUMENTS_TABLE))
ACTOR_TABLE_NAMES = frozenset(
    current_table_name
    for current_table_name in PUBLIC_TABLE_LAYOUTS
    if current_table_name.startswith('sprite_') or current_table_name == IMAGE_VERSION_TABLE
)
COMPANION_ID_PATTERN = re.compile(r'[a-z][a-z0-9_-]{0,63}')
ACTOR_FILE_PATTERN = re.compile(
    r'actors/(?:(?:player|monster)-[a-z][a-z0-9_-]*|companion-' + COMPANION_ID_PATTERN.pattern + r')\.yaml'
)
IMMUTABLE_TABLE_NAMES = {
    IMAGE_VERSION_TABLE,
    SPRITE_SHEET_TABLE,
    *ANIMATION_DETAIL_LAYOUTS,
    PALETTE_VERSIONS_TABLE,
}
PRIVATE_FIELD_PATTERN = re.compile(
    r'^(?:password|secret|token|api_?key|access_?token|changed_?by|editor_?email|internal_?prompt|draft|monster_?spawns?|mob_?spawns?|private|unpublished|credentials?|authorization|session_?id|player_?id|user_?id|account_?id|refresh_?token|private_?key|client_?secret|database_?url)$',
    re.I,
)


def encode_ledger_value(current_data_value):
    # JSON 흐름 표기는 YAML 1.2의 부분집합이다. numeric 열은 정밀도 손실 없이 10진 문자열로 고정한다.
    return json.dumps(
        current_data_value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(',', ':')
    ).encode()


def hash_ledger_bytes(current_file_bytes):
    return sha256(current_file_bytes).hexdigest()


def reject_private_values(current_data_value):
    if isinstance(current_data_value, dict):
        for current_field_name, current_field_value in current_data_value.items():
            if PRIVATE_FIELD_PATTERN.fullmatch(current_field_name):
                raise ValueError('공개 원장에 허용되지 않는 필드 ' + current_field_name)
            reject_private_values(current_field_value)
    elif isinstance(current_data_value, list):
        for current_list_item in current_data_value:
            reject_private_values(current_list_item)
    elif isinstance(current_data_value, str) and current_data_value.startswith(
        ('/home/', '/Users/', '/tmp/', 'file://', 'postgres://', 'postgresql://', 'Bearer ', '-----BEGIN ')
    ):
        raise ValueError('공개 원장에 로컬 경로가 포함되어 있습니다.')


def validate_table_record(current_table_name, current_row_values):
    if current_table_name == SPRITE_PROFILE_TABLE:
        actor_height_percent = current_row_values[SpriteProfileColumn.HEIGHT_PERCENT]
        if actor_height_percent is not None and (
            type(actor_height_percent) is not int or not 0 < actor_height_percent <= 2147483647
        ):
            raise ValueError('인물 키 비율은 양의 정수여야 합니다.')
        if tuple(current_row_values[:2]) == GARAM_PLAYER_PROFILE and actor_height_percent != 100:
            raise ValueError('가람의 기준 키 비율은 100입니다.')
    if current_table_name.startswith('map_'):
        validate_public_map_path(current_row_values[0])
    if current_table_name == SPRITE_SHEET_TABLE:
        current_source_metadata = current_row_values[SpriteSheetColumn.SOURCE_METADATA]
        if not isinstance(current_source_metadata, dict) or any(
            current_field_name in current_source_metadata
            for current_field_name in (
                'legacyPath',
                'sha256',
                'image',
                'width',
                'height',
                'animation',
                'frame_count',
                'frameCount',
            )
        ):
            raise ValueError('시트 출처 이관 또는 중복 필드 확인 필요')
        if hash_ledger_bytes(encode_ledger_value(current_source_metadata)) != current_row_values[SpriteSheetColumn.SOURCE_SHA256]:
            raise ValueError('시트 출처 콘텐츠 해시 불일치')
    if (
        current_table_name == BILLBOARD_ASSETS_TABLE
        and set(current_row_values[-1]) - PUBLIC_ASSET_METADATA_FIELDS
    ):
        raise ValueError('빌보드 공개 메타데이터 필드 오류')
    if current_table_name == EFFECT_ASSET_TABLE:
        if set(current_row_values[1]) - {
            'id',
            'name',
            'image',
            'renderer',
            'columns',
            'rows',
            'frames',
            'animation',
            'animationData',
            'alignment',
        }:
            raise ValueError('이펙트 공개 메타데이터 필드 오류')
    reject_private_values(current_row_values)


def normalize_table_value(current_column_value):
    if isinstance(current_column_value, Decimal):
        if not current_column_value.is_finite():
            raise ValueError('유한한 numeric 값이 필요합니다.')
        current_decimal_text = format(current_column_value, 'f')
        return (
            (
                current_decimal_text.rstrip('0').rstrip('.')
                if '.' in current_decimal_text
                else current_decimal_text
            )
            if current_column_value
            else '0'
        )
    return current_column_value


def read_public_table(current_database_connection, current_table_name):
    current_key_length, current_column_text = PUBLIC_TABLE_LAYOUTS[current_table_name]
    current_column_names = current_column_text.split()
    current_table_query = sql.SQL('SELECT {} FROM content.{}').format(
        sql.SQL(',').join(map(sql.Identifier, current_column_names)), sql.Identifier(current_table_name)
    )
    current_table_records = {}
    for current_record_values in current_database_connection.execute(current_table_query):
        current_row_values = [
            normalize_table_value(current_record_values[current_column_name])
            for current_column_name in current_column_names
        ]
        current_table_records[tuple(current_row_values[:current_key_length])] = current_row_values
    return current_table_records


def encode_table_rows(current_table_name, current_table_records, include_table_yaml=True, *, legacy_billboard_layout=False):
    current_key_length, current_column_text = PUBLIC_TABLE_LAYOUTS[current_table_name]
    if legacy_billboard_layout and current_table_name == BILLBOARD_PROPERTIES_TABLE:
        current_column_text = current_column_text.removesuffix(' ' + BILLBOARD_SHAPE_COLUMN)
    current_encoded_rows = []
    current_content_digest = sha256()
    for current_record_key in sorted(current_table_records):
        current_row_values = current_table_records[current_record_key]
        if tuple(current_row_values[:current_key_length]) != current_record_key or len(
            current_row_values
        ) != len(current_column_text.split()):
            raise ValueError('원장 행 계약 불일치 ' + current_table_name)
        validate_table_record(current_table_name, current_row_values)
        current_row_bytes = encode_ledger_value(current_row_values)
        current_content_digest.update(current_row_bytes + b'\n')
        current_encoded_rows.append(current_row_values)
    current_table_bytes = (
        table_yaml(current_column_text.split(), current_encoded_rows) if include_table_yaml else None
    )
    return {
        'count': len(current_table_records),
        'sha256': current_content_digest.hexdigest(),
    }, current_table_bytes


def build_table_files(current_table_name, current_table_records):
    current_descriptor, current_table_bytes = encode_table_rows(current_table_name, current_table_records)
    if current_table_name in PALETTE_LEDGER_TABLE_NAMES and not current_table_records:
        return dict(current_descriptor, files={}), {}
    current_file_name = current_table_name + '.yaml'
    current_file_bytes = current_table_bytes
    current_descriptor['files'] = {current_file_name: hash_ledger_bytes(current_file_bytes)}
    return current_descriptor, {current_file_name: current_file_bytes}


def describe_map_tables(current_map_tables):
    return {
        current_table_name: dict(
            encode_table_rows(
                current_table_name, current_map_tables[current_table_name], include_table_yaml=False
            )[0],
            files={},
        )
        for current_table_name in MAP_TABLE_NAMES
    }


def build_map_files(current_map_tables):
    current_map_descriptors = describe_map_tables(current_map_tables)
    current_map_files = encode_map_files(current_map_tables)
    # 세 테이블이 물리 파일을 공유하므로 문서 항목에만 파일 해시를 기록한다.
    current_map_descriptors[MAP_DOCUMENTS_TABLE]['files'] = {
        current_file_name: hash_ledger_bytes(current_file_bytes)
        for current_file_name, current_file_bytes in current_map_files.items()
    }
    return current_map_descriptors, current_map_files


def uses_map_files(current_table_descriptors):
    return LEGACY_MAP_DOCUMENTS_FILE not in current_table_descriptors[MAP_DOCUMENTS_TABLE]['files']


def load_map_tables(current_ledger_root, current_table_descriptors):
    if not uses_map_files(current_table_descriptors):
        return {
            current_table_name: load_ledger_table(
                current_ledger_root, current_table_name, current_table_descriptors[current_table_name]
            )
            for current_table_name in MAP_TABLE_NAMES
        }
    current_map_files = {}
    current_file_hashes = current_table_descriptors[MAP_DOCUMENTS_TABLE]['files']
    for current_file_name, current_file_hash in current_file_hashes.items():
        current_file_bytes = read_verified_ledger_bytes(current_ledger_root, current_file_name, current_file_hash)
        current_map_files[current_file_name] = split_file(current_file_bytes)[0]
    current_map_tables = decode_map_files(current_map_files)
    current_map_descriptors = describe_map_tables(current_map_tables)
    current_map_descriptors[MAP_DOCUMENTS_TABLE]['files'] = current_file_hashes
    if any(
        current_map_descriptors[current_table_name] != current_table_descriptors[current_table_name]
        for current_table_name in MAP_TABLE_NAMES
    ):
        raise ValueError('맵 원장 테이블 해시 또는 행 수 불일치')
    return current_map_tables


def build_actor_files(current_table_records, *, owners=None):
    """선택되지 않은 구버전도 원본 경로가 지정하는 배우 원장에 한 번만 기록한다."""
    current_actor_files = {}
    current_owner_files = {}
    for current_profile_row in current_table_records[SPRITE_PROFILE_TABLE].values():
        current_actor_id, current_actor_kind = current_profile_row[:2]
        current_file_name = 'actors/' + current_actor_kind + '-' + current_actor_id + '.yaml'
        if not ACTOR_FILE_PATTERN.fullmatch(current_file_name):
            raise ValueError('외형 원장 경로 오류')
        current_owner_files[current_actor_id] = current_file_name
        current_actor_files[current_file_name] = {
            current_table_name: {} for current_table_name in ACTOR_TABLE_NAMES
        }
    current_sheet_files = {}
    current_image_files = {}
    for current_sheet_key, current_sheet_row in current_table_records[SPRITE_SHEET_TABLE].items():
        current_actor_id = sheet_actor_id(
            current_sheet_row[SpriteSheetColumn.METADATA_PATH], current_sheet_row[SpriteSheetColumn.ANIMATION_ID]
        )
        if current_actor_id not in current_owner_files:
            raise ValueError('시트 소유자 프로필 누락 ' + current_actor_id)
        current_file_name = current_owner_files[current_actor_id]
        current_sheet_files[current_sheet_key] = current_file_name
        current_image_key = tuple(current_sheet_row[SHEET_IMAGE_COLUMNS])
        if current_image_files.setdefault(current_image_key, current_file_name) != current_file_name:
            current_image_files[current_image_key] = None
    current_descriptors = {}
    current_shared_images = {}
    for current_table_name in sorted(ACTOR_TABLE_NAMES):
        current_rows = current_table_records[current_table_name]
        current_descriptors[current_table_name] = encode_table_rows(current_table_name, current_rows)[0]
        for current_row_key, current_row_values in current_rows.items():
            if current_table_name == IMAGE_VERSION_TABLE:
                current_file_name = current_image_files.get(current_row_key)
                if current_file_name is None:
                    if owners is not None:
                        owners[current_table_name, current_row_key] = IMAGE_LEDGER_FILENAME
                    current_shared_images[current_row_key] = current_row_values
                    continue
            elif current_table_name in (SPRITE_PROFILE_TABLE, SPRITE_BINDING_TABLE):
                current_file_name = current_owner_files[current_row_key[0]]
            else:
                current_file_name = current_sheet_files[current_row_key[:2]]
            if owners is not None:
                owners[current_table_name, current_row_key] = current_file_name
            current_actor_files[current_file_name][current_table_name][current_row_key] = current_row_values
    current_image_descriptor, current_files = build_table_files(IMAGE_VERSION_TABLE, current_shared_images)
    current_actor_hashes = {}
    for current_file_name, current_actor_tables in current_actor_files.items():
        current_file_bytes = ''.join(
            name + ':\n' + indent(encode_table_rows(name, current_actor_tables[name])[1].decode(), '  ')
            for name in sorted(ACTOR_TABLE_NAMES)
        ).encode()
        current_files[current_file_name] = current_file_bytes
        current_actor_hashes[current_file_name] = hash_ledger_bytes(current_file_bytes)
    for current_table_name, current_descriptor in current_descriptors.items():
        current_descriptor['files'] = current_actor_hashes.copy()
    current_descriptors[IMAGE_VERSION_TABLE]['files'].update(current_image_descriptor['files'])
    return current_descriptors, current_files


def build_ledger_manifest(current_table_descriptors):
    if set(current_table_descriptors) != set(PUBLIC_TABLE_LAYOUTS):
        raise ValueError('공개 테이블 목록 불일치')
    # 서로 다른 DB의 로컬 세대 번호와 무관하게 동일 콘텐츠는 동일한 세대 식별자를 가진다.
    # 배우 파일 안의 여덟 테이블은 하나의 물리 파일 해시를 공유한다.
    current_actor_hashes = current_table_descriptors[SPRITE_PROFILE_TABLE]['files']
    current_manifest_tables = {}
    for current_table_name, current_descriptor in current_table_descriptors.items():
        # 최초 팔레트 발행 전에는 기존 매니페스트 바이트와 세대 해시를 유지한다.
        if (
            current_table_name in PALETTE_LEDGER_TABLE_NAMES
            and current_descriptor == build_table_files(current_table_name, {})[0]
        ):
            continue
        if current_table_name in ACTOR_TABLE_NAMES:
            current_file_hashes = current_descriptor['files']
            if {
                current_name: current_hash
                for current_name, current_hash in current_file_hashes.items()
                if current_name.startswith('actors/')
            } != current_actor_hashes:
                raise ValueError('캐릭터 원장 파일 목록 불일치')
            current_descriptor = {
                **current_descriptor,
                'files': {
                    current_name: current_hash
                    for current_name, current_hash in current_file_hashes.items()
                    if not current_name.startswith('actors/')
                },
            }
        current_manifest_tables[current_table_name] = current_descriptor
    current_manifest_record = {
        'schemaVersion': LEDGER_SCHEMA_VERSION,
        'tables': current_manifest_tables,
        'actors': current_actor_hashes,
    }
    current_manifest_record['generation'] = hash_ledger_bytes(encode_ledger_value(current_manifest_record))
    return dump_yaml(current_manifest_record)


def validate_manifest_tables(current_table_descriptors):
    # 맵 파일 형식은 다른 테이블의 files를 참조하므로 모든 설명 구조부터 확인한다.
    for descriptor in current_table_descriptors.values():
        if (
            not isinstance(descriptor, dict)
            or set(descriptor) != {'files', 'sha256', 'count'}
            or type(descriptor['count']) != int
            or descriptor['count'] < 0
            or not isinstance(descriptor['files'], dict)
        ):
            raise ValueError('원장 테이블 설명 오류')
    for name, descriptor in current_table_descriptors.items():
        expected_files = set() if name.startswith('sprite_') else {name + '.yaml'}
        if name in PALETTE_LEDGER_TABLE_NAMES and descriptor['count'] == 0:
            expected_files = set()
        if name == TABLE:
            expected_files = {path for path in descriptor['files'] if CATALOG.fullmatch(path)}
        if name in MAP_TABLE_NAMES and uses_map_files(current_table_descriptors):
            expected_files = {
                current_file_name
                for current_file_name in descriptor['files']
                if name == MAP_DOCUMENTS_TABLE and MAP_FILE_PATTERN.fullmatch(current_file_name)
            }
        if (
            set(descriptor['files']) != expected_files
            or not is_ledger_digest(descriptor['sha256'])
            or not all(is_ledger_digest(value) for value in descriptor['files'].values())
        ):
            raise ValueError('테이블 파일 목록 또는 해시 오류')


def read_ledger_manifest(current_ledger_root):
    current_manifest_bytes = resolve_ledger_path(current_ledger_root, LEDGER_MANIFEST_NAME).read_bytes()
    current_manifest_record = load_manifest_document(current_manifest_bytes)
    current_table_descriptors = current_manifest_record['tables']
    for current_palette_table in sorted(PALETTE_LEDGER_TABLE_NAMES):
        current_table_descriptors.setdefault(
            current_palette_table, build_table_files(current_palette_table, {})[0]
        )
    if set(current_table_descriptors) != set(PUBLIC_TABLE_LAYOUTS):
        raise ValueError('공개 테이블 목록 오류')
    if not all(is_ledger_digest(value) for value in current_manifest_record['actors'].values()):
        raise ValueError('캐릭터 원장 해시 형식 오류')
    validate_manifest_tables(current_table_descriptors)
    for current_table_name in ACTOR_TABLE_NAMES:
        current_table_descriptors[current_table_name]['files'].update(current_manifest_record['actors'])
    if current_manifest_bytes != build_ledger_manifest(current_table_descriptors):
        raise ValueError('원장 manifest 버전·해시 불일치')
    for current_table_name, current_table_descriptor in current_table_descriptors.items():
        for current_file_name in current_table_descriptor['files']:
            if current_table_name == TABLE and CATALOG.fullmatch(current_file_name):
                continue
            if current_table_name == MAP_DOCUMENTS_TABLE and MAP_FILE_PATTERN.fullmatch(current_file_name):
                continue
            if current_table_name in ACTOR_TABLE_NAMES and ACTOR_FILE_PATTERN.fullmatch(current_file_name):
                continue
            if current_table_name.startswith('sprite_') or current_file_name != current_table_name + '.yaml':
                raise ValueError('원장 테이블 경로 오류')
    return current_table_descriptors


def load_actor_tables(current_ledger_root, current_descriptors):
    body_hashes = {}
    current_actor_rows = {current_table_name: {} for current_table_name in ACTOR_TABLE_NAMES}
    for current_file_name, current_file_hash in current_descriptors[IMAGE_VERSION_TABLE]['files'].items():
        current_file_bytes = read_verified_ledger_bytes(current_ledger_root, current_file_name, current_file_hash)
        body = split_file(current_file_bytes)[0]
        body_hashes[current_file_name] = hash_ledger_bytes(body)
        current_actor_document = load_yaml(body)
        if current_file_name == IMAGE_LEDGER_FILENAME:
            current_actor_document = {IMAGE_VERSION_TABLE: current_actor_document}
        expected = {IMAGE_VERSION_TABLE} if current_file_name == IMAGE_LEDGER_FILENAME else ACTOR_TABLE_NAMES
        if not isinstance(current_actor_document, dict) or set(current_actor_document) != expected:
            raise ValueError('캐릭터 원장 테이블 목록 오류')
        for current_table_name, current_table_document in current_actor_document.items():
            columns = PUBLIC_TABLE_LAYOUTS[current_table_name][1].split()
            if (
                not isinstance(current_table_document, dict)
                or set(current_table_document) != {'columns', 'rows'}
                or current_table_document['columns'] != columns
                or not isinstance(current_table_document['rows'], list)
            ):
                raise ValueError('캐릭터 원장 열 오류')
            if any(
                not isinstance(row, list) or len(row) != len(columns)
                for row in current_table_document['rows']
            ):
                raise ValueError('캐릭터 원장 행 크기 오류')
            current_key_length = PUBLIC_TABLE_LAYOUTS[current_table_name][0]
            for current_row_values in current_table_document['rows']:
                current_record_key = tuple(current_row_values[:current_key_length])
                if current_record_key in current_actor_rows[current_table_name]:
                    raise ValueError('캐릭터 원장 행 중복')
                current_actor_rows[current_table_name][current_record_key] = current_row_values
    expected_descriptors = {
        name: dict(
            current_descriptors[name],
            files={path: body_hashes[path] for path in current_descriptors[name]['files']},
        )
        for name in ACTOR_TABLE_NAMES
    }
    if build_actor_files(current_actor_rows)[0] != expected_descriptors:
        raise ValueError('캐릭터 원장 소유자·해시·행 수 불일치')
    return current_actor_rows


def load_legacy_billboard_properties(current_table_body, previous_column_names, current_table_descriptor):
    """파일 해시 확인 후 구형 행의 순서·개수·내용 해시까지 검증한다."""
    previous_table_rows = {}
    for previous_row_values in table_rows(current_table_body, previous_column_names):
        current_asset_key = (previous_row_values[0],)
        if current_asset_key in previous_table_rows:
            raise ValueError('빌보드 원장 기본키 중복')
        previous_table_rows[current_asset_key] = previous_row_values
    previous_table_descriptor, previous_table_body = encode_table_rows(
        BILLBOARD_PROPERTIES_TABLE, previous_table_rows, legacy_billboard_layout=True
    )
    previous_table_descriptor['files'] = {BILLBOARD_PROPERTIES_TABLE + '.yaml': hash_ledger_bytes(previous_table_body)}
    if previous_table_descriptor != current_table_descriptor:
        raise ValueError('이전 빌보드 원장 행 수·해시·직렬화 불일치')
    return {current_asset_key: [*previous_row_values, None]
            for current_asset_key, previous_row_values in previous_table_rows.items()}


def load_ledger_table(current_ledger_root, current_table_name, current_table_descriptor):
    if current_table_name == TABLE:
        descriptors = read_ledger_manifest(current_ledger_root)
        if descriptors[TABLE] != current_table_descriptor:
            raise ValueError('등록 원장 세대 변경')
        return read_rows(current_ledger_root, {'actors': {}, 'tables': descriptors})[0]
    if (
        current_table_name in MAP_TABLE_NAMES
        and current_table_name + '.yaml' not in current_table_descriptor['files']
    ):
        current_descriptors = read_ledger_manifest(current_ledger_root)
        if current_descriptors[current_table_name] != current_table_descriptor:
            raise ValueError('맵 원장 읽기 중 세대 변경')
        return load_map_tables(current_ledger_root, current_descriptors)[current_table_name]
    if current_table_name in ACTOR_TABLE_NAMES:
        current_descriptors = read_ledger_manifest(current_ledger_root)
        if current_descriptors[current_table_name] != current_table_descriptor:
            raise ValueError('원장 읽기 중 세대 변경')
        return load_actor_tables(current_ledger_root, current_descriptors)[current_table_name]
    current_key_length = PUBLIC_TABLE_LAYOUTS[current_table_name][0]
    current_table_records = {}
    current_column_names = PUBLIC_TABLE_LAYOUTS[current_table_name][1].split()
    for current_file_name, expected_file_hash in current_table_descriptor['files'].items():
        current_file_bytes = read_verified_ledger_bytes(current_ledger_root, current_file_name, expected_file_hash)
        body = split_file(current_file_bytes)[0]
        current_table_descriptor = dict(
            current_table_descriptor, files={current_file_name: hash_ledger_bytes(body)}
        )
        if current_table_name == BILLBOARD_PROPERTIES_TABLE:
            # 016 이전 원장만 구형 열 순서로 검증한 뒤 끝에 미지정 형태를 붙인다.
            previous_column_names = current_column_names[:-1]
            previous_table_header = table_yaml(previous_column_names, []).removesuffix(b' []\n')
            if body.startswith(previous_table_header):
                return load_legacy_billboard_properties(body, previous_column_names, current_table_descriptor)
        for current_row_values in table_rows(body, current_column_names):
            current_primary_key = tuple(current_row_values[:current_key_length])
            if current_primary_key in current_table_records:
                raise ValueError('원장 기본키 중복 ' + current_file_name)
            current_table_records[current_primary_key] = current_row_values
    if build_table_files(current_table_name, current_table_records)[0] != current_table_descriptor:
        raise ValueError('테이블 행 수·해시·직렬화 불일치 ' + current_table_name)
    return current_table_records

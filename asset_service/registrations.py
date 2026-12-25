"""소유자 YAML 원장에 분산된 에셋 등록 정보를 메모리에서 조합한다."""
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
import re

from asset_service.animation_projection import (
    IMAGE_VERSION_TABLE, SPRITE_SHEET_TABLE, EFFECT_ASSET_TABLE, EFFECT_LEDGER_FILENAME, ANIMATION_DOCUMENT_SUFFIX, sheet_history_versions,
)
from asset_service.asset_edit_contracts import BILLBOARD_VERSION_PREFIX, billboard_image_path
from asset_service.ledger_yaml import (
    LEDGER_MANIFEST_NAME, collect_ledger_file_hashes, is_ledger_digest, dump_yaml, load_yaml, read_verified_manifest,
)

IMAGE_REFERENCE = 'image'
SHEET_REFERENCE = 'sheet'
EFFECT_REFERENCE = 'effect'
REFERENCE_FIELDS = frozenset((IMAGE_REFERENCE, SHEET_REFERENCE, EFFECT_REFERENCE))
ENTRY_FIELD_ORDER = ('managementId', 'version', 'path', 'name', 'width', 'height', 'sha256', 'source')


TABLE = 'asset_registrations'
SPRITE_PROFILE_TABLE = 'sprite_profiles'
MAP_DOCUMENT_TABLE = 'map_documents'
RETIRED_REGISTRATION_STATUS = 'retired'
IMAGE_WITH_DIMENSIONS = 'dimensions'
ORIGINAL_IMAGE_REFERENCE = 'original'
CATALOG = re.compile(r'catalog/[a-z][a-z0-9_-]*\.yaml')
REGISTRATION_SECTION_NAME = 'registrations'
REGISTRATION_KEY_FIELDS = ('managementId', 'version')
SECTION = (REGISTRATION_SECTION_NAME + ':\n').encode()
REQUIRED = {'managementId', 'version', 'path', 'sha256', 'source'}
OPTIONAL = {'frontend_path', 'name', 'width', 'height', 'license'}


STORY_ASSET_CATEGORY = 'story'
CHARACTER_ASSET_CATEGORY = 'characters'
MONSTER_SPRITE_PREFIX = 'assets/sprites/monsters/'
MONSTER_STANDING_DIRECTORY = 'standing-v1'
CHARACTER_ASSET_PREFIX = f'assets/{CHARACTER_ASSET_CATEGORY}/'
REGISTERED_MONSTER_PREFIX = MONSTER_SPRITE_PREFIX + 'registered/'
STANDING_MONSTER_PREFIX = MONSTER_SPRITE_PREFIX + MONSTER_STANDING_DIRECTORY + '/'
SPRITE_METADATA_PREFIXES = (CHARACTER_ASSET_PREFIX, REGISTERED_MONSTER_PREFIX, STANDING_MONSTER_PREFIX)
MONSTER_IDLE_SEPARATOR = '-idle-'
EFFECT_SPRITE_PREFIX = 'assets/sprites/effects/'
EFFECT_LEDGER_PATH = EFFECT_LEDGER_FILENAME
ACTOR_FILE_PREFIX = 'actors/'
SHARED_SOURCE_FILES = {EFFECT_LEDGER_PATH: EFFECT_ASSET_TABLE, IMAGE_VERSION_TABLE + '.yaml': IMAGE_VERSION_TABLE}
REGISTRATION_SOURCE_LAYOUTS = {
    IMAGE_VERSION_TABLE: (
        2,
        'image_id image_version source_path image_sha256 image_width image_height published_path',
    ),
    SPRITE_SHEET_TABLE: (
        2,
        'animation_id sheet_version image_id image_version metadata_path source_metadata metadata_sha256 source_sha256 fps has_markers',
    ),
    EFFECT_ASSET_TABLE: (1, 'asset_id document'),
}
MAP_ASSET_PREFIX = 'assets/maps/'
CATEGORY_LEDGER_PATHS = {
    'billboards': 'billboard_assets.yaml',
    'buildings': 'building_properties.yaml',
}
PLAYER_PROFILE_IDENTIFIER = 'garam'
DEFAULT_PROFILE_ALIAS = 'default'
PLAYER_LEDGER_PATH = 'actors/player-garam.yaml'
CATALOG_OWNER_TEMPLATE = 'catalog/{}.yaml'
ACTOR_OWNER_TEMPLATE = 'actors/{}-{}.yaml'


# 파일명이나 장면이 바뀌어도 한 관리번호의 모든 버전을 같은 곳에 둔다.
STORY_CATALOG_RANGES = ('a-c', 'd-g', 'h-l', 'm', 'n-p', 'q-r', 's', 't-z')


STORY_EPISODES = (
    'prologue', 'footprints', 'revenge', 'survivors',
    'divided-roads', 'manifestation', 'return', 'epilogue',
)
EPISODE_ART = re.compile(r'image\.backend\.story\.cs-garam-ep(0[0-7])-art-(?!000)[0-9]{3}')


LEGACY_EPISODE_ART = re.compile(r'image\.backend\.story\.ms-s01-ep(0[0-7])-art-(?!000)[0-9]{3}')


STORY_IDENTIFIER_PREFIX = 'image.backend.story.'
EPISODE_IDENTIFIER_PREFIXES = ('image.backend.story.ms-s', 'image.backend.story.cs-garam-')
STORY_ILLUSTRATION_ROOT = 'assets/story/illustrations/'
GARAM_ILLUSTRATION_ROOT = STORY_ILLUSTRATION_ROOT + 'garam/'
LEGACY_SEASON_PREFIX = STORY_ILLUSTRATION_ROOT + 'season-'
NUMBERED_ART_PREFIX = 'ms-art-'
NUMBERED_STORY_ART = re.compile(r'image\.backend\.story\.ms-art-([0-9]{4})')
EPISODE_ART_VERSION = re.compile(r'main|v[1-9][0-9]*')
NUMBERED_ART_VERSION = re.compile(r'v[1-9][0-9]*')


def sheet_actor_id(metadata_path: str, animation_id: str) -> str:
    """기존 대기 시트는 방향 폴더에 있으므로 애니메이션 ID에서 소유자를 찾는다."""
    if metadata_path.startswith(STANDING_MONSTER_PREFIX):
        return animation_id.removeprefix('monster.').removesuffix('.idle')
    for prefix in (CHARACTER_ASSET_PREFIX, REGISTERED_MONSTER_PREFIX):
        if metadata_path.startswith(prefix):
            actor_id, _, filename = metadata_path.removeprefix(prefix).partition('/')
            if actor_id and filename:
                return actor_id
    raise ValueError('시트 소유자 경로 오류 ' + metadata_path)


def story_catalog_owner(story_management_id):
    episode = EPISODE_ART.fullmatch(story_management_id)
    if episode:
        return f'catalog/story-garam-ep{episode[1]}.yaml'
    if story_management_id.startswith(EPISODE_IDENTIFIER_PREFIXES):
        raise ValueError('스토리 에피소드 관리번호 형식 오류 ' + story_management_id)
    # 숫자 삽화 ID는 첫 글자가 모두 같으므로 번호로 기존 구간에 분산한다.
    story_art_number = NUMBERED_STORY_ART.fullmatch(story_management_id)
    if story_art_number:
        story_range_position = int(story_art_number[1]) % len(STORY_CATALOG_RANGES)
        return f'catalog/story-{STORY_CATALOG_RANGES[story_range_position]}.yaml'
    story_identifier_match = re.fullmatch(r'image\.backend\.story\.([a-z])[a-z0-9._-]*', story_management_id)
    if not story_identifier_match:
        raise ValueError('스토리 관리번호 형식 오류 ' + story_management_id)
    story_initial_letter = story_identifier_match[1]
    for story_letter_range in STORY_CATALOG_RANGES:
        if story_letter_range[0] <= story_initial_letter <= story_letter_range[-1]:
            return f'catalog/story-{story_letter_range}.yaml'
    raise ValueError('스토리 원장 구간 누락 ' + story_management_id)


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()


def validate_story_illustration(entry, *, allow_legacy_story_paths):
    """기존 등록을 복원할 때만 구 관리번호와 시즌 경로를 허용한다."""
    identifier = entry['managementId']
    version = entry['version']
    path = entry['path']
    name = identifier.removeprefix(STORY_IDENTIFIER_PREFIX)
    if identifier.startswith(EPISODE_IDENTIFIER_PREFIXES) or path.startswith(
        (LEGACY_SEASON_PREFIX, GARAM_ILLUSTRATION_ROOT)
    ):
        episode = EPISODE_ART.fullmatch(identifier)
        if allow_legacy_story_paths and not episode:
            episode = LEGACY_EPISODE_ART.fullmatch(identifier)
        if not episode or not EPISODE_ART_VERSION.fullmatch(version):
            raise ValueError('스토리 에피소드 관리번호 또는 버전 오류 ' + path)
        folder = f'ep{episode[1]}-{STORY_EPISODES[int(episode[1])]}'
        suffix = f'{folder}/{name}-{version}.webp'
        accepted_paths = {GARAM_ILLUSTRATION_ROOT + suffix}
        if allow_legacy_story_paths:
            accepted_paths.add(LEGACY_SEASON_PREFIX + '01/' + suffix)
        if path not in accepted_paths:
            raise ValueError('스토리 에피소드 경로 불일치 ' + path)
        if not allow_legacy_story_paths and 'canonical_path' in entry['source']:
            target = entry['source']['canonical_path']
            if not isinstance(target, str) or not target.startswith(GARAM_ILLUSTRATION_ROOT):
                raise ValueError('스토리 현행 참조 경로 오류 ' + path)
    elif path.startswith(STORY_ILLUSTRATION_ROOT + NUMBERED_ART_PREFIX) or identifier.startswith(
        STORY_IDENTIFIER_PREFIX + NUMBERED_ART_PREFIX
    ):
        if (
            not NUMBERED_STORY_ART.fullmatch(identifier)
            or not NUMBERED_ART_VERSION.fullmatch(version)
            or path != f'{STORY_ILLUSTRATION_ROOT}{name}-{version}.webp'
        ):
            raise ValueError('스토리 삽화 관리번호와 버전 불일치 ' + path)


def validate_entries(entries, *, allow_legacy_story_paths=False):
    seen = set()
    paths = set()
    for entry in entries:
        if not isinstance(entry, dict) or not REQUIRED <= entry.keys() or entry.keys() - REQUIRED - OPTIONAL:
            raise ValueError('에셋 등록 필드 오류')
        if not isinstance(entry['source'], dict) or any(not isinstance(entry[k], str) or not entry[k] for k in REQUIRED - {'source'}):
            raise ValueError('에셋 등록 값 오류')
        key = (entry['managementId'], entry['version'])
        path = entry['path']
        validate_story_illustration(entry, allow_legacy_story_paths=allow_legacy_story_paths)
        if key in seen or path in paths:
            raise ValueError('에셋 등록 키 또는 경로 중복 ' + path)
        seen.add(key)
        paths.add(path)
        if (not path.startswith('assets/') or str(PurePosixPath(path)) != path or '..' in path.split('/')
                or '\\' in path or not re.fullmatch('[a-f0-9]{64}', entry['sha256'])):
            raise ValueError('에셋 경로 또는 해시 오류 ' + path)
        if ('width' in entry) != ('height' in entry) or any(type(entry[k]) is not int or entry[k] <= 0 for k in ('width','height') if k in entry):
            raise ValueError('에셋 규격 오류 ' + path)
    return entries


def is_retired_registration(current_asset_entry):
    return current_asset_entry['source'].get('lifecycle_status') == RETIRED_REGISTRATION_STATUS


def validate_story_references(entries):
    """부분 편집 요청을 병합한 전체 등록에서 현행 참조의 대상과 원본을 대조한다."""
    active = {entry['path']: entry for entry in entries
              if EPISODE_ART.fullmatch(entry['managementId'])
              and not is_retired_registration(entry)}
    for entry in entries:
        if not EPISODE_ART.fullmatch(entry['managementId']) or 'canonical_path' not in entry['source']:
            continue
        target = active.get(entry['source']['canonical_path'])
        if target is None or target is entry or any(
                entry.get(field) != target.get(field) for field in ('sha256', 'width', 'height')):
            raise ValueError('스토리 현행 참조 대상 불일치 ' + entry['path'])


def actor_ledger_paths(sprite_profile_rows):
    owner_by_profile = {
        current_profile_row[0]: ACTOR_OWNER_TEMPLATE.format(current_profile_row[1], current_profile_row[0])
        for current_profile_row in sprite_profile_rows
    }
    # 구버전 기본 캐릭터 경로는 플레이어 가람의 프로필이 있을 때만 연결한다.
    if owner_by_profile.get(PLAYER_PROFILE_IDENTIFIER) == PLAYER_LEDGER_PATH:
        owner_by_profile[DEFAULT_PROFILE_ALIAS] = PLAYER_LEDGER_PATH
    return owner_by_profile


def registration_owner_path(current_asset_entry, actor_owner_paths, map_management_ids):
    from asset_service.map_ledger import map_owner_path

    current_asset_path = current_asset_entry['path']
    asset_management_id = current_asset_entry['managementId']
    asset_path_parts = current_asset_path.split('/')
    current_asset_category = asset_path_parts[1]
    default_owner_path = CATALOG_OWNER_TEMPLATE.format(current_asset_category)
    if current_asset_category == STORY_ASSET_CATEGORY:
        return story_catalog_owner(asset_management_id)
    if current_asset_category == CHARACTER_ASSET_CATEGORY:
        if len(asset_path_parts) < 3:
            raise ValueError('캐릭터 경로 누락 ' + current_asset_path)
        return actor_owner_paths.get(asset_path_parts[2], default_owner_path)
    if current_asset_path.startswith(MONSTER_SPRITE_PREFIX) and len(asset_path_parts) > 4:
        # 기존 대기 시트는 방향 폴더 아래의 파일명에 몬스터 ID가 있다.
        if asset_path_parts[3] == MONSTER_STANDING_DIRECTORY:
            monster_profile_id = asset_path_parts[-1].partition(MONSTER_IDLE_SEPARATOR)[0]
        else:
            monster_profile_id = asset_path_parts[4]
        return actor_owner_paths.get(monster_profile_id, default_owner_path)
    if current_asset_path.startswith(EFFECT_SPRITE_PREFIX):
        return EFFECT_LEDGER_PATH
    if current_asset_path.startswith(MAP_ASSET_PREFIX):
        map_document_path = current_asset_path.removeprefix(MAP_ASSET_PREFIX)
        if map_document_path in map_management_ids:
            if map_management_ids[map_document_path] != asset_management_id:
                raise ValueError('맵 관리 ID 불일치 ' + current_asset_path)
            return map_owner_path(map_document_path, map_management_ids)
    return CATEGORY_LEDGER_PATHS.get(current_asset_category, default_owner_path)


def split_entries(entries, tables):
    from asset_service.table_ledger import reject_private_values
    actor_owner_paths = actor_ledger_paths(tables[SPRITE_PROFILE_TABLE].values())
    sheets = {(row[4], row[6]): row[:2] for row in tables[SPRITE_SHEET_TABLE].values()}
    map_management_ids = {
        current_map_row[0]: current_map_row[1] for current_map_row in tables[MAP_DOCUMENT_TABLE].values()
    }
    effects = defaultdict(list)
    for effect_id, document in tables[EFFECT_ASSET_TABLE].values():
        if 'animation' in document:
            effects[document['animation']].append(effect_id)
    rows = {}
    validate_entries(entries)
    validate_story_references(entries)
    for entry in entries:
        reject_private_values(entry)
        data = entry.copy()
        key = data.pop('managementId'), data.pop('version')
        path = entry['path']
        current_owner_path = registration_owner_path(entry, actor_owner_paths, map_management_ids)
        image = tables[IMAGE_VERSION_TABLE].get(image_history_key(key, entry['source']))
        if 'billboardImageVersion' in entry['source']:
            if (not image or path != billboard_image_path(entry['sha256'])
                    or entry['source']['billboardImageVersion'] != BILLBOARD_VERSION_PREFIX + entry['sha256']):
                raise ValueError('빌보드 이미지 이력 불일치 ' + path)
        if image:
            if image[2:4] != [path, entry['sha256']] or ('width' in entry and image[4:6] != [entry['width'], entry['height']]):
                raise ValueError('불변 이미지 등록 충돌 ' + path)
            data[IMAGE_REFERENCE] = IMAGE_WITH_DIMENSIONS if 'width' in data else ORIGINAL_IMAGE_REFERENCE
            for field in ('path','sha256','width','height'):
                data.pop(field, None)
        elif (path, entry['sha256']) in sheets:
            data[SHEET_REFERENCE] = sheets[path, entry['sha256']]
            del data['path'], data['sha256']
        elif path in effects:
            # 여러 이펙트가 같은 시트를 참조해도 SELECT 순서로 소유자가 바뀌지 않게 한다.
            existing = tables.get(TABLE, {}).get(key)
            previous = existing[3].get(EFFECT_REFERENCE) if existing else None
            data[EFFECT_REFERENCE] = previous if previous in effects[path] else min(effects[path])
            del data['path'], data['sha256']
        elif path.endswith(ANIMATION_DOCUMENT_SUFFIX) and not is_retired_registration(entry):
            raise ValueError('시트 또는 이펙트 참조 누락 ' + path)
        rows[key] = [*key, current_owner_path, data]
    return rows


def image_history_key(key, source):
    """공개 등록 버전은 main 또는 기존 v1, 같은 ID의 이미지 이력은 작업 단위로 구분한다."""
    if 'billboardImageVersion' in source:
        image_version_key = source['billboardImageVersion']
        if (key[1] not in ('main', 'v1') or 'sheetHistoryId' in source or not isinstance(image_version_key, str)
                or not re.fullmatch(r'source-sha256-[a-f0-9]{64}', image_version_key)):
            raise ValueError('빌보드 이미지 이력 키 오류')
        return key[0], image_version_key
    if 'sheetHistoryId' not in source:
        return key
    _, image_version = sheet_history_versions(key[1], source['sheetHistoryId'])
    return key[0], image_version


def registration_source_row(tables: dict, table: str, key: tuple):
    key_size, columns = REGISTRATION_SOURCE_LAYOUTS[table]
    if len(key) != key_size or not all(isinstance(part, str) and part for part in key):
        raise ValueError(f'{table} 참조 키 오류')
    row = tables.get(table, {}).get(key)
    if not isinstance(row, (list, tuple)) or len(row) != len(columns.split()):
        raise ValueError(f'{table} 참조 행 누락 또는 형식 오류: {key}')
    return row


def restore_registration_reference(key: tuple, data: dict, tables: dict) -> None:
    """등록 항목 사본에 원본 경로와 해시를 복원한다. 직접 등록한 파일은 그대로 둔다."""
    from asset_service.animation_projection import effect_bytes

    references = REFERENCE_FIELDS.intersection(data)
    if not references:
        return
    if len(references) != 1 or not isinstance(data.get('source'), dict):
        raise ValueError('등록 출처 또는 참조 종류 오류')
    if IMAGE_REFERENCE in references:
        mode = data.pop(IMAGE_REFERENCE)
        if mode not in (IMAGE_WITH_DIMENSIONS, ORIGINAL_IMAGE_REFERENCE):
            raise ValueError('이미지 참조 형식 오류')
        image = registration_source_row(tables, IMAGE_VERSION_TABLE, image_history_key(key, data['source']))
        data.update(path=image[2], sha256=image[3])
        if mode == IMAGE_WITH_DIMENSIONS:
            data.update(width=image[4], height=image[5])
    elif SHEET_REFERENCE in references:
        sheet_key = data.pop(SHEET_REFERENCE)
        if not isinstance(sheet_key, (list, tuple)):
            raise ValueError('시트 참조 형식 오류')
        sheet = registration_source_row(tables, SPRITE_SHEET_TABLE, tuple(sheet_key))
        data.update(path=sheet[4], sha256=sheet[6])
    else:
        effect = registration_source_row(tables, EFFECT_ASSET_TABLE, (data.pop(EFFECT_REFERENCE),))[1]
        if (not isinstance(effect, dict) or not isinstance(effect.get('animation'), str)
                or not isinstance(effect.get('animationData'), dict)):
            raise ValueError('이펙트 애니메이션 누락 또는 형식 오류')
        data.update(path=effect['animation'], sha256=sha256(effect_bytes(effect['animationData'])).hexdigest())


def expand_entries(rows, tables):
    entries = []
    for key, (management_id, version, owner, attributes) in sorted(rows.items()):
        data = dict(attributes, managementId=management_id, version=version)
        try:
            restore_registration_reference(key, data, tables)
        except ValueError as error:
            raise ValueError(f'{owner} 등록 참조 오류 ({management_id}, {version}): {error}') from error
        extra_fields = sorted(data.keys() - set(ENTRY_FIELD_ORDER))
        entries.append({field: data[field] for field in (*ENTRY_FIELD_ORDER, *extra_fields) if field in data})
    return validate_entries(entries, allow_legacy_story_paths=True)


def split_file(raw):
    if raw.startswith(SECTION):
        return b'', raw
    offset = raw.find(b'\n' + SECTION)
    return (raw, b'') if offset < 0 else (raw[:offset+1], raw[offset+1:])


def sections(rows):
    owners = defaultdict(list)
    for key, (identifier, version, owner, data) in sorted(rows.items()):
        owners[owner].append(dict(managementId=identifier, version=version, **data))
    return {name: dump_yaml({REGISTRATION_SECTION_NAME: entries}) for name, entries in owners.items()}


def read_registration_section(owner_path, appendix):
    """YAML 별칭은 같은 객체를 공유하므로 원본을 변경하지 않고 키와 본문을 분리한다."""
    section = load_yaml(appendix)
    if not isinstance(section, dict) or section.keys() != {REGISTRATION_SECTION_NAME}:
        raise ValueError('등록 원장 구조 오류 ' + owner_path)
    entries = section[REGISTRATION_SECTION_NAME]
    if not isinstance(entries, list):
        raise ValueError('등록 원장 구조 오류 ' + owner_path)
    for index, entry in enumerate(entries, start=1):
        if not isinstance(entry, dict) or any(
            not isinstance(entry.get(field), str) or not entry[field] for field in REGISTRATION_KEY_FIELDS
        ):
            raise ValueError(f'등록 키 형식 오류 {owner_path} 항목 {index}')
        key = tuple(entry[field] for field in REGISTRATION_KEY_FIELDS)
        data = {field: value for field, value in entry.items() if field not in REGISTRATION_KEY_FIELDS}
        yield key, data


def index_registration_sources(name: str, body: bytes, sources: dict) -> None:
    """배우 파일은 여러 테이블을 담고 공용 파일은 테이블 본문만 담는다."""
    if name in SHARED_SOURCE_FILES:
        tables = {SHARED_SOURCE_FILES[name]: load_yaml(body)}
    elif name.startswith(ACTOR_FILE_PREFIX):
        tables = load_yaml(body)
    else:
        return
    if not isinstance(tables, dict):
        raise ValueError(f'에셋 참조 문서 오류: {name}')
    for table, (key_size, columns) in REGISTRATION_SOURCE_LAYOUTS.items():
        if table not in tables:
            continue
        document = tables[table]
        if not isinstance(document, dict) or not isinstance(document.get('rows'), list):
            raise ValueError(f'에셋 참조 행 목록 오류: {name} {table}')
        width = len(columns.split())
        for number, row in enumerate(document['rows'], start=1):
            if (not isinstance(row, list) or len(row) != width
                    or not all(isinstance(value, str) and value for value in row[:key_size])):
                raise ValueError(f'에셋 참조 행 오류: {name} {table} {number}행')
            key = tuple(row[:key_size])
            if key in sources[table]:
                raise ValueError(f'에셋 참조 중복: {name} {table} {key}')
            sources[table][key] = row


def read_rows(root, manifest, include_sources=False):
    descriptor = manifest['tables'].get(TABLE)
    if (
        not isinstance(descriptor, dict)
        or type(descriptor.get('count')) is not int
        or descriptor['count'] < 0
        or not is_ledger_digest(descriptor.get('sha256'))
    ):
        raise ValueError('등록 원장 행 수 또는 해시 형식 오류')
    files = collect_ledger_file_hashes(manifest['tables'], manifest['actors'])
    rows = {}
    sources = {name: {} for name in REGISTRATION_SOURCE_LAYOUTS}
    for name, digest in files.items():
        path = root / name
        if not path.resolve().is_relative_to(root.resolve()) or path.resolve() != path.absolute():
            raise ValueError('등록 원장 경로 오류')
        raw = path.read_bytes()
        if sha256(raw).hexdigest() != digest:
            raise ValueError('등록 원장 해시 불일치 ' + name)
        body, appendix = split_file(raw)
        if include_sources:
            index_registration_sources(name, body, sources)
        if not appendix:
            continue
        for key, data in read_registration_section(name, appendix):
            if key in rows:
                raise ValueError('등록 키 중복')
            rows[key] = [*key, name, data]
    content = sha256()
    for key in sorted(rows):
        content.update(canonical(rows[key]) + b'\n')
    if len(rows) != descriptor['count'] or content.hexdigest() != descriptor['sha256']:
        raise ValueError('등록 원장 행 수 또는 해시 불일치')
    return rows, sources


def read_catalog(repository, *, include_manifest_hash=False):
    root = Path(repository).resolve() / 'ledger'
    manifest, raw = read_verified_manifest(root)
    rows, sources = read_rows(root, manifest, True)
    if raw != (root / LEDGER_MANIFEST_NAME).read_bytes():
        raise ValueError('등록 원장 세대 변경')
    catalog = {'schema_version': 1, 'assets': expand_entries(rows, sources)}
    if include_manifest_hash:
        # 조회에 사용한 매니페스트와 같은 세대의 불변 이미지 경로를 전달한다.
        return {'manifestHash': sha256(raw).hexdigest(), 'catalog': catalog,
                'immutableImages': sorted({row[2] for row in sources[IMAGE_VERSION_TABLE].values()})}
    return catalog


if __name__ == '__main__':
    import sys
    repository = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.cwd()
    print(json.dumps(read_catalog(repository, include_manifest_hash=sys.argv[2:] == ['--with-manifest-hash']),
                     ensure_ascii=False))


def shared_owner_files(descriptors):
    """등록부를 다시 붙이기 전에 같은 물리 파일을 참조하는 테이블의 해시를 대조한다."""
    owners = defaultdict(list)
    for table_name, descriptor in descriptors.items():
        if table_name == TABLE:
            continue
        files = descriptor['files']
        for name, digest in files.items():
            references = owners[name]
            if references and references[0][name] != digest:
                raise ValueError('공유 원장 해시 충돌 ' + name)
            references.append(files)
    return owners


def attach_sections(root, descriptors, files, rows):
    from asset_service.table_ledger import encode_table_rows

    owners = shared_owner_files(descriptors)
    descriptor = encode_table_rows(TABLE, rows, include_table_yaml=False)[0]
    descriptor['files'] = {}
    descriptors[TABLE] = descriptor
    pending = sections(rows)
    for name, references in owners.items():
        if name in files:
            body = files[name]
        else:
            body = split_file((root / name).read_bytes())[0]
        raw = body + pending.pop(name, b'')
        digest = sha256(raw).hexdigest()
        if digest != references[0][name]:
            files[name] = raw
        for mapping in references:
            mapping[name] = digest
    for name, raw in pending.items():
        if not CATALOG.fullmatch(name):
            raise ValueError('에셋 등록 소유자 누락 ' + name)
        files[name] = raw
        descriptor['files'][name] = sha256(raw).hexdigest()

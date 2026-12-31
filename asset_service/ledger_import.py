"""Git에서 검증한 테이블과 마지막 공유 상태, 로컬 DB를 기본키별로 비교한다."""

from dataclasses import dataclass
from typing import NamedTuple
from hashlib import new as new_digest
from pathlib import Path
import json
import struct
import subprocess

from psycopg import sql
from psycopg.types.json import Jsonb

from asset_service.ledger_results import CompletedLedgerImport, LedgerImportResult, PartialLedgerPublication
from asset_service.sprite_row_columns import (
    SpriteSheetColumn,
    BINDING_SHEET_COLUMNS,
    SHEET_IMAGE_COLUMNS,
)
from asset_service.content_asset_seed import ContentImageSeed
from asset_service.content_map_documents import BATTLEFIELD_DOCUMENT_PREFIX
from asset_service.content_map_store import validate_battlefield_documents
from asset_service.map_ledger import MAP_OBJECT_RECORDS_TABLE, assemble_map_documents
from asset_service.ledger_yaml import LEDGER_DIRECTORY
from asset_service.registrations import (
    EFFECT_ASSET_TABLE,
    SPRITE_BINDING_TABLE,
    GARAM_PLAYER_PROFILE,
    CATALOG_OWNER_TEMPLATE,
    SPRITE_METADATA_PREFIXES,
    SPRITE_PROFILE_TABLE,
    RETIRED_REGISTRATION_STATUS,
    IMAGE_REFERENCE,
    IMAGE_VERSION_TABLE,
    TABLE,
    SPRITE_SHEET_TABLE,
    ANIMATION_DOCUMENT_SUFFIX,
    EFFECT_SPRITE_PREFIX,
    image_history_key,
    is_retired_registration,
)
from asset_service.ledger_publisher import (
    DEV_EXCLUDED_KEY,
    ledger_file_hashes,
    lock_asset_ledger,
    verify_ledger_tree,
    dev_ledger_enabled,
)
from asset_service.table_ledger import (
    BUILDING_PROPERTIES_TABLE,
    MAP_PALETTE_DOCUMENTS_TABLE,
    MAP_TABLE_NAMES,
    load_map_tables,
    ACTOR_TABLE_NAMES,
    load_actor_tables,
    IMMUTABLE_TABLE_NAMES,
    LEDGER_MANIFEST_NAME,
    PUBLIC_TABLE_LAYOUTS,
    encode_ledger_value,
    hash_ledger_bytes,
    load_ledger_table,
    read_ledger_manifest,
    read_public_table,
    resolve_ledger_path,
)

EFFECT_ANIMATION_FIELD = 'animation'
EFFECT_PATH_FIELDS = ('image', EFFECT_ANIMATION_FIELD)
STORY_CATALOG_PREFIX = 'catalog/story'
LEGACY_EPISODE_OWNER_PATH = STORY_CATALOG_PREFIX + '-m.yaml'
IMAGE_SEED_FIELDS = ('imageId', 'version', 'path', 'sha256', 'width', 'height', 'publishedPath')
UI_CATALOG_OWNER_PATH = CATALOG_OWNER_TEMPLATE.format('ui')
DEV_MANIFEST_KEY = '_dev_manifest'
LEDGER_CATALOG_PATH = f'{LEDGER_DIRECTORY}/catalog'
JSON_TABLE_COLUMNS = {
    'source_metadata',
    'document',
    'metadata',
    'display_adjustments',
    'document_metadata',
    'grid_formats',
    'object_metadata',
    'cell_value',
}


class LedgerMergeConflict(ValueError):
    """양쪽에서 같은 키를 다른 값으로 편집했다."""


def read_git_output(current_repository_root, *current_git_arguments):
    return subprocess.run(
        ['git', '-c', 'core.fsmonitor=false', *current_git_arguments],
        cwd=current_repository_root,
        check=True,
        capture_output=True,
    ).stdout


def read_git_commit(current_repository_root):
    return read_git_output(current_repository_root, 'rev-parse', '--verify', 'HEAD').decode().strip()


def verify_committed_files(current_repository_root, current_commit_id, current_file_hashes):
    current_index_changes = read_git_output(
        current_repository_root,
        'diff',
        '--cached',
        '--no-renames',
        '--name-only',
        '-z',
        current_commit_id,
        '--',
        'ledger',
        'assets',
    )
    for current_index_path in current_index_changes.decode().split('\0'):
        if current_index_path.startswith('ledger/') or current_index_path in current_file_hashes:
            raise LedgerMergeConflict('스테이징된 변경을 먼저 보존하세요. ' + current_index_path)
    current_git_files = {}
    for current_tree_item in read_git_output(
        current_repository_root, 'ls-tree', '-rz', current_commit_id, '--', 'ledger', 'assets'
    ).split(b'\0'):
        if current_tree_item:
            current_file_header, current_path_name = current_tree_item.split(b'\t', 1)
            current_file_mode, current_object_type, current_object_id = current_file_header.decode().split()
            if current_file_mode in ('100644', '100755') and current_object_type == 'blob':
                current_git_files[current_path_name.decode()] = current_object_id
    if {
        current_file_name
        for current_file_name in current_git_files
        if current_file_name.startswith('ledger/')
    } != {
        current_file_name
        for current_file_name in current_file_hashes
        if current_file_name.startswith('ledger/')
    }:
        raise LedgerMergeConflict('커밋의 테이블 파일 목록이 현재 원장과 다릅니다.')
    for current_file_name, current_expected_hash in current_file_hashes.items():
        current_file_bytes = resolve_ledger_path(current_repository_root, current_file_name).read_bytes()
        current_object_hash = new_digest(
            'sha1' if len(current_commit_id) == 40 else 'sha256',
            b'blob %d\0' % len(current_file_bytes) + current_file_bytes,
        ).hexdigest()
        if (
            current_git_files.get(current_file_name) != current_object_hash
            or hash_ledger_bytes(current_file_bytes) != current_expected_hash
        ):
            raise LedgerMergeConflict('미커밋 변경 또는 원본 해시 불일치 ' + current_file_name)
    if read_git_commit(current_repository_root) != current_commit_id:
        raise LedgerMergeConflict('동기화 중 Git 커밋이 바뀌었습니다.')


def verify_worktree_files(current_repository_root, current_commit_id, current_file_hashes):
    """로컬 원장과 참조 원본이 동기화 중 바뀌지 않았는지 확인한다."""
    if read_git_commit(current_repository_root) != current_commit_id:
        raise LedgerMergeConflict('동기화 중 Git 커밋이 바뀌었습니다.')
    for current_file_name, current_expected_hash in current_file_hashes.items():
        current_file_path = resolve_ledger_path(current_repository_root, current_file_name)
        if (
            not current_file_path.is_file()
            or hash_ledger_bytes(current_file_path.read_bytes()) != current_expected_hash
        ):
            raise LedgerMergeConflict(
                '동기화 중 원본이 변경되었거나 해시가 일치하지 않습니다. ' + current_file_name
            )


def resolve_version_source(current_repository_root, current_source_path, current_source_hash):
    current_source_file = resolve_ledger_path(current_repository_root, current_source_path)
    if (
        current_source_file.is_file()
        and hash_ledger_bytes(current_source_file.read_bytes()) == current_source_hash
    ):
        return current_source_path
    current_archive_name = 'assets/versions/' + current_source_hash + Path(current_source_path).suffix
    if (
        hash_ledger_bytes(resolve_ledger_path(current_repository_root, current_archive_name).read_bytes())
        != current_source_hash
    ):
        raise ValueError('불변 원본 해시 불일치 ' + current_source_path)
    return current_archive_name


ARCHIVED_SHEET_STATUS = "archived"


def retired_sprite_images(tables):
    """폐기 등록 또는 미등록 보관 이력만 남고 동작 연결도 없는 이미지의 원본 검사를 생략한다."""
    bindings = {tuple(row[BINDING_SHEET_COLUMNS]) for row in tables.get(SPRITE_BINDING_TABLE, {}).values()}
    retired_images, retired_sheets = set(), set()
    active_images, active_sheets = set(), set()
    for key, row in tables.get(TABLE, {}).items():
        data = row[3]
        retired = data['source'].get('lifecycle_status') == RETIRED_REGISTRATION_STATUS
        if 'image' in data:
            images = retired_images if retired else active_images
            images.add(image_history_key(key, data['source']))
        if 'sheet' in data:
            sheets = retired_sheets if retired else active_sheets
            sheets.add(tuple(data['sheet']))
    candidates, required = set(), set()
    for key, sheet in tables[SPRITE_SHEET_TABLE].items():
        image = tuple(sheet[SHEET_IMAGE_COLUMNS])
        archived = sheet[SpriteSheetColumn.SOURCE_METADATA].get('status') == ARCHIVED_SHEET_STATUS
        retired = key in retired_sheets and image in retired_images
        if (archived or retired) and key not in bindings and key not in active_sheets:
            candidates.add(image)
        else:
            required.add(image)
    return candidates - required - active_images


ORIGINAL_BILLBOARD_VERSION = 'v1'
LEGACY_BILLBOARD_VERSION = 'v2'
BILLBOARD_SOURCE_DIRECTORY = 'assets/billboards/'
PNG_FILE_SIGNATURE = b'\x89PNG\r\n\x1a\n'
PNG_DIMENSION_HEADER_SIZE = 24


def collect_billboard_aliases(images, registered):
    # 폐기된 경로의 불변 행은 유지하고 등록된 동일 원본만 검증한다.
    billboard_aliases = {}
    for active_key, source in registered.items():
        # 교체 후에도 최초 v1 원본이 보존하는 v2 이전 경로를 해석한다.
        if 'billboardImageVersion' in source:
            original_image_key = (active_key[0], ORIGINAL_BILLBOARD_VERSION)
            original_image_row = images.get(original_image_key)
            for previous_registration in source.get('previousRegistrations', []):
                if (
                    original_image_row
                    and previous_registration.get('managementId') == active_key[0]
                    and previous_registration.get('version') == ORIGINAL_BILLBOARD_VERSION
                    and previous_registration.get('path') == original_image_row[2]
                    and previous_registration.get('sha256') == original_image_row[3]
                ):
                    active_key = original_image_key
                    source = previous_registration['source']
                    break
        previous = source.get('previous_image_path')
        if previous and source.get('lifecycle_status') != RETIRED_REGISTRATION_STATUS:
            active = images[active_key]
            if (
                not active[2].startswith(BILLBOARD_SOURCE_DIRECTORY)
                or active[1] != ORIGINAL_BILLBOARD_VERSION
                or not active[2].endswith('-v1.png')
                or previous != active[2].removesuffix('-v1.png') + '-v2.png'
            ):
                raise ValueError('빌보드 이전 원본 경로 오류')
            billboard_aliases[previous] = active
    return billboard_aliases


def verify_image_source(
    current_repository_root: Path, current_version_source: str, current_image_seed: ContentImageSeed,
    *, has_pending_publication: bool,
) -> str:
    """발행 대기 중에는 이전 버전 원본도 찾는다. 실제로 해시와 규격을 검증한 경로를 반환한다."""
    if has_pending_publication:
        current_version_source = resolve_version_source(
            current_repository_root, current_version_source, current_image_seed.sha256
        )
    elif (
        hash_ledger_bytes(
            resolve_ledger_path(current_repository_root, current_version_source).read_bytes()
        )
        != current_image_seed.sha256
    ):
        raise ValueError('등록 이미지 해시 불일치 ' + current_version_source)
    current_image_path = resolve_ledger_path(current_repository_root, current_version_source)
    with current_image_path.open('rb') as current_image_file:
        current_png_header = current_image_file.read(PNG_DIMENSION_HEADER_SIZE)
    if (
        len(current_png_header) != PNG_DIMENSION_HEADER_SIZE
        or not current_png_header.startswith(PNG_FILE_SIGNATURE)
        or struct.unpack('>II', current_png_header[16:24])
        != (current_image_seed.width, current_image_seed.height)
    ):
        raise ValueError('이미지 규격 불일치 ' + current_image_seed.path)
    return current_version_source


def resolve_billboard_source(
    current_image_record, current_image_seed: ContentImageSeed, billboard_source_aliases: dict,
    *, is_registered_version: bool,
) -> str:
    """미등록 v2의 해시와 가로·세로가 모두 같을 때만 채택된 v1 파일을 공유한다."""
    original_image_row = billboard_source_aliases.get(current_image_seed.path)
    if (
        not is_registered_version
        and current_image_seed.version == LEGACY_BILLBOARD_VERSION
        and original_image_row
        and original_image_row[3:6] == current_image_record[3:6]
    ):
        return original_image_row[2]
    return current_image_seed.path


def collect_image_hashes(current_repository_root, current_table_records, *, pending_publish):
    """폐기 시트와 동일 경로에 덮인 이전 버전을 제외하고 원본별 불변 해시를 검증한다."""
    current_image_versions = current_table_records[IMAGE_VERSION_TABLE]
    registered_image_sources = {}
    for current_asset_key, current_registration_row in current_table_records.get(TABLE, {}).items():
        if IMAGE_REFERENCE in current_registration_row[3]:
            current_source_record = current_registration_row[3]['source']
            current_image_key = image_history_key(current_asset_key, current_source_record)
            if current_image_key in current_image_versions:
                registered_image_sources[current_image_key] = current_source_record
    active_image_paths = {
        (current_image_key[0], current_image_versions[current_image_key][2])
        for current_image_key in registered_image_sources
    }
    billboard_source_aliases = collect_billboard_aliases(current_image_versions, registered_image_sources)
    current_source_hashes = {}
    retired_image_keys = retired_sprite_images(current_table_records)
    for current_image_key, current_image_record in current_image_versions.items():
        if current_image_key in retired_image_keys:
            continue
        current_image_seed = ContentImageSeed.model_validate(
            dict(zip(IMAGE_SEED_FIELDS, current_image_record, strict=True))
        )
        is_registered_version = current_image_key in registered_image_sources
        if not is_registered_version and (current_image_seed.imageId, current_image_seed.path) in active_image_paths:
            continue
        selected_image_path = resolve_billboard_source(
            current_image_record, current_image_seed, billboard_source_aliases,
            is_registered_version=is_registered_version,
        )
        current_version_source = verify_image_source(
            current_repository_root, selected_image_path, current_image_seed, has_pending_publication=pending_publish
        )
        if (
            current_source_hashes.setdefault(current_version_source, current_image_seed.sha256)
            != current_image_seed.sha256
        ):
            raise ValueError('이미지 불변 버전 경로 충돌')
    return current_source_hashes


def validate_sprite_metadata_paths(current_table_records):
    for current_sheet_record in current_table_records[SPRITE_SHEET_TABLE].values():
        current_asset_path = current_sheet_record[SpriteSheetColumn.METADATA_PATH]
        if not current_asset_path.startswith(SPRITE_METADATA_PREFIXES):
            raise ValueError('스프라이트 메타데이터 경로 오류')
        if '..' in current_asset_path.split('/') or not current_asset_path.endswith(
            ANIMATION_DOCUMENT_SUFFIX
        ):
            raise ValueError('애니메이션 논리 경로 오류')


def collect_source_hashes(current_repository_root, current_table_records, *, pending_publish=False):
    current_source_hashes = collect_image_hashes(
        current_repository_root, current_table_records, pending_publish=pending_publish
    )
    validate_sprite_metadata_paths(current_table_records)
    if current_table_records.get(EFFECT_ASSET_TABLE):
        from asset_service.registrations import expand_entries

        current_registry_entries = expand_entries(current_table_records[TABLE], current_table_records)
        for current_asset_id, current_document_record in current_table_records[EFFECT_ASSET_TABLE].values():
            for current_path_field in EFFECT_PATH_FIELDS:
                if current_path_field not in current_document_record:
                    continue
                current_asset_path = current_document_record[current_path_field]
                if not current_asset_path.startswith(EFFECT_SPRITE_PREFIX):
                    raise ValueError('이펙트 경로 오류')
                (current_source_hash,) = [
                    current_registry_entry['sha256']
                    for current_registry_entry in current_registry_entries
                    if current_registry_entry['path'] == current_asset_path
                ]
                if current_path_field == EFFECT_ANIMATION_FIELD:
                    from asset_service.animation_projection import effect_bytes

                    if (
                        hash_ledger_bytes(effect_bytes(current_document_record['animationData']))
                        != current_source_hash
                    ):
                        raise ValueError('이펙트 애니메이션 해시 불일치')
                    continue
                if (
                    hash_ledger_bytes(
                        resolve_ledger_path(current_repository_root, current_asset_path).read_bytes()
                    )
                    != current_source_hash
                ):
                    raise ValueError('이펙트 원본 해시 불일치 ' + current_asset_id)
                current_source_hashes[current_asset_path] = current_source_hash
    if TABLE in current_table_records:
        from asset_service.registrations import expand_entries

        for entry in expand_entries(current_table_records[TABLE], current_table_records):
            if is_retired_registration(entry) or entry['path'].endswith(ANIMATION_DOCUMENT_SUFFIX):
                continue
            current_source_hashes[entry['path']] = entry['sha256']
    return current_source_hashes


def verify_sprite_tables(current_repository_root, current_table_records):
    from asset_service.sprite_ledger import split_sprite_sheet
    current_expected_rows = {current_table_name:{} for current_table_name in PUBLIC_TABLE_LAYOUTS}
    for current_sheet_record in current_table_records[SPRITE_SHEET_TABLE].values():
        from asset_service.animation_projection import restore_animation
        current_sheet_data = json.loads(restore_animation(current_table_records, current_sheet_record))
        current_image_record = current_table_records[IMAGE_VERSION_TABLE][tuple(current_sheet_record[SHEET_IMAGE_COLUMNS])]
        split_sprite_sheet(current_expected_rows, current_sheet_data, [
            dict(zip(('managementId','version','path','sha256'),current_image_record[:4],strict=True)),
            {'path':current_sheet_record[SpriteSheetColumn.METADATA_PATH],'sha256':current_sheet_record[SpriteSheetColumn.METADATA_SHA256]},
            current_sheet_record[SpriteSheetColumn.SOURCE_METADATA]])
    for current_table_name in IMMUTABLE_TABLE_NAMES & ACTOR_TABLE_NAMES:
        if current_table_name == IMAGE_VERSION_TABLE:
            if any(current_table_records[current_table_name].get(current_record_key)!=current_row_values
                   for current_record_key,current_row_values in current_expected_rows[current_table_name].items()):
                raise ValueError('시트 이미지 규격 오류')
        elif current_expected_rows[current_table_name]!=current_table_records[current_table_name]:
            raise ValueError('시트 원본과 테이블 불일치 ' + current_table_name)



def calculate_record_hashes(current_table_records):
    return {encode_ledger_value(current_record_key).decode(): hash_ledger_bytes(encode_ledger_value(current_row_values))
            for current_record_key, current_row_values in current_table_records.items()}


def calculate_table_hashes(current_table_records):
    return {
        current_table_name: calculate_record_hashes(current_table_rows)
        for current_table_name, current_table_rows in current_table_records.items()
    }


def snapshot_hashes(current_table_records, current_manifest_hash):
    current_snapshot_hashes = calculate_table_hashes(current_table_records)
    if dev_ledger_enabled():
        current_snapshot_hashes[DEV_MANIFEST_KEY] = current_manifest_hash
    return current_snapshot_hashes


def store_dev_base(current_database_connection, current_table_records, current_manifest_hash):
    current_snapshot_hashes = snapshot_hashes(current_table_records, current_manifest_hash)
    current_database_connection.execute(
        'UPDATE content.ledger_sync_state SET base_hashes=%s WHERE singleton',
        (Jsonb(current_snapshot_hashes),),
    )


def dev_merge_base(current_sync_record, current_database_tables, pending_table_names):
    # 변경 통지는 같은 트랜잭션에서 기록된다. 미발행 변경이 없으면 DB가 직전 기준이다.
    if not pending_table_names:
        return calculate_table_hashes(current_database_tables)
    if current_sync_record['base_hashes'].get(DEV_MANIFEST_KEY) != current_sync_record['published_hash']:
        raise LedgerMergeConflict('개발 원장과 미발행 DB 변경의 공통 기준이 없습니다.')
    return current_sync_record['base_hashes']


def use_pending_sprite_hashes(inputs, merged, incoming, database):
    """보관본으로 검증된 이전 PNG와 DB에 등록된 새 PNG를 각각 확인한다."""
    versions = database[IMAGE_VERSION_TABLE]
    pending = {tuple(sheet[SHEET_IMAGE_COLUMNS]) for key, sheet in database[SPRITE_SHEET_TABLE].items()
               if key not in incoming[SPRITE_SHEET_TABLE]}
    for key in pending:
        path, digest = versions[key][2:4]
        old = inputs.get(path)
        if not old or old == digest or merged.get(path) != digest:
            continue
        archive = 'assets/versions/' + old + '.png'
        # 교체 전 파일은 입력 검증에만 남고 병합 후 원장에는 현재 PNG만 있다.
        if inputs.get(archive) == old and merged.get(archive, old) == old:
            inputs[path] = digest


def recover_ui_base(root, descriptors, incoming, database, published_hash):
    """UI 등록부만 DB 값으로 되돌려 직전 발행본이 재현되는지 확인한다."""
    from copy import deepcopy
    from asset_service.registrations import TABLE, attach_sections
    rows = {key: row for key, row in incoming[TABLE].items() if row[2] != UI_CATALOG_OWNER_PATH}
    previous_ui = {key: row for key, row in database[TABLE].items() if row[2] == UI_CATALOG_OWNER_PATH}
    if rows.keys() & previous_ui.keys():
        return None
    rows.update(previous_ui)
    if rows == incoming[TABLE]:
        return None
    candidate = deepcopy(descriptors)
    attach_sections(root, candidate, {}, rows)
    if ledger_file_hashes(candidate)[LEDGER_MANIFEST_NAME] != published_hash:
        return None
    return {name: calculate_record_hashes(rows if name == TABLE else records)
            for name, records in incoming.items()}


def recover_story_base(root, descriptors, incoming, database, published_hash, *, committed=False):
    """스토리 변경분만 제외해 직전 발행 세대를 정확히 재현할 수 있을 때만 사용한다."""
    from copy import deepcopy
    from asset_service.registrations import TABLE, attach_sections, EPISODE_ART, story_catalog_owner
    current = incoming[TABLE]
    previous = database[TABLE]
    old_story = {key: row for key, row in previous.items() if row[2].startswith(STORY_CATALOG_PREFIX)}
    new_story = {key: row for key, row in current.items() if row[2].startswith(STORY_CATALOG_PREFIX)}
    if not published_hash or old_story == new_story:
        return None
    # 이전 워커가 에피소드 삽화를 story-m으로 분류했을 수 있다.
    # 소유자만 보정한 발행본의 해시를 확인하되 병합 기준은 실제 DB 행을 쓴다.
    canonical_story = {
        key: [*row[:2], story_catalog_owner(key[0]), row[3]]
        if row[2] == LEGACY_EPISODE_OWNER_PATH and EPISODE_ART.fullmatch(key[0]) else row
        for key, row in old_story.items()
    }
    if not committed and any(new_story.get(key) != row for key, row in canonical_story.items()):
        return None
    registrations = {key: row for key, row in current.items() if key not in new_story}
    if registrations.keys() & old_story.keys():
        return None
    registrations.update(old_story)
    candidates = [registrations]
    if canonical_story != old_story:
        candidates.append(registrations | canonical_story)
    for rows in candidates:
        candidate = deepcopy(descriptors)
        attach_sections(root, candidate, {}, rows)
        if ledger_file_hashes(candidate)[LEDGER_MANIFEST_NAME] == published_hash:
            break
    else:
        return None
    return {name: calculate_record_hashes(registrations if name == TABLE else rows)
            for name, rows in incoming.items()}


def matches_pre_height_baseline(current_table_name, current_local_record, current_baseline_hash) -> bool:
    """신장 열 추가 전의 해시는 기존 다섯 열과 이관 기본값이 모두 일치할 때만 인정한다."""
    if current_table_name != SPRITE_PROFILE_TABLE or not current_local_record or len(current_local_record) != 6:
        return False
    migrated_height_percent = 100 if tuple(current_local_record[:2]) == GARAM_PLAYER_PROFILE else None
    return (
        current_local_record[5] == migrated_height_percent
        and hash_ledger_bytes(encode_ledger_value(current_local_record[:5])) == current_baseline_hash
    )


def optional_ledger_hash(current_table_record) -> str | None:
    return hash_ledger_bytes(encode_ledger_value(current_table_record)) if current_table_record else None


def merge_table_records(current_table_name, previous_row_hashes, current_database_rows, incoming_file_rows) -> dict:
    """삭제도 변경으로 본다. 양쪽이 공통 기준에서 다른 값으로 바뀌면 전체 병합을 중단한다."""
    current_merged_rows = {}
    for current_record_key in current_database_rows.keys() | incoming_file_rows.keys():
        current_local_record = current_database_rows.get(current_record_key)
        current_remote_record = incoming_file_rows.get(current_record_key)
        current_chosen_record = current_local_record
        if current_local_record != current_remote_record:
            current_baseline_hash = previous_row_hashes.get(encode_ledger_value(current_record_key).decode())
            current_database_hash = optional_ledger_hash(current_local_record)
            current_remote_hash = optional_ledger_hash(current_remote_record)
            if matches_pre_height_baseline(current_table_name, current_local_record, current_baseline_hash):
                current_database_hash = current_baseline_hash
            if current_database_hash == current_baseline_hash:
                current_chosen_record = current_remote_record
            elif current_remote_hash != current_baseline_hash:
                raise LedgerMergeConflict(f'동일 행 변경 충돌 {current_table_name} {current_record_key}')
        if current_chosen_record is not None:
            current_merged_rows[current_record_key] = current_chosen_record
    return current_merged_rows


def apply_table_changes(current_database_connection, previous_database_tables, merged_table_records):
    # 자식부터 제거한 뒤 부모부터 삽입한다. 배치 순서의 UNIQUE 키 교환도 처리한다.
    current_changed_tables = set()
    for current_table_name in reversed(PUBLIC_TABLE_LAYOUTS):
        previous_table_rows = previous_database_tables[current_table_name]
        updated_table_rows = merged_table_records[current_table_name]
        if previous_table_rows == updated_table_rows:
            continue
        current_changed_tables.add(current_table_name)
        current_key_length, current_column_text = PUBLIC_TABLE_LAYOUTS[current_table_name]
        current_deleted_keys = previous_table_rows.keys() - updated_table_rows.keys()
        if current_table_name in IMMUTABLE_TABLE_NAMES and any(
                updated_table_rows.get(current_row_key) != current_row_values for current_row_key, current_row_values in previous_table_rows.items()):
            raise LedgerMergeConflict('불변 행 제거 또는 수정 거절 ' + current_table_name)
        if current_table_name == MAP_OBJECT_RECORDS_TABLE:
            current_deleted_keys.update(current_row_key for current_row_key in previous_table_rows
                                        if previous_table_rows[current_row_key] != updated_table_rows.get(current_row_key))
        if current_deleted_keys:
            current_filter_clause = sql.SQL(' AND ').join(sql.SQL('{}=%s').format(sql.Identifier(current_column_name))
                for current_column_name in current_column_text.split()[:current_key_length])
            with current_database_connection.cursor() as current_delete_cursor:
                current_delete_cursor.executemany(sql.SQL('DELETE FROM content.{} WHERE {}').format(
                    sql.Identifier(current_table_name), current_filter_clause), sorted(current_deleted_keys))
    for current_table_name in PUBLIC_TABLE_LAYOUTS:
        if current_table_name not in current_changed_tables:
            continue
        current_key_length, current_column_text = PUBLIC_TABLE_LAYOUTS[current_table_name]
        current_column_names = current_column_text.split()
        current_insert_query = sql.SQL('INSERT INTO content.{} ({}) VALUES ({})').format(
            sql.Identifier(current_table_name), sql.SQL(',').join(map(sql.Identifier,current_column_names)),
            sql.SQL(',').join(sql.Placeholder() for current_column_name in current_column_names))
        if current_table_name not in IMMUTABLE_TABLE_NAMES:
            current_insert_query += sql.SQL(' ON CONFLICT ({}) DO UPDATE SET {}').format(
                sql.SQL(',').join(map(sql.Identifier,current_column_names[:current_key_length])),
                sql.SQL(',').join(sql.SQL('{0}=EXCLUDED.{0}').format(sql.Identifier(current_column_name))
                                  for current_column_name in current_column_names[current_key_length:]))
        current_rows = merged_table_records[current_table_name].items()
        if current_table_name == TABLE:
            # 기존 등록에서 원본 경로를 해제한 뒤 보관 버전에 같은 경로를 등록한다.
            current_rows = sorted(current_rows, key=lambda item: item[0] not in previous_database_tables[current_table_name])
        current_changed_rows = ([Jsonb(current_column_value) if current_column_name in JSON_TABLE_COLUMNS else current_column_value
                                 for current_column_name, current_column_value in zip(current_column_names, current_row_values, strict=True)]
                                for current_row_key, current_row_values in current_rows
                                if previous_database_tables[current_table_name].get(current_row_key) != current_row_values)
        with current_database_connection.cursor() as current_update_cursor:
            current_update_cursor.executemany(current_insert_query, current_changed_rows)
    return current_changed_tables


def read_incoming_tables(current_ledger_root, incoming_table_descriptors):
    incoming_file_tables = {
        current_table_name: load_ledger_table(
            current_ledger_root, current_table_name, current_table_descriptor
        )
        for current_table_name, current_table_descriptor in incoming_table_descriptors.items()
        if current_table_name not in ACTOR_TABLE_NAMES | MAP_TABLE_NAMES
    }
    incoming_file_tables.update(load_map_tables(current_ledger_root, incoming_table_descriptors))
    incoming_file_tables.update(load_actor_tables(current_ledger_root, incoming_table_descriptors))
    from asset_service.registrations import TABLE, expand_entries, split_entries

    entries = expand_entries(incoming_file_tables[TABLE], incoming_file_tables)
    expected_entries = split_entries(entries, incoming_file_tables)
    for key, row in incoming_file_tables[TABLE].items():
        if expected_entries.get(key) != row:
            raise LedgerMergeConflict(
                f'등록 정보 소유자 또는 참조 오류 {key} ({row[2]}). 원장과 발행기 버전을 확인하세요.'
            )
    if len(expected_entries) != len(incoming_file_tables[TABLE]):
        raise LedgerMergeConflict('등록 정보 참조 수 불일치')
    return incoming_file_tables


class LockedImportTables(NamedTuple):
    current_generation_record: dict
    current_sync_record: dict
    current_database_tables: dict


def lock_import_tables(current_database_connection) -> LockedImportTables:
    current_database_connection.execute('SET TRANSACTION ISOLATION LEVEL SERIALIZABLE')
    current_generation_record = current_database_connection.execute(
        'SELECT * FROM content.generations WHERE singleton FOR UPDATE'
    ).fetchone()
    current_sync_record = current_database_connection.execute(
        'SELECT * FROM content.ledger_sync_state WHERE singleton FOR UPDATE'
    ).fetchone()
    current_database_connection.execute(
        sql.SQL('LOCK TABLE {} IN SHARE ROW EXCLUSIVE MODE').format(
            sql.SQL(',').join(
                sql.Identifier('content', current_table_name)
                for current_table_name in PUBLIC_TABLE_LAYOUTS
                if current_table_name not in IMMUTABLE_TABLE_NAMES
            )
        )
    )
    previous_database_tables = {
        current_table_name: read_public_table(current_database_connection, current_table_name)
        for current_table_name in PUBLIC_TABLE_LAYOUTS
    }
    return LockedImportTables(current_generation_record, current_sync_record, previous_database_tables)


def validate_partial_publication(current_repository_root, incoming_file_tables, output):
    from asset_service.registrations import TABLE, expand_entries, split_entries
    from asset_service.registration_integrity import verify_active_sources

    entries = expand_entries(output[TABLE], output)
    if split_entries(entries, output) != output[TABLE]:
        raise LedgerMergeConflict('부분 발행의 등록 참조가 일치하지 않습니다.')
    verify_sprite_tables(current_repository_root, output)
    if output[TABLE] != incoming_file_tables[TABLE]:
        changed_keys = {key for key, row in output[TABLE].items() if incoming_file_tables[TABLE].get(key) != row}
        verify_active_sources(current_repository_root, entries, output[TABLE], output, selected_keys=changed_keys)


def validate_imported_battlefields(current_database_connection, merged_table_records):
    """맵과 공용 속성이 서로 다른 원본에서 병합될 수 있어 최종 DB 속성으로 배치를 확인한다."""
    battlefield_table_records = {
        current_table_name: {
            current_record_key: current_row_values
            for current_record_key, current_row_values in merged_table_records[current_table_name].items()
            if current_record_key[0].startswith(BATTLEFIELD_DOCUMENT_PREFIX)
        }
        for current_table_name in MAP_TABLE_NAMES
    }
    current_field_documents = assemble_map_documents(battlefield_table_records)
    for current_field_record in current_field_documents.values():
        # DB 리비전은 편집 API의 문서 본문에 포함되지 않는다.
        del current_field_record['revision']
    validate_battlefield_documents(current_database_connection, current_field_documents)


def apply_verified_table_changes(current_database_connection, previous_database_tables, merged_table_records):
    current_changed_tables = apply_table_changes(
        current_database_connection, previous_database_tables, merged_table_records
    )
    current_database_connection.execute('SET CONSTRAINTS ALL IMMEDIATE')
    validate_imported_battlefields(current_database_connection, merged_table_records)
    if merged_table_records[MAP_PALETTE_DOCUMENTS_TABLE]:
        from asset_service.palette_store import verify_published_palette_documents

        verify_published_palette_documents(current_database_connection)
    for current_table_name in current_changed_tables:
        if (
            read_public_table(current_database_connection, current_table_name)
            != merged_table_records[current_table_name]
        ):
            raise ValueError('DB 재조회 결과 불일치 ' + current_table_name)
    return current_changed_tables


def record_pending_publication(
    current_database_connection, merged_table_records, publication_target_tables, current_changed_tables
) -> list[str]:
    current_database_connection.execute('DELETE FROM content.ledger_changes')
    current_dirty_tables = sorted(
        current_table_name
        for current_table_name in PUBLIC_TABLE_LAYOUTS
        if merged_table_records[current_table_name] != publication_target_tables[current_table_name]
    )
    if current_dirty_tables:
        current_database_connection.execute(
            'INSERT INTO content.ledger_changes(table_name) SELECT unnest(%s::text[])',
            (current_dirty_tables,),
        )
        current_database_connection.execute('NOTIFY asset_ledger_changed')
    if current_changed_tables:
        current_database_connection.execute(
            'UPDATE content.generations SET current_generation=current_generation+1 WHERE singleton'
        )
    return current_dirty_tables


@dataclass(frozen=True, kw_only=True)
class LedgerMergeBase:
    # dev 종료 시 공통 기준을 복구하지 못하면 미발행 테이블은 제외 후보로 남긴다.
    previous_row_hashes: dict | None
    pending_table_names: frozenset[str] = frozenset()


@dataclass(frozen=True, kw_only=True)
class LedgerMergeResult:
    merged_database_tables: dict
    publication_file_tables: dict
    excluded_file_names: list[str]


@dataclass(frozen=True)
class LedgerImportSource:
    ledger: Path
    commit: str
    descriptors: dict
    manifest: dict
    tables: dict
    inputs: dict

    @property
    def manifest_hash(self):
        return self.manifest[LEDGER_MANIFEST_NAME]


def initial_merge_base(
    current_database_connection,
    locked_import_tables: LockedImportTables,
    current_import_source: LedgerImportSource,
):
    """첫 동기화에서는 마이그레이션이나 발행 해시로 입증되는 행만 기준으로 삼는다."""
    current_sync_record = locked_import_tables.current_sync_record
    if current_sync_record['base_commit']:
        return current_sync_record['base_hashes']
    from asset_service.ledger_sync import is_initial_migration_state

    current_database_tables = locked_import_tables.current_database_tables
    if is_initial_migration_state(
        current_database_connection, locked_import_tables.current_generation_record
    ):
        return {
            BUILDING_PROPERTIES_TABLE: calculate_record_hashes(
                current_database_tables[BUILDING_PROPERTIES_TABLE]
            )
        }
    if current_sync_record['published_hash'] == current_import_source.manifest_hash:
        return calculate_table_hashes(current_import_source.tables)
    if current_database_tables != current_import_source.tables:
        raise LedgerMergeConflict(
            '공통 기준이 없는 기존 DB입니다. 로컬 원장을 먼저 보존하고 기준을 확인하세요.'
        )
    return current_sync_record['base_hashes']


def recover_worktree_base(
    current_import_source: LedgerImportSource,
    current_database_tables,
    current_published_hash,
    *,
    story_changes_only,
    story_merge_approved,
):
    catalog_is_committed = story_merge_approved or not read_git_output(
        current_import_source.ledger.parent,
        'diff',
        '--name-only',
        current_import_source.commit,
        '--',
        LEDGER_CATALOG_PATH,
    )
    recovered_row_hashes = recover_story_base(
        current_import_source.ledger,
        current_import_source.descriptors,
        current_import_source.tables,
        current_database_tables,
        current_published_hash,
        committed=catalog_is_committed,
    )
    if recovered_row_hashes is not None:
        return recovered_row_hashes
    if story_changes_only:
        raise LedgerMergeConflict('스토리 외 원장 변경이 있습니다. 작업 원장과 DB를 검토하세요.')
    from asset_service.map_import_base import matches_published_region_base

    if matches_published_region_base(
        current_import_source.ledger, current_import_source.descriptors,
        current_import_source.tables, current_database_tables, current_published_hash,
    ):
        return calculate_table_hashes(current_database_tables)
    return recover_ui_base(
        current_import_source.ledger,
        current_import_source.descriptors,
        current_import_source.tables,
        current_database_tables,
        current_published_hash,
    )


def resolve_dev_base(
    current_database_connection,
    locked_import_tables: LockedImportTables,
    unresolved_ledger_files,
    *,
    is_dev_shutdown,
) -> LedgerMergeBase:
    """종료 발행에서만 기준이 없는 테이블을 제외 대상으로 넘긴다."""
    pending_table_names = frozenset(
        current_pending_row['table_name']
        for current_pending_row in current_database_connection.execute(
            'SELECT DISTINCT table_name FROM content.ledger_changes'
        )
    )
    try:
        previous_row_hashes = dev_merge_base(
            locked_import_tables.current_sync_record,
            locked_import_tables.current_database_tables,
            pending_table_names or unresolved_ledger_files,
        )
    except LedgerMergeConflict:
        if not is_dev_shutdown:
            raise
        previous_row_hashes = None
    return LedgerMergeBase(previous_row_hashes=previous_row_hashes, pending_table_names=pending_table_names)


def merge_import_tables(
    current_database_tables, incoming_file_tables, current_merge_base: LedgerMergeBase, *, is_dev_shutdown
) -> LedgerMergeResult:
    previous_row_hashes = current_merge_base.previous_row_hashes
    if is_dev_shutdown:
        from asset_service.dev_ledger_shutdown import partition_changes

        merged_database_tables, publication_file_tables, excluded_file_names = partition_changes(
            current_database_tables,
            incoming_file_tables,
            previous_row_hashes,
            current_merge_base.pending_table_names,
        )
    else:
        if previous_row_hashes is None:
            raise LedgerMergeConflict('원장 병합 기준이 없습니다.')
        merged_database_tables = {
            current_table_name: merge_table_records(
                current_table_name,
                previous_row_hashes.get(current_table_name, {}),
                current_database_tables[current_table_name],
                incoming_file_tables[current_table_name],
            )
            for current_table_name in PUBLIC_TABLE_LAYOUTS
        }
        publication_file_tables = incoming_file_tables
        excluded_file_names = []
    return LedgerMergeResult(
        merged_database_tables=merged_database_tables,
        publication_file_tables=publication_file_tables,
        excluded_file_names=excluded_file_names,
    )


def record_unchanged_import(current_database_connection, incoming_file_tables, current_manifest_hash):
    current_database_connection.execute('DELETE FROM content.ledger_changes')
    current_database_connection.execute(
        'UPDATE content.ledger_sync_state SET published_hash=%s,last_error=NULL WHERE singleton',
        (current_manifest_hash,),
    )
    if dev_ledger_enabled():
        store_dev_base(
            current_database_connection,
            incoming_file_tables,
            current_manifest_hash,
        )


def finish_ledger_import(
    current_database_connection,
    current_commit_id,
    changed_table_names,
    pending_table_names,
    *,
    check_only_mode: bool,
) -> CompletedLedgerImport:
    """검사 전용 실행은 변경이 없는 경우에도 발행 상태 기록까지 되돌린다."""
    if check_only_mode:
        current_database_connection.rollback()
    return CompletedLedgerImport(
        commit=current_commit_id,
        changes=sorted(changed_table_names),
        pending=pending_table_names,
        checkOnly=check_only_mode,
    )


def read_import_source(resolved_repository_root, *, allow_worktree_files) -> LedgerImportSource:
    """커밋 원본은 즉시 검증한다. 작업 트리는 DB의 미발행 이미지 해시를 반영한 후 검증한다."""
    current_ledger_root = resolve_ledger_path(resolved_repository_root, LEDGER_DIRECTORY)
    incoming_table_descriptors = read_ledger_manifest(current_ledger_root)
    current_manifest_hashes = ledger_file_hashes(incoming_table_descriptors)
    verify_ledger_tree(current_ledger_root, current_manifest_hashes)
    current_commit_id = read_git_commit(resolved_repository_root)
    incoming_file_tables = read_incoming_tables(current_ledger_root, incoming_table_descriptors)
    current_input_hashes = {
        LEDGER_DIRECTORY + '/' + current_file_name: current_file_digest
        for current_file_name, current_file_digest in current_manifest_hashes.items()
    }
    current_input_hashes.update(
        collect_source_hashes(
            resolved_repository_root, incoming_file_tables, pending_publish=allow_worktree_files
        )
    )
    if not allow_worktree_files:
        verify_committed_files(resolved_repository_root, current_commit_id, current_input_hashes)
    verify_sprite_tables(resolved_repository_root, incoming_file_tables)
    return LedgerImportSource(
        ledger=current_ledger_root,
        commit=current_commit_id,
        descriptors=incoming_table_descriptors,
        manifest=current_manifest_hashes,
        tables=incoming_file_tables,
        inputs=current_input_hashes,
    )


def resolve_import_base(
    current_database_connection,
    locked_import_tables: LockedImportTables,
    current_import_source: LedgerImportSource,
    *,
    allow_worktree_files,
    story_changes_only,
    approved_story_hashes,
    is_dev_shutdown,
) -> LedgerMergeBase:
    """파일과 DB의 공통 기준 및 종료 발행에서 구분할 미발행 테이블을 결정한다."""
    current_sync_record = locked_import_tables.current_sync_record
    current_published_hash = current_sync_record['published_hash']
    unresolved_ledger_files = current_sync_record['base_hashes'].get(DEV_EXCLUDED_KEY)
    if unresolved_ledger_files and not (
        dev_ledger_enabled() and allow_worktree_files and not story_changes_only
    ):
        raise LedgerMergeConflict('dev 종료 시 제외한 원장을 먼저 해결하세요.')
    previous_row_hashes = initial_merge_base(
        current_database_connection, locked_import_tables, current_import_source
    )
    if approved_story_hashes is not None and (
        not story_changes_only
        or approved_story_hashes != (current_published_hash, current_import_source.manifest_hash)
    ):
        raise LedgerMergeConflict('승인한 스토리 원장과 현재 발행 세대가 다릅니다.')
    if not allow_worktree_files or not current_published_hash:
        if story_changes_only:
            raise LedgerMergeConflict('스토리 병합 기준이 없습니다.')
        return LedgerMergeBase(previous_row_hashes=previous_row_hashes)

    # 발행 후 Git 기준 행 해시가 이전 세대에 머물러 있을 수 있다.
    if not unresolved_ledger_files and current_published_hash == current_import_source.manifest_hash:
        return LedgerMergeBase(previous_row_hashes=calculate_table_hashes(current_import_source.tables))
    if dev_ledger_enabled() and not story_changes_only:
        return resolve_dev_base(
            current_database_connection,
            locked_import_tables,
            unresolved_ledger_files,
            is_dev_shutdown=is_dev_shutdown,
        )
    recovered_row_hashes = recover_worktree_base(
        current_import_source,
        locked_import_tables.current_database_tables,
        current_published_hash,
        story_changes_only=story_changes_only,
        story_merge_approved=approved_story_hashes is not None,
    )
    return LedgerMergeBase(
        previous_row_hashes=previous_row_hashes if recovered_row_hashes is None else recovered_row_hashes
    )


def verify_merged_sources(
    current_import_source: LedgerImportSource,
    current_merge_result: LedgerMergeResult,
    current_database_tables,
    *,
    allow_worktree_files,
):
    """작업 트리는 아직 발행하지 않은 시트의 해시를 입력 검사에 반영한다."""
    resolved_repository_root = current_import_source.ledger.parent
    merged_database_tables = current_merge_result.merged_database_tables
    if current_merge_result.excluded_file_names:
        validate_partial_publication(
            resolved_repository_root,
            current_import_source.tables,
            current_merge_result.publication_file_tables,
        )
    if merged_database_tables != current_import_source.tables:
        merged_source_hashes = collect_source_hashes(resolved_repository_root, merged_database_tables)
        if allow_worktree_files:
            use_pending_sprite_hashes(
                current_import_source.inputs,
                merged_source_hashes,
                current_import_source.tables,
                current_database_tables,
            )
        verify_sprite_tables(resolved_repository_root, merged_database_tables)


def record_import_baseline(current_database_connection, current_import_source: LedgerImportSource):
    current_database_connection.execute(
        """UPDATE content.ledger_sync_state SET base_commit=%s, base_hashes=%s,
        published_hash=%s,last_error=NULL WHERE singleton""",
        (
            current_import_source.commit,
            Jsonb(snapshot_hashes(current_import_source.tables, current_import_source.manifest_hash)),
            current_import_source.manifest_hash,
        ),
    )


def prepare_verified_merge(
    resolved_repository_root: Path,
    current_import_source: LedgerImportSource,
    current_database_tables: dict,
    current_merge_base: LedgerMergeBase,
    *,
    allow_worktree_files: bool,
    is_dev_shutdown: bool,
) -> LedgerMergeResult:
    """DB 쓰기 전 병합 결과와 원본을 검사한다. 작업 트리는 적용 직후에도 다시 대조한다."""
    current_merge_result = merge_import_tables(
        current_database_tables, current_import_source.tables, current_merge_base,
        is_dev_shutdown=is_dev_shutdown,
    )
    verify_merged_sources(
        current_import_source, current_merge_result, current_database_tables,
        allow_worktree_files=allow_worktree_files,
    )
    if allow_worktree_files:
        verify_worktree_files(
            resolved_repository_root, current_import_source.commit, current_import_source.inputs
        )
    return current_merge_result


class AppliedImportChanges(NamedTuple):
    changed_table_names: set[str]
    pending_table_names: list[str]
    excluded_file_names: list[str]


def apply_import_changes(
    current_database_connection,
    resolved_repository_root: Path,
    locked_import_tables: LockedImportTables,
    current_import_source: LedgerImportSource,
    current_merge_result: LedgerMergeResult,
    *,
    allow_worktree_files: bool,
) -> AppliedImportChanges:
    """호출자가 잠금과 트랜잭션을 유지한다. DB 변경 후 원본이 달라졌다면 기준 기록 전에 중단한다."""
    current_database_tables = locked_import_tables.current_database_tables
    if (
        locked_import_tables.current_sync_record['base_commit'] == current_import_source.commit
        and current_database_tables == current_import_source.tables
    ):
        validate_imported_battlefields(current_database_connection, current_database_tables)
        record_unchanged_import(
            current_database_connection, current_import_source.tables, current_import_source.manifest_hash
        )
        return AppliedImportChanges(set(), [], [])

    changed_table_names = apply_verified_table_changes(
        current_database_connection, current_database_tables, current_merge_result.merged_database_tables
    )
    verify_import_inputs = verify_worktree_files if allow_worktree_files else verify_committed_files
    verify_import_inputs(resolved_repository_root, current_import_source.commit, current_import_source.inputs)
    verify_ledger_tree(current_import_source.ledger, current_import_source.manifest)
    publication_target_tables = (
        current_merge_result.publication_file_tables
        if current_merge_result.excluded_file_names
        else current_import_source.tables
    )
    pending_table_names = record_pending_publication(
        current_database_connection, current_merge_result.merged_database_tables,
        publication_target_tables, changed_table_names,
    )
    if not current_merge_result.excluded_file_names:
        record_import_baseline(current_database_connection, current_import_source)
    return AppliedImportChanges(changed_table_names, pending_table_names, current_merge_result.excluded_file_names)


def publish_unconflicted_files(
    current_database_connection,
    resolved_repository_root: Path,
    ledger_lock_directory: Path,
    current_import_source: LedgerImportSource,
    current_merge_result: LedgerMergeResult,
    current_merge_base: LedgerMergeBase,
) -> None:
    """dev 종료 잠금을 유지한다. 제외된 파일의 기준 해시는 다음 병합에 필요하므로 보존한다."""
    from asset_service.dev_ledger_shutdown import publish_partial

    publish_partial(
        connection=current_database_connection,
        root=resolved_repository_root,
        lock_dir=ledger_lock_directory,
        descriptors=current_import_source.descriptors,
        files=current_import_source.tables,
        merged=current_merge_result.merged_database_tables,
        output=current_merge_result.publication_file_tables,
        excluded=current_merge_result.excluded_file_names,
        base=current_merge_base.previous_row_hashes,
    )


def import_committed_ledger(
    current_connection_factory,
    current_repository_root,
    check_only_mode=False,
    allow_worktree=False,
    *,
    story_changes_only=False,
    approved_story_hashes=None,
    dev_shutdown=False,
) -> LedgerImportResult:
    """파일과 DB를 같은 잠금 범위에서 병합한다. 검사 전용이면 변경과 발행 대기 기록까지 롤백한다."""
    if dev_shutdown and (
        not dev_ledger_enabled() or not allow_worktree or check_only_mode or story_changes_only
    ):
        raise ValueError('부분 발행은 dev 종료 시에만 가능합니다.')
    resolved_repository_root = Path(current_repository_root).resolve(strict=True)
    with (
        lock_asset_ledger(resolved_repository_root) as ledger_lock_directory,
        current_connection_factory() as current_database_connection,
    ):
        current_import_source = read_import_source(
            resolved_repository_root, allow_worktree_files=allow_worktree
        )
        locked_import_tables = lock_import_tables(current_database_connection)
        current_database_tables = locked_import_tables.current_database_tables
        current_merge_base = resolve_import_base(
            current_database_connection,
            locked_import_tables,
            current_import_source,
            allow_worktree_files=allow_worktree,
            story_changes_only=story_changes_only,
            approved_story_hashes=approved_story_hashes,
            is_dev_shutdown=dev_shutdown,
        )
        current_merge_result = prepare_verified_merge(
            resolved_repository_root,
            current_import_source, current_database_tables, current_merge_base,
            allow_worktree_files=allow_worktree, is_dev_shutdown=dev_shutdown,
        )
        applied_import_changes = apply_import_changes(
            current_database_connection, resolved_repository_root, locked_import_tables,
            current_import_source, current_merge_result, allow_worktree_files=allow_worktree,
        )
        if applied_import_changes.excluded_file_names:
            publish_unconflicted_files(
                current_database_connection, resolved_repository_root, ledger_lock_directory,
                current_import_source, current_merge_result, current_merge_base,
            )
            return PartialLedgerPublication(
                excluded=applied_import_changes.excluded_file_names,
                pending=applied_import_changes.pending_table_names,
            )
        return finish_ledger_import(
            current_database_connection,
            current_import_source.commit,
            applied_import_changes.changed_table_names,
            applied_import_changes.pending_table_names,
            check_only_mode=check_only_mode,
        )

"""현재 Git 작업 트리의 원장을 독립 에셋 서비스 입력으로 변환한다."""

import hashlib
import json
import subprocess
from pathlib import Path

from asset_service.asset_edit_contracts import REGISTERED_ASSET_PREFIX
from asset_service.ledger_yaml import LEDGER_DIRECTORY, ASSET_MANIFEST_PATH, LedgerLoader, load_yaml
from asset_service.registrations import EFFECT_SPRITE_PREFIX, EFFECT_LEDGER_PATH, MAP_ASSET_PREFIX
from asset_service.content_asset_seed import BillboardSeedBundle
from asset_service.content_map_documents import (
    SHARED_PROPERTY_DOCUMENT,
    split_map_document_records,
)


# 기존 호출부가 YAML 로더 이름으로 직접 참조하는 공개 별칭이다.
LedgerUniqueLoader = LedgerLoader


BILLBOARD_ROOT = 'assets/billboards/'
BILLBOARD_INDEX_PATH = BILLBOARD_ROOT + 'catalog.yaml'
SHARED_PROPERTIES_PATH = MAP_ASSET_PREFIX + SHARED_PROPERTY_DOCUMENT
MAP_FILE_GLOB = '*.yaml'
BILLBOARD_PARTITION_TEMPLATE = 'catalogs/{category}.yaml'
BILLBOARD_IMAGE_FIELDS = ('path', 'sha256', 'width', 'height')
EFFECT_CATEGORY = 'effects'
EFFECT_CATALOG_PATH = EFFECT_SPRITE_PREFIX + 'catalog.yaml'
EFFECT_TABLE_PATH = f'{LEDGER_DIRECTORY}/{EFFECT_LEDGER_PATH}'


def index_effect_documents(table: dict) -> dict[str, dict]:
    """중복 행을 덮어쓰면 다른 애니메이션을 가져올 수 있어 색인 생성 중에 거부한다."""
    rows = table.get('rows')
    if not isinstance(rows, list):
        raise ValueError('이펙트 원장 행 목록 오류')
    documents = {}
    for row in rows:
        if not isinstance(row, list) or len(row) != 2:
            raise ValueError('이펙트 원장 행 형식 오류')
        asset_id, document = row
        if not isinstance(asset_id, str) or not asset_id or not isinstance(document, dict):
            raise ValueError('이펙트 원장 ID·문서 오류')
        if asset_id in documents:
            raise ValueError(f'이펙트 원장 ID 중복: {asset_id}')
        documents[asset_id] = document
    return documents


class AssetLedgerSource:
    """추적 파일만 읽고 적용 직전에 입력 변경을 다시 확인한다."""

    def __init__(current_ledger_source, current_repository_root):
        current_ledger_source.current_repository_root = Path(current_repository_root).resolve()
        current_tracked_output = subprocess.run(
            ['git', '-c', 'core.fsmonitor=false', 'ls-files', '-z'],
            cwd=current_ledger_source.current_repository_root,
            check=True,
            capture_output=True,
        ).stdout
        current_ledger_source.current_tracked_paths = set(current_tracked_output.decode().split('\0'))
        current_ledger_source.current_file_hashes = {}

    def read_ledger_bytes(current_ledger_source, current_relative_path: str) -> bytes:
        """한 동기화에서 같은 파일을 다시 읽으면 최초 해시와 비교하고 변경 시 중단한다."""
        current_source_path = current_ledger_source.current_repository_root / current_relative_path
        if (
            current_relative_path not in current_ledger_source.current_tracked_paths
            or not current_source_path.resolve().is_relative_to(current_ledger_source.current_repository_root)
            or any(
                current_path_part.is_symlink()
                for current_path_part in (current_source_path, *current_source_path.parents)
            )
        ):
            raise ValueError('원장은 Git 추적된 일반 파일이어야 합니다: ' + current_relative_path)
        current_source_bytes = current_source_path.read_bytes()
        digest = hashlib.sha256(current_source_bytes).hexdigest()
        first_digest = current_ledger_source.current_file_hashes.setdefault(current_relative_path, digest)
        if digest != first_digest:
            raise ValueError(f'동기화 중 원장 파일이 변경되었습니다: {current_relative_path}')
        return current_source_bytes

    def read_ledger_document(current_ledger_source, current_relative_path):
        source_bytes = current_ledger_source.read_ledger_bytes(current_relative_path)
        try:
            current_source_record = load_yaml(source_bytes)
        except ValueError as source_error:
            raise ValueError(f'{current_relative_path} 원장 읽기 실패: {source_error}') from source_error
        if not isinstance(current_source_record, dict):
            raise ValueError('원장 문서는 객체여야 합니다: ' + current_relative_path)
        json.dumps(current_source_record, allow_nan=False)
        return current_source_record

    def verify_ledger_unchanged(current_ledger_source):
        current_reloaded_source = AssetLedgerSource(current_ledger_source.current_repository_root)
        current_reloaded_source.build_ledger_bundle()
        if current_reloaded_source.current_file_hashes != current_ledger_source.current_file_hashes:
            raise ValueError('동기화 중 원장 파일·추적 상태가 변경되었습니다. 다시 실행하세요.')

    def read_registration_tables(current_ledger_source):
        # 재검사 때 등록부를 구성한 모든 파일의 변경을 감지하도록 읽은 바이트를 기록한다.
        from asset_service.registrations import read_catalog
        from asset_service.table_ledger import ACTOR_TABLE_NAMES, load_actor_tables, read_ledger_manifest

        current_ledger_source.read_ledger_bytes(ASSET_MANIFEST_PATH)
        current_registry_document = read_catalog(current_ledger_source.current_repository_root)
        current_ledger_root = current_ledger_source.current_repository_root / LEDGER_DIRECTORY
        current_ledger_descriptors = read_ledger_manifest(current_ledger_root)
        for current_ledger_file in {
            name for descriptor in current_ledger_descriptors.values() for name in descriptor['files']
        }:
            current_ledger_source.read_ledger_bytes(f'{LEDGER_DIRECTORY}/{current_ledger_file}')
        current_actor_tables = load_actor_tables(current_ledger_root, current_ledger_descriptors)
        if (
            set(current_registry_document) != {'schema_version', 'assets'}
            or current_registry_document['schema_version'] != 1
            or not isinstance(current_registry_document['assets'], list)
        ):
            raise ValueError('에셋 등록부 필드·버전·자료형 오류')
        # read_catalog가 등록 필드와 ID·버전 중복을 검사한 뒤 반환한다.
        current_registry_records = {
            (entry['managementId'], entry['version']): entry for entry in current_registry_document['assets']
        }
        current_sprite_tables = {
            name: list(current_actor_tables[name].values()) for name in sorted(ACTOR_TABLE_NAMES)
        }
        return current_registry_records, current_registry_document['assets'], current_sprite_tables

    def read_billboard_records(
        current_ledger_source, current_catalog_index, current_registry_records, current_property_records
    ):
        current_asset_records = []
        current_family_names = set()
        for current_category_name, current_partition_path in current_catalog_index['catalog_files'].items():
            if current_partition_path != BILLBOARD_PARTITION_TEMPLATE.format(category=current_category_name):
                raise ValueError('빌보드 카탈로그 경로 오류')
            current_partition_record = current_ledger_source.read_ledger_document(
                BILLBOARD_ROOT + current_partition_path
            )
            if (
                set(current_partition_record) != {'schema_version', 'category', 'families', 'billboards'}
                or current_partition_record['schema_version'] != 1
                or current_partition_record['category'] != current_category_name
                or not isinstance(current_partition_record['families'], dict)
                or not isinstance(current_partition_record['billboards'], list)
            ):
                raise ValueError('빌보드 카탈로그 필드·버전 오류')
            for current_family_name, current_family_record in current_partition_record['families'].items():
                if (
                    current_family_name in current_family_names
                    or not isinstance(current_family_record, dict)
                    or not isinstance(current_family_record.get('name'), str)
                    or current_family_record.get('review_category') != current_category_name
                ):
                    raise ValueError('빌보드 계열 중복·타입 오류')
                current_family_names.add(current_family_name)
            for asset in current_partition_record['billboards']:
                current_asset_records.append(
                    current_ledger_source.build_billboard_record(
                        asset,
                        current_category_name,
                        current_partition_record['families'],
                        current_registry_records,
                        current_property_records,
                    )
                )
        return current_asset_records

    def build_billboard_record(
        self, asset: dict, category: str, families: dict, registry: dict, properties: dict
    ) -> dict:
        """계열·공용 속성·등록 이미지가 모두 연결된 항목만 시드로 변환한다."""
        if not isinstance(asset, dict) or not isinstance(asset.get('texture_key'), str):
            raise ValueError('빌보드 텍스처 ID 오류')
        texture = asset['texture_key']
        family = asset.get('family')
        if not isinstance(family, str) or family not in families:
            raise ValueError(f'빌보드 계열 참조 오류: {texture}')
        if texture not in properties or 'modeling' not in asset or 'map_references' not in asset:
            raise ValueError(f'빌보드 속성·메타데이터 누락: {texture}')
        image = self.read_billboard_image(texture, asset, registry)
        return {
            'assetId': texture,
            'assetType': category,
            'name': families[family]['name'],
            'image': image,
            'properties': properties[texture],
            'metadata': {
                'family': family,
                'familyDefinition': families[family],
                'modeling': asset['modeling'],
                'mapReferences': asset['map_references'],
                'metadataReferences': asset.get('metadata_references', []),
            },
        }

    def read_billboard_image(self, texture: str, asset: dict, registry: dict) -> dict:
        """등록부와 카탈로그의 이미지 정보가 같을 때 실제 파일 해시를 확인한다."""
        reference = asset.get('asset_ref')
        source = asset.get('source_file')
        if not isinstance(reference, dict) or not isinstance(source, dict):
            raise ValueError(f'빌보드 이미지 참조 오류: {texture}')
        image_id, version = reference.get('management_id'), reference.get('version')
        if not isinstance(image_id, str) or not isinstance(version, str):
            raise ValueError(f'빌보드 이미지 ID·버전 오류: {texture}')
        registered = registry.get((image_id, version))
        if not registered or any(
            field not in registered or source.get(field) != registered[field]
            for field in BILLBOARD_IMAGE_FIELDS
        ):
            raise ValueError(f'카탈로그·등록부 이미지 불일치: {texture}')
        path = source['path']
        self.read_ledger_bytes(path)
        if self.current_file_hashes[path] != source['sha256']:
            raise ValueError(f'이미지 SHA-256 불일치: {texture}')
        return {
            'imageId': image_id,
            'version': version,
            **{field: source[field] for field in BILLBOARD_IMAGE_FIELDS},
            'publishedPath': REGISTERED_ASSET_PREFIX + path,
        }

    def read_map_documents(current_ledger_source, current_asset_records):
        current_map_documents = {}
        current_footprint_sizes = {
            current_asset_record['assetId']: (
                current_asset_record['properties']['groundFootprintColumns'],
                current_asset_record['properties']['groundFootprintRows'],
            )
            for current_asset_record in current_asset_records
        }
        current_map_paths = {
            current_ledger_source.current_repository_root / current_relative_path
            for current_relative_path in current_ledger_source.current_tracked_paths
            if current_relative_path.startswith(MAP_ASSET_PREFIX)
            and Path(current_relative_path).match(MAP_FILE_GLOB)
        }
        current_map_paths.update(
            (current_ledger_source.current_repository_root / MAP_ASSET_PREFIX).rglob(MAP_FILE_GLOB)
        )
        for current_document_path in sorted(current_map_paths):
            if current_document_path.name == SHARED_PROPERTY_DOCUMENT:
                continue
            current_relative_path = current_document_path.relative_to(
                current_ledger_source.current_repository_root
            ).as_posix()
            current_document_record = current_ledger_source.read_ledger_document(current_relative_path)
            current_document_name = current_relative_path.removeprefix(MAP_ASSET_PREFIX)
            split_map_document_records(
                current_document_name, current_document_record, current_footprint_sizes
            )
            current_map_documents[current_document_name] = current_document_record
        return current_map_documents

    def read_effect_records(current_ledger_source):
        """이펙트 테이블이 없는 이전 원장은 카탈로그만 반환한다."""
        catalog = current_ledger_source.read_ledger_document(EFFECT_CATALOG_PATH)
        effects = catalog.get('effects')
        if (
            set(catalog) != {'schema_version', 'category', 'name', 'effects'}
            or catalog['schema_version'] != 1
            or catalog['category'] != EFFECT_CATEGORY
            or not isinstance(effects, list)
            or not all(isinstance(effect, dict) and isinstance(effect.get('id'), str) for effect in effects)
        ):
            raise ValueError('이펙트 카탈로그 형식 오류')
        if EFFECT_TABLE_PATH not in current_ledger_source.current_tracked_paths:
            return effects
        documents = index_effect_documents(current_ledger_source.read_ledger_document(EFFECT_TABLE_PATH))
        for effect in effects:
            if 'animation' not in effect:
                continue
            asset_id = effect['id']
            source = documents.get(asset_id)
            if (
                not source
                or source.get('animation') != effect['animation']
                or not isinstance(source.get('animationData'), dict)
            ):
                raise ValueError(f'이펙트 애니메이션 참조 불일치: {asset_id}')
            effect['animationData'] = source['animationData']
        return effects

    def read_billboard_index(current_ledger_source) -> dict:
        current_catalog_index = current_ledger_source.read_ledger_document(BILLBOARD_INDEX_PATH)
        if set(current_catalog_index) != {
            'schema_version',
            'description',
            'scope',
            'reference_contract',
            'placement_guidance',
            'review_categories',
            'review_category_guidance',
            'modeling_contract',
            'catalog_files',
        }:
            raise ValueError('빌보드 색인 필수 필드 누락 또는 알 수 없는 필드')
        if current_catalog_index.get('schema_version') != 2:
            raise ValueError('빌보드 원장 schema_version=2가 필요합니다.')
        current_category_records = current_catalog_index['review_categories']
        files = current_catalog_index['catalog_files']
        if (
            not isinstance(files, dict)
            or not isinstance(current_category_records, dict)
            or files.keys() != current_category_records.keys()
        ):
            raise ValueError('빌보드 타입별 원장 색인 불일치')
        return current_catalog_index

    def build_ledger_bundle(current_ledger_source):
        current_catalog_index = current_ledger_source.read_billboard_index()
        current_category_records = current_catalog_index['review_categories']
        current_property_document = current_ledger_source.read_ledger_document(SHARED_PROPERTIES_PATH)
        if set(current_property_document) != {'managementId', 'data'} or not isinstance(
            current_property_document['data'], dict
        ):
            raise ValueError('공용 속성 원장 필드 오류')
        current_property_records = current_property_document['data']
        current_registry_records, current_registrations, current_sprite_tables = (
            current_ledger_source.read_registration_tables()
        )
        current_asset_records = current_ledger_source.read_billboard_records(
            current_catalog_index, current_registry_records, current_property_records
        )
        current_billboard_bundle = BillboardSeedBundle.model_validate(
            {'types': current_category_records, 'assets': current_asset_records}
        ).model_dump()
        current_billboard_identifiers = {
            current_asset_record['assetId'] for current_asset_record in current_asset_records
        }
        current_map_documents = current_ledger_source.read_map_documents(current_asset_records)
        current_effect_records = current_ledger_source.read_effect_records()
        return {
            'billboards': current_billboard_bundle,
            'maps': {
                'documents': current_map_documents,
                'buildingProperties': {
                    current_asset_identifier: current_property_values
                    for current_asset_identifier, current_property_values in current_property_records.items()
                    if current_asset_identifier not in current_billboard_identifiers
                },
            },
            'effects': current_effect_records,
            'registrations': current_registrations,
            'spriteTables': current_sprite_tables,
        }

"""맵 원본 전달 묶음의 최초 적재와 세대 기록."""

import hashlib
import json
from asset_service.content_building_properties import (
    MIGRATION_TOWER_ANCHOR_X,
    MIGRATION_TOWER_ANCHOR_Y,
    WARD_TOWER_ID,
    validate_building_property_values,
)
from psycopg.types.json import Jsonb
from asset_service.seed_receipts import (
    MAP_SEED_ID,
    lock_seed_generation,
    read_seed_receipt,
    record_seed_result,
)
from asset_service.content_map_store import validate_battlefield_documents
from asset_service.content_map_documents import (
    validate_map_identifiers,
    insert_map_document_records,
    split_map_document_records,
)


def validate_map_seed_bundle(current_seed_bundle: dict) -> dict:
    """DB 잠금 전에 모든 문서를 분해해 검증하고 저장할 건물 보정값을 반환한다."""
    if not isinstance(current_seed_bundle, dict) or set(current_seed_bundle) != {
        'documents',
        'buildingProperties',
    }:
        raise ValueError('documents·buildingProperties가 필요합니다.')
    current_map_documents = current_seed_bundle['documents']
    current_building_properties = current_seed_bundle['buildingProperties']
    if (
        not isinstance(current_map_documents, dict)
        or not current_map_documents
        or not isinstance(current_building_properties, dict)
    ):
        raise ValueError('맵 시드 형식 오류')
    validate_map_identifiers(current_map_documents)
    for current_document_path, current_document_record in current_map_documents.items():
        split_map_document_records(current_document_path, current_document_record)
    validated_building_adjustments = {
        current_asset_identifier: validate_building_property_values(current_property_values)
        for current_asset_identifier, current_property_values in current_building_properties.items()
    }
    return validated_building_adjustments


def initialize_map_seed_bundle(current_database_connection, current_seed_bundle):
    """같은 시드의 재시도는 기존 응답을 반환한다. 적재와 영수증은 호출자 트랜잭션에 속한다."""
    validated_building_adjustments = validate_map_seed_bundle(current_seed_bundle)
    current_map_documents = current_seed_bundle['documents']
    current_building_properties = current_seed_bundle['buildingProperties']
    current_bundle_hash = hashlib.sha256(
        json.dumps(
            current_seed_bundle, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False
        ).encode()
    ).hexdigest()
    current_seed_generation = lock_seed_generation(current_database_connection)
    current_seed_receipt = read_seed_receipt(current_database_connection, MAP_SEED_ID)
    if current_seed_receipt is not None:
        if current_seed_receipt['request_sha256'] != current_bundle_hash:
            raise ValueError('맵 최초 시드가 이미 적재되었습니다.')
        return current_seed_receipt['response_values']
    if current_database_connection.execute('SELECT 1 FROM content.map_documents LIMIT 1').fetchone():
        raise ValueError('기존 맵 DB에 최초 시드를 적용할 수 없습니다.')
    validate_battlefield_documents(current_database_connection, current_map_documents)
    for current_asset_identifier, current_property_values in current_building_properties.items():
        current_insert_result = current_database_connection.execute(
            """INSERT INTO content.building_properties(asset_id,anchor_x,anchor_y,display_adjustments)
            VALUES(%s,%s,%s,%s) ON CONFLICT (asset_id) DO UPDATE
            SET anchor_x=EXCLUDED.anchor_x,anchor_y=EXCLUDED.anchor_y,display_adjustments=EXCLUDED.display_adjustments
            WHERE content.building_properties.asset_id=%s
              AND content.building_properties.anchor_x=%s AND content.building_properties.anchor_y=%s
              AND content.building_properties.display_adjustments='{}'::jsonb RETURNING asset_id""",
            (
                current_asset_identifier,
                current_property_values['anchorX'],
                current_property_values['anchorY'],
                Jsonb(validated_building_adjustments[current_asset_identifier]),
                WARD_TOWER_ID,
                MIGRATION_TOWER_ANCHOR_X,
                MIGRATION_TOWER_ANCHOR_Y,
            ),
        ).fetchone()
        if current_insert_result is None:
            raise ValueError('기존 건물 속성이 있어 최초 시드를 적용할 수 없습니다.')
    for current_document_path, current_document_record in current_map_documents.items():
        insert_map_document_records(
            current_database_connection, current_document_path, current_document_record
        )
    current_response_values = {
        'generation': current_seed_generation + 1,
        'count': len(current_map_documents),
        'sha256': current_bundle_hash,
    }
    record_seed_result(current_database_connection, MAP_SEED_ID, current_bundle_hash, current_response_values)
    return current_response_values

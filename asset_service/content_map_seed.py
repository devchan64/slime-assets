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
from asset_service.content_map_documents import (
    validate_map_identifiers,
    insert_map_document_records,
    split_map_document_records,
)


def initialize_map_seed_bundle(current_database_connection, current_seed_bundle):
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
    building_adjustments = {
        asset_id: validate_building_property_values(properties)
        for asset_id, properties in current_building_properties.items()
    }
    current_bundle_hash = hashlib.sha256(
        json.dumps(
            current_seed_bundle, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False
        ).encode()
    ).hexdigest()
    current_generation_record = current_database_connection.execute(
        'SELECT * FROM content.generations WHERE singleton=true FOR UPDATE'
    ).fetchone()
    if current_generation_record is None:
        raise ValueError('콘텐츠 스키마 초기화가 필요합니다.')
    current_seed_receipt = current_database_connection.execute(
        "SELECT * FROM content.change_receipts WHERE request_id='map-initial-seed'"
    ).fetchone()
    if current_seed_receipt is not None:
        if current_seed_receipt['request_sha256'] != current_bundle_hash:
            raise ValueError('맵 최초 시드가 이미 적재되었습니다.')
        return current_seed_receipt['response_values']
    if current_database_connection.execute('SELECT 1 FROM content.map_documents LIMIT 1').fetchone():
        raise ValueError('기존 맵 DB에 최초 시드를 적용할 수 없습니다.')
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
                Jsonb(building_adjustments[current_asset_identifier]),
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
    current_next_generation = current_generation_record['current_generation'] + 1
    current_response_values = {
        'generation': current_next_generation,
        'count': len(current_map_documents),
        'sha256': current_bundle_hash,
    }
    current_database_connection.execute(
        'UPDATE content.generations SET current_generation=%s WHERE singleton=true',
        (current_next_generation,),
    )
    current_database_connection.execute(
        """INSERT INTO content.change_receipts
        (request_id,request_sha256,content_generation,changed_by,before_values,after_values,response_values)
        VALUES(%s,%s,%s,%s,%s,%s,%s)""",
        (
            'map-initial-seed',
            current_bundle_hash,
            current_next_generation,
            'initial-seed',
            Jsonb({}),
            Jsonb(current_response_values),
            Jsonb(current_response_values),
        ),
    )
    return current_response_values

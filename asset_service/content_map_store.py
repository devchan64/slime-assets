"""맵 문서 묶음의 revision·세대 조건부 원자 저장."""

import hashlib
import json
import re
from psycopg.types.json import Jsonb
from asset_service.asset_edit_contracts import MANAGEMENT_GATEWAY_EDITOR, PENDING_SNAPSHOT_STATE
from asset_service.palette_store import reconcile_palette_edit, validate_palette_map_change
from asset_service.content_asset_store import ContentRevisionConflict
from asset_service.content_map_documents import (
    insert_map_document_records,
    read_map_document_records,
    split_map_document_records,
    validate_public_map_path,
    validate_battlefield_registered_objects,
)

from asset_service.content_map_documents import (
    BATTLEFIELD_DOCUMENT_PREFIX,
    TERRAIN_DOCUMENT_PREFIX,
    FIELD_TILE_PREFIX,
    FIELD_TILE_METADATA,
)
from asset_service.terrain_effects import validate_terrain_effect_records
from asset_service.terrain_ambient import validate_terrain_ambient_tint
from asset_service.terrain_bridges import TerrainBridgeDefinition, validate_bridge_geometry

MAP_RECEIPT_MISSING = 'not_found'
MAP_RECEIPT_MISMATCH = 'mismatch'
MAP_RECEIPT_MATCHED = 'matched'


def is_field_tile_document(current_document_path):
    return (
        current_document_path.startswith(FIELD_TILE_PREFIX)
        and current_document_path not in FIELD_TILE_METADATA
    )


def read_content_map_receipt(current_database_connection, current_request_identifier, current_expected_hash):
    """변경을 재전송하지 않고 접수 ID와 요청 해시의 일치 여부만 확인한다."""
    if not isinstance(current_request_identifier, str) or not 1 <= len(current_request_identifier) <= 180:
        raise ValueError('요청 ID 오류')
    if not isinstance(current_expected_hash, str) or not re.fullmatch(r'[a-f0-9]{64}', current_expected_hash):
        raise ValueError('요청 해시 오류')
    current_receipt_record = current_database_connection.execute(
        'SELECT request_sha256 FROM content.change_receipts WHERE request_id=%s',
        (current_request_identifier,),
    ).fetchone()
    if current_receipt_record is None:
        return {'state': MAP_RECEIPT_MISSING}
    if current_receipt_record['request_sha256'] != current_expected_hash:
        return {'state': MAP_RECEIPT_MISMATCH}
    return {'state': MAP_RECEIPT_MATCHED}


def validate_map_field_changes(
    current_document_path, current_document_record, current_before_record, current_old_record
):
    current_optional_fields = {'cliffOverrides'}
    # 전투필드도 기본 지면만 쓰다가 개별 외형을 처음 추가하거나 마지막 외형을 제거할 수 있다.
    if current_document_path.startswith(BATTLEFIELD_DOCUMENT_PREFIX) or is_field_tile_document(
        current_document_path
    ):
        current_optional_fields.add('groundOverrides')
    if current_document_path.startswith(TERRAIN_DOCUMENT_PREFIX):
        current_optional_fields.update({'bridges', 'terrainEffects', 'ambientTint'})
        if 'bridges' in current_document_record['data']:
            current_bridge_records = [
                TerrainBridgeDefinition.model_validate(current_bridge_value)
                for current_bridge_value in current_document_record['data']['bridges']
            ]
            validate_bridge_geometry(
                current_bridge_records,
                current_document_record['data']['elevations'],
                current_document_record['data']['columns'],
                current_document_record['data']['rows'],
            )
    changed_field_names = set(current_document_record['data']) ^ set(current_before_record['data'])
    if (
        current_document_record['managementId'] != current_old_record['management_id']
        or changed_field_names - current_optional_fields
    ):
        raise ValueError('맵 ID 또는 허용 필드 불일치')


def prepare_map_changes(current_database_connection, current_document_changes):
    if not isinstance(current_document_changes, list) or not 1 <= len(current_document_changes) <= 10:
        raise ValueError('맵 문서 변경 수 오류')
    current_palette_edits = {}
    current_before_records = {}
    current_after_records = {}
    current_revision_records = {}
    for current_change_record in current_document_changes:
        current_required_fields = {'path', 'revision', 'document'}
        if (
            not isinstance(current_change_record, dict)
            or set(current_change_record)
            not in (
                current_required_fields,
                current_required_fields | {'paletteDocument'},
                current_required_fields | {'preservePalette'},
            )
            or current_change_record.get('preservePalette', True) is not True
        ):
            raise ValueError('맵 변경 필드 오류')
        current_document_path = current_change_record['path']
        validate_public_map_path(current_document_path)
        if current_document_path in current_before_records:
            raise ValueError('맵 문서 중복')
        current_old_record = current_database_connection.execute(
            'SELECT *, EXISTS(SELECT 1 FROM content.map_palette_documents p WHERE p.document_path=map_documents.document_path) AS has_palette FROM content.map_documents WHERE document_path=%s FOR UPDATE',
            (current_document_path,),
        ).fetchone()
        if (
            current_old_record is None
            or type(current_change_record['revision']) is not int
            or current_old_record['document_revision'] != current_change_record['revision']
        ):
            raise ContentRevisionConflict('맵 문서 revision 불일치: ' + current_document_path)
        if current_old_record.get('has_palette') and current_change_record.get('preservePalette'):
            current_change_record = dict(
                current_change_record,
                paletteDocument=reconcile_palette_edit(
                    current_database_connection, current_document_path, current_change_record['document']
                ),
            )
        if 'paletteDocument' in current_change_record:
            validate_palette_map_change(current_database_connection, current_change_record)
            current_palette_edits[current_document_path] = current_change_record['paletteDocument']
        elif current_old_record.get('has_palette'):
            raise ContentRevisionConflict('팔레트 참조가 필요한 맵입니다. 편집 문서를 다시 조회하세요.')
        current_document_record = current_change_record['document']
        split_map_document_records(current_document_path, current_document_record)
        current_before_record = read_map_document_records(current_database_connection, current_document_path)
        validate_map_field_changes(
            current_document_path, current_document_record, current_before_record, current_old_record
        )
        current_before_records[current_document_path] = current_before_record
        current_after_records[current_document_path] = current_document_record
        current_revision_records[current_document_path] = current_change_record['revision'] + 1
    return current_before_records, current_after_records, current_revision_records, current_palette_edits


def validate_battlefield_footprints(
    current_database_connection, current_document_path, current_document_record
):
    current_registered_rows = current_database_connection.execute("""SELECT b.asset_id,b.retired,
        p.footprint_columns,p.footprint_rows,p.blocks_movement FROM content.billboard_assets b
        LEFT JOIN content.billboard_properties p ON p.asset_id=b.asset_id""").fetchall()
    validate_battlefield_registered_objects(
        current_document_record,
        {
            current_asset_record['asset_id']: current_asset_record
            for current_asset_record in current_registered_rows
        },
    )
    # 구조 검사에서 허용한 최대 크기 대신 등록된 실제 점유 범위로 차단 좌표를 재검증한다.
    current_registered_footprints = {
        current_asset_record['asset_id']: (
            current_asset_record['footprint_columns'],
            current_asset_record['footprint_rows'],
        )
        for current_asset_record in current_registered_rows
        if current_asset_record['footprint_columns'] is not None
    }
    split_map_document_records(current_document_path, current_document_record, current_registered_footprints)


def validate_related_map_documents(current_database_connection, current_after_records):
    for current_document_path, current_document_record in current_after_records.items():
        if current_document_path.startswith(BATTLEFIELD_DOCUMENT_PREFIX):
            validate_battlefield_footprints(
                current_database_connection, current_document_path, current_document_record
            )
        if current_document_path.startswith(TERRAIN_DOCUMENT_PREFIX):
            current_map_data = current_document_record['data']
            validate_terrain_ambient_tint(current_map_data)
            current_tiles_path = current_document_path.replace(TERRAIN_DOCUMENT_PREFIX, FIELD_TILE_PREFIX)
            current_tiles_document = current_after_records.get(current_tiles_path)
            if current_tiles_document is None:
                current_tiles_document = read_map_document_records(
                    current_database_connection, current_tiles_path
                )
            validate_terrain_effect_records(
                current_map_data.get('terrainEffects', []),
                current_map_data['columns'],
                current_map_data['rows'],
                current_tiles_document['data'].get('objects', []),
            )
    for current_document_path, current_document_record in current_after_records.items():
        if is_field_tile_document(current_document_path):
            current_terrain_path = current_document_path.replace(FIELD_TILE_PREFIX, TERRAIN_DOCUMENT_PREFIX)
            current_terrain_document = current_after_records.get(current_terrain_path)
            if current_terrain_document is None:
                current_terrain_document = read_map_document_records(
                    current_database_connection, current_terrain_path
                )
            current_map_data = current_terrain_document['data']
            validate_terrain_effect_records(
                current_map_data.get('terrainEffects', []),
                current_map_data['columns'],
                current_map_data['rows'],
                current_document_record['data'].get('objects', []),
            )


def write_map_changes(
    current_database_connection, current_after_records, current_revision_records, current_palette_edits
):
    for current_document_path, current_document_record in current_after_records.items():
        current_database_connection.execute(
            'DELETE FROM content.map_grid_cells WHERE document_path=%s', (current_document_path,)
        )
        current_database_connection.execute(
            'DELETE FROM content.map_object_records WHERE document_path=%s', (current_document_path,)
        )
        current_database_connection.execute(
            'DELETE FROM content.map_documents WHERE document_path=%s', (current_document_path,)
        )
        insert_map_document_records(
            current_database_connection, current_document_path, current_document_record
        )
        current_database_connection.execute(
            'UPDATE content.map_documents SET document_revision=%s WHERE document_path=%s',
            (current_revision_records[current_document_path], current_document_path),
        )
    for current_document_path, current_edit_record in current_palette_edits.items():
        current_database_connection.execute(
            """INSERT INTO content.map_palette_documents(document_path,document) VALUES(%s,%s)
               ON CONFLICT(document_path) DO UPDATE SET document=EXCLUDED.document""",
            (current_document_path, Jsonb(current_edit_record)),
        )


def save_content_map_documents(current_database_connection, current_request_payload):
    """완료된 동일 요청은 저장된 응답으로 끝낸다. 새 문서·팔레트·세대·영수증은 호출자가 함께 커밋한다."""
    if not isinstance(current_request_payload, dict) or set(current_request_payload) != {
        'requestId',
        'expectedGeneration',
        'documents',
    }:
        raise ValueError('requestId·expectedGeneration·documents가 필요합니다.')
    current_request_identifier = current_request_payload['requestId']
    if not isinstance(current_request_identifier, str) or not 1 <= len(current_request_identifier) <= 180:
        raise ValueError('요청 ID 오류')
    if type(current_request_payload['expectedGeneration']) is not int:
        raise ValueError('세대는 정수여야 합니다.')
    current_request_hash = hashlib.sha256(
        json.dumps(current_request_payload, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()
    ).hexdigest()
    current_generation_record = current_database_connection.execute(
        'SELECT * FROM content.generations WHERE singleton=true FOR UPDATE'
    ).fetchone()
    current_saved_receipt = current_database_connection.execute(
        'SELECT * FROM content.change_receipts WHERE request_id=%s', (current_request_identifier,)
    ).fetchone()
    if current_saved_receipt:
        if current_saved_receipt['request_sha256'] != current_request_hash:
            raise ContentRevisionConflict('동일 요청 ID의 입력 불일치')
        return current_saved_receipt['response_values']
    if (
        current_generation_record is None
        or current_generation_record['current_generation'] != current_request_payload['expectedGeneration']
    ):
        raise ContentRevisionConflict('맵 또는 공용 에셋 속성이 변경되었습니다. 다시 검증하세요.')
    current_document_changes = current_request_payload['documents']
    current_before_records, current_after_records, current_revision_records, current_palette_edits = (
        prepare_map_changes(current_database_connection, current_document_changes)
    )
    validate_related_map_documents(current_database_connection, current_after_records)
    write_map_changes(
        current_database_connection, current_after_records, current_revision_records, current_palette_edits
    )
    current_next_generation = current_generation_record['current_generation'] + 1
    current_response_record = {
        'saved': True,
        'generation': current_next_generation,
        'revisions': current_revision_records,
        'snapshot': PENDING_SNAPSHOT_STATE,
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
            current_request_identifier,
            current_request_hash,
            current_next_generation,
            MANAGEMENT_GATEWAY_EDITOR,
            Jsonb(current_before_records),
            Jsonb(current_after_records),
            Jsonb(current_response_record),
        ),
    )
    return current_response_record

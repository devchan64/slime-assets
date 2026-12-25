"""빌보드 폐기와 맵 배치 제거를 같은 DB 트랜잭션으로 처리한다."""

from pathlib import PurePosixPath
from asset_service.asset_edit_contracts import PENDING_SNAPSHOT_STATE
from asset_service.content_asset_queries import read_billboard_asset_record, read_content_generation_state
from asset_service.content_map_documents import BATTLEFIELD_DOCUMENT_PREFIX, BATTLEFIELD_OBSTACLE_ROLE
from asset_service.map_palettes import BILLBOARD_PALETTE_KIND
from asset_service.edit_receipts import ContentRevisionConflict, lock_generation_edit, record_asset_edit
from asset_service.content_snapshots import hash_content_snapshot_payload


RETIREMENT_EDITOR = 'management-retirement'


def remove_billboard_placements(connection, asset_id: str) -> None:
    """같은 맵에서 여러 배치를 제거해도 해당 문서의 리비전은 한 번만 올린다."""
    connection.execute(
        """WITH removed AS (
               DELETE FROM content.map_object_records WHERE asset_id=%s RETURNING document_path
           )
           UPDATE content.map_documents SET document_revision=document_revision+1
           WHERE document_path IN (SELECT document_path FROM removed)""",
        (asset_id,),
    )


def check_billboard_palette_bindings(current_database_connection, current_asset_identifier):
    """맵은 연결한 불변 버전의 모든 항목을 검증하므로 미배치 항목도 먼저 교체해야 한다."""
    current_palette_binding = current_database_connection.execute(
        """SELECT maps.document_path, palettes.palette_id, palettes.palette_version
           FROM content.map_palette_documents AS maps
           CROSS JOIN LATERAL jsonb_each(maps.document->'bindings') AS binding
           JOIN content.palette_versions AS palettes
             ON palettes.palette_id = binding.value->>'id'
            AND palettes.palette_version = (binding.value->>'version')::integer
           WHERE palettes.document->>'kind' = %s
             AND EXISTS (
                SELECT 1 FROM jsonb_each(palettes.document->'entries') AS entry
                WHERE entry.value->>'textureKey' = %s
             )
           ORDER BY maps.document_path, palettes.palette_id, palettes.palette_version LIMIT 1""",
        (BILLBOARD_PALETTE_KIND, current_asset_identifier),
    ).fetchone()
    if current_palette_binding:
        raise ValueError(
            f"빌보드를 포함한 팔레트를 먼저 교체하세요. {current_palette_binding['document_path']} "
            f"({current_palette_binding['palette_id']} v{current_palette_binding['palette_version']})"
        )


def preview_content_asset_retirement(
    current_database_connection, current_asset_identifier, current_expected_revision
):
    current_asset_record = read_billboard_asset_record(current_database_connection, current_asset_identifier)
    if current_asset_record['retired']:
        raise ValueError('이미 폐기된 빌보드입니다.')
    if (
        type(current_expected_revision) is not int
        or current_asset_record['revision'] != current_expected_revision
    ):
        raise ContentRevisionConflict('선택 이후 에셋이 변경되었습니다. 다시 선택하세요.')
    if current_asset_record['metadata'].get('metadataReferences'):
        raise ValueError('프레임 메타데이터가 있는 에셋은 별도 폐기 검수가 필요합니다.')
    # 지형에 남는 차단 칸은 다른 장애물로 교체하거나 맵 편집에서 먼저 해제해야 한다.
    obstacle = current_database_connection.execute(
        """SELECT document_path FROM content.map_object_records
           WHERE asset_id=%s AND starts_with(document_path, %s) AND object_metadata->>'role'=%s
           ORDER BY document_path LIMIT 1""",
        (current_asset_identifier, BATTLEFIELD_DOCUMENT_PREFIX, BATTLEFIELD_OBSTACLE_ROLE),
    ).fetchone()
    if obstacle:
        raise ValueError(f"전투필드 장애물을 먼저 교체하거나 차단 칸을 해제하세요: {obstacle['document_path']}")
    check_billboard_palette_bindings(current_database_connection, current_asset_identifier)
    return {
        'assetId': current_asset_identifier,
        'expectedRevision': current_expected_revision,
        'expectedGeneration': read_content_generation_state(current_database_connection)['generation'],
        'maps': [
            {
                'map': PurePosixPath(current_reference['path']).stem,
                'path': current_reference['path'],
                'removed': current_reference['texture_key_occurrences'],
            }
            for current_reference in current_asset_record['metadata']['mapReferences']
        ],
        'original_preserved': True,
    }


def retire_content_asset_record(current_database_connection, current_request_payload):
    """배치 제거·빌보드 폐기·영수증 기록 중 하나라도 실패하면 모두 되돌린다."""
    if not isinstance(current_request_payload, dict) or set(current_request_payload) != {
        'requestId',
        'assetId',
        'expectedRevision',
        'expectedGeneration',
    }:
        raise ValueError('폐기 요청 필드 오류')
    if (
        not isinstance(current_request_payload['requestId'], str)
        or not 1 <= len(current_request_payload['requestId']) <= 200
    ):
        raise ValueError('폐기 requestId 오류')
    current_request_hash = hash_content_snapshot_payload(current_request_payload)
    with current_database_connection.transaction():
        edit = lock_generation_edit(
            current_database_connection,
            current_request_payload['requestId'],
            current_request_hash,
            current_request_payload['expectedGeneration'],
            stale_message='폐기 확인 후 맵·에셋이 변경되었습니다. 다시 확인하세요.',
            conflict_message='폐기 요청 ID 내용 불일치',
        )
        if edit.previous_response is not None:
            return edit.previous_response
        asset_id = current_request_payload['assetId']
        plan = preview_content_asset_retirement(
            current_database_connection, asset_id, current_request_payload['expectedRevision']
        )
        remove_billboard_placements(current_database_connection, asset_id)
        current_database_connection.execute(
            'UPDATE content.billboard_assets SET retired=true,asset_revision=asset_revision+1 WHERE asset_id=%s',
            (asset_id,),
        )
        response = {
            **plan,
            'texture': asset_id,
            'retired': True,
            'generation': edit.next_generation,
            'snapshot': PENDING_SNAPSHOT_STATE,
        }
        record_asset_edit(
            current_database_connection,
            edit,
            editor=RETIREMENT_EDITOR,
            before=plan,
            after=response,
            response=response,
        )
        return response

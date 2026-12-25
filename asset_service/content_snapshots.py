"""DB 스냅샷 세대와 외부 파일 게시 완료를 추적한다."""

import hashlib
import json
from uuid import uuid4

from psycopg.errors import SerializationFailure

from asset_service.content_building_properties import decode_building_property_record
from asset_service.content_map_documents import validate_public_map_path
from asset_service.content_asset_queries import BILLBOARD_QUERY_SELECT, build_billboard_response_record
from asset_service.content_asset_store import ContentRevisionConflict

CONTENT_SNAPSHOT_LEASE_SECONDS = 120
SNAPSHOT_LEASE_OWNER = 'management-snapshot-worker'
RUNNING_SNAPSHOT_STATE = 'running'
COMPLETED_SNAPSHOT_STATE = 'completed'
FAILED_SNAPSHOT_STATE = 'failed'
SNAPSHOT_ERROR_LIMIT = 2000
PUBLIC_ASSET_METADATA_FIELDS = frozenset(
    ('family', 'familyDefinition', 'modeling', 'mapReferences', 'metadataReferences')
)


def validate_asset_export_boundary(current_snapshot_payload):
    """공개 원장에 전달할 경로와 메타데이터 최상위 경계를 확인한다."""
    for current_asset_record in current_snapshot_payload['assets']:
        if set(current_asset_record['metadata']) - PUBLIC_ASSET_METADATA_FIELDS:
            raise ValueError('공개 에셋 메타데이터에 허용하지 않은 필드가 있습니다.')
    for current_document_name in current_snapshot_payload['mapDocuments']:
        validate_public_map_path(current_document_name)


def hash_content_snapshot_payload(current_snapshot_payload):
    return hashlib.sha256(
        json.dumps(
            current_snapshot_payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(',', ':'),
            allow_nan=False,
        ).encode()
    ).hexdigest()


def read_content_snapshot_payload(current_database_connection, current_generation_number):
    current_type_records = current_database_connection.execute(
        'SELECT * FROM content.asset_types ORDER BY asset_type'
    ).fetchall()
    current_asset_records = current_database_connection.execute(
        BILLBOARD_QUERY_SELECT + ' ORDER BY billboard.asset_id'
    ).fetchall()
    current_snapshot_payload = {
        'schemaVersion': 1,
        'generation': current_generation_number,
        'types': {
            current_type_record['asset_type']: current_type_record['display_name']
            for current_type_record in current_type_records
        },
        'assets': [
            build_billboard_response_record(current_asset_record)
            for current_asset_record in current_asset_records
        ],
    }
    from asset_service.content_map_documents import read_map_document_records

    current_document_paths = current_database_connection.execute(
        'SELECT document_path,document_revision FROM content.map_documents ORDER BY document_path'
    ).fetchall()
    current_snapshot_payload['mapDocuments'] = {
        current_path_record['document_path']: read_map_document_records(
            current_database_connection, current_path_record['document_path']
        )
        for current_path_record in current_document_paths
    }
    current_snapshot_payload['mapRevisions'] = {
        current_path_record['document_path']: current_path_record['document_revision']
        for current_path_record in current_document_paths
    }
    current_building_records = current_database_connection.execute(
        'SELECT * FROM content.building_properties ORDER BY asset_id'
    ).fetchall()
    current_snapshot_payload['buildingProperties'] = {
        current_building_record['asset_id']: decode_building_property_record(current_building_record)
        for current_building_record in current_building_records
    }
    current_snapshot_payload['effects'] = [
        current_effect_record['document']
        for current_effect_record in current_database_connection.execute(
            'SELECT document FROM content.effect_assets ORDER BY asset_id'
        ).fetchall()
    ]
    validate_asset_export_boundary(current_snapshot_payload)
    return current_snapshot_payload


def expire_previous_snapshot_runs(connection, *, conflict_message='파일 스냅샷이 이미 실행 중입니다.'):
    """세대 행 잠금 안에서 만료된 실행을 정리하고 유효한 실행이 있으면 새 출력을 막는다."""
    connection.execute(
        """UPDATE content.snapshot_runs SET state=%s,
        error_message='실행 lease 만료; 다음 스냅샷으로 복구',finished_at=clock_timestamp()
        WHERE state=%s AND (lease_expires_at IS NULL OR lease_expires_at<=clock_timestamp())""",
        (FAILED_SNAPSHOT_STATE, RUNNING_SNAPSHOT_STATE),
    )
    if connection.execute(
        'SELECT 1 FROM content.snapshot_runs WHERE state=%s', (RUNNING_SNAPSHOT_STATE,)
    ).fetchone():
        raise ContentRevisionConflict(conflict_message)


def reserve_snapshot_generation(connection, replay):
    """출력이 필요할 때만 세대 행의 버전을 갱신하며 실제 세대 번호는 유지한다."""
    state = connection.execute(
        'SELECT current_generation, snapshot_generation FROM content.generations WHERE singleton FOR UPDATE'
    ).fetchone()
    if state is None:
        raise ValueError('콘텐츠 DB 초기화가 필요합니다.')
    expire_previous_snapshot_runs(connection)
    generation = state['current_generation']
    if not replay and generation == state['snapshot_generation']:
        return {'needed': False, 'generation': generation}

    # 행 잠금만으로는 대기 중인 REPEATABLE READ 요청에 새 실행이 보이지 않는다.
    # 같은 행에 새 버전을 남겨 이전 스냅샷의 잠금 요청이 직렬화 충돌로 끝나게 한다.
    connection.execute('UPDATE content.generations SET current_generation=current_generation WHERE singleton')
    return {'needed': True, 'generation': generation}


def begin_content_snapshot_export(current_database_connection, current_replay_requested=False):
    """REPEATABLE READ에서 실행을 예약한다. 충돌 시 호출자는 트랜잭션 전체를 롤백한다."""
    try:
        reservation = reserve_snapshot_generation(current_database_connection, current_replay_requested)
    except SerializationFailure as error:
        raise ContentRevisionConflict('스냅샷 준비 중 세대가 변경되었습니다. 다시 요청하세요.') from error
    if not reservation['needed']:
        return reservation
    current_snapshot_payload = read_content_snapshot_payload(
        current_database_connection, reservation['generation']
    )
    current_payload_hash = hash_content_snapshot_payload(current_snapshot_payload)
    current_run_identifier = str(uuid4())
    current_database_connection.execute(
        """INSERT INTO content.snapshot_runs
        (run_id,content_generation,state,lease_owner,lease_expires_at,payload_sha256)
        VALUES(%s,%s,%s,%s,clock_timestamp()+(%s * interval '1 second'),%s)""",
        (
            current_run_identifier,
            current_snapshot_payload['generation'],
            RUNNING_SNAPSHOT_STATE,
            SNAPSHOT_LEASE_OWNER,
            CONTENT_SNAPSHOT_LEASE_SECONDS,
            current_payload_hash,
        ),
    )
    return {
        'needed': True,
        'runId': current_run_identifier,
        'payloadHash': current_payload_hash,
        'payload': current_snapshot_payload,
    }


def lock_snapshot_run(connection, run_id):
    """완료와 실패가 동시에 도착하면 먼저 확정한 결과를 잠금 획득 후 다시 확인한다."""
    run = connection.execute(
        'SELECT * FROM content.snapshot_runs WHERE run_id=%s FOR UPDATE', (run_id,)
    ).fetchone()
    if run is None:
        raise ValueError('스냅샷 실행을 찾을 수 없습니다.')
    return run


def complete_content_snapshot_export(
    current_database_connection, current_run_identifier, current_payload_hash, current_manifest_hash
):
    current_database_connection.execute('SELECT * FROM content.generations WHERE singleton=true FOR UPDATE')
    current_run_record = lock_snapshot_run(current_database_connection, current_run_identifier)
    if current_run_record['payload_sha256'] != current_payload_hash:
        raise ValueError('스냅샷 실행 또는 입력 해시가 일치하지 않습니다.')
    if current_run_record['state'] == COMPLETED_SNAPSHOT_STATE:
        if current_run_record['manifest_sha256'] != current_manifest_hash:
            raise ContentRevisionConflict('완료된 스냅샷의 manifest가 변경되었습니다.')
        return {'completed': True, 'generation': current_run_record['content_generation']}
    if current_run_record['state'] != RUNNING_SNAPSHOT_STATE:
        raise ContentRevisionConflict('종료된 스냅샷은 새 실행으로 복구해야 합니다.')
    completed = current_database_connection.execute(
        """UPDATE content.snapshot_runs SET state=%s,manifest_sha256=%s,
        finished_at=clock_timestamp(),lease_expires_at=NULL
        WHERE run_id=%s AND lease_expires_at>clock_timestamp() RETURNING run_id""",
        (COMPLETED_SNAPSHOT_STATE, current_manifest_hash, current_run_identifier),
    ).fetchone()
    if completed is None:
        raise ContentRevisionConflict('스냅샷 실행 기한이 만료되었습니다. 새 실행으로 복구하세요.')
    current_database_connection.execute(
        """UPDATE content.generations
        SET snapshot_generation=greatest(snapshot_generation,%s) WHERE singleton=true""",
        (current_run_record['content_generation'],),
    )
    return {'completed': True, 'generation': current_run_record['content_generation']}


def fail_content_snapshot_export(current_database_connection, current_run_identifier, current_error_message):
    """실패 재전송은 최초 오류를 유지하며 완료된 실행을 실패로 바꾸지 않는다."""
    run = lock_snapshot_run(current_database_connection, current_run_identifier)
    if run['state'] == FAILED_SNAPSHOT_STATE:
        return {'failed': True}
    if run['state'] != RUNNING_SNAPSHOT_STATE:
        raise ContentRevisionConflict('실행 중인 스냅샷만 실패로 기록할 수 있습니다.')
    current_database_connection.execute(
        """UPDATE content.snapshot_runs SET state=%s,error_message=%s,
        finished_at=now(),lease_expires_at=NULL WHERE run_id=%s""",
        (FAILED_SNAPSHOT_STATE, current_error_message[:SNAPSHOT_ERROR_LIMIT], current_run_identifier),
    )
    return {'failed': True}


def read_content_snapshot_health(current_database_connection):
    """관리자가 DB 저장 완료와 파일 반영 실패·정체를 구분할 수 있는 상태."""
    from asset_service.content_asset_queries import read_content_generation_state

    current_generation_state = read_content_generation_state(current_database_connection)
    current_latest_run = current_database_connection.execute(
        """
        SELECT run_id,content_generation,state,error_message,started_at,finished_at,
            lease_expires_at,(state=%s AND (lease_expires_at IS NULL OR lease_expires_at<=clock_timestamp())) AS lease_expired
        FROM content.snapshot_runs ORDER BY started_at DESC,run_id DESC LIMIT 1
    """,
        (RUNNING_SNAPSHOT_STATE,),
    ).fetchone()
    current_run_status = None
    if current_latest_run is not None:
        current_run_status = {
            'runId': str(current_latest_run['run_id']),
            'generation': current_latest_run['content_generation'],
            'state': current_latest_run['state'],
            'error': current_latest_run['error_message'],
            'leaseExpired': bool(current_latest_run['lease_expired']),
        }
        for current_database_field, current_response_field in (
            ('started_at', 'startedAt'),
            ('finished_at', 'finishedAt'),
            ('lease_expires_at', 'leaseExpiresAt'),
        ):
            current_timestamp_value = current_latest_run[current_database_field]
            current_run_status[current_response_field] = (
                current_timestamp_value.isoformat() if current_timestamp_value else None
            )
    return {
        **current_generation_state,
        'pending': current_generation_state['generation'] > current_generation_state['snapshotGeneration'],
        'latestSnapshot': current_run_status,
    }

"""최초 적재의 세대 잠금과 재시도 영수증을 호출자의 트랜잭션 안에서 관리한다."""

from psycopg.types.json import Jsonb

BILLBOARD_SEED_ID = 'billboard-initial-seed'
MAP_SEED_ID = 'map-initial-seed'
COMPLETE_SEED_ID = 'complete-initial-seed'
INITIAL_SEED_EDITOR = 'initial-seed'


def lock_seed_generation(connection) -> int:
    """동시 적재가 끝날 때까지 기다린 뒤 영수증을 조회할 수 있도록 세대를 잠근다."""
    row = connection.execute(
        'SELECT current_generation FROM content.generations WHERE singleton=true FOR UPDATE'
    ).fetchone()
    if row is None:
        raise ValueError('콘텐츠 스키마 초기화가 필요합니다.')
    return row['current_generation']


def read_seed_receipt(connection, seed_id: str) -> dict | None:
    return connection.execute(
        'SELECT request_sha256,response_values FROM content.change_receipts WHERE request_id=%s',
        (seed_id,),
    ).fetchone()


def record_seed_result(connection, seed_id: str, bundle_hash: str, response: dict) -> None:
    """전체 적재는 하위 시드가 갱신한 마지막 세대에 이어서 기록한다."""
    generation = response['generation']
    connection.execute(
        'UPDATE content.generations SET current_generation=%s WHERE singleton=true',
        (generation,),
    )
    connection.execute(
        """INSERT INTO content.change_receipts
        (request_id,request_sha256,content_generation,changed_by,before_values,after_values,response_values)
        VALUES(%s,%s,%s,%s,%s,%s,%s)""",
        (seed_id, bundle_hash, generation, INITIAL_SEED_EDITOR, Jsonb({}), Jsonb(response), Jsonb(response)),
    )

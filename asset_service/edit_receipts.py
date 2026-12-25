"""편집 트랜잭션의 세대 잠금과 요청별 최초 응답을 관리한다."""

from dataclasses import dataclass
import hashlib
import json

from psycopg.types.json import Jsonb


class ContentRevisionConflict(ValueError):
    """다시 조회한 뒤 적용해야 하는 동시 편집 충돌."""


@dataclass(frozen=True)
class LockedAssetEdit:
    request_id: str
    request_hash: str
    current_generation: int | None
    previous_response: dict | None

    @property
    def next_generation(self) -> int:
        if self.current_generation is None:
            raise ValueError('콘텐츠 DB 초기화가 필요합니다.')
        return self.current_generation + 1

    def require_generation(self, expected: int, message: str) -> None:
        """최초 요청만 세대를 대조한다. 재전송은 이미 저장된 응답을 사용한다."""
        if self.previous_response is None and (
            type(expected) is not int or self.current_generation != expected
        ):
            raise ContentRevisionConflict(message)


def hash_building_request(
    current_asset_identifier: str, current_request_payload: dict, *, current_action_name: str | None = None
) -> str:
    """기존 영수증과 비교할 수 있도록 앵커 저장에서는 action 키 자체를 생략한다."""
    current_receipt_input = {'asset': current_asset_identifier, 'request': current_request_payload}
    if current_action_name is not None:
        current_receipt_input['action'] = current_action_name
    encoded_receipt_input = json.dumps(
        current_receipt_input, sort_keys=True, separators=(',', ':'), allow_nan=False
    ).encode()
    return hashlib.sha256(encoded_receipt_input).hexdigest()


def lock_asset_edit(
    connection,
    request_id: str,
    request_hash: str,
    *,
    conflict_message: str,
    generation_conflict: str | None = None,
) -> LockedAssetEdit:
    """세대 잠금 후 영수증을 먼저 확인한다. 이미 교체된 대상도 최초 응답으로 재시도할 수 있다."""
    generation = connection.execute(
        'SELECT current_generation FROM content.generations WHERE singleton=true FOR UPDATE'
    ).fetchone()
    if generation is None and generation_conflict is None:
        raise ValueError('콘텐츠 DB 초기화가 필요합니다.')
    receipt = connection.execute(
        'SELECT request_sha256,response_values FROM content.change_receipts WHERE request_id=%s',
        (request_id,),
    ).fetchone()
    if receipt and receipt['request_sha256'] != request_hash:
        raise ContentRevisionConflict(conflict_message)
    if generation is None and receipt is None:
        raise ContentRevisionConflict(generation_conflict)
    return LockedAssetEdit(
        request_id,
        request_hash,
        generation['current_generation'] if generation else None,
        receipt['response_values'] if receipt else None,
    )


def lock_generation_edit(
    connection,
    request_id: str,
    request_hash: str,
    expected_generation: int,
    *,
    stale_message: str,
    conflict_message: str = '동일 요청 ID의 입력 불일치',
) -> LockedAssetEdit:
    """세대 기준 편집은 완료된 영수증이 없을 때만 요청 세대를 확인한다."""
    edit = lock_asset_edit(
        connection,
        request_id,
        request_hash,
        conflict_message=conflict_message,
        generation_conflict=stale_message,
    )
    edit.require_generation(expected_generation, stale_message)
    return edit


def record_asset_edit(
    connection, edit: LockedAssetEdit, *, editor: str, before: dict, after: dict, response: dict
) -> None:
    """호출자의 변경과 같은 트랜잭션에서 세대와 최초 응답을 기록한다."""
    if edit.previous_response is not None or response['generation'] != edit.next_generation:
        raise ValueError('최초 편집의 다음 세대만 기록할 수 있습니다.')
    connection.execute(
        'UPDATE content.generations SET current_generation=%s WHERE singleton=true',
        (edit.next_generation,),
    )
    insert_change_receipt(
        connection,
        request_id=edit.request_id,
        request_hash=edit.request_hash,
        editor=editor,
        before=before,
        after=after,
        response=response,
    )


def insert_change_receipt(
    connection, *, request_id: str, request_hash: str, editor: str, before: dict, after: dict, response: dict
) -> None:
    """호출자가 같은 트랜잭션에서 갱신한 세대를 응답과 함께 기록한다."""
    connection.execute(
        'INSERT INTO content.change_receipts(request_id,request_sha256,content_generation,'
        'changed_by,before_values,after_values,response_values) VALUES(%s,%s,%s,%s,%s,%s,%s)',
        (
            request_id,
            request_hash,
            response['generation'],
            editor,
            Jsonb(before),
            Jsonb(after),
            Jsonb(response),
        ),
    )

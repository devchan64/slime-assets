"""DB 커밋과 세대 갱신을 공유하는 빌보드 저장소."""

from dataclasses import dataclass
import hashlib
import json
from psycopg import sql
from slime_engine.billboard import MOVEMENT_FIELDS
from asset_service.content_asset_seed import ContentImageSeed
from asset_service.content_map_store import validate_billboard_battlefields
from asset_service.edit_receipts import (
    ContentRevisionConflict,
    LockedAssetEdit as LockedAssetEdit,
    lock_asset_edit,
    record_asset_edit,
)
from asset_service.asset_edit_contracts import (
    BILLBOARD_VERSION_PREFIX,
    billboard_image_path,
    PENDING_SNAPSHOT_STATE,
)
from asset_service.content_asset_contracts import (
    BILLBOARD_PROPERTY_COLUMN_NAMES,
    BILLBOARD_SHAPE_FIELD,
    BillboardSaveRequest,
    decode_billboard_property_record,
)


BATTLEFIELD_PLACEMENT_PROPERTIES = MOVEMENT_FIELDS


def replace_billboard_image(
    current_database_connection, current_asset_identifier: str, current_asset_record: dict,
    current_image_record: ContentImageSeed,
) -> None:
    """같은 이미지 버전의 재사용은 원본 정보가 일치할 때만 허용한다. 이전 버전은 보존한다."""
    if (
        current_image_record.imageId != current_asset_record['image_id']
        or current_image_record.version != BILLBOARD_VERSION_PREFIX + current_image_record.sha256
        or current_image_record.path != billboard_image_path(current_image_record.sha256)
        or not current_image_record.publishedPath.endswith('/' + current_image_record.path)
    ):
        raise ValueError('빌보드 이미지 관리 ID 또는 불변 경로·버전 오류')
    # 등록부는 원본 경로가 유일해야 한다. 충돌은 DB 포인터 변경 전에 거절한다.
    if current_database_connection.execute(
        """SELECT 1 FROM content.billboard_assets
            JOIN content.image_versions USING(image_id,image_version)
            WHERE source_path=%s AND (asset_id<>%s OR image_version<>%s)""",
        (current_image_record.path, current_asset_identifier, current_image_record.version),
    ).fetchone():
        raise ContentRevisionConflict('이미 등록된 빌보드 원본 경로입니다.')
    if current_asset_record['metadata'].get('metadataReferences'):
        raise ValueError('프레임 메타데이터가 있는 이미지는 별도 검수가 필요합니다.')
    current_database_connection.execute(
        'INSERT INTO content.image_versions (image_id,image_version,source_path,image_sha256,image_width,image_height,published_path) VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING',
        (
            current_image_record.imageId,
            current_image_record.version,
            current_image_record.path,
            current_image_record.sha256,
            current_image_record.width,
            current_image_record.height,
            current_image_record.publishedPath,
        ),
    )
    current_existing_image = current_database_connection.execute(
        'SELECT * FROM content.image_versions WHERE image_id=%s AND image_version=%s',
        (current_image_record.imageId, current_image_record.version),
    ).fetchone()
    if (
        current_existing_image['source_path'],
        current_existing_image['image_sha256'],
        current_existing_image['image_width'],
        current_existing_image['image_height'],
        current_existing_image['published_path'],
    ) != (
        current_image_record.path,
        current_image_record.sha256,
        current_image_record.width,
        current_image_record.height,
        current_image_record.publishedPath,
    ):
        raise ContentRevisionConflict('기존 이미지 버전의 내용은 변경할 수 없습니다.')
    current_database_connection.execute(
        'UPDATE content.billboard_assets SET image_id=%s,image_version=%s WHERE asset_id=%s',
        (current_image_record.imageId, current_image_record.version, current_asset_identifier),
    )


def update_billboard_properties(
    current_database_connection, current_asset_identifier: str, current_save_request: BillboardSaveRequest,
    current_missing_fields: set[str],
) -> tuple[dict, dict]:
    """영수증에 쓸 변경 전후 속성을 반환한다. 생략된 그림자 설정은 잠근 행의 값으로 채운다."""
    current_property_record = current_database_connection.execute(
        'SELECT * FROM content.billboard_properties WHERE asset_id=%s', (current_asset_identifier,)
    ).fetchone()
    if current_property_record is None:
        raise ValueError('공용 속성이 등록되지 않았습니다: ' + current_asset_identifier)
    current_before_values = decode_billboard_property_record(current_property_record)
    current_property_values = dict(current_save_request.properties)
    # 기존 클라이언트가 보내지 않은 그림자 설정은 기존 값을 보존한다.
    for current_omitted_field in current_missing_fields:
        current_property_values[current_omitted_field] = current_before_values.get(current_omitted_field)
    current_after_values = {key: value for key, value in current_property_values.items() if value is not None}
    current_update_statement = sql.SQL('UPDATE content.billboard_properties SET {} WHERE asset_id=%s').format(
        sql.SQL(',').join(
            sql.SQL('{}=%s').format(sql.Identifier(current_column_name))
            for current_column_name in BILLBOARD_PROPERTY_COLUMN_NAMES.values()
        )
    )
    current_database_connection.execute(
        current_update_statement,
        tuple(
            current_property_values[current_field_name]
            for current_field_name in BILLBOARD_PROPERTY_COLUMN_NAMES
        )
        + (current_asset_identifier,),
    )
    return current_before_values, current_after_values


OPTIONAL_BILLBOARD_SHADOW_FIELDS = frozenset((BILLBOARD_SHAPE_FIELD, 'shadowGradientStart', 'shadowLengthRatio', 'shadowOpacity'))
BILLBOARD_REQUEST_FIELDS = frozenset(BillboardSaveRequest.model_fields)


def billboard_request_hash(
    asset_id: str, editor: str, request: BillboardSaveRequest, image: dict | None, omitted_shadow_fields: set[str]
) -> str:
    """경로별 추가 필드는 별도로 기록하고, 생략한 그림자 설정과 명시한 기본값을 구분한다."""
    values = request.model_dump(
        include=set(BILLBOARD_REQUEST_FIELDS), exclude={'properties': omitted_shadow_fields}
    )
    payload = {'asset': asset_id, 'editor': editor, 'request': values, 'image': image}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def lock_active_billboard(current_database_connection, current_asset_identifier: str, expected_asset_revision: int) -> dict:
    """재전송 영수증이 없을 때만 현재 리비전을 확인하고 트랜잭션 종료까지 행을 잠근다."""
    current_asset_record = current_database_connection.execute(
        'SELECT asset_revision,retired,image_id,image_version,metadata FROM content.billboard_assets WHERE asset_id=%s FOR UPDATE',
        (current_asset_identifier,),
    ).fetchone()
    if current_asset_record is None or current_asset_record['retired']:
        raise ValueError('활성 빌보드가 아닙니다: ' + current_asset_identifier)
    if current_asset_record['asset_revision'] != expected_asset_revision:
        raise ContentRevisionConflict('에셋이 변경되었습니다. 최신 값을 조회하세요.')
    return current_asset_record


@dataclass(frozen=True, kw_only=True)
class PreparedBillboardEdit:
    validated_save_request: BillboardSaveRequest
    validated_image_record: ContentImageSeed | None
    image_receipt_values: dict | None
    omitted_shadow_fields: set[str]
    original_request_hash: str


def prepare_billboard_edit(
    current_asset_identifier, current_request_values, current_editor_identifier, current_image_values
) -> PreparedBillboardEdit:
    """같은 검증 결과를 요청 해시와 실제 저장에 쓰고, 생략된 속성은 DB 값으로 유지한다."""
    current_save_request = BillboardSaveRequest.model_validate(current_request_values)
    current_image_record = (
        ContentImageSeed.model_validate(current_image_values) if current_image_values is not None else None
    )
    current_missing_fields = set(
        OPTIONAL_BILLBOARD_SHADOW_FIELDS.difference(current_save_request.properties.model_fields_set)
    )
    current_image_values_for_receipt = current_image_record.model_dump() if current_image_record else None
    current_request_hash = billboard_request_hash(
        current_asset_identifier,
        current_editor_identifier,
        current_save_request,
        current_image_values_for_receipt,
        current_missing_fields,
    )
    return PreparedBillboardEdit(
        validated_save_request=current_save_request,
        validated_image_record=current_image_record,
        image_receipt_values=current_image_values_for_receipt,
        omitted_shadow_fields=current_missing_fields,
        original_request_hash=current_request_hash,
    )


@dataclass(frozen=True, kw_only=True)
class AppliedBillboardEdit:
    previous_asset_record: dict
    previous_property_values: dict
    saved_property_values: dict
    saved_asset_revision: int


def apply_locked_billboard_edit(
    current_database_connection, current_asset_identifier: str, prepared_billboard_edit: PreparedBillboardEdit
) -> AppliedBillboardEdit:
    """세대 잠금 안에서 이미지와 속성을 함께 바꾼다. 배치 검증 실패 시 호출자가 모두 롤백한다."""
    current_save_request = prepared_billboard_edit.validated_save_request
    current_asset_record = lock_active_billboard(
        current_database_connection, current_asset_identifier, current_save_request.expectedRevision
    )
    if prepared_billboard_edit.validated_image_record is not None:
        replace_billboard_image(
            current_database_connection, current_asset_identifier, current_asset_record,
            prepared_billboard_edit.validated_image_record,
        )
    current_before_values, current_after_values = update_billboard_properties(
        current_database_connection, current_asset_identifier, current_save_request,
        prepared_billboard_edit.omitted_shadow_fields,
    )
    if any(
        current_before_values[current_property_name] != current_after_values[current_property_name]
        for current_property_name in BATTLEFIELD_PLACEMENT_PROPERTIES
    ):
        validate_billboard_battlefields(current_database_connection, current_asset_identifier)
    current_next_revision = current_asset_record['asset_revision'] + 1
    current_database_connection.execute(
        'UPDATE content.billboard_assets SET asset_revision=%s WHERE asset_id=%s',
        (current_next_revision, current_asset_identifier),
    )
    return AppliedBillboardEdit(
        previous_asset_record=current_asset_record,
        previous_property_values=current_before_values,
        saved_property_values=current_after_values,
        saved_asset_revision=current_next_revision,
    )


def save_billboard_property_values(
    current_database_connection,
    current_asset_identifier,
    current_request_values,
    current_editor_identifier,
    current_image_values=None,
) -> dict:
    """같은 요청은 기존 응답을 반환한다. 최초 변경과 영수증은 호출자의 트랜잭션에서 함께 커밋한다."""
    prepared_billboard_edit = prepare_billboard_edit(
        current_asset_identifier, current_request_values, current_editor_identifier, current_image_values
    )
    current_save_request = prepared_billboard_edit.validated_save_request
    locked_asset_edit = lock_asset_edit(
        current_database_connection,
        current_save_request.requestId,
        prepared_billboard_edit.original_request_hash,
        conflict_message='동일 요청 ID에 다른 입력을 사용할 수 없습니다.',
    )
    if locked_asset_edit.previous_response is not None:
        return locked_asset_edit.previous_response
    applied_billboard_edit = apply_locked_billboard_edit(
        current_database_connection, current_asset_identifier, prepared_billboard_edit
    )
    current_response_values = {
        'saved': True,
        'asset': current_asset_identifier,
        'revision': applied_billboard_edit.saved_asset_revision,
        'generation': locked_asset_edit.next_generation,
        'properties': applied_billboard_edit.saved_property_values,
        'snapshot': PENDING_SNAPSHOT_STATE,
    }
    if prepared_billboard_edit.validated_image_record is not None:
        current_response_values['image'] = prepared_billboard_edit.image_receipt_values
    record_asset_edit(
        current_database_connection,
        locked_asset_edit,
        editor=current_editor_identifier,
        before={
            'asset': current_asset_identifier,
            'properties': applied_billboard_edit.previous_property_values,
            'imageId': applied_billboard_edit.previous_asset_record['image_id'],
            'imageVersion': applied_billboard_edit.previous_asset_record['image_version'],
        },
        after={
            'asset': current_asset_identifier,
            'properties': applied_billboard_edit.saved_property_values,
            'image': prepared_billboard_edit.image_receipt_values,
        },
        response=current_response_values,
    )
    return current_response_values

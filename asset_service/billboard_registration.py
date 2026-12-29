"""워크플로가 등록한 원본에 신규 빌보드 한 건과 공용 표시 속성을 연결한다."""
import hashlib
import json

from pydantic import BaseModel, ConfigDict, Field
from psycopg.types.json import Jsonb

from asset_service.asset_edit_contracts import MANAGEMENT_GATEWAY_EDITOR, PENDING_SNAPSHOT_STATE
from asset_service.content_asset_seed import BillboardAssetSeed, BillboardSeedBundle, insert_billboard_seed_rows
from asset_service.edit_receipts import ContentRevisionConflict, lock_generation_edit, record_asset_edit
from asset_service.registrations import IMAGE_REFERENCE, IMAGE_WITH_DIMENSIONS
from asset_service.table_ledger import reject_private_values

BILLBOARD_REGISTRATION_ROUTE = '/internal/v1/content/billboards'
BILLBOARD_SOURCE_PREFIX = 'assets/billboards/'
REGISTERED_IMAGE_PREFIX = '/registered-assets/'
BILLBOARD_INITIAL_VERSION = 'v1'


class BillboardRegistrationRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid', allow_inf_nan=False)
    requestId: str = Field(min_length=1, max_length=180)
    expectedGeneration: int = Field(ge=0)
    asset: BillboardAssetSeed


def validate_registered_billboard_image(current_database_connection, current_image_record):
    """동일 트랜잭션에서 이미지 버전 참조로 바꿀 등록 행을 잠근다."""
    current_registration_row = current_database_connection.execute(
        'SELECT document FROM content.asset_registrations WHERE management_id=%s AND version=%s FOR UPDATE',
        (current_image_record.imageId, current_image_record.version),
    ).fetchone()
    if not current_registration_row:
        raise ValueError('빌보드 이미지 사전 등록 필요')
    current_registration_document = current_registration_row['document'].copy()
    if (current_image_record.version != BILLBOARD_INITIAL_VERSION
            or not current_image_record.path.startswith(BILLBOARD_SOURCE_PREFIX)
            or not current_image_record.path.endswith('.png')
            or current_image_record.publishedPath != REGISTERED_IMAGE_PREFIX + current_image_record.path):
        raise ValueError('빌보드 원본 버전 또는 공개 경로 오류')
    for current_field_name in ('path', 'sha256', 'width', 'height'):
        if current_registration_document.pop(current_field_name, None) != getattr(current_image_record, current_field_name):
            raise ValueError('빌보드 등록 정보 불일치')
    current_registration_document[IMAGE_REFERENCE] = IMAGE_WITH_DIMENSIONS
    return current_registration_document


def register_billboard_asset(current_database_connection, current_registration_request):
    """등록·이미지 버전·공용 속성·영수증을 호출자의 트랜잭션에서 함께 반영한다."""
    current_asset_record = current_registration_request.asset
    current_image_record = current_asset_record.image
    current_request_payload = current_registration_request.model_dump()
    reject_private_values(current_request_payload)
    current_request_bytes = json.dumps(
        [BILLBOARD_REGISTRATION_ROUTE, current_request_payload], sort_keys=True, allow_nan=False,
    ).encode()
    current_locked_edit = lock_generation_edit(
        current_database_connection, current_registration_request.requestId,
        hashlib.sha256(current_request_bytes).hexdigest(), current_registration_request.expectedGeneration,
        stale_message='빌보드 등록 전 콘텐츠 세대가 변경되었습니다.',
    )
    if current_locked_edit.previous_response is not None:
        return current_locked_edit.previous_response
    current_type_record = current_database_connection.execute(
        'SELECT display_name FROM content.asset_types WHERE asset_type=%s', (current_asset_record.assetType,),
    ).fetchone()
    if not current_type_record:
        raise ValueError('미등록 빌보드 분류')
    if current_database_connection.execute(
        'SELECT 1 FROM content.billboard_assets WHERE asset_id=%s '
        'UNION ALL SELECT 1 FROM content.building_properties WHERE asset_id=%s '
        'UNION ALL SELECT 1 FROM content.image_versions WHERE image_id=%s OR source_path=%s',
        (current_asset_record.assetId, current_asset_record.assetId, current_image_record.imageId, current_image_record.path),
    ).fetchone():
        raise ContentRevisionConflict('이미 사용 중인 에셋 ID 또는 이미지입니다.')
    current_updated_document = validate_registered_billboard_image(current_database_connection, current_image_record)
    insert_billboard_seed_rows(current_database_connection, BillboardSeedBundle(
        types={current_asset_record.assetType: current_type_record['display_name']}, assets=[current_asset_record],
    ))
    current_database_connection.execute(
        'UPDATE content.asset_registrations SET document=%s WHERE management_id=%s AND version=%s',
        (Jsonb(current_updated_document), current_image_record.imageId, current_image_record.version),
    )
    current_saved_response = dict(saved=True, asset=current_asset_record.assetId, revision=1,
                                  generation=current_locked_edit.next_generation, snapshot=PENDING_SNAPSHOT_STATE)
    record_asset_edit(current_database_connection, current_locked_edit, editor=MANAGEMENT_GATEWAY_EDITOR,
                      before={}, after=current_asset_record.model_dump(), response=current_saved_response)
    return current_saved_response

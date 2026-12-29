"""기존 /internal/v1/content 계약의 개발 에셋 서비스. 미전환 명령은 등록하지 않는다."""

from collections import deque
from contextlib import asynccontextmanager, nullcontext
from pathlib import Path as FileSystemPath
from asset_service.billboard_registration import BILLBOARD_REGISTRATION_ROUTE, BillboardRegistrationRequest, register_billboard_asset
from asset_service.asset_edit_contracts import MANAGEMENT_GATEWAY_EDITOR, PENDING_SNAPSHOT_STATE
from asset_service.consumer_delivery import ConsumerDeliveryWorker
from asset_service.ledger_json import load_ledger_json
from asset_service.ledger_worker import TableLedgerWorker, read_table_ledger_status
import hmac
import os
from typing import Annotated
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import Depends, FastAPI, Header, HTTPException, Path, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from database.migrate import (
    ASSET_STAGE_VARIABLE,
    ASSET_LOCAL_STAGE as LOCAL_ASSET_STAGE,
    ASSET_DEVELOPMENT_STAGE as DEVELOPMENT_ASSET_STAGE,
    read_asset_database_secret,
)
from asset_service.connection import open_asset_service_connection, validate_asset_runtime_connection
from asset_service.content_asset_contracts import BillboardSaveRequest
from asset_service.content_asset_queries import (
    list_billboard_asset_records,
    read_billboard_asset_record,
    read_content_generation_state,
)
from asset_service.content_asset_store import ContentRevisionConflict, save_billboard_property_values
from asset_service.content_snapshots import (
    SNAPSHOT_ERROR_LIMIT,
    begin_content_snapshot_export,
    complete_content_snapshot_export,
    fail_content_snapshot_export,
    read_content_snapshot_health,
)

from asset_service.content_asset_seed import (
    ContentImageSeed,
    BillboardSeedBundle,
    initialize_billboard_seed_bundle,
)
from asset_service.content_map_seed import initialize_map_seed_bundle
from asset_service.content_map_store import save_content_map_documents, read_content_map_receipt
from asset_service.palette_store import read_map_palette_catalog, register_map_palette_version
from asset_service.content_runtime_documents import (
    read_runtime_map_document,
    read_review_document_bundle,
    read_billboard_image_manifest,
    collect_document_texture_keys,
)

from asset_service.content_seed_bundle import initialize_complete_seed_bundle
from asset_service.content_effect_assets import (
    save_effect_alignment_values,
    register_content_effect_asset,
    replace_waypoint_effect_asset,
)

from asset_service.content_asset_retirement import (
    preview_content_asset_retirement,
    retire_content_asset_record,
)

from asset_service.local_api_contract import (
    ASSET_AUTH_VARIABLE, ASSET_SECRET_VARIABLE, ASSET_STATUS_ROUTE,
    BEARER_PREFIX, LOOPBACK_AUTH_MODE, TOKEN_AUTH_MODE,
)

ASSET_HOSTS_VARIABLE = 'ASSET_SERVICE_ALLOWED_HOSTS'
LOOPBACK_HOSTS = ('127.0.0.1', '::1')
DEFAULT_ALLOWED_HOSTS = 'localhost,127.0.0.1'
READ_ONLY_TRANSACTION = 'SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY'
ASSET_REQUEST_MAXIMUM_BYTES = 1024 * 1024
ASSET_SEED_MAXIMUM_BYTES = 16 * 1024 * 1024
ASSET_SEED_REQUEST_ROUTES = frozenset(
    (
        '/internal/v1/content/seed/bundle',
        '/internal/v1/content/seed/billboards',
        '/internal/v1/content/seed/maps',
    )
)


class AssetBillboardBatchEntry(BillboardSaveRequest):
    assetId: str = Field(pattern=r'^[a-z][a-z0-9-]*$')


class AssetBillboardBatchRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    changes: list[AssetBillboardBatchEntry] = Field(min_length=1, max_length=1000)

    def validate_unique_ids(self) -> None:
        asset_ids = set()
        request_ids = set()
        for change in self.changes:
            if change.assetId in asset_ids:
                raise ValueError('에셋 ID가 중복되었습니다.')
            if change.requestId in request_ids:
                raise ValueError('요청 ID가 중복되었습니다.')
            asset_ids.add(change.assetId)
            request_ids.add(change.requestId)


class AssetBillboardImageRequest(BillboardSaveRequest):
    image: ContentImageSeed


class AssetRetirementPreviewRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    assetId: str = Field(pattern=r'^[a-z][a-z0-9-]*$')
    expectedRevision: int = Field(ge=1)


class AssetRetirementRequest(AssetRetirementPreviewRequest):
    requestId: str = Field(min_length=1, max_length=200)
    expectedGeneration: int = Field(ge=0)


class AssetCompletionRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    payloadHash: str = Field(pattern=r'^[0-9a-f]{64}$')
    manifestHash: str = Field(pattern=r'^[0-9a-f]{64}$')


class AssetFailureRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    message: str = Field(min_length=1, max_length=SNAPSHOT_ERROR_LIMIT)


class AssetRequestSizeLimit:
    """본문 전체가 제한 이내일 때만 원래 순서로 전달한다. 수신 중 연결이 끊기면 편집을 시작하지 않는다."""

    def __init__(self, app: ASGIApp):
        self.current_service_application = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope['type'] != 'http':
            return await self.current_service_application(scope, receive, send)

        is_seed_request = scope['path'] in ASSET_SEED_REQUEST_ROUTES
        limit = ASSET_SEED_MAXIMUM_BYTES if is_seed_request else ASSET_REQUEST_MAXIMUM_BYTES
        messages: deque[Message] = deque()
        received_bytes = 0
        while True:
            message = await receive()
            if message['type'] == 'http.disconnect':
                return
            received_bytes += len(message.get('body', b''))
            if received_bytes > limit:
                response = JSONResponse(status_code=413, content={'detail': '요청 크기가 제한을 초과했습니다.'})
                return await response(scope, receive, send)
            messages.append(message)
            if not message.get('more_body', False):
                break

        async def receive_buffered_request() -> Message:
            if messages:
                return messages.popleft()
            return await receive()

        await self.current_service_application(scope, receive_buffered_request, send)


def matches_asset_origin(origin: str, host: str | None) -> bool:
    """파싱할 수 없는 Origin도 허용 범위 밖의 출처와 동일하게 처리한다."""
    try:
        parts = urlsplit(origin)
    except ValueError:
        return False
    return (
        parts.scheme in ('http', 'https')
        and parts.netloc == host
        and not parts.username
        and not parts.password
        and parts.path in ('', '/')
        and not parts.query
        and not parts.fragment
    )


async def validate_asset_json(request: Request) -> None:
    """인증 후 원문을 검사해 FastAPI의 객체 변환에서 사라진 중복 키도 쓰기 전에 거부한다."""
    if request.scope['route'].body_field is not None:
        raw = await request.body()
        if raw:
            load_ledger_json(raw, '에셋 요청')


def configure_asset_authentication(state):
    """서비스 시작 시 실행 환경과 인증 모드를 확인한 뒤 토큰 모드에서만 비밀 파일을 읽는다."""
    current_stage_name = os.environ.get(ASSET_STAGE_VARIABLE, LOCAL_ASSET_STAGE)
    if current_stage_name not in (
        LOCAL_ASSET_STAGE,
        DEVELOPMENT_ASSET_STAGE,
    ):
        raise ValueError('에셋 편집 서비스는 local/dev에서만 실행할 수 있습니다.')
    current_auth_mode = os.environ.get(ASSET_AUTH_VARIABLE, TOKEN_AUTH_MODE)
    if current_auth_mode not in (TOKEN_AUTH_MODE, LOOPBACK_AUTH_MODE):
        raise ValueError('지원하지 않는 에셋 인증 모드입니다.')
    if current_auth_mode == LOOPBACK_AUTH_MODE and current_stage_name != LOCAL_ASSET_STAGE:
        raise ValueError('토큰 없는 실행은 local 개발 환경만 허용합니다.')
    state.current_auth_mode = current_auth_mode
    if current_auth_mode == TOKEN_AUTH_MODE:
        current_secret_path = os.environ.get(ASSET_SECRET_VARIABLE)
        if not current_secret_path:
            raise ValueError('SLIME_CONTENT_SERVICE_SECRET_FILE이 필요합니다.')
        state.current_service_secret = read_asset_database_secret(current_secret_path)


def authenticate_asset_request(
    current_http_request: Request,
    current_authorization_value: Annotated[str, Header(alias='Authorization')] = '',
):
    if current_http_request.app.state.current_auth_mode == LOOPBACK_AUTH_MODE:
        if current_http_request.client is None or current_http_request.client.host not in LOOPBACK_HOSTS:
            raise HTTPException(status_code=403, detail='로컬 개발 서버의 루프백 접속만 허용합니다.')
    else:
        current_expected_value = BEARER_PREFIX + current_http_request.app.state.current_service_secret
        if not hmac.compare_digest(current_authorization_value.encode(), current_expected_value.encode()):
            raise HTTPException(status_code=401, detail='에셋 관리 서비스 인증이 필요합니다.')
    origin = current_http_request.headers.get('origin')
    if origin and not matches_asset_origin(origin, current_http_request.headers.get('host')):
        raise HTTPException(status_code=403, detail='허용되지 않은 Origin입니다.')


def read_allowed_asset_hosts() -> list[str]:
    current_allowed_hosts = os.environ.get(ASSET_HOSTS_VARIABLE, DEFAULT_ALLOWED_HOSTS).split(',')
    if any(
        not current_host_value
        or '*' in current_host_value
        or current_host_value.strip() != current_host_value
        for current_host_value in current_allowed_hosts
    ):
        raise ValueError('ASSET_SERVICE_ALLOWED_HOSTS에는 명시적인 호스트 이름만 허용합니다.')
    return current_allowed_hosts


def asset_service_lifespan(current_connection_factory, current_ledger_root, *, enable_consumer_delivery):
    """DB 검증 후 원장 작업자를 먼저 시작하고 종료 시 소비자 전달 작업자를 먼저 정리한다."""

    @asynccontextmanager
    async def manage_asset_service_lifetime(current_service_application):
        configure_asset_authentication(current_service_application.state)
        # 전달 설정 오류로 기동이 중단되면 원장 워커의 종료 발행도 시작하지 않는다.
        delivery_worker_context = (
            ConsumerDeliveryWorker(current_ledger_root) if enable_consumer_delivery else nullcontext()
        )
        with current_connection_factory() as current_database_connection:
            validate_asset_runtime_connection(current_database_connection)
            read_content_generation_state(current_database_connection)
        with (
            TableLedgerWorker(current_connection_factory, current_ledger_root)
            if current_ledger_root
            else nullcontext()
        ):
            with delivery_worker_context as current_delivery_worker:
                current_service_application.state.consumer_delivery_worker = current_delivery_worker
                yield

    return manage_asset_service_lifetime


def create_asset_service(current_connection_factory=None, current_ledger_root=None):
    enable_consumer_delivery = current_connection_factory is None and current_ledger_root is None
    if enable_consumer_delivery:
        current_ledger_root = FileSystemPath(__file__).resolve().parents[1]
    current_connection_factory = current_connection_factory or open_asset_service_connection

    current_service_application = FastAPI(
        title='SLIME asset management',
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=asset_service_lifespan(
            current_connection_factory, current_ledger_root, enable_consumer_delivery=enable_consumer_delivery
        ),
        dependencies=[Depends(authenticate_asset_request), Depends(validate_asset_json)],
    )
    current_allowed_hosts = read_allowed_asset_hosts()
    current_service_application.add_middleware(AssetRequestSizeLimit)
    current_service_application.add_middleware(TrustedHostMiddleware, allowed_hosts=current_allowed_hosts)

    @current_service_application.exception_handler(ContentRevisionConflict)
    async def handle_asset_revision_conflict(
        current_http_request: Request, current_conflict_error: ContentRevisionConflict
    ):
        return JSONResponse(status_code=409, content={'detail': str(current_conflict_error)})

    @current_service_application.exception_handler(ValueError)
    async def handle_asset_validation_failure(
        current_http_request: Request, current_validation_error: ValueError
    ):
        return JSONResponse(status_code=422, content={'detail': str(current_validation_error)})

    register_asset_catalog_routes(current_service_application, current_connection_factory)
    register_snapshot_export_routes(current_service_application, current_connection_factory)
    register_map_read_routes(current_service_application, current_connection_factory)
    register_building_editor_routes(current_service_application, current_connection_factory)
    register_asset_edit_routes(current_service_application, current_connection_factory, current_ledger_root)
    register_map_editor_routes(current_service_application, current_connection_factory)
    register_asset_seed_route(current_service_application, current_connection_factory, current_ledger_root)
    register_effect_editor_routes(current_service_application, current_connection_factory)
    register_billboard_change_routes(current_service_application, current_connection_factory)
    register_asset_retirement_routes(current_service_application, current_connection_factory)
    return current_service_application


def register_asset_catalog_routes(current_service_application, current_connection_factory):
    @current_service_application.get(ASSET_STATUS_ROUTE)
    def read_asset_service_status():
        with current_connection_factory() as current_database_connection:
            current_database_connection.execute(READ_ONLY_TRANSACTION)
            current_delivery_worker = getattr(
                current_service_application.state, 'consumer_delivery_worker', None
            )
            current_delivery_status = (
                {'consumerDelivery': current_delivery_worker.read_delivery_status()}
                if current_delivery_worker
                else {}
            )
            return {
                **read_content_snapshot_health(current_database_connection),
                **current_delivery_status,
                'tableLedger': read_table_ledger_status(current_database_connection),
                'capabilities': {
                    'reviewedBillboardEffectRegistration': True,
                    'waypointEffectWrites': True,
                    'effectAlignmentUniqueness': True,
                },
            }

    @current_service_application.get('/internal/v1/content/types')
    def read_asset_type_catalog():
        with current_connection_factory() as current_database_connection:
            return {
                'types': {
                    current_type_record['asset_type']: current_type_record['display_name']
                    for current_type_record in current_database_connection.execute(
                        'SELECT * FROM content.asset_types ORDER BY asset_type'
                    ).fetchall()
                }
            }

    @current_service_application.get('/internal/v1/content/billboards')
    def read_asset_billboard_page(
        current_asset_type: Annotated[str, Query(alias='type')],
        current_page_cursor: Annotated[str, Query(alias='cursor')] = '',
        current_page_limit: Annotated[int, Query(alias='limit', ge=1, le=500)] = 100,
    ):
        with current_connection_factory() as current_database_connection:
            current_database_connection.execute(READ_ONLY_TRANSACTION)
            return list_billboard_asset_records(
                current_database_connection, current_asset_type, current_page_cursor, current_page_limit
            )

    @current_service_application.get('/internal/v1/content/billboards/{current_asset_identifier}')
    def read_asset_billboard_detail(current_asset_identifier: str):
        with current_connection_factory() as current_database_connection:
            return read_billboard_asset_record(current_database_connection, current_asset_identifier)

    @current_service_application.patch('/internal/v1/content/billboards/{current_asset_identifier}')
    def save_asset_billboard_detail(
        current_asset_identifier: str, current_save_request: BillboardSaveRequest
    ):
        with current_connection_factory() as current_database_connection:
            return save_billboard_property_values(
                current_database_connection,
                current_asset_identifier,
                current_save_request,
                MANAGEMENT_GATEWAY_EDITOR,
            )


def register_snapshot_export_routes(current_service_application, current_connection_factory):
    @current_service_application.post('/internal/v1/content/snapshots/export')
    def export_asset_ledger_payload(current_replay_requested: Annotated[bool, Query(alias='replay')] = False):
        with current_connection_factory() as current_database_connection:
            current_database_connection.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
            return begin_content_snapshot_export(current_database_connection, current_replay_requested)

    @current_service_application.post('/internal/v1/content/snapshots/{current_run_identifier}/complete')
    def complete_asset_ledger_export(
        current_run_identifier: UUID, current_request_record: AssetCompletionRequest
    ):
        with current_connection_factory() as current_database_connection:
            return complete_content_snapshot_export(
                current_database_connection,
                str(current_run_identifier),
                current_request_record.payloadHash,
                current_request_record.manifestHash,
            )

    @current_service_application.post('/internal/v1/content/snapshots/{current_run_identifier}/fail')
    def fail_asset_ledger_export(current_run_identifier: UUID, current_request_record: AssetFailureRequest):
        with current_connection_factory() as current_database_connection:
            return fail_content_snapshot_export(
                current_database_connection, str(current_run_identifier), current_request_record.message
            )

    @current_service_application.post('/internal/v1/content/seed/billboards')
    def seed_asset_billboard_records(current_seed_bundle: BillboardSeedBundle):
        with current_connection_factory() as current_database_connection:
            return initialize_billboard_seed_bundle(
                current_database_connection, current_seed_bundle.model_dump()
            )

    @current_service_application.post('/internal/v1/content/seed/maps')
    def seed_asset_map_documents(current_seed_bundle: dict):
        with current_connection_factory() as current_database_connection:
            return initialize_map_seed_bundle(current_database_connection, current_seed_bundle)


def register_map_read_routes(current_service_application, current_connection_factory):
    @current_service_application.get('/internal/v1/content/map-document')
    def read_asset_map_document(current_document_path: Annotated[str, Query(alias='path')]):
        with current_connection_factory() as current_database_connection:
            current_database_connection.execute(READ_ONLY_TRANSACTION)
            return read_runtime_map_document(current_database_connection, current_document_path)

    @current_service_application.get('/internal/v1/content/review-bundle')
    def read_asset_review_bundle(current_map_identifier: Annotated[str | None, Query(alias='map')] = None):
        with current_connection_factory() as current_database_connection:
            current_database_connection.execute(READ_ONLY_TRANSACTION)
            current_review_documents = read_review_document_bundle(
                current_database_connection, current_map_identifier
            )
            return {
                'documents': current_review_documents,
                'imageManifest': read_billboard_image_manifest(
                    current_database_connection, collect_document_texture_keys(current_review_documents)
                ),
                'revisions': {
                    current_revision_record['document_path']: current_revision_record['document_revision']
                    for current_revision_record in current_database_connection.execute(
                        'SELECT document_path,document_revision FROM content.map_documents'
                    ).fetchall()
                },
                'effectProfiles': {
                    current_effect_record['document']['alignment']['texture']: current_effect_record[
                        'document'
                    ]['alignment']
                    for current_effect_record in current_database_connection.execute(
                        'SELECT document FROM content.effect_assets ORDER BY asset_id'
                    ).fetchall()
                    if 'alignment' in current_effect_record['document']
                },
                **read_content_generation_state(current_database_connection),
            }


def register_building_editor_routes(current_service_application, current_connection_factory):
    @current_service_application.get('/internal/v1/content/building-lifecycle-capabilities')
    def read_asset_building_lifecycle_capabilities():
        return {'register': True, 'retire': True}

    @current_service_application.post(
        '/internal/v1/content/buildings/{current_asset_identifier}/lifecycle/{current_action_name}'
    )
    def change_asset_building_properties_lifecycle(
        current_asset_identifier: str, current_action_name: str, current_request_payload: dict
    ):
        from asset_service.content_building_lifecycle import change_asset_building_lifecycle

        with current_connection_factory() as current_database_connection:
            return change_asset_building_lifecycle(
                current_database_connection,
                current_asset_identifier,
                current_request_payload,
                current_action_name,
            )

    @current_service_application.get('/internal/v1/content/buildings/{current_asset_identifier}/properties')
    def read_asset_building_properties(current_asset_identifier: str):
        from asset_service.content_building_properties import decode_building_property_record

        with current_connection_factory() as current_database_connection:
            current_database_connection.execute(READ_ONLY_TRANSACTION)
            current_building_record = current_database_connection.execute(
                'SELECT * FROM content.building_properties WHERE asset_id=%s', (current_asset_identifier,)
            ).fetchone()
            if current_building_record is None:
                raise ValueError('등록되지 않은 건물입니다.')
            return {
                'asset': current_asset_identifier,
                'properties': decode_building_property_record(current_building_record),
                **read_content_generation_state(current_database_connection),
            }

    @current_service_application.post('/internal/v1/content/buildings/{current_asset_identifier}/anchor')
    def save_asset_building_properties(current_asset_identifier: str, current_request_payload: dict):
        from asset_service.building_editor_store import save_building_anchor_values

        with current_connection_factory() as current_database_connection:
            return save_building_anchor_values(
                current_database_connection, current_asset_identifier, current_request_payload
            )


def register_asset_edit_routes(current_service_application, current_connection_factory, current_ledger_root):
    async def registration_payload(payload: dict):
        from asset_service.registration_store import validate_registration_request

        validate_registration_request(payload, require_manifest=True)
        return payload

    @current_service_application.post('/internal/v1/content/registrations')
    def edit_registrations(payload: Annotated[dict, Depends(registration_payload)]):
        from asset_service.registration_store import apply_registration_request
        from asset_service.ledger_publisher import export_committed_tables, read_published_manifest_hash

        if not current_ledger_root:
            raise ValueError('등록 편집 요청 오류')
        with current_connection_factory() as connection:
            apply_registration_request(connection, current_ledger_root, payload)
        # 커밋 이후 실패는 요청 거절이 아니다. 워커가 ledger_changes를 재처리한다.
        try:
            export_committed_tables(current_connection_factory, current_ledger_root)
            return {'published': read_published_manifest_hash(current_ledger_root)}
        except Exception as error:
            raise HTTPException(status_code=503, detail='등록 커밋 완료, 원장 발행 재시도 중') from error


def register_map_editor_routes(current_service_application, current_connection_factory):
    @current_service_application.get('/internal/v1/content/map-palette-document')
    def read_asset_palette_document(current_document_path: Annotated[str, Query(alias='path')]):
        from asset_service.content_map_documents import validate_public_map_path

        validate_public_map_path(current_document_path)
        with current_connection_factory() as current_database_connection:
            current_document_row = current_database_connection.execute(
                """SELECT g.current_generation,m.document_revision,p.document
                   FROM content.map_documents m CROSS JOIN content.generations g
                   LEFT JOIN content.map_palette_documents p ON p.document_path=m.document_path
                   WHERE g.singleton AND m.document_path=%s""",
                (current_document_path,),
            ).fetchone()
            if current_document_row is None:
                raise HTTPException(status_code=404, detail='맵 문서가 없습니다.')
            return dict(
                generation=current_document_row['current_generation'],
                revision=current_document_row['document_revision'],
                paletteDocument=current_document_row['document'],
            )

    @current_service_application.get('/internal/v1/content/map-palettes')
    def read_asset_map_palettes(
        current_palette_identifier: Annotated[str | None, Query(alias='id')] = None,
        current_palette_version: Annotated[int | None, Query(alias='version', ge=1)] = None,
    ):
        with current_connection_factory() as current_database_connection:
            return read_map_palette_catalog(
                current_database_connection, current_palette_identifier, current_palette_version
            )

    @current_service_application.post('/internal/v1/content/map-palettes')
    def register_asset_map_palette(current_request_payload: dict):
        with current_connection_factory() as current_database_connection:
            return register_map_palette_version(current_database_connection, current_request_payload)

    @current_service_application.post('/internal/v1/content/map-changes')
    def save_asset_map_documents(current_request_payload: dict):
        with current_connection_factory() as current_database_connection:
            return save_content_map_documents(current_database_connection, current_request_payload)

    @current_service_application.get('/internal/v1/content/map-change-receipt')
    def read_asset_map_change_receipt(
        current_request_identifier: str = Query(alias='requestId'),
        current_request_hash: str = Query(alias='requestSha256'),
    ):
        with current_connection_factory() as current_database_connection:
            return read_content_map_receipt(
                current_database_connection, current_request_identifier, current_request_hash
            )


def register_asset_seed_route(current_service_application, current_connection_factory, current_ledger_root):
    @current_service_application.post('/internal/v1/content/seed/bundle')
    def seed_complete_asset_bundle(current_seed_bundle: dict):
        with current_connection_factory() as current_database_connection:
            return initialize_complete_seed_bundle(
                current_database_connection,
                current_seed_bundle,
                current_ledger_root or FileSystemPath(__file__).resolve().parents[1],
            )


def register_effect_editor_routes(current_service_application, current_connection_factory):
    @current_service_application.get('/internal/v1/content/effects')
    def list_asset_effect_records():
        with current_connection_factory() as current_database_connection:
            return {
                'effects': [
                    current_effect_record['document']
                    for current_effect_record in current_database_connection.execute(
                        'SELECT document FROM content.effect_assets ORDER BY asset_id'
                    ).fetchall()
                ]
            }

    @current_service_application.patch('/internal/v1/content/effects/{current_asset_identifier}')
    def save_asset_effect_alignment(current_asset_identifier: str, current_request_payload: dict):
        with current_connection_factory() as current_database_connection:
            return save_effect_alignment_values(
                current_database_connection, current_asset_identifier, current_request_payload
            )

    @current_service_application.post('/internal/v1/content/effects')
    def register_asset_effect_record(current_effect_record: dict):
        with current_connection_factory() as current_database_connection:
            return register_content_effect_asset(current_database_connection, current_effect_record)

    @current_service_application.post('/internal/v1/content/effects/reviewed')
    def register_reviewed_asset_effect(current_request_payload: dict):
        if (
            set(current_request_payload) != {'effect', 'expectedBillboardRevision'}
            or type(current_request_payload['expectedBillboardRevision']) is not int
            or current_request_payload['expectedBillboardRevision'] < 1
        ):
            raise ValueError('이펙트와 검토한 빌보드 리비전이 필요합니다.')
        with current_connection_factory() as current_database_connection:
            return register_content_effect_asset(
                current_database_connection,
                current_request_payload['effect'],
                current_request_payload['expectedBillboardRevision'],
            )

    @current_service_application.post('/internal/v1/content/effects/{current_asset_identifier}/replace')
    def replace_asset_waypoint_record(current_asset_identifier: str, current_request_payload: dict):
        with current_connection_factory() as current_database_connection:
            return replace_waypoint_effect_asset(
                current_database_connection, current_asset_identifier, current_request_payload
            )


def register_billboard_change_routes(current_service_application, current_connection_factory):
    @current_service_application.post(BILLBOARD_REGISTRATION_ROUTE)
    def register_new_billboard(current_registration_request: BillboardRegistrationRequest):
        with current_connection_factory() as current_database_connection:
            return register_billboard_asset(current_database_connection, current_registration_request)

    @current_service_application.post('/internal/v1/content/billboard-changes')
    def save_asset_billboard_batch(current_batch_request: AssetBillboardBatchRequest):
        # 한 건이라도 실패하면 앞서 저장한 변경과 영수증을 함께 롤백한다.
        current_batch_request.validate_unique_ids()
        with current_connection_factory() as connection:
            saved = [
                save_billboard_property_values(connection, change.assetId, change, MANAGEMENT_GATEWAY_EDITOR)
                for change in current_batch_request.changes
            ]
            return {
                'saved': True,
                'count': len(saved),
                'changes': saved,
                'snapshot': PENDING_SNAPSHOT_STATE,
            }

    @current_service_application.post('/internal/v1/content/billboards/{current_asset_identifier}/image')
    def save_asset_billboard_image(
        current_asset_identifier: str, current_image_request: AssetBillboardImageRequest
    ):
        with current_connection_factory() as current_database_connection:
            return save_billboard_property_values(
                current_database_connection,
                current_asset_identifier,
                current_image_request,
                MANAGEMENT_GATEWAY_EDITOR,
                current_image_request.image,
            )

    @current_service_application.get('/internal/v1/content/images/{current_image_digest}')
    def read_asset_image_version(current_image_digest: Annotated[str, Path(pattern=r'^[0-9a-f]{64}$')]):
        with current_connection_factory() as current_database_connection:
            current_image_record = current_database_connection.execute(
                'SELECT source_path,image_sha256,image_width,image_height FROM content.image_versions WHERE image_sha256=%s ORDER BY source_path LIMIT 1',
                (current_image_digest,),
            ).fetchone()
            if current_image_record is None:
                raise ValueError('등록되지 않은 이미지 해시')
            return {
                'path': current_image_record['source_path'],
                'sha256': current_image_record['image_sha256'],
                'width': current_image_record['image_width'],
                'height': current_image_record['image_height'],
            }


def register_asset_retirement_routes(current_service_application, current_connection_factory):
    @current_service_application.post('/internal/v1/content/retirement-preview')
    def preview_asset_retirement_request(current_preview_request: AssetRetirementPreviewRequest):
        with current_connection_factory() as current_database_connection:
            current_database_connection.execute(READ_ONLY_TRANSACTION)
            return preview_content_asset_retirement(
                current_database_connection,
                current_preview_request.assetId,
                current_preview_request.expectedRevision,
            )

    @current_service_application.post('/internal/v1/content/retirement')
    def execute_asset_retirement_request(current_retirement_request: AssetRetirementRequest):
        with current_connection_factory() as current_database_connection:
            return retire_content_asset_record(
                current_database_connection, current_retirement_request.model_dump()
            )


ASSET_INTERNAL_API_APP = create_asset_service()

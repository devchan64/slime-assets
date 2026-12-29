# 개발 에셋 관리 API

이 서비스는 `local/dev` 에셋 DB의 조회·빌보드 속성 및 맵 편집·최초 적재·원장 전달을 담당한다. 운영 환경에서는 기동을 거절한다. 개발 DB 저장이 운영 게임을 직접 갱신하지 않으며 원장 파일을 검토·버전 고정해 배포한다.

`GET /internal/v1/content/map-change-receipt`는 `requestId`와 원래 `map-changes` 요청의 정렬 JSON SHA-256인 `requestSha256`을 받아 접수 해시의 `matched`, `mismatch`, `not_found`만 반환한다. 일반 관리 API와 같은 인증이 필요하며 저장을 실행하거나 접수 내용을 반환하지 않는다. `not_found`는 조회 시점의 결과이므로 진행 중인 트랜잭션의 향후 커밋이나 파일 원본과 DB의 일치를 배제하지 않는다. 저장 완료 여부는 DB 접수 조회와 별도로 원장 발행 상태와 소비자 잠금까지 확인한다.

접수 조회는 격리 PostgreSQL에서 실제 맵 변경 전과 미커밋 중 `not_found`, 커밋 후 `matched`, 다른 해시의 `mismatch`를 확인했다. 워크플로 클라이언트가 같은 요청을 해시해 인증된 에셋 API를 조회하는 경로도 테스트했다. 실행 중인 서비스의 코드 갱신이나 운영 화면 연결은 별도다.

격리 통합 검사에서는 별도 MCP stdio 프로세스, 임시 관리 게이트웨이와 인증된 에셋 HTTP 서버를 거쳐 테스트 PostgreSQL 접수를 확인했다. 운영 서버나 현재 Codex 연결의 갱신 여부는 확인하지 않는다.

## 에이전트의 에셋 편집

1. `database-status` 또는 인증된 `GET /internal/v1/content/status`로 세대·발행 상태를 확인하고 편집 대상의 리비전과 수정일, 원장 해시를 기록한다. DB 실행 여부와 API 응답 여부를 구분한다.
2. 가동 중에는 DB를 사용하는 등록·맵·시트·속성 도구를 사용한다. 쓰기 요청 전 기준값을 대조하고 요청 ID와 응답을 보관한다. 미지원 항목 또는 권한 오류는 원장 직접 편집으로 우회하지 않는다.
3. 에셋 DB가 중지되고 종료 발행까지 끝난 경우에만 소유 에셋 원장을 수정한다. 기록이 남은 전환 작업, 충돌 행, 잠금을 덮어쓰지 않는다. 저장 직전 상태와 해시를 재확인하고 지원 도구로 매니페스트를 검증한다. 검증이 끝나지 않으면 반영 대기로 기록한다.
4. 재시작 후 DB 리비전·수정일과 파일 수정일·SHA-256을 최초 기준과 비교한다. 같은 행이 양쪽에서 달라지면 보존 후 병합한다. 중단된 요청은 영수증과 DB 결과를 먼저 조회한다. 아래 환경별 복원 절차를 따른 뒤 `tableLedger.pending_transactions`가 0이고 오류가 없으며 발행 해시와 매니페스트가 일치하는지 확인한다. 관련 소비자 잠금도 검증한다.

공통 스킬의 이력은 `.local/ledger-edits/<작업 ID>.jsonl`에 둔다. 수정일은 시간대를 포함하고 서버 재시작 전후의 관측을 구분한다. 기존 발행 영수증과 잠금은 서비스가 관리한다.

## 맵 변경과 원장 검증을 추적하는 순서

- 팔레트를 유지하는 편집은 `content_map_store.prepare_map_changes`에서 문서와 지형 격자를 먼저 검사한 뒤 `palette_store.reconcile_palette_edit`에서 별칭 후보를 조회한다. `map_palettes.restore_palette_references`는 배치별로 이전 별칭을 확인한다. 같은 에셋을 가리키는 후보가 여러 개이고 기존 선택을 확인할 수 없으면 저장을 거절한다.
- 전투필드는 최초 적재와 편집 모두 `content_map_store.validate_battlefield_documents`를 거친다. 장애물로 쓰이는 빌보드는 폐기 미리보기와 실행 모두 HTTP 422를 반환한다. 먼저 해당 맵에서 장애물을 교체하거나 배치와 차단 칸을 함께 제거한 뒤 최신 리비전으로 다시 요청한다.
- 빌보드의 이동 차단 여부나 점유 크기가 바뀌면 `validate_billboard_battlefields`가 해당 배치가 있는 전투필드를 다시 검사한다. 검증 실패 시 속성·리비전·세대와 요청 영수증을 함께 롤백한다.
- 맵에 연결된 빌보드 팔레트는 해당 버전의 모든 항목이 유효해야 한다. 배치만 지운 경우에도 폐기는 거절된다. 대상이 빠진 버전으로 연결을 교체한 뒤 다시 미리보기를 요청한다. 연결되지 않은 과거 버전은 유지한다.
- 원장 가져오기는 `ledger_import.import_committed_ledger`에서 파일 잠금과 DB 트랜잭션을 함께 유지한다. `read_import_source`는 파일과 해시를 읽고 `resolve_import_base`는 DB와 비교할 기준을 선택한다. `validate_imported_battlefields`는 병합한 전투필드와 최종 DB 속성을 대조한다. 검사 전용 실행은 행 변경이 없어도 `finish_ledger_import`에서 발행 상태 갱신까지 롤백한다.

격리 DB에서 위 경계를 확인하려면 `asset_service.test_map_palettes`, `asset_service.test_battlefield_storage`, `asset_service.test_table_ledger`, `asset_service.test_dev_ledger`를 함께 실행한다.

## 실행 준비

1. 저장소 루트에서 `./scripts/asset.sh dev install`을 실행한다. 설치 전에 `vendor/engine_distribution.py`로 `asset_service/requirements.txt`의 엔진 경로와 Wheel 체크섬을 확인한다. 설치 후 같은 버전의 소스가 누락되거나 달라졌으면 한 번 복구한다. 준비·검사·시작 명령은 설치 목록과 설치본을 읽기 전용으로 대조한다. 별도 엔진 저장소나 서버 소스는 필요하지 않다. 테스트용 가상환경에서는 다음 순서로 이미지 검사 의존성까지 설치한다.

   ```bash
   python -I -S -B vendor/engine_distribution.py asset_service/requirements.txt
   python -m pip install -r asset_service/requirements-test.txt
   python -I -B -m slime_engine.verify_install vendor
   ```

2. [DB 안내](../database/README.md)에 따라 명시적으로 마이그레이션한다. API는 스키마 생성·초기 시드를 자동 실행하지 않는다.
3. DB 관리자가 전용 LOGIN 계정을 만들고 `asset_content_writer` 권한 그룹만 부여한다. 비밀번호는 비밀 워크플로로 설정한다. 슈퍼유저·CREATEDB·CREATEROLE·REPLICATION·BYPASSRLS 권한이나 content 스키마 CREATE 권한을 주지 않는다. 서비스 시작 시 이를 검사한다.
4. `ASSET_DB_STAGE`, `ASSET_DB_HOST`, `ASSET_DB_PORT`, `ASSET_DB_NAME`, `ASSET_DB_USER`, `ASSET_DB_PASSWORD_FILE`을 설정한다. 비밀 파일은 소유자만 접근 가능한 일반 파일이어야 한다. `SLIME_CONTENT_SERVICE_SECRET_FILE`에 별도의 API 인증 토큰 파일 경로를 설정한다. 비밀번호·토큰을 env 파일에 저장하지 않는다.
5. 에셋 호스트에서 `python -m uvicorn asset_service.api:ASSET_INTERNAL_API_APP --host 127.0.0.1 --port 8791`로 실행한다. 기본 허용 Host는 localhost/127.0.0.1이다. 사설망/VPN 접근은 TLS 프록시와 명시적 `ASSET_SERVICE_ALLOWED_HOSTS` 설정을 통해 제공한다. 와일드카드 Host는 허용하지 않는다.

개발 API의 DB 이름은 stage에 따라 `slime_assets_local` 또는 `slime_assets_dev`다. dev 접속은 TLS 인증서를 검증한다. DB owner 계정을 API 연결에 사용하지 않는다. 게임·Identity 스키마가 있으면 서비스 시작을 거절한다.

## 현재 지원하는 기존 경로

token 모드에서는 모든 경로에 `Authorization: Bearer <서비스 토큰>` 인증을 적용한다. 로컬 실행기의 local-loopback 모드에서는 토큰 없이 루프백 요청만 허용한다. URL 접두사는 `/internal/v1/content`다.

| 메서드·경로 | 기능 |
|---|---|
| GET `/status` | DB 세대·원장 출력 완료 세대·대기 상태 |
| GET `/types` | 에셋 분류 |
| POST `/billboards` | 등록부와 일치하는 신규 빌보드 한 건과 공용 속성 등록. 요청 ID와 예상 세대 필수 |
| GET `/billboards?type=...` | 분류별 커서 조회 |
| GET `/billboards/{id}` | 속성·이미지 참조 조회 |
| PATCH `/billboards/{id}` | expectedRevision·requestId 기반 속성 편집 |
| POST `/billboards/{id}/image` | 이미지 교체 시 DB 키는 `source-sha256-<해시>`, 발행 등록은 동일 관리 ID의 `v1`로 유지한다. `source.billboardImageVersion`과 `source.previousRegistrations`로 불변 이미지와 이전 등록을 복원한다. |
| POST `/seed/billboards` | 빌보드 최초 적재·동일 입력 재전송 |
| POST `/seed/bundle` | 빈 DB에 빌보드·맵·이펙트와 등록부·스프라이트 참조를 원자 적재 |
| GET `/effects` | 이펙트 원장 조회 |
| POST `/effects` | 신규 이펙트 등록, ID·발광 연결 중복 방지 |
| POST `/effects/reviewed` | 빌보드 리비전을 DB 트랜잭션에서 확인한 발광 등록 |
| PATCH `/effects/{id}` | 해시 revision·UUID requestId 기반 정렬 편집 |
| POST `/effects/{id}/replace` | revision·requestId 기반 웨이포인트 교체 |
| POST `/seed/maps` | 맵·건물 앵커 최초 적재·동일 입력 재전송 |
| GET `/map-document?path=...` | 맵·공용 속성 문서 조회 |
| GET `/review-bundle?map=...` | 동일 DB 세대의 맵·이미지·revision 묶음 |
| POST `/map-changes` | expectedGeneration·revision·requestId 기반 원자 저장 |
| POST `/billboard-changes` | 빌보드 속성 일괄 원자 저장 |
| GET `/map-change-receipt?requestId=...&requestSha256=...` | 맵 변경 접수 여부와 해시 일치 확인 |
| GET `/map-palettes` | 팔레트 목록과 세대 조회, ID·버전 지정 시 사용 위치 확인 |
| POST `/map-palettes` | 예상 세대 기준 버전 등록, 동일한 최신 버전은 기존 세대 반환 |
| GET `/map-palette-document?path=...` | 맵별 팔레트 편집 문서와 리비전 조회 |
| GET `/building-lifecycle-capabilities` | 건물 등록·폐기 지원 여부 조회 |
| GET `/buildings/{id}/properties` | 건물 속성 조회 |
| POST `/buildings/{id}/anchor` | 세대와 기존 속성을 확인하고 앵커·표시 속성 저장 |
| POST `/buildings/{id}/lifecycle/{action}` | 건물 등록(register) 또는 미사용 건물 폐기(retire) |
| POST `/registrations` | 등록부 변경 후 발행. 커밋 이후 발행 실패는 503으로 알리고 워커가 재시도 |
| GET `/images/{sha256}` | 등록 이미지 경로·규격 조회 |
| POST `/retirement-preview` | revision 기준 폐기 영향 조회 |
| POST `/retirement` | 세대 재확인 후 비활성화·맵 배치 제거 |
| POST `/snapshots/export` | 원장 출력용 일관된 세대와 해시 전달 |
| POST `/snapshots/{runId}/complete` | 출력 성공 기록 |
| POST `/snapshots/{runId}/fail` | 출력 실패 기록 |

`snapshots`는 기존 클라이언트 URL 호환 이름이며 DB 백업 명령이 아니다. API는 파일을 쓰지 않는다. workflow의 기존 `map-assets database-sync`가 payload를 검증하고 에셋 저장소의 원장을 출력한 뒤 완료를 기록한다. 기존 클라이언트의 `SLIME_CONTENT_SERVICE_ORIGIN`을 이 서비스로 연결할 수 있지만 아래 미전환 명령이 필요한 전체 관리 화면의 일괄 전환은 아직 수행하지 않는다.

이펙트 등록과 웨이포인트 교체는 DB 세대를 갱신하고 원장 출력을 대기시킨다. `/status`의 `capabilities.reviewedBillboardEffectRegistration`, `waypointEffectWrites`, `effectAlignmentUniqueness`는 각각 검토된 빌보드 발광 등록, 웨이포인트 등록·교체, 정렬 연결의 원자적 중복 차단 지원 여부를 표시한다. 등록 시 ID와 발광 텍스처·연결 키의 중복을 차단하며, 교체는 기존 revision과 요청 ID를 검사한다. 원본 이미지의 등록·해시와 게임 측 참조는 별도로 확인해야 한다.

등록되지 않은 경로는 404, 등록된 경로에 허용되지 않은 메서드는 405를 반환한다. 지원 표를 바꿀 때는 `python -m unittest asset_service.test_api_documentation`으로 실제 라우트와 대조한다. 백업·복구 구현은 보류 상태다. 기존 backend 구현은 전환 전 호환 경로로 남아 있으며 이 서비스가 백엔드 소스를 import하거나 우회 호출하지 않는다. 편집 후 게임 전체의 지형·효과 검증도 아직 이관하지 않았으므로 전체 게임 검증 완료를 의미하는 값을 반환하지 않는다.

## 검증 경계

에셋 속성 입력은 기존 엄격한 타입·필드·범위 계약을 유지한다. 원장 export에서 허용된 맵 경로와 metadata 최상위 필드를 검사하며 몹 스폰 경로·알 수 없는 metadata 필드는 거절한다. 맵 적재·조회·저장은 같은 공개 경로 허용 목록을 사용한다. 변경 저장은 기존 필드 삭제·추가 제한과 교량·지형 이펙트·배치 검증을 유지한다. 맵 최초 적재의 전체 도메인 검증, 중첩 metadata 검증은 후속 작업이다. 검수 조회는 콘텐츠 조회이며 게임 전체 검증 결과를 뜻하지 않는다. 현재 API를 공개 인터넷에 게시하거나 원장 payload를 무검토 자동 배포하지 않는다.

`database.test_migrations`와 같은 격리 테스트 DB를 준비해 `python -m unittest asset_service.test_api.AssetServiceApiTests -v`로 검증한다. 운영·일반 개발 DB에서는 실행하지 않는다. 테스트는 DB 초기화·권한 그룹 재생성을 수행하며 별도 백업을 실행하지 않는다. 실제 별도 호스트·VPN·TLS 배포 검증은 로컬 통합 검사와 구분한다.

통합 최초 적재는 빈 DB에서만 실행한다. 일부 시드가 이미 적재된 DB에는 전체 묶음을 추가 적용하지 않는다. 같은 전체 묶음의 재전송은 최초 응답을 반환하며 후속 편집을 덮어쓰지 않는다. 입력이 달라지면 409로 거절한다. 구성요소 적재와 전체 묶음 영수증은 한 트랜잭션에서 기록하며 응답 최상위 `generation`이 최종 세대다. 구성요소 응답의 세대는 각 적재 단계의 세대다.

빌보드 접지 그림자는 마이그레이션 `016_billboard_shadow_shape.sql`부터 `shadowShape`에 타원형(`circle`) 또는 사각형(`rectangle`)을 저장한다. 기존 행의 미지정 값은 둥근 직사각형으로 표시한다. 이전 편집기가 형태 필드를 생략하면 저장된 값을 유지한다. 형태 열이 없는 이전 원장은 기존 해시와 행 구조를 검증한 뒤 읽는다.

일괄 속성 편집은 에셋 ID·요청 ID 중복을 거절하고 한 항목 실패 시 같은 요청의 변경 전체를 롤백한다. 이미지 API는 등록 메타데이터를 저장하며 파일 업로드·이미지 생성은 수행하지 않는다. 같은 이미지 ID·버전의 내용을 바꿀 수 없으며 이전 버전도 보존한다. 폐기는 확인 시점의 세대를 다시 검사하여 빌보드를 비활성화하고 맵 배치와 문서 revision을 함께 변경한다. 이미지 원본은 삭제하지 않는다. 전체 게임 검증은 여전히 별도 전환 대상이다.

초기 적재 경로(seed/bundle, seed/billboards, seed/maps)는 요청 본문 최대 16MiB, 일반 경로는 1MiB다. 프록시도 해당 크기를 수용하도록 설정한다. 공개 맵 루트 문서는 world-map.yaml(표시 배치), battlefield_encounters.yaml(전장 지형 매핑)만 명시적으로 허용한다. 몹 스폰 정의를 허용하는 예외가 아니다.

전체 등록부를 포함하는 최초 적재 묶음은 `billboards`, `maps`, `effects`, `registrations`, `spriteTables`를 함께 전달한다. `spriteTables`에는 이미지 버전과 모든 스프라이트 공개 테이블의 행을 넣는다. 기존 빌보드 이미지와 같은 키의 내용이 다르거나 등록 항목의 참조가 빠지면 전체 트랜잭션이 롤백된다. 동일한 묶음 재요청은 최초 적재 영수증을 반환하며, 내용이 다른 재요청은 거절한다. 이전 형식의 빌보드·맵·선택 이펙트 묶음은 호환성을 위해 계속 허용하지만 등록부를 초기화하지 않으므로 자동 원장 발행에 필요한 전체 적재로 취급하지 않는다.

[현재 원장으로 시드 왕복 검사 실행](ONBOARDING.md#현재-원장으로-시드-왕복-검사-실행)에 따라 전달 JSON을 준비한 뒤 `ASSET_TEST_SEED_FILE`에 그 파일의 절대 경로를 지정해 격리 API 검사를 실행한다. 미지정 시 해당 검사는 건너뛰며 일반 fixture 검사만 수행한다. 테스트 자료는 원장 사본이며 공개 저장소에 추가하지 않는다.

실제 HTTP 연결 회귀는 격리 DB 검사에 `ASSET_TEST_WORKFLOW_ROOT`를 명시하여 실행한다. 관리 게이트웨이 검사는 기본으로 해당 경로의 `.venv/bin/python`을 사용하며, 다른 검증 환경은 `ASSET_TEST_WORKFLOW_PYTHON`으로 명시한다. `workflow.tests.test_asset_service_http`를 사용하며, 배포 서비스의 런타임 의존성이 아니다. 검사는 임시 루프백 uvicorn과 공용 명령 게이트웨이 처리기를 사용하는 임시 HTTP 서버를 시작해 명령 봉투·CLI 상태 조회·잘못된 토큰 거절을 확인한 뒤 종료한다. GUI 렌더링이나 별도 호스트 TLS 검증은 포함하지 않는다.

기존 백엔드 콘텐츠 API 호환성 검사는 격리 DB와 `ASSET_TEST_WORKFLOW_ROOT`, `ASSET_TEST_LEGACY_BACKEND_ROOT`를 지정하고 `asset_service.test_api.AssetServiceApiTests.test_legacy_backend_waypoint_management_over_real_http`를 실행한다. 기존 API를 임시 루프백 서버로 시작하고 웨이포인트 신규 등록·교체·동일 요청 재확인, 안개 등록·동시 중복 차단, 빌보드 발광 등록과 동시 리비전 변경·비활성 대상 거부를 검증한다. 운영 DB나 서버를 사용하지 않는다.

같은 세대의 출력 요청이 겹치면 먼저 실행을 예약한 요청만 진행한다. 409 응답을 받으면 상태를 다시 조회하고 실행이 끝나거나 기한이 지난 뒤에 재시도한다. 실행 예약은 콘텐츠 세대 번호를 증가시키지 않는다.

실행 기한은 출력 데이터를 준비한 시점부터 120초다. 기한이 지난 실행의 완료 요청은 409로 거절하며 다음 출력 요청이나 로컬 원장 묶음 동기화에서 기존 실행을 실패로 정리한다. 검사 전용 동기화에서는 이 변경도 롤백한다.

스냅샷 실패 재전송은 최초 오류와 종료 시각을 유지한다. 없는 실행 ID는 422, 이미 완료된 실행의 실패 요청과 실패한 실행의 완료 요청은 409로 거절한다. 완료 재전송은 입력 해시와 매니페스트 해시가 모두 같을 때만 성공한다.

`POST /internal/v1/content/snapshots/export?replay=true`는 이미 출력 완료한 현재 세대도 새 실행 ID로 전달한다. 세대 자체는 증가시키지 않으며 실행 중 lease와 공개 경로 검증은 동일하게 적용한다. 개발 원장 동기화의 로컬 영수증 유실을 복구하는 계약이며 과거 DB 백업 복원이 아니다.

원장 출력까지 검증하려면 위 격리 검사에 `ASSET_TEST_LEDGER_SOURCE_ROOT`로 에셋 원본 경로를 추가한다. 테스트는 maps·billboards·effects·등록부를 임시 디렉터리에 복사하고 실제 workflow 출력기와 카탈로그 생성기를 실행한다. 속성 변경 반영·출력 해시·반복 출력 무변경을 검사하며 원본 저장소는 수정하지 않는다. 이는 에셋 사본 검증용 fixture이며 백업 기능이 아니다.

## 단일 개발 서버 실행 스크립트

저장소 루트에서 통합 명령을 사용한다. `setup`은 로컬 DB·계정과 비밀 파일을 준비하고 마이그레이션한다.

`dev`는 로컬 개발 환경 준비와 검사를, `service`는 API 실행을 담당한다. 현재 `service start` 실행기는 local 전용이며 운영(prod) 서비스 실행은 지원하지 않는다.

```bash
./scripts/asset.sh --help
./scripts/asset.sh help dev setup
./scripts/asset.sh dev install
./scripts/asset.sh dev setup
./scripts/asset.sh dev check
./scripts/asset.sh dev start
```

각 명령의 `--help`로도 사용법을 볼 수 있다. 각 명령은 통합 스크립트에서 직접 실행한다.

### 소비 파일 전달 워커

권장 명령 `./scripts/asset.sh dev start`는 준비된 Compose DB를 시작하고 API와 원장 발행·소비 파일 전달 워커를 실행한다. `service start --start-db`도 같은 동작을 유지한다. 감시 대상은 DB 변경과 전달 상태이며 Python 코드 자동 재시작은 포함하지 않는다. DB가 이미 실행 중이면 `./scripts/asset.sh service start`를 사용한다. 두 경로 모두 API 수명에 맞춰 테이블 원장 발행과 소비 파일 전달 워커를 함께 실행한다. PostgreSQL 컨테이너 단독 실행, 설치, 초기화, `dev check`는 전달 워커를 실행하지 않는다.

- 관리 게이트웨이는 같은 에셋 API에 연결해야 한다. 기본 주소는 `127.0.0.1:8771`이며 다른 포트는 `.local/asset-service.env`의 `ASSET_DELIVERY_GATEWAY_PORT`로 지정한다. 별도의 주기 실행 명령은 필요 없다.
- API 기동 직후 게이트웨이의 `map-assets database-status` 응답에서 서버 실행 ID와 테이블 발행 상태를 확인한다. 최초에 `database-sync`로 소비 파일을 검증하고 이후 60초마다 전달 대기 또는 로컬 영수증 누락·세대 차이가 있을 때 동기화한다. 관리 게이트웨이 연결 지연, 대상 불일치, 발행 오류는 API를 중단하지 않고 10초 후 다시 확인한다.
- `GET /internal/v1/content/status`의 `consumerDelivery`에서 `running`, `state`, `generation`, `lastSuccessAt`, `lastError`를 확인한다. 정상 확인 후 `state=waiting`이고 `generation`은 마지막 확인 세대다. 최상위 `pending`은 소비 파일 전달 대기, `tableLedger.pending_transactions`는 원장 발행 대기다. 전달 완료는 최상위 두 세대와 `.local/content-ledger/synced.yaml`의 세대를 함께 확인한다.

기본값은 local·127.0.0.1:25432·slime_assets_local, API 127.0.0.1:8791이다. `--start-db`를 추가하면 준비된 Compose DB를 시작한다. `./scripts/asset.sh dev check --start-db`는 DB를 시작하고 사전 검사만 수행한다. 스키마·계정·의존성 설치는 별도 수행하고, API 시작 전 Git 추적 원장을 DB에 자동 동기화한다. 비밀 파일에는 소유자만 접근할 수 있어야 한다.

API는 전경 실행하며 Ctrl+C로 이번 실행의 API만 종료한다. 시작할 때 현재 로컬 원장과 참조 원본의 해시를 검증하고 DB와 세 방향으로 병합하며, 동시 변경이나 충돌 시 시작을 중단한다. 미커밋 원장도 검증된 현재 작업 내용으로 동기화하며 자동으로 커밋하지 않는다. 종료할 때 DB의 원장 발행 대기분과 시트 접수를 처리하고 완료될 때까지 기다린다. 동기화 중 Ctrl+C를 다시 누르면 대기 안내를 표시하며, 동기화를 중단하지 않는다. 충돌 또는 오류는 성공으로 처리하지 않으며 로그와 남은 대기 상태를 확인한다. DB는 유지한다. 로그는 `.local/logs/asset-service/`에 실행별 저장하며 5초 간격으로 실행 상태를 기록한다. `ASSET_API_LISTEN_PORT`로 API 포트를 지정할 수 있다. 이 실행기는 local 전용이며 실서비스 실행·전환을 수행하지 않는다.

시작할 때 같은 포트에서 에셋 상태 API가 응답하면 터미널에서 기존 서버를 종료하고 다시 시작할지 묻는다. `y`를 입력하면 이 저장소의 같은 사용자 소유 API 프로세스를 확인해 종료 신호를 보낸다. 원장 동기화 중에도 포트가 먼저 닫힐 수 있어 해당 프로세스의 종료를 최대 60초 기다린다. 시간 내 종료가 확인되지 않으면 강제 종료 없이 재시작을 중단한다. 종료를 확인하면 원장을 검사·동기화하고 새 서버를 실행한다. 이전 실행기의 종료 코드 143은 SIGTERM을 뜻하며 동기화 성공 여부는 종료 로그에서 확인한다. DB는 유지한다. Enter 또는 `n`은 기존 서버를 유지하고 새 실행을 마친다. 대화형 터미널이 아니면 묻지 않고 기존 서버를 유지한다. 프로세스를 확인할 수 없으면 해당 서버를 실행한 터미널에서 Ctrl+C로 종료한 뒤 다시 시작한다. 포트가 사용 중이지만 상태 API 또는 인증을 확인할 수 없으면 프로세스 조회나 종료 요청 없이 코드 1로 마친다. 인증 설정과 기존 서버 로그를 확인한 뒤 다시 실행한다. 같은 저장소의 다른 실행기가 해당 포트를 준비 중이면 잠시 후 다시 실행한다.

설치 직후와 DB 준비·서비스 검사·실행 전에 엔진을 검증한다. 저장소 루트에서 다음 두 명령으로 DB 연결 없이 같은 항목을 확인할 수 있다.

```bash
.local/venvs/asset-service/bin/python -I -S -B vendor/engine_distribution.py asset_service/requirements.txt
.local/venvs/asset-service/bin/python -I -B -m slime_engine.verify_install vendor
```

첫 명령이 실패하면 배포 파일과 설치 목록부터 확인한다. 엔진을 갱신할 때는 엔진 빌드 결과의 Wheel 한 개와 `SHA256SUMS`, `engine_distribution.py`를 `vendor/`에 함께 반영하고 `asset_service/requirements.txt`의 상대 경로를 맞춘다.

두 번째 명령만 실패하면 `./scripts/asset.sh dev install`로 설치본을 갱신한다. 배포본에 없는 추가 Python 파일이나 중복된 설치 기록은 자동으로 삭제하지 않는다. 복구가 중단되면 기존 환경을 보존하고 해당 파일과 설치 기록을 확인한다.

의존성 설치기는 `.local/venvs/asset-service`에 전용 가상환경을 만들고 기존 requirements를 설치한다. 실행기는 기본으로 이 환경을 사용하므로 activate가 필요 없다. 시스템 Python과 다른 저장소 환경은 변경하지 않는다. 설치 실패 로그는 `.local/logs/asset-service/install-*.log`에서 확인한다. Ubuntu에서 venv 지원이 없으면 선택한 Python 버전에 맞는 venv 패키지를 먼저 설치한다.

실행기와 등록 CLI, 기존 API 보조 워커는 같은 Bash 해석기로 `.local/asset-service.env`를 읽는다. 등록 CLI와 보조 워커는 파일을 지정하지 않고 기본 파일도 없을 때 기존 환경변수만 사용한다. 파일에는 비밀값 대신 계정·접속 정보·비밀 파일 경로만 작성한다. 파일 값이 셸 환경변수보다 우선하며 다른 파일은 `ASSET_SERVICE_ENV_FILE`로 지정한다. `KEY=value` 형식만 지원하고 따옴표·export·변수/명령 치환·중복 키·미등록 키는 거절한다. 상대 파일 경로는 저장소 루트 기준이다. 예제의 asset_service_runtime 계정과 비밀 파일은 별도로 준비해야 하며 환경 파일 작성만으로 생성되지 않는다.

현재 로컬 환경 파일은 `ASSET_SERVICE_AUTH_MODE=local-loopback`을 사용하며 API 토큰 파일은 필요 없다. 실행기는 127.0.0.1에 바인딩하고 프록시 전달 IP를 사용하지 않는다. 루프백 외 요청·다른 Origin은 거절한다. 무토큰 모드는 local에서만 허용하며 dev 원격 접속은 token 모드를 유지한다. 에셋 수정 API는 개발 서버(local/dev) 전용이고 prod 기동은 거절한다. DB 비밀번호 파일은 API 토큰과 별개로 필요하다.

초기 개발 DB는 `scripts/asset.sh dev setup`로 준비한다. 기본 환경 파일이 없으면 이 명령이 `config/asset-service.env.example`을 `.local/asset-service.env`에 복사한다. 기존 파일은 보존하며, `ASSET_SERVICE_ENV_FILE`로 지정한 파일은 미리 준비해야 한다. 기존 DB에 별도 계정이나 비밀 파일 경로를 사용했다면 해당 설정을 복구한 후 실행한다. 이 명령은 local 127.0.0.1:25432의 전용 Compose DB만 대상으로 owner/런타임 비밀번호 파일을 생성하고 마이그레이션 및 LOGIN 계정·writer 권한을 설정한다. 기존 비밀번호는 재설정하지 않는다. 이후 `scripts/asset.sh dev check`로 확인한다. 영구 DB·계정 생성 작업이며 시드·백업·게임 DB 변경은 수행하지 않는다.


## 자동 원장과 Git 동기화

`ASSET_DB_STAGE=dev`에서만 워커가 DB 통지 없이도 약 5초마다 `ledger/manifest.yaml`의 변경을 확인한다. 원장 파일과 매니페스트를 함께 갱신해야 한다. 검증을 통과한 원장은 마지막 발행 세대의 행 해시와 비교한다. 원장만 변경된 행은 DB로 가져오고 DB만 변경된 행은 원장으로 발행한다. 같은 행의 변경이 일치하면 하나로 처리한다. 양쪽이 서로 다르게 변경되었거나 미발행 변경의 공통 기준이 없으면 자동 덮어쓰기를 중지한다. Git 체크아웃이나 복사로 달라질 수 있는 파일 수정 시각은 판정에 사용하지 않는다.

dev에서 종료할 때 변경 순서를 판단할 수 없는 원장 파일은 그대로 둔다. 같은 파일에 함께 기록되는 행과 소유자가 이동하는 양쪽 파일도 함께 보류한다. 나머지 변경은 저장한 뒤 제외한 파일 경로를 경고 로그에 남기고 종료한다. 보류한 DB 변경은 발행 대기 상태로 유지한다. 다음 실행에서 양쪽의 충돌 내용을 확인하고 일치시키면 보류가 해제된다. 파일 손상이나 원본 검증 실패, DB 오류는 계속 오류로 처리한다.

`scripts/asset.sh service start`의 기본 `local` 환경은 기존 동작을 유지한다. 개발용 자동 감지를 위해 로컬 인증이나 DB 설정을 바꾸지 않는다.

`scripts/asset.sh dev setup`으로 저장소의 [전체 마이그레이션](../database/migrations)을 적용한 뒤 `scripts/asset.sh dev check`로 검사하고 `scripts/asset.sh dev start`로 시작한다. 에셋 DB 전용 환경을 설정한 셸에서는 `python -m asset_service.ledger_sync --status`로 자동 출력 상태를 확인한다. 저장소 루트에서 실행기와 동일한 파일을 쓰려면 아래 Bash 명령을 사용한다. 하위 셸을 닫으면 현재 터미널의 설정은 그대로 유지된다.

```bash
(
    set -eu
    source scripts/asset_environment.sh
    load_asset_server_environment "${ASSET_SERVICE_ENV_FILE:-.local/asset-service.env}" "$PWD"
    "${ASSET_PYTHON_EXECUTABLE:-.local/venvs/asset-service/bin/python}" -m asset_service.ledger_sync --status
)
```

편집 API는 DB 변경과 같은 트랜잭션에서 테이블 이름을 기록한다. 커밋 통지 후 워커가 반복 읽기 트랜잭션에서 대기 변경을 한 번에 읽는다. 밀린 편집은 마지막 일관된 상태로 합친다. 같은 해시와 롤백은 파일을 갱신하지 않는다. 새 파일을 검증하고 Linux의 같은 파일시스템에서 디렉터리를 교환한다. 변경 없는 파일은 기존 inode를 유지한다. 세대별 복사본을 쌓지 않으며 Git 명령으로 자동 커밋·푸시하지 않는다.

| 위치 | 포함 범위와 기준 |
|---|---|
| `ledger/actors/<유형>-<ID>.yaml` | player, monster, companion별 한 파일. sprite_profiles, sprite_action_bindings, sprite_sheet_versions, sprite_frames와 앵커, sprite_clips, sprite_clip_frames, sprite_markers 및 해당 시트의 image_versions를 포함한다. 선택되지 않은 구버전은 원본 경로 소유자에게 남는다. |
| `ledger/image_versions.yaml` | 캐릭터 전용 이미지 외 나머지와 공유 이미지의 버전·규격·해시·경로 |
| `ledger/asset_types.yaml`, `billboard_assets.yaml`, `billboard_properties.yaml`, `building_properties.yaml`, `effect_assets.yaml` | 분류, 폐기 상태, 표시·배치·공용 이펙트 정보 |
| `ledger/maps/outdoor/`, `cities/`, `battlefields/` | 야외·도시·전투 필드별 문서와 지형 격자, 배치 순서, 시작점. 몬스터 스폰 정의는 제외한다. |
| `ledger/maps/encounters/`, `world/`, `shared/` | 야외별 조우, 월드 표시, 공용 지형 코드·조우 설정과 등록 인덱스 |
| `ledger/manifest.yaml` | 버전 3 검증 색인. 각 파일 SHA-256, 테이블별 기본키 순 정규 행 SHA-256과 행 수, 전체 콘텐츠 세대를 기록한다. 들여쓰기 기반 YAML이며 numeric 열은 십진 문자열이다. |

### 에셋 등록과 복원

`content.asset_registrations`의 기본키는 관리 ID와 버전이다. 경로별 등록 정보는 하나만 유지한다. 이름·전달 경로·출처·라이선스·폐기 상태와 사유는 해당 행에 보존한다. 이미지 규격·경로·해시는 `image_versions`, 애니메이션은 시트 버전 또는 이펙트의 애니메이션 데이터에서 복원한다.

캐릭터·몬스터·스토리 동료와 맵은 기존 소유자 파일의 `registrations`에 등록한다. 빌보드·건물·이펙트도 해당 테이블 원장에 포함한다. 전용 원장이 없는 음원·타일·UI 등은 `ledger/catalog/<분류>.yaml`을 사용한다. 애니메이션 베이스라인은 워크플로에서 독립 관리한다.

- DB 없이 확인하려면 저장소 루트에서 `python3 -m asset_service.registrations .`를 실행한다. 출력은 메모리에서 조합하며 Git에 별도 저장하지 않는다.
- 편집기는 `POST /internal/v1/content/registrations`에 매니페스트 SHA-256인 `manifest`와 변경 행의 `before`, `after` 배열을 보낸다. 스프라이트는 전달 기록의 `previousRegistrations`와 `registrations`로 이미지와 시트 두 행을 함께 처리한다.
- DB 커밋 후 워커가 내용 해시가 달라진 소유자 파일과 매니페스트만 교체한다. 같은 입력이면 기존 파일을 유지한다. Git에는 변경한 원본·원장·매니페스트를 함께 반영한다. 빈 DB는 현재 저장소의 마이그레이션을 모두 적용한 후 커밋된 원장으로 복원한다.
- 최초 이관 시 1,593건 중 폐기 171건을 보존했다. 푸른 숲 음원 교체 뒤 누락된 카탈로그 해시를 갱신하고 이전 값은 `source.previous_catalog_sha256`에 남겼다. 타일 두 건은 개인 경로를 제거하고 생성 식별자, 파일명과 원래 경로의 해시를 남겼다.

### 등록 변경 검증과 장애 복구

`python -m asset_service.registrations <에셋 저장소> --with-manifest-hash`는 카탈로그와 함께 조회에 사용한 매니페스트 바이트의 SHA-256을 `manifestHash`에, 같은 세대의 불변 이미지 경로를 `immutableImages`에 담는다. 옵션을 생략하면 기존 카탈로그 형식을 유지한다. 워크플로는 다른 세대에서 읽은 결과를 캐시하거나 복구 완료 판정에 사용하지 않는다. 불변 이미지의 크기 변경은 새 버전으로 처리한다.

편집 API·로컬 등록 명령·최초 적재·시트 편집은 변경된 활성 원본의 SHA-256을 DB 커밋 전에 확인한다. 애니메이션은 시트 행 또는 이펙트 본문을 복원한 바이트로 검사한다. 폐기 행은 파일이 없어도 사유와 이력을 보존한다. 등록 테이블 발행 직전에도 전체 활성 경로를 검사하므로 커밋 후 원본이 바뀌면 기존 원장이 유지된다.

- 등록 요청이 검증 단계에서 거절되면 DB 변경을 취소한다. 등록 커밋 후 발행에 실패한 경우 API는 HTTP 503을 반환한다. 워커는 `content.ledger_changes`에 남은 작업을 재시도한다.
- 원본 누락이나 해시 불일치가 보고되면 해당 버전의 채택 원본과 출처를 확인하고 원본을 복구한다. 상태 API의 `tableLedger.pending_transactions`, `last_error`, `published_hash`를 확인한다.
- 워크플로의 `.local/content-ledger/registration-pending.json`은 변경 행 전달 기록이다. 원장 세대가 달라져도 대상 전체가 변경 전 상태이면 최신 세대에서 재시도한다. 모두 변경 후 상태이면 재전송하지 않는다. DB도 트랜잭션 안에서 변경 행 전체를 비교해 일부만 반영된 요청과 충돌한 요청을 거절한다.
- 충돌 시 후속 편집은 중단된다. 전달 기록이나 잠금을 지우지 말고 `before`·`after`와 DB 행, 원장, 원본 및 잠금을 함께 확인한다. 원장 발행이 끝나고 대상 전체가 변경 전 또는 변경 후 상태로 확인되면 워크플로의 `database-sync`를 다시 실행한다.

### 원장과 잠금 파일 검증

원장은 들여쓰기 기반 YAML로 출력한다. 맵 이외의 각 테이블의 `columns`가 열 순서를 정하고 `rows`의 각 항목은 그 순서를 따른다. 로더는 중복 키, 잘못된 열 순서, 행 길이와 기본키 중복을 검사한다. 원장의 숫자형 좌표 중 십진 문자열로 저장된 값은 그대로 보존한다.

| 검증 값 | 계산 대상 | 확인할 곳 |
|---|---|---|
| 테이블 콘텐츠 해시 | 기본키 순으로 정렬한 각 행을 정규 JSON으로 직렬화하고 행마다 줄바꿈을 붙인 바이트 | `manifest.yaml`의 `tables.<테이블>.sha256` |
| 파일 해시 | YAML 파일 전체 바이트 | `actors` 또는 각 테이블의 `files` |
| 애니메이션 해시 | 원장으로 복원한 해당 버전의 애니메이션 바이트 | `metadata_sha256`, 등록부와 소비자 잠금 |

YAML 표기만 바꿔도 파일 해시와 매니페스트 세대가 달라질 수 있다. 이때 테이블 콘텐츠 해시는 유지된다. 파일 해시를 직접 고치지 말고 발행된 원장을 기준으로 프런트엔드 잠금을 갱신한다.

### 맵 편집과 복원

맵 원장은 문서 경로별로 `managementId`, `revision`, `data`를 보존한다. 격자는 행 단위로 저장하고 배치 객체는 원래 순서를 유지한다. 야외별 조우 원장에는 해당 야외 ID의 지형 분류, 전투 필드 목록, 조우 구역을 기록한다. 공용 조우 문서와 결합해 기존 API 형식으로 복원한다.

맵을 편집한 뒤 `manifest.yaml`의 `tables.map_documents.files`에서 해당 파일의 해시를 확인한다. 세 맵 테이블의 행 수와 콘텐츠 해시는 각 테이블 항목에서 별도로 확인한다. 이전 테이블별 파일은 읽을 수 있으며 맵 테이블 변경을 발행할 때 맵별 형식으로 전환한다. 동일 정보를 두 형식으로 함께 관리하지 않는다.

미등록 맵도 원장에 보존한다. 사용 여부는 인덱스와 조우 설정으로 확인한다. 파일을 추가하는 것만으로 조우 대상이 되지 않는다. 실행용 `assets/maps/` 문서는 등록부에 있는 맵만 반영한다. 등록부와 서버 잠금 파일을 대조하고, 공용 표시 속성 변경 시 프런트엔드의 `sprite-assets.lock.yaml`도 함께 확인한다.

### 애니메이션 편집과 전달

1. 등록 PNG는 이미지 파일로 유지한다. 등록부와 잠금 파일의 `.animation.json`은 버전을 찾는 논리 경로다. 이 경로에 별도 파일을 만들지 않는다.
2. 캐릭터·동료·몬스터의 프레임, 앵커, 클립, 재생 순서, 마커는 배우별 원장에서 복원한다. 웨이포인트는 `effect_assets.yaml`의 `document.animationData`를 사용한다. [복원기](animation_projection.py)는 Python 3과 PyYAML을 사용한다.
3. 편집기는 변경 내용을 로컬 전달 기록의 `animationText`에 넣는다. 워커는 등록 해시와 이전 버전을 확인하고 DB에 반영한다. 시트 출처·신체 기준·그림자는 `sprite_sheet_versions.source_metadata`에 저장한다. 이전 출처 파일의 등록 정보는 `source_metadata.registration`에 보존한다.
4. 아래 상태 조회에서 발행 완료를 확인한다. 변경된 현재 PNG, 등록부, 원장과 매니페스트를 함께 검토한다. 같은 관리 ID와 경로의 이전 버전은 원장에 메타데이터만 보존한다. `assets/versions/*.png`는 발행 대기 중 복구에 사용하는 로컬 파일로 Git 추적에서 제외한다. 프런트엔드에서 `npm run prepare:sprite-assets`와 `npm run check:sprite-assets`를 순서대로 실행한다.

**동료 신규 시트:** 스프라이트 편집기에서 동료 프로필의 `story` 대기·걷기 바인딩을 조회하고 새 시트를 등록할 수 있다. 전달 기록은 대상 바인딩과 검토한 기존 바인딩, 양수의 신체 기준 높이를 명시하며, 검토 이후 바뀐 바인딩은 거부한다. 새 애니메이션 ID·버전은 기존 버전과 달라야 한다. 발행 완료와 프런트엔드 검증을 확인하고, 기존 시트를 덮어쓰거나 원장·매니페스트 해시를 수동으로 수정하지 않는다.

DB의 `generations`, `change_receipts`, `snapshot_runs`, `ledger_changes`, `ledger_sync_state`와 마이그레이션 이력은 환경별 실행·감사 정보다. 공개 원장에 비밀, 백업, 미승인 시트, 게임 상태를 넣지 않는다.

### 복원과 충돌 처리

- Git에서 받은 원장은 마이그레이션한 빈 DB에 서비스 시작 시 복원한다. `dev check`는 반영 후 롤백한다. 시작 명령은 fetch나 checkout을 하지 않는다. 기존 원장 보유 환경은 Git 변경 전에 로컬 수정본을 별도 브랜치 등으로 보존한다.
- 기존 DB는 마지막으로 반영한 커밋과 기본키별 행 해시로 비교한다. 한쪽의 변경만 있으면 채택하고, 서로 다른 키는 병합한다. 같은 키가 양쪽에서 다르게 변경되면 DB 전체 반영을 취소한다. 공통 기준이 없는 기존 DB는 자동 덮어쓰지 않는다.
- 충돌 시 로컬 값을 먼저 보존하고 표시된 테이블과 키를 검토한다. Git 값을 채택하려면 해당 DB 행을 Git 값과 일치시킨 뒤 재검사한다. 로컬을 채택할 때는 Git 기준을 반영한 뒤 보존한 변경을 편집기로 다시 적용한다. 불변 버전은 새 버전으로 등록한다. 생성 파일이나 manifest 해시를 직접 수정하지 않는다.
- 현재 자동 출력물이 아직 커밋되지 않았다면 API는 로컬 DB를 유지한다. Git 원장이나 작업 파일에 별도 편집이 있으면 출력이 중지된다. 원본과 작업 내용을 보존하고 해시 불일치, 권한, 디스크 공간을 복구한다. 서비스 재시작 또는 다음 재시도가 DB 대기 작업과 `.local/content-ledger/publish-transition.json`을 확인한다.
- 일반 발행의 전환 기록은 기존처럼 이전·다음 세대 해시 쌍이다. DB 커밋 전 중단된 발행을 추가 변경과 함께 재시도할 때는 최초 DB 기준(`published`)과 교환 직전·직후 해시(`beforeExchange`, `afterExchange`)를 한 객체에 저장한다. DB 기준이 같고 원장이 두 세대 중 하나와 일치할 때만 복구한다. DB 커밋이 끝날 때까지 전환 기록을 보존한다.
- `GET /internal/v1/content/status`의 `tableLedger`에서 pending_transactions, last_error, published_hash, base_commit을 확인한다. 기존 snapshotGeneration과 pending은 기존 게임 소비 파일 전달 상태다. 편집기 완료 기록 `.local/content-ledger/sprite-ready.json`은 워커가 DB 커밋 후 제거한다. 워커는 편집기와 같은 순서로 `sprite-asset-update.lock`, `registration.lock`을 잡고 시트 접수부터 원장 발행 또는 병합이 끝날 때까지 유지한다. 전달 기록을 지운 직후에도 다음 PNG가 먼저 교체되지 않도록 한다. 연속 저장 시 편집기는 잠금을 놓고 이전 전달을 최대 10초 기다린다. 미완료 저장 기록은 자동으로 삭제하지 않는다.
- 캐릭터·몬스터·동료 추가 시 프로필과 시트, 클립, 동작 연결을 DB에 등록한다. 신규 몬스터 편집기 등록은 비어 있는 동작을 연결하고 기존 동작에 추가된 버전은 선택 전까지 보관한다.
- 별도 격리 테스트 DB에만 `ASSET_TEST_DATABASE_PORT`, `ASSET_TEST_PASSWORD_FILE`을 지정하고 `ASSET_TEST_LEDGER_SOURCE_ROOT="$PWD" python -m unittest asset_service.test_table_ledger`로 검증한다. 테스트는 전용 DB 스키마를 초기화한다. 임시 Git 복제본에서 전체 원장을 복원하고 모든 테이블을 다시 직렬화해 해시 일치를 확인한다.

## 테이블 원장이 없는 경우의 기존 시작 동기화

아래 절차는 최초 전환 전 파일 원장에만 적용된다.

`scripts/asset.sh service start`는 권한 검사 → 원장 검증 → DB 동기화 → API 시작 순서로 실행한다.
빌보드 카탈로그·이미지 등록 참조·맵 문서·건물 공용 속성·이펙트 카탈로그가 대상이다.
다른 이미지·캐릭터 파일 전체를 DB에 복제하는 기능은 아니다. 원본 이미지는 파일로 유지한다.
Git 추적된 **현재 작업 트리**를 읽으며 fetch/pull/checkout은 하지 않는다. 커밋 전 편집도 반영된다.
추가 파일은 `git add`, 제거 파일은 명시적 Git 제거로 추적 목록을 갱신해야 한다.
누락 파일·심볼릭 링크·중복 YAML 키·등록부와 카탈로그의 이미지 해시 불일치는 거절한다.

- 빈 DB에는 최초 적재한다. 변경 없는 재실행은 세대·revision·감사 영수증을 추가하지 않는다.
- 기존 DB는 마지막 원장 출력 완료 세대와 현재 세대가 같을 때만 변경을 반영한다.
  같은 저장소의 기존 서버가 확인되면 대화형 터미널에서 종료 후 재시작할지 묻는다. 기본값은 유지다.
  미반영 DB 편집이 있으면 동기화를 중단한다. 대화형 시작에서 y를 선택하면 현재 DB로 API를 실행하며 파일 변경은 반영되지 않는다.
  원장 출력 전에 로컬 파일 변경을 보존하고 DB와 비교한다. 비대화형 시작과 dev check는 미반영 편집이 있으면 실패한다.
  미완료 원장 출력 작업이 있으면 시작을 중단한다.
  기존 관리 게이트웨이의 원장 출력·실패 복구 기능으로 편집을 보존하고 검수한 뒤 재실행한다.
  최초 시드 API로 생성한 기존 DB도 출력이 완료되기 전에는 이 보호 규칙을 적용한다.
- 맵·속성·이펙트 변경과 제거를 반영한다. 원장에서 빠진 빌보드는 남은 맵 참조가 없을 때 폐기 표시한다.
  이미지 불변 버전·감사 이력·폐기 에셋·분류 기록은 보존한다. 동일 이미지 ID/버전의 파일 내용 변경은 거절한다.
- 기존 이미지의 게시 경로는 유지한다. 신규 이미지의 `publishedPath`는 `/registered-assets/<원본 경로>`다.
  이 값은 게시 메타데이터이며 이 실행기가 정적 파일 라우트를 만드는 것은 아니다.
  워크플로는 기존 SHA-256 기반 이미지 조회 API를 사용한다.
- 세대 행 잠금 아래 하나의 트랜잭션으로 처리한다. 반영 직전 원장 입력을 다시 확인하고 오류 시 전체 롤백한다.
  `--check`도 실제 DB 제약까지 검증한 후 롤백하며 API를 시작하지 않는다. 검사 중 잠시 쓰기 잠금을 사용한다.

건물 표시 크기 보정값 보존을 위해 확장 마이그레이션 `003_building_display_adjustments.sql`이 필요하다.
기존 컬럼과 API 필드를 유지하며 선택적 보정값만 추가한다. 로컬 DB에서 먼저 다음을 실행한다.

```bash
./scripts/asset.sh dev install
./scripts/asset.sh dev setup
./scripts/asset.sh dev check
./scripts/asset.sh dev start
```

API 시작 시 관리자 권한으로 스키마를 자동 변경하지 않는다. 이 변경은 로컬 기동 경로만 대상으로 하며
AWS 배포·리소스·운영 비용에는 변화가 없다. 서버 코드를 되돌릴 때 추가 컬럼은 유지할 수 있지만,
구버전 원장 출력기는 표시 크기 보정값을 보존하지 못하므로 보정값을 사용하는 동안 되돌리지 않는다.

격리 PostgreSQL 검증은 `ASSET_TEST_DATABASE_PORT`와 `ASSET_TEST_PASSWORD_FILE`을 지정하고
`python -m unittest asset_service.test_ledger_sync asset_service.test_api`로 실행한다.
테스트 DB의 사용자 이름은 `asset_test_owner`여야 하며 운영 DB에는 실행하지 않는다.
전투필드 HTTP 통합 테스트에는 `ASSET_TEST_GAME_SERVER_ROOT`, `ASSET_TEST_WORKFLOW_ROOT`, `ASSET_TEST_LEDGER_SOURCE_ROOT`, `ASSET_TEST_SEED_FILE`이 모두 필요하다. 시드 왕복 검사에서 워크플로 출력까지 확인하려면 워크플로와 에셋 원본 경로를 함께 지정한다.

### 건물 공용 속성

개발 에셋 서비스는 인증된 `/internal/v1/content/building-lifecycle-capabilities`에서 건물 등록·폐기 지원을 알리고, 건물 생명주기 API에서 콘텐츠 세대와 요청 ID를 확인한다. 같은 요청은 기존 응답을 반환하고 다른 입력의 요청 ID 재사용과 오래된 세대는 거부한다. 빌보드 ID 충돌과 사용 중인 도시 맵 건물의 폐기를 차단하며 공용 결계탑은 등록·폐기하지 않는다. 등록·폐기 API는 건물 공용 속성과 콘텐츠 세대만 변경하며 이미지 파일·에셋 등록부는 워크플로가 별도로 처리한다. 두 단계 사이 장애 시 원본과 DB 상태를 확인해야 한다.

격리 PostgreSQL과 로컬 HTTP API에서 워크플로의 등록·폐기 응답이 각각 유실된 상황을 모의하고 같은 입력과 요청 ID로 복구하여 이미지 보존, 등록부 폐기 표시, DB 접수 기록을 확인했다. 이 시험은 운영 DB와 소비자 잠금 갱신을 검증하지 않는다.

같은 격리 환경에서 Hermes의 건물 앵커 검토·저장, 중복 접수 확인 및 저장 후 이전 콘텐츠 세대 거부를 실제 관리 게이트웨이와 콘텐츠 HTTP API로 검증했다. 게임 화면 렌더링과 운영 원장 반영을 확인한 것은 아니다.

인증된 `GET /internal/v1/content/buildings/{asset_id}/properties`는 DB의 앵커·크기 보정과 콘텐츠 세대를 반환한다. `POST /internal/v1/content/buildings/{asset_id}/anchor`는 `requestId`, `expectedGeneration`, `expected`, `properties`로 조건부 저장한다. 이전 값이나 세대 충돌은 거절하며 같은 요청 ID는 같은 결과를 반환한다. 앵커만 보내면 기존 크기 보정을 유지한다.

`004_ward_tower_properties.sql`은 `ward-tower-v1`의 기존 표시 기준을 등록하며 이미 편집한 값을 덮어쓰지 않는다. 변경은 기존 DB 스냅샷·에셋 원장 동기화로 보존한다. 이 API는 기존 인증·내부 접근 제한을 유지하며 외부 공개 배포를 추가하지 않는다.

건물 표시 속성은 선택적으로 `shadowShape`(circle/rectangle), `shadowOffsetColumn`·`shadowOffsetRow`(-4~4타일), `shadowScaleX`·`shadowScaleY`(0.1~4배)를 함께 저장한다. 위치는 점유 영역 중심 기준이며 크기는 점유 길이 대비 배율이다. 기존 JSONB 표시 속성에 보관하므로 추가 DB 열이나 마이그레이션은 필요 없다. 그림자 필드를 생략하는 이전 클라이언트는 저장된 그림자 값을 보존한다.

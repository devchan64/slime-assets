# 에셋 서비스 소스 읽기

처음 실행할 때는 [개발 DB와 API](../README.md#개발-db와-api)를 따른다. 코드를 변경하기 전에는 아래에서 **수정하려는 동작**을 고르고 호출부와 실패 시 남는 상태를 함께 확인한다. 원본을 편집할 때는 [DB 상태별 편집 절차](README.md#에이전트의-에셋-편집)가 먼저다.

## 어떤 원장을 읽는가

[실행기](../scripts/asset.sh)는 DB 권한을 확인한 뒤 [run_local_ledger_sync](ledger_sync.py)를 호출한다. 상태 조회는 동기화하지 않는다. 시작과 사전 검사는 [synchronize_table_startup](ledger_startup.py)의 결과로 갈린다.

| 조건 | 처리 | 실패·재시도 기준 |
|---|---|---|
| Git과 DB에 원장 이력이 없고 파일 원장과 발행 대기도 없음 | 함수가 `None`을 반환하면 기존 시드 경로인 `synchronize_ledger_bundle` 실행 | 맵 배치 변경 후 빌보드 폐기 가능 여부와 전투필드를 검증한다. 최종 원본 확인에 실패하면 호출자가 전체 트랜잭션을 롤백한다. |
| Git과 DB에 발행 이력이 없고 원장 디렉터리가 없지만 DB에 발행 대기가 남음 | `pending` 반환 | 기존 시드 적재를 건너뛴다. DB 대기 항목과 발행 로그를 확인한다. |
| 기존 테이블 원장이 사라짐 | 삭제 충돌로 중단 | Git 기준과 로컬 작업을 확인한 뒤 복구한다. 기존 시드로 자동 대체하지 않는다. |
| 발행 대기와 전환 기록이 일치함 | `recovering` 반환 | 다음 발행에서 전환 기록과 DB 기준을 대조한다. |
| DB 발행 해시와 일치하는 미커밋 자동 출력 | `localOutput` 반환 | 로컬 출력을 유지한다. 검사 모드에서는 원본까지 확인한다. |
| 커밋 또는 작업 트리의 테이블 원장 복원·병합 | [import_committed_ledger](ledger_import.py)가 잠금 안에서 공통 기준과 변경 행을 비교하고 결과를 검증 | 동일 행의 서로 다른 변경은 충돌이다. 검사 모드는 변경 유무와 관계없이 기준 기록까지 롤백한다. |

[응답 타입](ledger_results.py)은 기존 JSON 키를 유지한다. `pending` 하나만 보고 처리 경로를 추측하면 안 된다.

- `WaitingForPublication`과 `LocalPublicationState`의 `pending`은 DB 발행 대기 여부다. `recovering` 응답에는 이 필드가 없다.
- `CompletedLedgerImport`의 `pending`은 발행할 테이블 이름 목록이다. `checkOnly`가 참이면 검사 후 롤백한 결과다.
- dev 종료 시 `PartialLedgerPublication`의 `excluded`는 충돌로 제외한 파일 목록이고 `pending`은 대기로 유지한 테이블 목록이다. 재시도 전에 제외 파일의 변경을 확인한다.
- HTTP 상태 조회의 최상위 `pending`은 소비 파일 전달 대기다. 테이블 발행 대기 건수는 `tableLedger.pending_transactions`에서 확인한다.

`dev check`만으로 대기 중인 발행이 완료되지는 않는다. [워커](ledger_worker.py)는 등록 잠금 안에서 시트를 접수한 뒤 [테이블 발행](ledger_publisher.py)을 시도한다. 시트 접수가 먼저 커밋될 수 있으므로 발행이 중단되면 [복원과 충돌 처리](README.md#복원과-충돌-처리)에 따라 대기 상태부터 확인한다.

### 조회와 검증을 구분하는 방법

[run_local_ledger_sync](ledger_sync.py)의 `--status` 분기는 테이블 상태와 스프라이트 전달 파일 유무(`spritePending`)를 출력한다. 이 값만으로 발행 성공 여부를 판단할 수 없다. `--check`를 함께 주어도 상태 조회가 먼저 끝나므로 반영 검증은 별도로 실행한다.

파일 묶음 반영 경로에서 `--check`는 쓰기 검증 후 롤백한다. `PendingLedgerEdits`가 발생하면 연결을 벗어나 잠금을 해제한 뒤 처리한다. 검사 모드는 실패로 종료한다. 일반 기동에서 `--interactive-start`로 기존 DB 사용을 선택하면 파일 변경은 적용되지 않는다. [동기화 테스트](test_ledger_sync.py)에서 미발행 편집 차단과 앞선 쓰기의 롤백을 함께 확인한다.

## 시작 전 오류를 구분하는 순서

1. [공통 환경 파일 해석기](../scripts/asset_environment.sh)가 셸보다 파일 값을 우선한다. [등록 CLI와 보조 워커](local_environment.py)도 같은 규칙을 따른다. `dev start`와 `--start-db`는 기존 서버 조회 전에 DB 주소가 `127.0.0.1:25432`인지 확인한다. 별도 로컬 포트의 DB가 이미 실행 중이면 `service start`를 사용한다.
2. [실행기 설정 검사](../scripts/check_asset_settings.py)는 DB 연결 전에 로컬 실행 조건과 비밀 파일, 인증 모드, 전달 포트와 API 포트를 확인한다. 설정을 수정한 뒤 `./scripts/asset.sh dev check`로 다시 확인한다. 이 검사는 서버를 띄우거나 게이트웨이 응답을 확인하지 않는다.
3. 포트가 점유됐지만 상태 응답을 확인하지 못했다면 실행기는 코드 1로 종료한다. 기존 프로세스 조회와 종료 요청은 하지 않는다. 설정과 서버 로그를 확인한다. 상태 응답만으로 종료 대상을 결정하지 않는다.
4. 시작 후 전달 상태가 `retry`라면 [소비 파일 전달 워커](README.md#소비-파일-전달-워커)를 확인한다. 공용 속성이나 배치 변경 후 [빌보드 검증](../assets/billboards/README.md#갱신검증)을 진행한다.

## 등록 거절과 발행 실패 구분

[등록 CLI](registration_store.py)는 입력 또는 DB 검증이 거절된 경우에만 종료 코드 3을 반환한다. 커밋 후 파일 발행이 실패했다면 DB에 이미 반영됐을 수 있다. 원본이나 복구 표식을 삭제하지 말고 [복원과 충돌 처리](README.md#복원과-충돌-처리)에 따라 발행 상태와 원장 행을 대조한다.

## 수정할 코드와 선별 검사

아래 검사 이름은 저장소 루트에서 `python -m unittest asset_service.<검사 이름> -v`로 실행한다. DB 표시가 있는 검사는 반드시 [격리 통합 검사](../database/README.md#격리-통합-검사) 환경에서 실행한다. 테스트는 스키마와 권한 그룹을 초기화한다.

| 작업 | 먼저 읽을 코드 | 검사 이름 | DB |
|---|---|---|---|
| Compose 대상과 상태 조회 실패 | [실행기](../scripts/asset.sh) | `test_asset_launcher` | 불필요 |
| DB 설정 우선순위와 잘못된 파일 | [설정 읽기](local_environment.py) | `test_local_environment` | 불필요 |
| 등록 거절과 커밋 후 오류 | [등록 저장](registration_store.py) | `test_registration_store` | 불필요 |
| 임시 서버 기동 실패 | [HTTP 검사 서버](integration_servers.py) | `test_integration_servers` | 불필요 |
| API 경로 누락과 중복 | [지원 경로](README.md#현재-지원하는-기존-경로) | `test_api_documentation` | 불필요 |
| 사전 검사와 기동 조건 일치 | [설정 검사](../scripts/check_asset_settings.py) | `test_preflight_settings` | 불필요 |
| 포트 점유와 인증 실패 구분 | [포트 확인](../scripts/probe_asset_server.py), [서버 식별](../scripts/stop_asset_server.py) | `test_startup_guards` | 불필요 |
| 동료 프로필과 시트 연결 | [접수와 바인딩](sprite_inbox.py) | `test_companion_sprite_delivery` | 불필요 |
| 스프라이트 행과 DB 열 순서 | [열 이름](sprite_row_columns.py), [원장 레이아웃](table_ledger.py) | `test_sprite_row_columns` | 불필요 |
| 팔레트 버전과 이전 이미지 경로 | [팔레트](map_palettes.py), [이미지 검증](ledger_import.py) | `test_reference_resolution` | 불필요 |
| 별도 프로세스의 검사 생략 방지 | [검사 실행 코드](integration_cases/__init__.py) | `test_integration_programs` | 불필요 |
| 등록 경로와 이미지 원본 | [등록부 조합](registrations.py), [무결성](registration_integrity.py) | `test_registration_reader` | 불필요 |
| 맵 배치와 격자 복원 | [맵 원장](map_ledger.py), [문서 분해](content_map_documents.py) | `test_map_ledger` | 불필요 |
| 세대 잠금과 요청 재전송 | [편집 영수증](edit_receipts.py), [빌보드](content_asset_store.py), [건물](building_editor_store.py) | `test_edit_receipts` | 불필요 |
| 초기 적재와 편집 HTTP 계약 | [API](api.py), [맵 시드](content_map_seed.py), [빌보드 시드](content_asset_seed.py) | `test_api.AssetServiceApiTests` | 필요 |
| 테이블 원장 검사와 복원 실패 | [시작 분기](ledger_startup.py), [병합](ledger_import.py) | `test_table_ledger.TableLedgerTests.test_startup_check_and_failed_import_preserve_database` | 필요 |
| 기존 파일 시드 호환성 | [시드 동기화](ledger_sync.py) | `test_ledger_sync.LedgerStartupSyncTests` | 필요 |

## 테스트를 추가할 때

교량 편집과 복원은 [terrain_bridges.py](terrain_bridges.py)에서 직선 여부와 양 끝의 경계를 확인한 뒤 엔진으로 셀을 나열한다. 긴 구간을 만들기 전에 범위를 검사해야 한다. 고도표 형식과 교량 중복은 에셋 서비스에서 검사한다. 교량 경로를 수정하면 저장소 루트에서 `python -m unittest asset_service.test_engine_distribution asset_service.test_terrain_bridges asset_service.test_map_ledger`로 설치본과 상판 판정을 확인한다.

저장소 루트에서 테스트 전용 가상환경을 활성화하고 [실행 준비](README.md#실행-준비)의 테스트 설치 절차를 따른다. 설치 전에는 엔진 경로와 체크섬을, 설치 후에는 배포본과 설치된 소스를 대조한다. API 테스트의 실행 경로와 DB 준비는 [test_api.py](test_api.py)에 있다. 새 사례는 [빌보드](api_billboard_cases.py), [맵·건물](api_map_cases.py), [효과](api_effect_cases.py), [스냅샷·발행](api_delivery_cases.py), [워크플로 연계](api_workflow_cases.py) 중 해당 클래스에 추가한다. 다른 모듈의 TestCase를 최상위 이름으로 가져오면 unittest가 같은 검사를 다시 수집하므로 모듈을 가져와 참조한다.

최초 적재를 직접 검사할 때는 [`@requires_empty_catalog`](api_test_fixtures.py)를 테스트 메서드에 붙인다. 공통 `setUp`의 마이그레이션과 인증 준비는 유지하고 예제 빌보드만 생략한다. 테스트 본문에서 스키마를 다시 초기화하지 않는다. 임시 HTTP 주소는 [서버 컨텍스트 관리자](integration_servers.py)의 `with` 블록 안에서만 사용한다.

격리 DB와 테스트 의존성을 갖춘 Docker 작업에서 저장소 루트 기준으로 `ASSET_TEST_LEDGER_SOURCE_ROOT="$PWD" python -m unittest discover -v`를 실행하면 전체 원장 복제·재발행도 검사한다. [외부 환경이 필요한 검사](README.md#검증-경계)는 해당 경로와 시드가 필요하다. 결과를 인계할 때는 중복 테스트 ID와 건너뛴 이유를 확인한다.

### 선택 검사에 필요한 입력

- `ASSET_TEST_WORKFLOW_ROOT`는 워크플로 저장소다. 워크플로 하위 프로세스는 기본으로 그 안의 `.venv/bin/python`을 사용한다. 전투필드 검사의 기본값은 현재 검사를 실행하는 Python이다. 두 경우 모두 `ASSET_TEST_WORKFLOW_PYTHON`으로 바꿀 수 있다. 영수증 조회는 워크플로의 `.local/hermes-mcp/bin/python`을 사용하며, `bwrap`이 설치된 경우 네임스페이스 생성 권한이 필요하다.
- `ASSET_TEST_SEED_FILE`은 시드 묶음 JSON의 절대 경로다. `ASSET_TEST_LEDGER_SOURCE_ROOT`는 복제할 에셋 저장소의 절대 경로다. 실제 맵 편집과 출력까지 확인하려면 두 값과 워크플로 경로를 함께 지정한다.
- 전투필드 HTTP 검사는 위 세 경로와 `ASSET_TEST_GAME_SERVER_ROOT`가 필요하다. 기존 백엔드 웨이포인트 HTTP 검사는 워크플로 경로와 `ASSET_TEST_LEGACY_BACKEND_ROOT`가 필요하다. 두 서버 검사는 각각 지정된 저장소의 `app.content_internal_api`를 가져올 수 있어야 한다.

### 현재 원장으로 시드 왕복 검사 실행

[격리 DB 설정](../database/README.md#격리-통합-검사)을 마친 뒤 에셋 저장소 루트에서 실행한다. [원장 판독기](ledger_source.py)가 현재 작업 트리를 읽는다. 아래 명령은 임시 디렉터리에 시드를 만들고 검사 프로세스가 끝나면 삭제한다. 워크플로 출력까지 검사할 때는 앞에서 설명한 워크플로와 원본 경로를 먼저 설정한다.

```bash
python - <<'PYTHON'
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from asset_service.ledger_source import AssetLedgerSource

with tempfile.TemporaryDirectory() as temporary_seed_directory:
    current_seed_path = Path(temporary_seed_directory).resolve() / 'seed.json'
    current_seed_bundle = AssetLedgerSource(Path.cwd()).build_ledger_bundle()
    current_seed_path.write_text(json.dumps(current_seed_bundle, ensure_ascii=False), encoding='utf-8')
    subprocess.run(
        [sys.executable, '-m', 'unittest', '-v',
         'asset_service.test_api.AssetServiceApiTests.test_current_ledger_seed_export_roundtrip'],
        env=dict(os.environ, ASSET_TEST_SEED_FILE=str(current_seed_path)),
        check=True,
    )
PYTHON
```

[맵 저장](integration_cases/save_map_changes.py)과 [재시작 복구](integration_cases/recover_map_changes.py)는 같은 임시 원장을 이어서 사용한다. `asset_service.test_api.AssetServiceApiTests.test_public_map_editor_save_with_automatic_ledger`로 두 단계를 함께 실행한다. 하위 프로세스에서 단언문을 실행해야 하므로 `PYTHONOPTIMIZE`는 설정하지 않는다. [전투필드 발행](integration_cases/publish_battlefield_changes.py)과 [MCP 영수증 조회](integration_cases/check_map_receipt.py)에도 같은 조건이 적용된다.

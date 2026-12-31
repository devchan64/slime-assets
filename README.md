# SLIME 공개 에셋

문서 버전: main

게임에서 채택한 맵·이미지·음원 원본과 출처, 버전, SHA-256을 관리한다. 공개 클라이언트를 실행하려면 이 저장소를 `slime-frontend`와 같은 상위 디렉터리에 둔다. 파일을 읽는 데 DB나 관리 API는 필요 없다.

에이전트가 등록 정보를 바꿀 때는 [DB 상태별 편집과 재시작 복구](asset_service/README.md#에이전트의-에셋-편집)를 먼저 확인한다.

## 시작 경로 선택

공개 플레이는 이 폴더를 프론트엔드 옆에 두면 된다. 편집 담당자는 [개발 DB와 API](#개발-db와-api) 절차로 최초 설치와 검사를 진행한다. 워크스페이스 `slime.sh`의 asset-db는 PostgreSQL(25432), assets는 API(8791)와 전달 워커다. TUI에서 시작했다면 assets를 먼저 종료하고 발행 로그를 확인한 뒤 asset-db를 종료한다.

소스 수정은 [에셋 서비스 소스 읽기](asset_service/ONBOARDING.md)에서 시작한다. 원장 선택 기준과 작업별 선별 검사, 격리 DB가 필요한 경로를 정리했다.

## 공개 전장 미리보기

[공개 정원과 계단 전장](assets/samples/community-battlefield-main.yaml)은 [에셋 등록부](ledger/catalog/samples.yaml)의 `sample.community-battlefield`로 관리한다. `surface`에는 공통 격자·높이·경사·차단 칸을, `map`에는 정원의 시작점과 연결을, `field`에는 전장 지면과 진영별 시작점을 둔다. 공식 조우 목록에는 넣지 않는다. 등록 내용 변경 시 프론트의 `src/dev/community-battlefield.json`에서 `terrainRef`의 버전과 SHA-256도 대조한다.

## 원장 확인

Python 3과 LibYAML을 지원하는 PyYAML로 저장소 루트에서 실행한다.

```bash
python3 -m venv .local/venvs/catalog
.local/venvs/catalog/bin/python -m pip install PyYAML==6.0.3
.local/venvs/catalog/bin/python -m asset_service.registrations . > /dev/null
```

마지막 명령은 [매니페스트](ledger/manifest.yaml)의 세대와 `tables.asset_registrations`에 연결된 소유자별 YAML을 검사하고 등록 목록을 조합한다. 종료 코드 0이면 등록 정보를 읽을 수 있다. 실제 파일과 소비자 잠금의 일치는 소비자 빌드에서 별도로 검사한다.

### 건물·빌보드 중복 원본과 이력

- 동일한 확정 PNG는 `v1` 경로에서 읽는다. 폐기된 건물 등록의 `path`는 당시 경로다. `source.canonical_path`가 있으면 해당 경로의 현행 등록과 해시·규격을 대조한다. 클라이언트 잠금은 현행 경로만 사용한다.
- 빌보드의 `source.previous_image_path`는 등록이 끝난 이전 이미지 경로다. 원장 검사에서는 미등록 상태의 과거 v2 이미지와 현행 v1의 SHA-256과 크기가 모두 일치할 때만 v1을 함께 사용한다. 이전 이미지 버전과 팔레트 기록은 유지한다.
- 이력을 복구할 때는 이전 경로를 정리하기 직전 커밋에서 원본을 읽고 당시 해시와 대조한다. 현행본을 교체할 때는 과거 버전이 참조하는 원본을 먼저 복구하고 연결 정보를 정리한다.

### 배경음악·UI·배경·지형 타일의 현행 원본

과거 일괄 정리에서 확정한 파일과 활성 등록에는 `v1`이 남아 있다. 신규 채택과 재채택은 [등록 원칙](#등록-원칙)을 따른다. 기존 원본은 각 분류의 `history/` 아래에 당시 디렉터리 구조로 보관한다. 이전 등록은 관리 ID·버전·출처·해시를 유지하고 `source.original_path`에 이전 경로를 기록한다. `source.lifecycle_status`가 `retired`인 행은 게임용 목록에서 제외한다.

- 음악은 [맵별 재생 목록](assets/audio/map-bgm.yaml), 월드맵은 [썸네일 목록](assets/ui/world-map/thumbnails.yaml)에서 경로·버전·해시를 함께 확인한다.
- 지형 타일의 기존 관리 ID와 맵의 텍스처 키에는 이전 번호가 남을 수 있다. 파일 이름은 등록 경로와 소비자 잠금의 `source_path`를 따른다.
- 여행 허가증의 과거 `image.ui.bag.traveler-permit` v1과 v2는 모두 보존한다. 채택된 그림은 `image.ui.bag.traveler-permit-v1` v1에 등록했다.

### 등록 경로 밖의 보존 자료

등록 목록에 없는 파일을 정리하기 전에 불변 이미지 원장과 이전 커밋을 확인한다. `python -m unittest asset_service.test_preserved_sources`는 아래 원본의 보존 상태를 검사한다. 기준 해시는 현재 파일로 다시 만들지 않는다.

| 자료 | 보존 근거 |
|---|---|
| Grove·Iseulon·Meadow의 이전 음원 6개와 Grainstead·Saltford의 이전 썸네일 2개 | `855a043d`에서 이관했다. `4b4e6329`의 경로에서 읽은 원본과 바이트가 같다. 이전 경로는 현재 경로에서 `history/`를 뺀 값이다. |
| 과수원 어린 나무, 가람 대기, 슬라임 대기 이미지 3개 | `image_versions`의 경로와 SHA-256으로 확인한다. 같은 바이트를 쓰는 다른 경로가 있어도 이력 참조를 보존한다. |
| [이펙트 이력](assets/sprites/effects/history/phase5.json) | `fa91f6af`에서 분리한 3행이다. `215ed152`의 `ledger/effect_assets.yaml`에서 같은 ID의 행과 대조한다. |

빌보드 색인과 분류별 카탈로그, 문서, 라이선스, 빈 디렉터리를 유지하는 `.gitkeep`은 등록 원본과 별도로 관리한다.

## 필드와 전투 인물 키

필드, 전투판, 확대 전투 액션, 관전 화면과 워크플로 미리보기는 같은 인물별 비율을 사용한다. 각 화면에서 가람의 기준 신장에 비율을 한 번 적용한다. 공격자와 피격자 모두 같은 기준으로 계산한다.

[캐릭터별 원장](ledger/actors/)의 `sprite_profiles.height_percent`가 인물별 키 비율의 단일 원본이다. 가람은 [기본 플레이어](ledger/actors/player-garam.yaml)의 100%이며 필드에서 160cm가 카메라 확대 전 80px에 대응한다. [다미](ledger/actors/companion-dami.yaml)의 110%는 176cm, 88px다. 비율은 양의 정수이며 미지정(`null`)이면 기존 기본 신장이나 몬스터 체급을 유지한다. 동작의 원본 신체 높이와 발 앵커는 그대로 둔다. 각 동작의 배율은 화면상 신장을 해당 동작의 기준 신체 높이로 나누어 구한다.

### 키 변경과 선등록

DB에 `012_actor_height_percent.sql`까지 적용하고 작업 원장과 DB 세대를 맞춘 뒤 [에셋 서비스](asset_service/README.md)의 개발용 쓰기 계정 환경에서 실행한다. 다음 명령은 예시이며 실제 원장을 갱신한다.

```bash
python -m asset_service.actor_height dami 115 --expected 110
python -m asset_service.actor_height guest_example 105 --new-companion '예시 동료'
```

- 기존 인물은 현재 비율을 `--expected`로 전달한다. 미지정 상태에서는 `--expected null`을 쓴다. 값이 달라졌으면 최신 원장을 다시 확인한다.
- 신규 동료는 시트 없이 프로필부터 만들 수 있다. 이후 첫 대기 시트를 기존 프로필에 연결하면 키가 유지된다. 시트부터 새로 등록하는 동료의 초기 비율은 100%다.
- 발행 후 캐릭터 파일과 `ledger/manifest.yaml`을 확인한다. 비교 시트를 다시 만들고 프론트엔드에서 `npm run prepare:sprite-assets`와 `npm run check:sprite-assets`를 실행해 `actor-ledger.lock.yaml`을 갱신·검증한다. 워크플로 전투 렌더러도 다시 빌드·설치한다.
- 통합 키 파일 `field-heights-v1.yaml`과 `field-heights-v2.yaml`은 삭제했다. [캐릭터 카탈로그](ledger/catalog/characters.yaml)에 두 버전을 `retired`로 기록하고 원래 경로와 SHA-256을 보존한다. 환산 cm·px나 개별 비율을 다른 설정에 복사하지 않는다.
- 이전 값을 대조할 때는 카탈로그의 `source.archive_commit`과 `source.original_path`로 Git 이력을 조회한다. 예를 들어 `git show 7c7e7fc94b5bb7f75b1bc20cfc112a1ff06c40cc:assets/characters/field-heights-v2.yaml`로 이관 전 36명의 값을 확인할 수 있다.

## 원본과 소비자

| 경로 | 관리 대상 |
| --- | --- |
| `ledger/` | 캐릭터별 원장, 공용 테이블, 분류별 카탈로그와 매니페스트 |
| `assets/maps/` | 도시 배치, 필드 타일, 이동 연결, 지형, 시작점과 이름 |
| `assets/characters/`, `assets/sprites/` | 캐릭터, 몬스터, 효과와 재생 정보 |
| `assets/tiles/`, `assets/buildings/`, `assets/billboards/` | 지형 타일, 건물 스프라이트와 [빌보드](assets/billboards/README.md) |
| `assets/backgrounds/`, `assets/ui/`, `assets/story/` | 배경, 웹 UI, 초상화와 [스토리 삽화](assets/story/illustrations/README.md) |
| `assets/audio/` | 배포용 음원과 [맵 BGM 목록](assets/audio/map-bgm.yaml) |

`slime-workflow`에서 제작·검수한 후보 중 명시적으로 채택한 파일만 등록한다. 원본을 변경하면 해당 원장과 매니페스트를 갱신하고 소비자가 채택한 버전과 해시를 함께 검증한다.

- `slime-frontend`는 개발·빌드 시 인접 원본을 읽고 `map-assets.lock.yaml`, `sprite-assets.lock.yaml`, `ui-assets.lock.yaml` 등을 검증한다. 배포 시 브라우저는 번들에 포함된 에셋과 서버 API를 사용한다.
- 공식 서버와 맵 편집기는 `assets/maps/` 원본을 소비자의 `map-data.lock.yaml`과 대조한다. 공개 커뮤니티 서버는 자체 `config/`의 샘플 월드를 사용한다.

## 등록 원칙

- 사용자가 채택한 에셋만 등록한다. 실험 결과나 후보는 자동 등록하지 않는다.
- 신규 채택본은 `main`, 리비전은 `rYY.1`, `rYY.2` 순으로 표기한다. 기존 채택본은 검수 중에는 유지하고 수정 저장하거나 재채택하면 `main`으로 전환한다. 참조 경로와 소비자 잠금 해시를 함께 갱신한다. 새 리비전은 같은 자료의 올해 최대 순번에서 이어간다. 기존 관리 ID를 유지한다. 불변 등록부에서 변경된 바이트에 필요한 등록 버전은 별도로 관리한다.
- 확정 애니메이션의 내부 `version`은 등록 버전(`main` 또는 기존 `v1`)과 일치시킨다. 프레임 속도는 `fps`와 재생 시간으로 관리한다. 웨이포인트의 이전 등록은 `source.previousRegistrations`에서 확인하고 `source.previousAnimationData`를 `effect_bytes`로 직렬화해 당시 SHA-256과 대조한다.
- 동료·몬스터 시트를 재채택하면 새 등록 항목과 애니메이션 JSON의 채택본 버전을 `main`으로 맞춘다. 기존 불변 등록과 충돌하면 먼저 원본과 이력을 보존하고 전환 경로를 확인한다. 등록 출처와 시트 출처의 `sheetHistoryId`는 JSON의 `historyId`와 같아야 한다. 이 값으로 이미지 이력 `<채택본>-edit-작업ID`와 시트 이력 `<채택본>.edit-작업ID`를 조회한다. 기존 이력은 다시 쓰지 않는다. 이력 ID가 없는 기존 시트는 저장된 버전과 해시로 검증한다.
- 파일과 출처·해시·제작 도구를 함께 관리한다. 자체 제작 에셋에는 저장소 기본 라이선스를 적용한다.
- 내부 프롬프트·개인 경로·인증정보·비공개 기획 및 설계 자료는 포함하지 않는다.
- 공개 저장소라는 사실은 개별 에셋의 사용 허가를 뜻하지 않는다. 재사용 조건은 에셋별 라이선스 정보를 따른다.

## 개발 DB와 API

에셋 DB의 독립 실행 구성은 [DB 실행 안내](database/README.md)를 따른다. 개발 API는 DB 커밋을 감지해 [캐릭터별 원장과 공용 테이블](asset_service/README.md#자동-원장과-git-동기화)을 갱신한다.

[개발 에셋 API](asset_service/README.md)는 조회·빌보드 속성 편집·원장 전달부터 독립 구현했다. 미지원 명령과 실제 전환 여부는 해당 안내를 따른다.

`scripts/asset.sh`에서 의존성 설치, 로컬 DB 준비, 검사와 API 실행을 관리한다.

Linux에서 Bash, Python 3.10 이상의 venv·pip, Docker Compose와 flock을 준비한다. 최초 설치에는 아래 dev 명령을 순서대로 사용한다. `dev setup`은 기본 설정이 없으면 예제에서 `.local/asset-service.env`를 만들고 DB를 기동한다. 별도로 DB를 미리 생성할 필요가 없다. `dev start`는 준비된 DB를 시작하며 `service start`는 기본적으로 이미 실행 중인 로컬 DB에 연결한다. 운영 배포용 명령은 제공하지 않는다.

```bash
./scripts/asset.sh --help
./scripts/asset.sh help dev setup
./scripts/asset.sh dev install
./scripts/asset.sh dev setup
./scripts/asset.sh dev check
# 통합 환경에서는 먼저 slime-workflow의 연결 파일을 준비하고 gateway를 시작한다.
./scripts/asset.sh dev start
```

`dev check`와 시작 전 동기화는 Git HEAD의 `ledger/manifest.yaml`을 확인한다. 소스 압축만 푼 디렉터리에서는 Git 검사가 실패한다. `git rev-parse --verify HEAD`로 확인한다. 게이트웨이의 연결 파일에서 serviceOrigin은 `http://127.0.0.1:8791`, assetRoot는 이 저장소의 절대 경로로 지정한다. 최초 전달 후 아래 출력의 state가 waiting이고 lastSuccessAt이 있어야 한다. API가 응답해도 retry이면 lastError를 확인한다.

```bash
curl -fsS http://127.0.0.1:8791/internal/v1/content/status | python3 -c 'import json,sys; print(json.load(sys.stdin)["consumerDelivery"])'
```

`setup`은 로컬 DB·계정 생성과 마이그레이션을 수행한다. `start`는 원장을 DB에 동기화한 후 API와 [소비 파일 전달 워커](asset_service/README.md#소비-파일-전달-워커)를 함께 실행한다. 전달에는 로컬 관리 게이트웨이가 필요하다. `check`는 동기화를 검사하고 DB 변경을 롤백한다. DB 상태는 `docker compose -f docker-compose.database.yml ps`로 확인한다. DB가 정지된 경우 `./scripts/asset.sh dev check --start-db`로 기동과 검사를 함께 진행한다. 실패하면 `.local/logs/asset-service/`의 해당 실행 로그를 확인한다. 상세 설정과 실행 방법은 [개발 에셋 API 안내](asset_service/README.md)를 따른다.

## 타일과 음악

건물은 `assets/buildings/`에 완성형 스프라이트로 등록한다. 벽·문·창문·지붕을 조립하는 건물 타일은 사용하지 않는다. 맵 배경 이미지는 반복 배치하는 지형 타일과 구분해 `assets/backgrounds/`에서 관리한다.

현행 BGM은 `assets/audio/bgm/<맵 ID>/`에 둔다. 등록 버전은 재생 목록과 등록부에서 `v1`, `v2`처럼 관리하고 채택 상태는 파일명의 `main`으로 표시한다. 원곡은 `<맵 ID>-vocal-main.mp3`, 반주는 `<맵 ID>-instrumental-main.mp3`로 저장한다. 반주 전용 맵에는 반주 파일만 둔다. 교체 전 음원은 `assets/audio/history/bgm/`에 보존하고 기존 관리 ID와 과거 경로를 유지한다.

각 맵의 `generation.yaml`은 현재 채택한 음원의 생성 기록이다. 최상위 `title`에 원곡과 반주가 공유하는 한국어 곡명을 적는다. 원곡과 반주의 MP3 ID3 제목(TIT2)은 최상위 `title`과 일치시킨다. 기존 `tracks`의 개별 제목은 제작 당시 기록으로 보존한다. 교체할 때 등록부와 생성 작업의 최종 시도를 대조해 함께 갱신한다. `source.revision`은 생성 후보 번호이고 `tracks`의 `version`은 등록 버전이다. 생성 요청이나 종료 기록을 확인할 수 없는 항목은 생략한다. 내부 프롬프트와 가사, 로그는 포함하지 않는다. 재생 경로와 해시는 `map-bgm.yaml`과 등록부를 기준으로 검증한다.

신규 승인 음악은 `assets/audio/`에 배포용 320kbps MP3만 보관한다. 원장에 버전·출처·해시를 기록하고 생성 WAV는 워크플로 생성 이력에 보존한다. `map-bgm.yaml`의 스키마 2는 맵별 `instrumental`·`vocal` 버전을 구분한다. 프론트엔드에서 해시를 검증해 MP3를 번들링하고 재생한다.

## 이용 조건

프로젝트가 권리를 보유한 에셋의 기본 조건은 [SLIME 비영리 에셋 라이선스 1.0](LICENSE)이다. 수정 에셋을 배포하거나 게임으로 제공할 때는 해당 버전의 편집 가능한 원본을 게시한다. 사용할 파일의 개별 고지와 등록부에 기록된 원본 출처를 함께 확인한다.

브랜드 아이콘 원본과 웹 배포용 저작자 표시는 [에셋 라이선스의 웹 클라이언트 에셋별 고지 부록](LICENSE)에 있다.

## AI 생성 에셋 이용

AI로 생성한 이미지·모션·음원을 게임에 포함하거나 재배포하는 사용자는 해당 에셋의 출처와 고지를 확인하고, 제작에 사용된 모델 또는 생성 서비스의 조건 중 생성물에 적용되는 조항을 직접 확인하고 준수해야 한다. 모델 가중치도 함께 배포할 경우에는 각 모델 버전의 가중치 재배포 조건을 별도로 확인한다.

"""에셋 저장소 루트 기준 로컬 경로와 편집기·발행기가 공유하는 파일 이름."""

ASSET_ENVIRONMENT_PATH = '.local/asset-service.env'
LEDGER_LOCK_DIRECTORY = '.local/content-ledger'
TABLE_EXPORT_LOCK = 'table-export.lock'
PUBLICATION_TRANSITION_FILE = 'publish-transition.json'
DELIVERY_RECEIPT_PATH = f'{LEDGER_LOCK_DIRECTORY}/synced.yaml'

# 워크플로 편집기와 잠금 순서를 맞춰 시트와 등록부의 동시 편집을 막는다.
REGISTRATION_LOCK_ORDER = ('sprite-asset-update.lock', 'registration.lock')
SPRITE_READY_FILE = 'sprite-ready.json'
SPRITE_DELIVERY_PATH = f'{LEDGER_LOCK_DIRECTORY}/{SPRITE_READY_FILE}'
# 접수는 준비 완료 파일만 읽는다. 이관은 편집 중인 파일도 없어야 시작할 수 있다.
PENDING_SPRITE_FILES = (SPRITE_READY_FILE, 'sprite-update-pending.json')

"""워크플로 저장소에서 별도 Python 프로세스로 실행하는 통합 검사."""

import os
import uuid
from pathlib import Path

import yaml
from workflow.domains.map_assets.database_client import execute_content_api_request
from workflow.domains.map_assets.database_snapshot import execute_content_snapshot_cycle
from workflow.domains.map_assets.map_ledger_save import save_published_map_changes

root = Path(os.environ['SLIME_ASSETS_ROOT'])
assert execute_content_snapshot_cycle(None)['ledgerSynced']
name = 'terrain/battlefields/mist-lake-field-11.yaml'
document = yaml.safe_load((root / 'assets/maps' / name).read_text())
objects = {item['id']: item for item in document['data']['objects']}
objects['mist-landscape-1']['textureKey'] = 'town-reed-bundles-v1'
objects['natural-landscape-2']['textureKey'] = 'field-pebble-shore-rope-coil-size-large-v1'
generation = execute_content_api_request('GET', '/internal/v1/content/status')['generation']
request = {
    'requestId': str(uuid.uuid4()),
    'expectedGeneration': generation,
    'documents': [{'path': name, 'revision': 1, 'document': document}],
}
objects['mist-landscape-1']['role'] = 'obstacle'
objects['mist-landscape-1']['blockedCells'] = [[0, 0]]
try:
    save_published_map_changes(root, 'mist-lake', request)
    raise AssertionError('차단 지형이 아닌 장애물을 거절해야 합니다.')
except ValueError as error:
    assert '차단 칸' in str(error), str(error)
assert execute_content_api_request('GET', '/internal/v1/content/status')['generation'] == generation
del objects['mist-landscape-1']['role'], objects['mist-landscape-1']['blockedCells']
result = save_published_map_changes(root, 'mist-lake', request)
assert result['saved'] and result['ledgerSynced'] and result['revisions'][name] == 2
assert yaml.safe_load((root / 'assets/maps' / name).read_text()) == document
print('battlefield validation, save and automatic publication passed')

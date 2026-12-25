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
name = 'map_names/mist-lake.yaml'
document = yaml.safe_load((root / 'assets/maps' / name).read_text())
document['data']['ko'] = '공개 소비자 검증 호수'
status = execute_content_api_request('GET', '/internal/v1/content/status')
request = {
    'requestId': str(uuid.uuid4()),
    'expectedGeneration': status['generation'],
    'documents': [{'path': name, 'revision': 1, 'document': document}],
}
from unittest.mock import patch

from workflow.domains.map_assets.source_consistency import inspect_hermes_map_sources

attempts = []


def lose_response(method, route, data):
    assert route == '/internal/v1/content/registrations'
    attempts.append(route)
    execute_content_api_request(method, route, data)
    raise RuntimeError('등록 발행 응답 유실')


with patch(
    'workflow.domains.map_assets.database_client.execute_content_api_request', side_effect=lose_response
):
    result = save_published_map_changes(root, 'mist-lake', request)
assert len(attempts) == 1
assert not (root / '.local/content-ledger/registration-pending.json').exists()
assert inspect_hermes_map_sources(root, Path(os.environ['SLIME_MAP_CONSUMER_LOCK']))['status'] == 'matched'
assert execute_content_snapshot_cycle(None)['ledgerSynced']
assert result['saved'] and result['ledgerSynced'] and result['revisions'][name] == 2
assert yaml.safe_load((root / 'assets/maps' / name).read_text()) == document
# 다음 편집은 원본과 잠금을 쓴 뒤 등록 요청이 서버에 도달하기 전에 끊는다.
document['data']['ko'] = '재시작 복구 호수'
request.update(requestId=str(uuid.uuid4()), expectedGeneration=result['generation'])
request['documents'][0]['revision'] = 2
with patch(
    'workflow.common.asset_registrations.submit_registration', side_effect=ConnectionError('전송 실패')
):
    try:
        save_published_map_changes(root, 'mist-lake', request)
    except RuntimeError as error:
        assert '등록 반영 확인 대기' in str(error), error
    else:
        raise AssertionError('전송 실패 누락')
assert (root / '.local/content-ledger/registration-pending.json').is_file()
assert yaml.safe_load((root / 'assets/maps' / name).read_text()) == document

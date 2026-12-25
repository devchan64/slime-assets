"""워크플로 저장소에서 별도 Python 프로세스로 실행하는 통합 검사."""

import os
import uuid
from pathlib import Path
from unittest.mock import patch

import yaml
from workflow.domains.map_assets.database_client import execute_content_api_request
from workflow.domains.map_assets.database_snapshot import execute_content_snapshot_cycle
from workflow.domains.map_assets.map_ledger_save import save_published_map_changes
from workflow.domains.map_assets.source_consistency import inspect_hermes_map_sources


def save_map_changes() -> None:
    current_asset_root = Path(os.environ['SLIME_ASSETS_ROOT'])
    assert execute_content_snapshot_cycle(None)['ledgerSynced']
    current_map_path = 'map_names/mist-lake.yaml'
    current_map_document = yaml.safe_load((current_asset_root / 'assets/maps' / current_map_path).read_text())
    current_map_document['data']['ko'] = '공개 소비자 검증 호수'
    current_content_status = execute_content_api_request('GET', '/internal/v1/content/status')
    current_save_request = {
        'requestId': str(uuid.uuid4()),
        'expectedGeneration': current_content_status['generation'],
        'documents': [{'path': current_map_path, 'revision': 1, 'document': current_map_document}],
    }

    registration_request_attempts = []

    def lose_registration_response(current_http_method, current_route_path, current_request_data):
        assert current_route_path == '/internal/v1/content/registrations'
        registration_request_attempts.append(current_route_path)
        execute_content_api_request(current_http_method, current_route_path, current_request_data)
        raise RuntimeError('등록 발행 응답 유실')

    with patch(
        'workflow.domains.map_assets.database_client.execute_content_api_request',
        side_effect=lose_registration_response,
    ):
        current_save_result = save_published_map_changes(
            current_asset_root, 'mist-lake', current_save_request
        )
    assert len(registration_request_attempts) == 1
    assert not (current_asset_root / '.local/content-ledger/registration-pending.json').exists()
    assert (
        inspect_hermes_map_sources(current_asset_root, Path(os.environ['SLIME_MAP_CONSUMER_LOCK']))['status']
        == 'matched'
    )
    assert execute_content_snapshot_cycle(None)['ledgerSynced']
    assert (
        current_save_result['saved']
        and current_save_result['ledgerSynced']
        and current_save_result['revisions'][current_map_path] == 2
    )
    assert (
        yaml.safe_load((current_asset_root / 'assets/maps' / current_map_path).read_text())
        == current_map_document
    )
    # 다음 편집은 원본과 잠금을 쓴 뒤 등록 요청이 서버에 도달하기 전에 끊는다.
    current_map_document['data']['ko'] = '재시작 복구 호수'
    current_save_request.update(
        requestId=str(uuid.uuid4()), expectedGeneration=current_save_result['generation']
    )
    current_save_request['documents'][0]['revision'] = 2
    with patch(
        'workflow.common.asset_registrations.submit_registration', side_effect=ConnectionError('전송 실패')
    ):
        try:
            save_published_map_changes(current_asset_root, 'mist-lake', current_save_request)
        except RuntimeError as expected_save_error:
            assert '등록 반영 확인 대기' in str(expected_save_error), expected_save_error
        else:
            raise AssertionError('전송 실패 누락')
    assert (current_asset_root / '.local/content-ledger/registration-pending.json').is_file()
    assert (
        yaml.safe_load((current_asset_root / 'assets/maps' / current_map_path).read_text())
        == current_map_document
    )


if __name__ == '__main__':
    save_map_changes()

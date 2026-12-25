"""워크플로 저장소에서 별도 Python 프로세스로 실행하는 통합 검사."""

import os
import uuid
from pathlib import Path

import yaml
from workflow.domains.map_assets.database_client import execute_content_api_request
from workflow.domains.map_assets.database_snapshot import execute_content_snapshot_cycle
from workflow.domains.map_assets.map_ledger_save import save_published_map_changes


def publish_battlefield_changes() -> None:
    current_asset_root = Path(os.environ['SLIME_ASSETS_ROOT'])
    assert execute_content_snapshot_cycle(None)['ledgerSynced']
    current_map_path = 'terrain/battlefields/mist-lake-field-11.yaml'
    current_map_document = yaml.safe_load((current_asset_root / 'assets/maps' / current_map_path).read_text())
    objects_by_identifier = {
        current_map_object['id']: current_map_object
        for current_map_object in current_map_document['data']['objects']
    }
    objects_by_identifier['mist-landscape-1']['textureKey'] = 'town-reed-bundles-v1'
    objects_by_identifier['natural-landscape-2']['textureKey'] = 'field-pebble-shore-rope-coil-size-large-v1'
    current_content_generation = execute_content_api_request('GET', '/internal/v1/content/status')[
        'generation'
    ]
    current_save_request = {
        'requestId': str(uuid.uuid4()),
        'expectedGeneration': current_content_generation,
        'documents': [{'path': current_map_path, 'revision': 1, 'document': current_map_document}],
    }
    objects_by_identifier['mist-landscape-1']['role'] = 'obstacle'
    objects_by_identifier['mist-landscape-1']['blockedCells'] = [[0, 0]]
    try:
        save_published_map_changes(current_asset_root, 'mist-lake', current_save_request)
        raise AssertionError('차단 지형이 아닌 장애물을 거절해야 합니다.')
    except ValueError as expected_save_error:
        assert '차단 칸' in str(expected_save_error), str(expected_save_error)
    assert (
        execute_content_api_request('GET', '/internal/v1/content/status')['generation']
        == current_content_generation
    )
    del (
        objects_by_identifier['mist-landscape-1']['role'],
        objects_by_identifier['mist-landscape-1']['blockedCells'],
    )
    current_save_result = save_published_map_changes(current_asset_root, 'mist-lake', current_save_request)
    assert (
        current_save_result['saved']
        and current_save_result['ledgerSynced']
        and current_save_result['revisions'][current_map_path] == 2
    )
    assert (
        yaml.safe_load((current_asset_root / 'assets/maps' / current_map_path).read_text())
        == current_map_document
    )
    print('battlefield validation, save and automatic publication passed')


if __name__ == '__main__':
    publish_battlefield_changes()

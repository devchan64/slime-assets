"""전투필드 편집이 등록된 빌보드 속성을 지키는지 격리 DB에서 확인한다."""
import unittest
import os
from pathlib import Path
from asset_service import test_api


BATTLEFIELD_TEST_VARIABLES = (
    'ASSET_TEST_GAME_SERVER_ROOT', 'ASSET_TEST_WORKFLOW_ROOT',
    'ASSET_TEST_LEDGER_SOURCE_ROOT', 'ASSET_TEST_SEED_FILE',
)


class BattlefieldStorageTests(unittest.TestCase):
    setUpClass = classmethod(test_api.AssetServiceApiTests.setUpClass.__func__)
    tearDownClass = classmethod(test_api.AssetServiceApiTests.tearDownClass.__func__)
    setUp = test_api.AssetServiceApiTests.setUp
    open_runtime_connection = test_api.AssetServiceApiTests.open_runtime_connection
    open_asset_test_client = test_api.AssetServiceApiTests.open_asset_test_client

    @unittest.skipUnless(
        all(os.environ.get(current_variable_name) for current_variable_name in BATTLEFIELD_TEST_VARIABLES),
        '격리 게임 서버·워크플로·에셋 원본·원장 시드가 모두 필요합니다.',
    )
    def test_battlefield_validation_and_publication_over_http(current_test_case):
        import json
        import shutil
        import socket
        import subprocess
        import sys
        import tempfile
        import threading
        import time
        from unittest.mock import patch
        import uvicorn
        from database.migrate import apply_asset_migrations
        from database.test_migrations import AssetDatabaseMigrationTests
        from asset_service.api import create_asset_service
        from asset_service.ledger_publisher import export_committed_tables

        AssetDatabaseMigrationTests.setUp(current_test_case)
        apply_asset_migrations(current_test_case.current_database_connection)
        current_seed_bundle = json.loads(Path(os.environ['ASSET_TEST_SEED_FILE']).read_text())
        with current_test_case.open_asset_test_client() as current_api_client:
            current_seed_response = current_api_client.post('/internal/v1/content/seed/bundle', json=current_seed_bundle)
            current_test_case.assertEqual(current_seed_response.status_code, 200, current_seed_response.text)
        current_game_root = Path(os.environ['ASSET_TEST_GAME_SERVER_ROOT']).resolve()
        current_workflow_root = Path(os.environ['ASSET_TEST_WORKFLOW_ROOT']).resolve()
        current_source_root = Path(os.environ['ASSET_TEST_LEDGER_SOURCE_ROOT']).resolve()
        current_workflow_python = os.environ.get('ASSET_TEST_WORKFLOW_PYTHON', sys.executable)
        current_test_case.current_resource_stack.enter_context(patch.dict(os.environ, {
            'SLIME_MAP_ASSET_ROOT': str(current_source_root / 'assets/maps')}))
        sys.path.insert(0, str(current_game_root))
        current_test_case.addCleanup(sys.path.remove, str(current_game_root))
        from app import content_internal_api

        with tempfile.TemporaryDirectory() as current_directory_name:
            current_temp_root = Path(current_directory_name)
            current_asset_root = current_temp_root / 'slime-assets'
            current_asset_root.mkdir()
            shutil.copytree(current_source_root / 'assets', current_asset_root / 'assets')
            export_committed_tables(current_test_case.open_runtime_connection, current_asset_root)
            current_lock_path = current_temp_root / 'public-consumer.lock.yaml'
            subprocess.run([current_workflow_python, '-m', 'workflow.maintenance.create_map_consumer_lock',
                            '--asset-root', str(current_asset_root), '--output', str(current_lock_path)],
                           cwd=current_workflow_root, check=True, capture_output=True, text=True)
            current_secret_path = current_temp_root / 'game-secret'
            current_secret_path.write_text('isolated-game-token')
            with socket.socket() as current_asset_socket, socket.socket() as current_game_socket:
                for current_socket in (current_asset_socket, current_game_socket):
                    current_socket.bind(('127.0.0.1', 0))
                    current_socket.listen(128)
                current_asset_port = current_asset_socket.getsockname()[1]
                current_game_port = current_game_socket.getsockname()[1]
                with patch.dict(os.environ, {'ASSET_SERVICE_ALLOWED_HOSTS': '127.0.0.1'}), \
                     patch.object(content_internal_api, 'read_internal_service_secret', return_value='isolated-game-token'):
                    current_asset_server = uvicorn.Server(uvicorn.Config(
                        create_asset_service(current_test_case.open_runtime_connection, current_asset_root), log_level='error', ws='none'))
                    current_game_server = uvicorn.Server(uvicorn.Config(
                        content_internal_api.CONTENT_INTERNAL_API_APP, log_level='error', ws='none', lifespan='off'))
                    current_threads = [threading.Thread(target=current_asset_server.run, kwargs={'sockets': [current_asset_socket]}, daemon=True),
                                       threading.Thread(target=current_game_server.run, kwargs={'sockets': [current_game_socket]}, daemon=True)]
                    for current_thread in current_threads:
                        current_thread.start()
                    try:
                        current_deadline = time.monotonic() + 20
                        while not current_asset_server.started or not current_game_server.started:
                            if any(not current_thread.is_alive() for current_thread in current_threads) or time.monotonic() > current_deadline:
                                raise RuntimeError('격리 HTTP 서버 시작 실패')
                            time.sleep(0.05)
                        current_program = '''import os, uuid, yaml
from pathlib import Path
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
request = {'requestId': str(uuid.uuid4()), 'expectedGeneration': generation,
           'documents': [{'path': name, 'revision': 1, 'document': document}]}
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
print('battlefield validation, save and automatic publication passed')'''
                        current_environment = dict(os.environ, SLIME_CONTENT_STORAGE='database', SLIME_ASSETS_ROOT=str(current_asset_root),
                            SLIME_MAP_CONSUMER_LOCK=str(current_lock_path), SLIME_CONTENT_SERVICE_ORIGIN='http://127.0.0.1:' + str(current_asset_port),
                            SLIME_GAME_CONTENT_ORIGIN='http://127.0.0.1:' + str(current_game_port), SLIME_GAME_CONTENT_SECRET_FILE=str(current_secret_path))
                        current_result = subprocess.run([current_workflow_python, '-c', current_program], cwd=current_workflow_root,
                            env=current_environment, capture_output=True, text=True, timeout=240)
                        current_test_case.assertEqual(current_result.returncode, 0, current_result.stdout + current_result.stderr)
                    finally:
                        current_asset_server.should_exit = True
                        current_game_server.should_exit = True
                        for current_thread in current_threads:
                            current_thread.join(timeout=15)
                            current_test_case.assertFalse(current_thread.is_alive(), '격리 HTTP 서버 종료 실패')
    def test_invalid_scenery_is_rejected_before_map_save(current_test_case):
        current_document_path = 'terrain/battlefields/example.yaml'
        current_document_record = {'managementId': 'map.example', 'data': {
            'columns': 4, 'rows': 3, 'terrain': ['gggg'] * 3, 'obstacleLayout': 'explicit',
            'allySpawns': [[0,0],[1,0],[0,1],[1,1]], 'enemySpawns': [[3,2],[2,2],[3,1],[2,1]],
            'objects': [{'id': 'fern', 'kind': 'decoration', 'textureKey': 'test-grass',
                         'position': {'column': 1, 'row': 1}}]}}
        with current_test_case.open_asset_test_client() as current_api_client:
            current_seed_result = current_api_client.post('/internal/v1/content/seed/maps', json={
                'documents': {current_document_path: current_document_record}, 'buildingProperties': {}})
            current_test_case.assertEqual(current_seed_result.status_code, 200, current_seed_result.text)
            current_generation = current_seed_result.json()['generation']
            current_request_record = {'requestId': 'scenery-check', 'expectedGeneration': current_generation,
                'documents': [{'path': current_document_path, 'revision': 1, 'document': current_document_record}]}
            for invalid in (dict(terrain=['ggwg','gggg','gggg']),dict(terrain=['ggbg','gggg','gggg']),
                            dict(groundOverrides=[dict(position=dict(column=0,row=0),textureKey='mist-lake-deep-water-v1')])):
                with current_test_case.subTest(invalid=invalid):
                    candidate = dict(current_document_record, data=current_document_record['data'] | invalid)
                    request = dict(current_request_record, documents=[dict(path=current_document_path, revision=1, document=candidate)])
                    response = current_api_client.post('/internal/v1/content/map-changes',json=request)
                    current_test_case.assertEqual(response.status_code,422,response.text)
            current_document_record['data']['columns'] = 5
            current_response = current_api_client.post('/internal/v1/content/map-changes', json=current_request_record)
            current_test_case.assertEqual(current_response.status_code, 422, current_response.text)
            current_document_record['data']['columns'] = 4
            current_document_record['data']['obstacleLayout'] = 'automatic'
            current_response = current_api_client.post('/internal/v1/content/map-changes', json=current_request_record)
            current_test_case.assertEqual(current_response.status_code, 422, current_response.text)
            current_document_record['data']['obstacleLayout'] = 'explicit'
            current_document_record['data']['enemySpawns'] = [[3,2],[2,2],[3,1],[0,2]]
            current_response = current_api_client.post('/internal/v1/content/map-changes', json=current_request_record)
            current_test_case.assertEqual(current_response.status_code, 422, current_response.text)
            current_document_record['data']['enemySpawns'] = [[3,2],[2,2],[3,1],[2,1]]
            with current_test_case.open_runtime_connection() as current_database_connection:
                current_database_connection.execute("UPDATE content.billboard_properties SET blocks_movement=true WHERE asset_id='test-grass'")
            current_response = current_api_client.post('/internal/v1/content/map-changes', json=current_request_record)
            current_test_case.assertEqual(current_response.status_code, 422, current_response.text)
            current_test_case.assertEqual(current_api_client.get('/internal/v1/content/status').json()['generation'], current_generation)
            with current_test_case.open_runtime_connection() as current_database_connection:
                current_database_connection.execute("UPDATE content.billboard_properties SET blocks_movement=false WHERE asset_id='test-grass'")
            current_response = current_api_client.post('/internal/v1/content/map-changes', json=current_request_record)
            current_test_case.assertEqual(current_response.status_code, 200, current_response.text)
            current_test_case.assertEqual(current_response.json()['revisions'][current_document_path], 2)

            override = dict(position=dict(column=0, row=0), textureKey='dirt-road')
            change = current_request_record['documents'][0]
            for revision, values in [(2, [override, override]), (2, [dict(override, position=dict(column=4, row=0))]),
                                     (2, [override]), (3, None)]:
                change['revision'] = revision
                if values is None:
                    del current_document_record['data']['groundOverrides']
                else:
                    current_document_record['data']['groundOverrides'] = values
                request = dict(current_request_record, requestId=f'ground-check-{revision}',
                               expectedGeneration=current_generation + revision - 1)
                response = current_api_client.post('/internal/v1/content/map-changes', json=request)
                expected = 200 if values is None or values == [override] else 422
                current_test_case.assertEqual(response.status_code, expected, response.text)

    def test_seed_checks_spawn_symmetry_before_inserting(self):
        data = dict(columns=4, rows=3, terrain=['gggg'] * 3, obstacleLayout='explicit',
                    allySpawns=[[0, 0], [1, 0], [0, 1], [1, 1]],
                    enemySpawns=[[0, 0], [2, 2], [3, 1], [2, 1]], objects=[])
        path = 'terrain/battlefields/example.yaml'
        payload = dict(documents={path: dict(managementId='map.example', data=data)}, buildingProperties={})
        with self.open_asset_test_client() as client:
            response = client.post('/internal/v1/content/seed/maps', json=payload)
            self.assertEqual(response.status_code, 422, response.text)
            self.assertIn('대칭', response.json()['detail'])
            data['enemySpawns'][0] = [3, 2]
            saved = client.post('/internal/v1/content/seed/maps', json=payload)
            self.assertEqual(saved.status_code, 200, saved.text)
            self.assertEqual(client.post('/internal/v1/content/seed/maps', json=payload).json(), saved.json())

    def test_retirement_preserves_battlefield_obstacle(self):
        obstacle = dict(id='rock', kind='billboard', textureKey='test-grass', role='obstacle',
                        blockedCells=[[2, 0]], position=dict(column=2, row=0))
        data = dict(columns=4, rows=3, terrain=['ggbg', 'gggg', 'gggg'], obstacleLayout='explicit',
                    allySpawns=[[0, 0], [1, 0], [0, 1], [1, 1]],
                    enemySpawns=[[3, 2], [2, 2], [3, 1], [2, 1]], objects=[obstacle])
        path = 'terrain/battlefields/example.yaml'
        payload = dict(documents={path: dict(managementId='map.example', data=data)}, buildingProperties={})
        with self.open_asset_test_client() as client:
            seed = client.post('/internal/v1/content/seed/maps', json=payload)
            self.assertEqual(seed.status_code, 200, seed.text)
            request = dict(assetId='test-grass', expectedRevision=1)
            preview = client.post('/internal/v1/content/retirement-preview', json=request)
            request.update(requestId='keep-rock', expectedGeneration=seed.json()['generation'])
            result = client.post('/internal/v1/content/retirement', json=request)
            self.assertEqual(result.status_code, 422, result.text)
            self.assertEqual(preview.status_code, 422, preview.text)
            self.assertIn('장애물', result.json()['detail'])
            saved = client.get('/internal/v1/content/map-document', params={'path': path}).json()
            self.assertEqual(saved['data']['objects'], [obstacle])
            self.assertFalse(client.get('/internal/v1/content/billboards/test-grass').json()['retired'])

    def build_scenery_seed(self):
        current_field_path = 'terrain/battlefields/example.yaml'
        current_field_data = dict(
            columns=4,
            rows=3,
            terrain=['gggg'] * 3,
            obstacleLayout='explicit',
            allySpawns=[[0, 0], [1, 0], [0, 1], [1, 1]],
            enemySpawns=[[3, 2], [2, 2], [3, 1], [2, 1]],
            objects=[
                dict(
                    id='grass',
                    kind='billboard',
                    textureKey='test-grass',
                    role='scenery',
                    position=dict(column=2, row=0),
                )
            ],
        )
        return dict(
            documents={current_field_path: dict(managementId='map.example', data=current_field_data)},
            buildingProperties={},
        )

    def test_import_rejects_conflicting_billboard_merge(self):
        from copy import deepcopy
        from asset_service.content_map_seed import initialize_map_seed_bundle
        from asset_service.ledger_import import apply_verified_table_changes, lock_import_tables
        from asset_service.table_ledger import PUBLIC_TABLE_LAYOUTS, read_public_table

        with self.open_runtime_connection() as current_database_connection:
            initialize_map_seed_bundle(current_database_connection, self.build_scenery_seed())

        current_property_table = 'billboard_properties'
        movement_column_index = (
            PUBLIC_TABLE_LAYOUTS[current_property_table][1].split().index('blocks_movement')
        )
        with self.assertRaisesRegex(ValueError, '통행 장식'):
            with self.open_runtime_connection() as current_database_connection:
                _, _, current_database_tables = lock_import_tables(current_database_connection)
                merged_table_records = deepcopy(current_database_tables)
                merged_table_records[current_property_table]['test-grass',][movement_column_index] = True
                apply_verified_table_changes(
                    current_database_connection, current_database_tables, merged_table_records
                )

        with self.open_runtime_connection() as current_database_connection:
            self.assertEqual(
                read_public_table(current_database_connection, current_property_table),
                current_database_tables[current_property_table],
            )

    def test_property_change_rechecks_scenery(self):
        current_seed_payload = self.build_scenery_seed()
        current_asset_path = '/internal/v1/content/billboards/test-grass'
        with self.open_asset_test_client() as current_api_client:
            current_seed_result = current_api_client.post(
                '/internal/v1/content/seed/maps', json=current_seed_payload
            )
            self.assertEqual(current_seed_result.status_code, 200, current_seed_result.text)
            current_original_asset = current_api_client.get(current_asset_path).json()
            current_edit_request = dict(requestId='resize-grass', expectedRevision=1)
            for invalid_property_change in (
                dict(billboardBlocksMovement=True),
                dict(groundFootprintColumns=3),
                dict(groundFootprintRows=4),
            ):
                current_edit_request['properties'] = self.current_property_values | invalid_property_change
                current_save_result = current_api_client.patch(current_asset_path, json=current_edit_request)
                self.assertEqual(current_save_result.status_code, 422, current_save_result.text)
                self.assertEqual(current_api_client.get(current_asset_path).json(), current_original_asset)
                current_status_record = current_api_client.get('/internal/v1/content/status').json()
                self.assertEqual(
                    current_status_record['generation'], current_seed_result.json()['generation']
                )
            current_edit_request['properties'] = self.current_property_values | dict(groundFootprintColumns=2)
            current_saved_record = current_api_client.patch(
                current_asset_path, json=current_edit_request
            ).json()
            self.assertEqual(current_saved_record['revision'], 2)
            self.assertEqual(
                current_api_client.patch(current_asset_path, json=current_edit_request).json(),
                current_saved_record,
            )

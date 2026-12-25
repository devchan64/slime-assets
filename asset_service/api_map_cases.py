"""맵·건물의 최초 적재와 변경 영수증 검사. test_api의 공통 격리 DB 환경을 사용한다."""

import hashlib
import json
import os
import sys
import subprocess
import threading
from http.server import ThreadingHTTPServer
import tempfile
from pathlib import Path
from fastapi.testclient import TestClient
from asset_service.integration_cases import MAP_RECEIPT_PROGRAM, read_integration_program
from unittest.mock import patch
from database.migrate import apply_asset_migrations
from database import test_migrations
from asset_service.api import create_asset_service
from asset_service.content_map_store import save_content_map_documents


class MapEditingApiCases:
    def test_map_seed_review_edit_retry_and_conflict(current_test_case):
        current_map_document = {'managementId':'map.names.test-city','data':{'name':'검증 도시'}}
        current_seed_bundle = {'documents':{
            'field_tiles/index.yaml':{'managementId':'map.fields.index','data':{}},
            'city_layouts/index.yaml':{'managementId':'map.cities.index','data':{'includes':{'layouts':['test-city']}}},
            'city_layouts/test-city.yaml':{'managementId':'map.city.test-city','data':{'rows':['aa','aa']}},
            'map_names/test-city.yaml':current_map_document},'buildingProperties':{}}
        with current_test_case.open_asset_test_client() as current_api_client:
            current_seed_response = current_api_client.post('/internal/v1/content/seed/maps',json=current_seed_bundle)
            current_test_case.assertEqual(current_seed_response.status_code,200,current_seed_response.text)
            current_test_case.assertEqual(current_api_client.post('/internal/v1/content/seed/maps',json=current_seed_bundle).json(),current_seed_response.json())
            current_review_response = current_api_client.get('/internal/v1/content/review-bundle',params={'map':'test-city'})
            current_test_case.assertEqual(current_review_response.status_code,200,current_review_response.text)
            current_test_case.assertEqual(current_review_response.json()['documents']['city_layouts/test-city.yaml']['data']['rows'],['aa','aa'])
            current_request_payload = {'requestId':'😀'*180,'expectedGeneration':current_seed_response.json()['generation'],
                'documents':[{'path':'map_names/test-city.yaml','revision':1,'document':{'managementId':'map.names.test-city','data':{'name':'변경 도시'}}}]}
            current_request_hash=hashlib.sha256(json.dumps(current_request_payload,sort_keys=True,ensure_ascii=False,allow_nan=False).encode()).hexdigest()
            current_receipt_query={'requestId':current_request_payload['requestId'],'requestSha256':current_request_hash}
            current_test_case.assertEqual(current_api_client.get('/internal/v1/content/map-change-receipt',params=current_receipt_query).json(),{'state':'not_found'})
            with current_test_case.open_runtime_connection() as current_pending_connection:
                current_pending_response=save_content_map_documents(current_pending_connection,current_request_payload)
                current_test_case.assertEqual(current_api_client.get('/internal/v1/content/map-change-receipt',params=current_receipt_query).json(),{'state':'not_found'})
                current_pending_connection.commit()
            current_saved_response = current_api_client.post('/internal/v1/content/map-changes',json=current_request_payload)
            current_test_case.assertEqual(current_saved_response.status_code,200,current_saved_response.text)
            current_test_case.assertEqual(current_saved_response.json(),current_pending_response)
            current_test_case.assertEqual(current_api_client.get('/internal/v1/content/map-change-receipt',params=current_receipt_query).json(),{'state':'matched'})
            current_test_case.assertEqual(current_api_client.get('/internal/v1/content/map-change-receipt',params={**current_receipt_query,'requestSha256':'a'*64}).json(),{'state':'mismatch'})
            current_workflow_root=os.environ.get('ASSET_TEST_WORKFLOW_ROOT')
            if current_workflow_root:
                current_test_case.verify_workflow_receipt(current_workflow_root, current_api_client, current_request_payload, current_request_hash)
            current_test_case.assertNotIn('validationErrors',current_saved_response.json())
            current_test_case.assertEqual(current_api_client.post('/internal/v1/content/map-changes',json=current_request_payload).json(),current_saved_response.json())
            current_test_case.assertEqual(current_api_client.post('/internal/v1/content/map-changes',json=current_request_payload | {'requestId':'map-stale'}).status_code,409)
            current_test_case.assertEqual(current_api_client.get('/internal/v1/content/map-document',params={'path':'map_names/test-city.yaml'}).json()['data']['name'],'변경 도시')
            current_export_response = current_api_client.post('/internal/v1/content/snapshots/export',json={})
            current_test_case.assertEqual(current_export_response.status_code,200,current_export_response.text)
            current_test_case.assertEqual(current_export_response.json()['payload']['mapRevisions']['map_names/test-city.yaml'],2)
            current_invalid_payload = {'requestId':'map-invalid-batch','expectedGeneration':current_saved_response.json()['generation'],
                'documents':[
                    {'path':'map_names/test-city.yaml','revision':2,'document':current_map_document},
                    {'path':'city_layouts/test-city.yaml','revision':1,'document':{'managementId':'map.city.test-city','data':{}}}]}
            current_test_case.assertEqual(current_api_client.post('/internal/v1/content/map-changes',json=current_invalid_payload).status_code,422)
            current_test_case.assertEqual(current_api_client.get('/internal/v1/content/map-document',params={'path':'map_names/test-city.yaml'}).json()['data']['name'],'변경 도시')

    def test_building_lifecycle_generation_receipts_and_usage(current_test_case):
        current_seed_bundle={'documents':{
            'city_layouts/index.yaml':{'managementId':'map.city.index','data':{'includes':{'layouts':['test-city']}}},
            'city_layouts/test-city.yaml':{'managementId':'map.city.test','data':{'buildings':[{'sprite':{'textureKey':'town-used-v1'}}]}}},
            'buildingProperties':{'town-used-v1':{'anchorX':0.5,'anchorY':1}}}
        with current_test_case.open_asset_test_client() as current_api_client:
            current_capability_response=current_api_client.get('/internal/v1/content/building-lifecycle-capabilities')
            current_test_case.assertEqual(current_capability_response.json(),{'register':True,'retire':True})
            current_seed_response=current_api_client.post('/internal/v1/content/seed/maps',json=current_seed_bundle)
            current_test_case.assertEqual(current_seed_response.status_code,200,current_seed_response.text)
            current_generation_value=current_seed_response.json()['generation']
            current_register_path='/internal/v1/content/buildings/town-new-v1/lifecycle/register'
            current_register_payload={'requestId':'building-register-test','expectedGeneration':current_generation_value,'properties':{'anchorX':0.5,'anchorY':1}}
            current_register_response=current_api_client.post(current_register_path,json=current_register_payload)
            current_test_case.assertEqual(current_register_response.status_code,200,current_register_response.text)
            current_test_case.assertEqual(current_api_client.post(current_register_path,json=current_register_payload).json(),current_register_response.json())
            current_test_case.assertEqual(current_api_client.post(current_register_path,json={**current_register_payload,'properties':{'anchorX':1,'anchorY':1}}).status_code,409)
            current_retire_path='/internal/v1/content/buildings/town-new-v1/lifecycle/retire'
            current_retire_payload={'requestId':'building-retire-test','expectedGeneration':current_generation_value}
            current_test_case.assertEqual(current_api_client.post(current_retire_path,json=current_retire_payload).status_code,409)
            current_retire_payload['expectedGeneration']=current_register_response.json()['generation']
            current_used_response=current_api_client.post('/internal/v1/content/buildings/town-used-v1/lifecycle/retire',json={**current_retire_payload,'requestId':'building-used-test'})
            current_test_case.assertEqual(current_used_response.status_code,422,current_used_response.text)
            current_retire_response=current_api_client.post(current_retire_path,json=current_retire_payload)
            current_test_case.assertEqual(current_retire_response.status_code,200,current_retire_response.text)
            current_test_case.assertEqual(current_api_client.post(current_retire_path,json=current_retire_payload).json(),current_retire_response.json())
            current_test_case.assertEqual(current_api_client.post('/internal/v1/content/buildings/ward-tower-v1/lifecycle/retire',json={**current_retire_payload,'requestId':'tower-test','expectedGeneration':current_retire_response.json()['generation']}).status_code,422)
            current_test_case.assertEqual(current_api_client.get('/internal/v1/content/buildings/town-new-v1/properties').status_code,422)
            current_test_case.assertEqual(current_api_client.get('/internal/v1/content/buildings/town-used-v1/properties').status_code,200)

    def test_private_map_paths_rejected_before_seed(current_test_case):
        with current_test_case.open_asset_test_client() as current_api_client:
            for current_invalid_path in ('monster_spawns/index.yaml','terrain/../private.yaml','terrain//index.yaml','/terrain/index.yaml'):
                current_seed_bundle = {'documents':{current_invalid_path:{'managementId':'private.data','data':{}}},'buildingProperties':{}}
                current_test_case.assertEqual(current_api_client.post('/internal/v1/content/seed/maps',json=current_seed_bundle).status_code,422)
                current_test_case.assertEqual(current_api_client.get('/internal/v1/content/map-document',params={'path':current_invalid_path}).status_code,422)
            current_test_case.assertEqual(current_api_client.get('/internal/v1/content/review-bundle',params={'map':'../private'}).status_code,422)
        current_test_case.assertEqual(current_test_case.current_database_connection.execute('SELECT count(*) FROM content.map_documents').fetchone()[0],0)

    def test_complete_seed_rollback_retry_and_effect_edit(current_test_case):
        from uuid import uuid4
        from asset_service.content_effect_assets import hash_effect_asset_document
        test_migrations.AssetDatabaseMigrationTests.setUp(current_test_case)
        apply_asset_migrations(current_test_case.current_database_connection)
        current_effect_document = {'id':'test-glow','name':'검증 발광','image':'assets/sprites/effects/test.png',
            'renderer':'billboard','columns':4,'rows':2,'frames':8,
            'alignment':{'texture':'test-grass','key':'test-glow','alpha':0.5,'target':[0,0,1,1],'frames':[[0,0,1,1]]*8}}
        current_seed_bundle = {'billboards':{'types':{'vegetation':'자연물'},'assets':[{
            'assetId':'test-grass','assetType':'vegetation','name':'검증 풀','properties':current_test_case.current_property_values,'metadata':{},
            'image':{'imageId':'image.test-grass','version':'v1','path':'assets/billboards/test-grass.png',
                'sha256':'a'*64,'width':128,'height':128,'publishedPath':'/assets/test-grass.png'}}]},
            'maps':{'documents':{'monster_spawns/index.yaml':{'managementId':'private.spawns','data':{}}},'buildingProperties':{}},
            'effects':[current_effect_document]}
        with current_test_case.open_asset_test_client() as current_api_client:
            current_test_case.assertEqual(current_api_client.post('/internal/v1/content/seed/bundle',json=current_seed_bundle).status_code,422)
            for current_table_name in ('billboard_assets','effect_assets','change_receipts','map_documents'):
                from psycopg import sql
                current_test_case.assertEqual(current_test_case.current_database_connection.execute(sql.SQL('SELECT count(*) FROM content.{}').format(sql.Identifier(current_table_name))).fetchone()[0],0)
            current_seed_bundle['maps']['documents']={'map_names/test.yaml':{'managementId':'map.test','data':{'name':'테스트'}}}
            current_seed_response=current_api_client.post('/internal/v1/content/seed/bundle',json=current_seed_bundle)
            current_test_case.assertEqual(current_seed_response.status_code,200,current_seed_response.text)
            current_test_case.assertEqual(current_api_client.post('/internal/v1/content/seed/bundle',json=current_seed_bundle).json(),current_seed_response.json())
            current_test_case.assertEqual(current_api_client.post('/internal/v1/content/seed/bundle',json=current_seed_bundle | {'effects':[]}).status_code,409)
            current_test_case.assertEqual(current_api_client.get('/internal/v1/content/effects').json()['effects'],[current_effect_document])
            current_edit_payload={'requestId':str(uuid4()),'expectedRevision':hash_effect_asset_document(current_effect_document),
                'alignment':current_effect_document['alignment'] | {'alpha':0.8}}
            current_saved_response=current_api_client.patch('/internal/v1/content/effects/test-glow',json=current_edit_payload)
            current_test_case.assertEqual(current_saved_response.status_code,200,current_saved_response.text)
            current_test_case.assertEqual(current_api_client.patch('/internal/v1/content/effects/test-glow',json=current_edit_payload).json(),current_saved_response.json())
            current_test_case.assertEqual(current_api_client.patch('/internal/v1/content/effects/test-glow',json=current_edit_payload | {'requestId':str(uuid4())}).status_code,409)
            current_test_case.assertEqual(current_api_client.patch('/internal/v1/content/effects/test-glow',json=current_edit_payload | {'requestId':12}).status_code,422)
            current_test_case.assertEqual(current_api_client.post('/internal/v1/content/seed/bundle',json=current_seed_bundle).json(),current_seed_response.json())
            current_test_case.assertEqual(current_api_client.get('/internal/v1/content/effects').json()['effects'][0]['alignment']['alpha'],0.8)

    def test_initial_map_seed_preserves_edited_migration_building(current_test_case):
        current_test_case.current_database_connection.execute("UPDATE content.building_properties SET anchor_y=0.7 WHERE asset_id='ward-tower-v1'")
        current_seed_bundle={'documents':{'city_layouts/index.yaml':{'managementId':'map.index','data':{'cities':[]}}},'buildingProperties':{'ward-tower-v1':{'anchorX':0.5,'anchorY':0.8}}}
        with current_test_case.open_asset_test_client() as current_api_client:
            current_seed_response=current_api_client.post('/internal/v1/content/seed/maps',json=current_seed_bundle)
            current_test_case.assertEqual(current_seed_response.status_code,422,current_seed_response.text)
        current_tower_value=current_test_case.current_database_connection.execute("SELECT anchor_y FROM content.building_properties WHERE asset_id='ward-tower-v1'").fetchone()[0]
        current_test_case.assertEqual(float(current_tower_value),0.7)
        current_test_case.assertEqual(current_test_case.current_database_connection.execute('SELECT count(*) FROM content.map_documents').fetchone()[0],0)

    def verify_isolated_receipt(current_test_case, current_request_payload: dict, current_request_hash: str) -> None:
        """설치된 bwrap으로 관찰자 소켓만 노출한 환경에서도 영수증을 조회한다."""
        import socket
        import shutil

        current_bwrap_path = shutil.which('bwrap')
        if current_bwrap_path:
            from workflow.domains.hermes_agent import management_bridge, management_status_client

            with (
                tempfile.TemporaryDirectory() as current_socket_directory,
                socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as current_listener_socket,
            ):
                current_socket_path = Path(current_socket_directory) / 'observer.sock'
                current_listener_socket.bind(str(current_socket_path))
                current_listener_socket.listen(1)
                current_listener_socket.settimeout(10)

                def handle_isolated_receipt_connection():
                    try:
                        current_client_socket, _ = current_listener_socket.accept()
                        management_bridge.handle_hermes_observer_connection(current_client_socket)
                    except TimeoutError:
                        pass

                current_observer_thread = threading.Thread(
                    target=handle_isolated_receipt_connection, daemon=True
                )
                current_observer_thread.start()
                current_sandbox_request = json.dumps(
                    {
                        'database_request_id': current_request_payload['requestId'],
                        'request_sha256': current_request_hash,
                    }
                )
                current_sandbox_arguments = [
                    current_bwrap_path,
                    '--die-with-parent',
                    '--unshare-all',
                    '--clearenv',
                    '--ro-bind',
                    '/usr',
                    '/usr',
                    '--ro-bind',
                    '/lib',
                    '/lib',
                    '--ro-bind',
                    '/lib64',
                    '/lib64',
                    '--dir',
                    '/control',
                    '--ro-bind',
                    str(current_socket_path),
                    '/control/management-status.sock',
                    '--ro-bind',
                    str(Path(management_status_client.__file__)),
                    '/control/management-status.py',
                    '--proc',
                    '/proc',
                    '--dev',
                    '/dev',
                    '--',
                    '/usr/bin/python3',
                    '/control/management-status.py',
                    'map-database-receipt',
                    current_sandbox_request,
                ]
                current_sandbox_result = subprocess.run(
                    current_sandbox_arguments, capture_output=True, text=True, timeout=12
                )
                current_test_case.assertEqual(
                    current_sandbox_result.returncode, 0, current_sandbox_result.stderr
                )
                current_test_case.assertEqual(json.loads(current_sandbox_result.stdout)['state'], 'matched')
                current_observer_thread.join(timeout=2)
                current_test_case.assertFalse(current_observer_thread.is_alive())

    def verify_workflow_receipt(
        current_test_case,
        current_workflow_root: str,
        current_api_client: TestClient,
        current_request_payload: dict,
        current_request_hash: str,
    ) -> None:
        """클라이언트 대조 뒤 실제 게이트웨이와 MCP로 같은 요청의 영수증을 확인한다."""
        with patch.object(sys, 'path', [current_workflow_root, *sys.path]):
            from workflow.domains.map_assets import database_client

            current_original_content_request = database_client.execute_content_api_request

            def read_test_content_response(current_http_method, current_relative_path):
                current_test_case.assertEqual(current_http_method, 'GET')
                current_response_value = current_api_client.get(current_relative_path)
                current_test_case.assertEqual(
                    current_response_value.status_code, 200, current_response_value.text
                )
                return current_response_value.json()

            with patch.object(
                database_client, 'execute_content_api_request', side_effect=read_test_content_response
            ):
                current_test_case.assertEqual(
                    database_client.read_content_map_receipt_by_hash(
                        current_request_payload['requestId'], current_request_hash
                    )['state'],
                    'matched',
                )
                current_test_case.assertEqual(
                    database_client.read_content_map_receipt_by_hash(
                        current_request_payload['requestId'], 'a' * 64
                    )['state'],
                    'mismatch',
                )
                from workflow.domains.hermes_agent.service import HermesServiceManager

                current_hermes_manager = HermesServiceManager()
                current_hermes_payload = {
                    'database_request_id': current_request_payload['requestId'],
                    'request_sha256': current_request_hash,
                }
                current_hermes_response = current_hermes_manager.execute_hermes_command(
                    'hermes-map-database-receipt', current_hermes_payload
                )
                current_test_case.assertEqual(current_hermes_response['state'], 'matched')
                current_test_case.assertIn('보장하지 않습니다', current_hermes_response['note'])
                from workflow.tests.test_hermes_mcp import hermes_module_value

                with patch.object(
                    hermes_module_value,
                    'run_hermes_mcp_command',
                    side_effect=current_hermes_manager.execute_hermes_command,
                ):
                    current_mcp_result = hermes_module_value.read_hermes_map_database_receipt(
                        current_request_payload['requestId'], current_request_hash
                    )
                current_test_case.assertEqual(current_mcp_result['state'], 'matched')
                from workflow.common.management_gateway import ManagementCommandGateway
                from gateway.server import create_gateway_request_handler

                current_gateway_value = ManagementCommandGateway(
                    {'hermes-agent': current_hermes_manager.handle_hermes_request}
                )
                current_gateway_server = ThreadingHTTPServer(
                    ('127.0.0.1', 0), create_gateway_request_handler(current_gateway_value.handle)
                )
                current_gateway_server.emit_gateway_trace = lambda *gateway_trace_values: None
                current_gateway_thread = threading.Thread(
                    target=current_gateway_server.serve_forever, daemon=True
                )
                current_gateway_thread.start()
                try:
                    import socket
                    import time
                    import uvicorn

                    current_asset_socket = socket.socket()
                    current_asset_socket.bind(('127.0.0.1', 0))
                    current_asset_port = current_asset_socket.getsockname()[1]
                    with patch.dict(os.environ, {'ASSET_SERVICE_ALLOWED_HOSTS': 'localhost,127.0.0.1'}):
                        current_asset_application = create_asset_service(
                            current_test_case.open_runtime_connection
                        )
                    current_asset_server = uvicorn.Server(
                        uvicorn.Config(current_asset_application, log_level='error', ws='none')
                    )
                    current_asset_thread = threading.Thread(
                        target=current_asset_server.run,
                        kwargs={'sockets': [current_asset_socket]},
                        daemon=True,
                    )
                    current_asset_thread.start()
                    current_start_deadline = time.monotonic() + 10
                    while not current_asset_server.started:
                        if not current_asset_thread.is_alive() or time.monotonic() > current_start_deadline:
                            raise RuntimeError('격리 에셋 API 시작 실패')
                        time.sleep(0.05)
                    current_mcp_python = Path(current_workflow_root) / '.local/hermes-mcp/bin/python'
                    current_mcp_program = read_integration_program(MAP_RECEIPT_PROGRAM)
                    current_asset_origin = 'http://127.0.0.1:' + str(current_asset_port)
                    current_mcp_environment = dict(
                        os.environ,
                        SLIME_MANAGEMENT_GATEWAY_URL='http://127.0.0.1:'
                        + str(current_gateway_server.server_port),
                        PYTHONPATH=current_workflow_root,
                        TEST_MAP_REQUEST_ID=current_request_payload['requestId'],
                        TEST_MAP_REQUEST_HASH=current_request_hash,
                    )
                    with (
                        patch.dict(os.environ, {'SLIME_CONTENT_SERVICE_ORIGIN': current_asset_origin}),
                        patch.object(
                            database_client,
                            'execute_content_api_request',
                            side_effect=current_original_content_request,
                        ),
                    ):
                        current_mcp_process = subprocess.run(
                            [str(current_mcp_python), '-c', current_mcp_program],
                            cwd=current_workflow_root,
                            env=current_mcp_environment,
                            capture_output=True,
                            text=True,
                            timeout=30,
                        )
                        current_test_case.verify_isolated_receipt(
                            current_request_payload, current_request_hash
                        )
                    current_test_case.assertEqual(
                        current_mcp_process.returncode, 0, current_mcp_process.stderr[-4000:]
                    )
                finally:
                    if 'current_asset_server' in locals():
                        current_asset_server.should_exit = True
                        current_asset_thread.join(timeout=10)
                        current_asset_socket.close()
                    current_gateway_server.shutdown()
                    current_gateway_server.server_close()
                    current_gateway_thread.join(timeout=5)
                    if 'current_asset_server' in locals():
                        current_test_case.assertFalse(
                            current_asset_thread.is_alive(), '격리 에셋 API 종료 실패'
                        )
                # 관리 화면은 요청 해시를 대조한 후 상태별 안내를 표시한다.
                current_test_case.assertEqual(current_hermes_response['request_sha256'], current_request_hash)
                current_test_case.assertIn('파일 동기화', current_hermes_response['note'])

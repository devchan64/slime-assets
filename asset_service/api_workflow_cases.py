"""격리된 워크플로·서버 연계 검사. test_api의 공통 격리 DB 환경을 사용한다."""

import hashlib
import json
import os
import sys
import subprocess
import threading
import tempfile
import unittest
from pathlib import Path
from asset_service.integration_cases import MAP_SAVE_PROGRAM, MAP_RECOVERY_PROGRAM, read_integration_program
from unittest.mock import patch
from database.migrate import apply_asset_migrations
from database import test_migrations
from asset_service.api import create_asset_service


class WorkflowIntegrationApiCases:
    @unittest.skipUnless(os.environ.get('ASSET_TEST_SEED_FILE'), '명시적으로 전달한 현재 원장 fixture가 필요합니다.')
    def test_current_ledger_seed_export_roundtrip(current_test_case):
        import json
        from asset_service.api import ASSET_SEED_MAXIMUM_BYTES
        test_migrations.AssetDatabaseMigrationTests.setUp(current_test_case)
        apply_asset_migrations(current_test_case.current_database_connection)
        current_seed_bundle=json.loads(Path(os.environ['ASSET_TEST_SEED_FILE']).read_text())
        with current_test_case.open_asset_test_client() as current_api_client:
            current_seed_response=current_api_client.post('/internal/v1/content/seed/bundle',json=current_seed_bundle)
            current_test_case.assertEqual(current_seed_response.status_code,200,current_seed_response.text)
            from uuid import uuid4
            from asset_service.content_effect_assets import hash_effect_asset_document
            current_waypoint_source=next(current_effect_record for current_effect_record in current_seed_bundle['effects'] if current_effect_record.get('renderer')=='waypoint-animation')
            current_waypoint_original={**current_waypoint_source,'id':'isolated-ledger-waypoint-old'}
            current_waypoint_replacement={**current_waypoint_source,'id':'isolated-ledger-waypoint-new'}
            current_register_response=current_api_client.post('/internal/v1/content/effects',json=current_waypoint_original)
            current_test_case.assertEqual(current_register_response.status_code,200,current_register_response.text)
            current_replace_response=current_api_client.post('/internal/v1/content/effects/isolated-ledger-waypoint-old/replace',json={'requestId':str(uuid4()),'expectedRevision':hash_effect_asset_document(current_waypoint_original),'effect':current_waypoint_replacement})
            current_test_case.assertEqual(current_replace_response.status_code,200,current_replace_response.text)
            current_map_path = 'map_names/mist-lake.yaml'
            current_expected_maps = json.loads(json.dumps(current_seed_bundle['maps']['documents']))
            current_expected_maps[current_map_path]['data']['ko'] = '격리 검증 호수'
            current_status_response = current_api_client.get('/internal/v1/content/status')
            current_test_case.assertEqual(current_status_response.status_code, 200, current_status_response.text)
            import socket
            import time
            import httpx
            import uvicorn
            current_map_request = {'requestId': str(uuid4()), 'expectedGeneration': current_status_response.json()['generation'],
                'documents': [{'path': current_map_path, 'revision': 1, 'document': current_expected_maps[current_map_path]}]}
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as current_http_socket:
                current_http_socket.bind(('127.0.0.1', 0))
                current_http_socket.listen(128)
                current_http_port = current_http_socket.getsockname()[1]
                current_http_server = uvicorn.Server(uvicorn.Config(create_asset_service(current_test_case.open_runtime_connection),
                                                                     log_level='error', ws='none'))
                current_http_thread = threading.Thread(target=current_http_server.run, kwargs={'sockets': [current_http_socket]}, daemon=True)
                current_http_thread.start()
                try:
                    current_start_deadline = time.monotonic() + 10
                    while not current_http_server.started:
                        if not current_http_thread.is_alive() or time.monotonic() > current_start_deadline:
                            raise RuntimeError('격리 에셋 HTTP 서버 시작 실패')
                        time.sleep(0.05)
                    current_map_response = httpx.post(f'http://127.0.0.1:{current_http_port}/internal/v1/content/map-changes',
                        headers={'Host': 'localhost', 'Authorization': 'Bearer isolated-test-service-token'},
                        json=current_map_request, timeout=30)
                finally:
                    current_http_server.should_exit = True
                    current_http_thread.join(timeout=10)
                    current_test_case.assertFalse(current_http_thread.is_alive(), '격리 에셋 HTTP 서버 종료 실패')
            current_test_case.assertEqual(current_map_response.status_code, 200, current_map_response.text)
            current_test_case.assertEqual(current_map_response.json()['revisions'][current_map_path], 2)
            current_export_response=current_api_client.post('/internal/v1/content/snapshots/export',json={})
            current_test_case.assertEqual(current_export_response.status_code,200,current_export_response.text)
            current_export_payload=current_export_response.json()['payload']
            current_test_case.assertIn(current_waypoint_replacement,current_export_payload['effects'])
            current_test_case.assertNotIn(current_waypoint_original,current_export_payload['effects'])
            if os.environ.get('ASSET_TEST_LEDGER_SOURCE_ROOT') and os.environ.get('ASSET_TEST_WORKFLOW_ROOT'):
                import subprocess
                current_workflow_root=Path(os.environ['ASSET_TEST_WORKFLOW_ROOT']).resolve()
                with tempfile.TemporaryDirectory() as current_directory_name:
                    import shutil
                    from asset_service.ledger_publisher import export_committed_tables
                    current_source_root = Path(os.environ['ASSET_TEST_LEDGER_SOURCE_ROOT']).resolve()
                    current_published_root = Path(current_directory_name) / 'published-assets'
                    current_published_root.mkdir()
                    shutil.copytree(current_source_root/'assets', current_published_root/'assets')
                    export_committed_tables(current_test_case.open_runtime_connection, current_published_root)
                    current_export_path=Path(current_directory_name)/'export.json'
                    current_export_path.write_text(json.dumps(current_export_payload))
                    current_environment_values=os.environ.copy()
                    current_environment_values.update(ASSET_LEDGER_EXPORT_FILE=str(current_export_path),
                        ASSET_LEDGER_SOURCE_ROOT=os.environ['ASSET_TEST_LEDGER_SOURCE_ROOT'],
                        ASSET_LEDGER_CHANGED_MAP=current_map_path,
                        ASSET_LEDGER_DB_EXPORT_ROOT=str(current_published_root))
                    current_workflow_python=os.environ.get('ASSET_TEST_WORKFLOW_PYTHON',str(current_workflow_root/'.venv/bin/python'))
                    current_test_result=subprocess.run([current_workflow_python,'-m','unittest',
                        'workflow.tests.test_asset_ledger_roundtrip','-v'],cwd=current_workflow_root,
                        env=current_environment_values,capture_output=True,text=True,timeout=240)
                    current_test_case.assertEqual(current_test_result.returncode,0,current_test_result.stdout+current_test_result.stderr)
            current_test_case.assertEqual(current_export_payload['mapDocuments'],current_expected_maps)
            current_test_case.assertEqual(current_export_payload['mapRevisions'][current_map_path], 2)
            current_test_case.assertEqual(len(current_export_payload['assets']),len(current_seed_bundle['billboards']['assets']))
            current_test_case.assertEqual(current_api_client.post('/internal/v1/content/seed/bundle',json=current_seed_bundle).json(),current_seed_response.json())
            current_test_case.assertEqual(current_api_client.post('/internal/v1/content/seed/bundle',content=b'x'*(ASSET_SEED_MAXIMUM_BYTES+1)).status_code,413)

    @unittest.skipUnless(os.environ.get('ASSET_TEST_WORKFLOW_ROOT'), '관리도구 HTTP 검증 저장소를 명시해야 합니다.')
    def test_public_map_editor_save_with_automatic_ledger(current_test_case):
        import shutil
        import socket
        import time
        import uvicorn
        from asset_service.ledger_publisher import export_committed_tables

        if not os.environ.get('ASSET_TEST_SEED_FILE') or not os.environ.get('ASSET_TEST_LEDGER_SOURCE_ROOT'):
            current_test_case.skipTest('실제 시드와 공개 에셋 원본이 필요합니다.')
        test_migrations.AssetDatabaseMigrationTests.setUp(current_test_case)
        apply_asset_migrations(current_test_case.current_database_connection)
        current_seed_bundle = json.loads(Path(os.environ['ASSET_TEST_SEED_FILE']).read_text())
        with current_test_case.open_asset_test_client() as current_api_client:
            current_invalid_bundle = json.loads(json.dumps(current_seed_bundle))
            current_invalid_bundle['registrations'][0]['sha256'] = 'invalid'
            current_test_case.assertEqual(current_api_client.post('/internal/v1/content/seed/bundle', json=current_invalid_bundle).status_code, 422)
            with current_test_case.open_runtime_connection() as current_database_connection:
                current_test_case.assertEqual(current_database_connection.execute('SELECT count(*) AS count FROM content.asset_registrations').fetchone()['count'], 0)
                current_test_case.assertEqual(current_database_connection.execute('SELECT count(*) AS count FROM content.image_versions').fetchone()['count'], 0)
            current_seed_response = current_api_client.post('/internal/v1/content/seed/bundle', json=current_seed_bundle)
            current_test_case.assertEqual(current_seed_response.status_code, 200, current_seed_response.text)
            current_test_case.assertEqual(current_api_client.post('/internal/v1/content/seed/bundle', json=current_seed_bundle).json(), current_seed_response.json())
            with current_test_case.open_runtime_connection() as current_database_connection:
                current_test_case.assertEqual(current_database_connection.execute('SELECT count(*) AS count FROM content.asset_registrations').fetchone()['count'], len(current_seed_bundle['registrations']))
        current_source_root = Path(os.environ['ASSET_TEST_LEDGER_SOURCE_ROOT']).resolve()
        current_workflow_root = Path(os.environ['ASSET_TEST_WORKFLOW_ROOT']).resolve()
        current_workflow_python = os.environ.get('ASSET_TEST_WORKFLOW_PYTHON', str(current_workflow_root / '.venv/bin/python'))
        with tempfile.TemporaryDirectory() as current_directory_name:
            current_asset_root = Path(current_directory_name) / 'slime-assets'
            current_asset_root.mkdir()
            shutil.copytree(current_source_root/'assets', current_asset_root/'assets')
            export_committed_tables(current_test_case.open_runtime_connection, current_asset_root)
            current_lock_path = Path(current_directory_name) / 'public-consumer.lock.yaml'
            subprocess.run([current_workflow_python, '-m', 'workflow.maintenance.create_map_consumer_lock',
                            '--asset-root', str(current_asset_root), '--output', str(current_lock_path)],
                           cwd=current_workflow_root, check=True, text=True)
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as current_http_socket:
                current_http_socket.bind(('127.0.0.1', 0))
                current_http_socket.listen(128)
                current_http_port = current_http_socket.getsockname()[1]
                with patch.dict(os.environ, {'ASSET_SERVICE_ALLOWED_HOSTS': '127.0.0.1'}):
                    current_server = uvicorn.Server(uvicorn.Config(
                        create_asset_service(current_test_case.open_runtime_connection, current_asset_root), log_level='error', ws='none'))
                    current_thread = threading.Thread(target=current_server.run, kwargs={'sockets': [current_http_socket]}, daemon=True)
                    current_thread.start()
                    try:
                        current_start_deadline = time.monotonic() + 10
                        while not current_server.started:
                            if not current_thread.is_alive() or time.monotonic() > current_start_deadline:
                                raise RuntimeError('격리 에셋 서버 시작 실패')
                            time.sleep(0.05)
                        current_save_program = read_integration_program(MAP_SAVE_PROGRAM)
                        current_environment = dict(os.environ, SLIME_CONTENT_STORAGE='database',
                            SLIME_ASSETS_ROOT=str(current_asset_root), SLIME_MAP_CONSUMER_LOCK=str(current_lock_path),
                            SLIME_CONTENT_SERVICE_ORIGIN='http://127.0.0.1:' + str(current_http_port))
                        current_result = subprocess.run([current_workflow_python, '-c', current_save_program], cwd=current_workflow_root,
                            env=current_environment, capture_output=True, text=True, timeout=180)
                        current_test_case.assertEqual(current_result.returncode, 0, current_result.stdout + current_result.stderr)
                        # 다른 테이블이 발행된 뒤 새 프로세스가 이전 요청만 다시 전송한다.
                        with current_test_case.open_runtime_connection() as connection:
                            connection.execute("INSERT INTO content.sprite_profiles VALUES ('retry-bird','monster','새','down_left',false)")
                        export_committed_tables(current_test_case.open_runtime_connection, current_asset_root)
                        current_recovery_program = read_integration_program(MAP_RECOVERY_PROGRAM)
                        result = subprocess.run([current_workflow_python, '-c', current_recovery_program], cwd=current_workflow_root,
                            env=current_environment, capture_output=True, text=True, timeout=180)
                        current_test_case.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                        from asset_service.registration_store import reference_tables
                        from asset_service.registrations import TABLE, expand_entries, read_catalog
                        with current_test_case.open_runtime_connection() as connection:
                            tables = reference_tables(connection)
                            current_test_case.assertEqual(expand_entries(tables[TABLE], tables), read_catalog(current_asset_root)['assets'])
                            current_test_case.assertEqual(connection.execute('SELECT count(*) AS n FROM content.ledger_changes').fetchone()['n'], 0)
                        current_test_case.assertFalse((Path(current_directory_name) / 'slime-server-private').exists())
                    finally:
                        current_server.should_exit = True
                        current_thread.join(timeout=15)
                        current_test_case.assertFalse(current_thread.is_alive(), '격리 에셋 서버 종료 실패')

    @unittest.skipUnless(os.environ.get('ASSET_TEST_WORKFLOW_ROOT'), '관리도구 HTTP 검증 저장소를 명시해야 합니다.')
    def test_building_management_recovers_lost_responses_over_http(current_test_case):
        import base64
        import io
        import socket
        import sys
        import threading
        import time
        import uvicorn
        import yaml
        from PIL import Image
        from asset_service.content_map_seed import initialize_map_seed_bundle
        current_workflow_root=Path(os.environ['ASSET_TEST_WORKFLOW_ROOT']).resolve()
        sys.path.insert(0,str(current_workflow_root))
        current_test_case.addCleanup(sys.path.remove,str(current_workflow_root))
        from workflow.domains.map_assets import building_editor
        with current_test_case.open_runtime_connection() as current_database_connection:
            current_seed_result=initialize_map_seed_bundle(current_database_connection,{'documents':{
                'city_layouts/index.yaml':{'managementId':'map.city.index','data':{'includes':{'layouts':{}}}},
                'field_tiles/index.yaml':{'managementId':'map.field.index','data':{'includes':{'maps':{}}}}},'buildingProperties':{}})
        current_server_socket=socket.socket()
        current_server_socket.bind(('127.0.0.1',0))
        current_service_port=current_server_socket.getsockname()[1]
        with patch.dict(os.environ,{'ASSET_SERVICE_ALLOWED_HOSTS':'localhost,127.0.0.1'}):
            current_http_application=create_asset_service(current_test_case.open_runtime_connection)
        current_server_value=uvicorn.Server(uvicorn.Config(current_http_application,log_level='error',ws='none'))
        current_server_thread=threading.Thread(target=current_server_value.run,kwargs={'sockets':[current_server_socket]},daemon=True)
        current_server_thread.start()
        try:
            current_start_deadline=time.monotonic()+10
            while not current_server_value.started:
                if not current_server_thread.is_alive() or time.monotonic()>current_start_deadline:raise RuntimeError('격리 HTTP API 시작 실패')
                time.sleep(0.05)
            with tempfile.TemporaryDirectory() as current_directory_name:
                current_asset_root=Path(current_directory_name)
                (current_asset_root/'assets/buildings').mkdir(parents=True)
                current_registry_path=current_asset_root/'registration-fixture.yaml'
                current_registry_path.write_text('assets: []\n')
                current_image_value=Image.new('RGBA',(8,8),(0,0,0,0))
                current_image_value.putpixel((4,4),(1,2,3,255))
                current_image_stream=io.BytesIO()
                current_image_value.save(current_image_stream,format='PNG')
                current_register_payload={'texture':'town-http-test-v1','generation':current_seed_result['generation'],'requestId':'building-http-register','imageBase64':base64.b64encode(current_image_stream.getvalue()).decode(),'properties':{'anchorX':0.5,'anchorY':1}}
                current_original_request=building_editor.execute_content_api_request
                current_lost_responses={'register':True,'retire':True}
                def execute_and_lose_response(current_http_method,current_route_path,current_request_payload=None):
                    current_response_record=current_original_request(current_http_method,current_route_path,current_request_payload)
                    for current_action_name in ('register','retire'):
                        if current_http_method=='POST' and current_route_path.endswith('/lifecycle/'+current_action_name) and current_lost_responses[current_action_name]:
                            current_lost_responses[current_action_name]=False
                            raise OSError('응답 유실 모의')
                    return current_response_record
                with patch.object(building_editor.RegistrationEdit,'open',return_value=current_registry_path),patch.dict(os.environ,{'SLIME_CONTENT_SERVICE_ORIGIN':'http://127.0.0.1:'+str(current_service_port)}),patch.object(building_editor,'load_registered_tiles',return_value=(current_asset_root,{})),patch.object(building_editor,'execute_content_api_request',side_effect=execute_and_lose_response):
                    with current_test_case.assertRaisesRegex(RuntimeError,'DB 등록을 확인하지 못했습니다'):
                        building_editor.execute_building_lifecycle(current_register_payload,'register')
                    current_register_result=building_editor.execute_building_lifecycle(current_register_payload,'register')
                    current_test_case.assertTrue(current_register_result['saved'])
                    current_updated_catalog = current_test_case.verify_building_anchor_retry(current_asset_root)
                    current_retire_payload={'texture':'town-http-test-v1','generation':current_updated_catalog['generation'],'requestId':'building-http-retire'}
                    with current_test_case.assertRaisesRegex(OSError,'응답 유실'):
                        building_editor.execute_building_lifecycle(current_retire_payload,'retire')
                    current_test_case.assertNotIn('lifecycle_status',yaml.safe_load(current_registry_path.read_text())['assets'][0]['source'])
                    current_retire_result=building_editor.execute_building_lifecycle(current_retire_payload,'retire')
                    current_test_case.assertTrue(current_retire_result['saved'])
                    current_test_case.assertEqual(yaml.safe_load(current_registry_path.read_text())['assets'][0]['source']['lifecycle_status'],'retired')
                    current_test_case.assertTrue((current_asset_root/'assets/buildings/town-http-test-v1.png').is_file())
                with current_test_case.open_runtime_connection() as current_database_connection:
                    current_test_case.assertIsNone(current_database_connection.execute("SELECT 1 FROM content.building_properties WHERE asset_id='town-http-test-v1'").fetchone())
                    current_test_case.assertEqual(current_database_connection.execute("SELECT count(*) AS total FROM content.change_receipts WHERE request_id IN ('building-http-register','building-http-retire')").fetchone()['total'],2)
        finally:
            current_server_value.should_exit=True
            current_server_thread.join(timeout=10)
            current_server_socket.close()
            current_test_case.assertFalse(current_server_thread.is_alive(),'격리 API 종료 실패')

    @unittest.skipUnless(os.environ.get('ASSET_TEST_WORKFLOW_ROOT'), '관리도구 HTTP 검증 저장소를 명시해야 합니다.')
    def test_management_gateway_over_real_http(current_test_case):
        import socket
        import subprocess
        import threading
        import time
        import uvicorn
        current_workflow_root=Path(os.environ['ASSET_TEST_WORKFLOW_ROOT']).resolve()
        current_test_case.current_database_connection.execute("UPDATE content.billboard_assets SET metadata='{\"modeling\":{}}'::jsonb WHERE asset_id='test-grass'")
        from asset_service.content_effect_assets import seed_effect_asset_records
        import yaml
        current_catalog_path=Path(__file__).resolve().parents[1]/'assets/sprites/effects/catalog.yaml'
        current_catalog_record=yaml.safe_load(current_catalog_path.read_text(encoding='utf-8'))
        current_effect_document=next(current_record for current_record in current_catalog_record['effects'] if current_record['id']=='firefly-swarm-v1')
        with current_test_case.open_runtime_connection() as current_database_connection:
            seed_effect_asset_records(current_database_connection,[current_effect_document])
        from asset_service.content_map_seed import initialize_map_seed_bundle
        current_fixture_documents={
            'field_tiles/index.yaml':{'managementId':'map.field-index','data':{'includes':{'maps':{'test-field':'test-field.yaml'}}}},
            'city_layouts/index.yaml':{'managementId':'map.city-index','data':{'includes':{'layouts':{}}}},
            'field_tiles/codes.yaml':{'managementId':'map.field-codes','data':{'g':'grass'}},
            'map_names/test-field.yaml':{'managementId':'map.name-test','data':{'name':'테스트 필드'}},
            'field_tiles/test-field.yaml':{'managementId':'map.field-test','data':{'rows':['ggggg']*5,'objects':[
                {'id':'grass-one','kind':'decoration','textureKey':'test-grass','position':{'column':1,'row':1}},
                {'id':'grass-two','kind':'decoration','textureKey':'test-grass','position':{'column':2,'row':1}}]}},
            'terrain/maps/test-field.yaml':{'managementId':'map.terrain-test','data':{'columns':5,'rows':5,'elevations':[[0]*5 for current_row_index in range(5)]}},
            'map_spawns/test-field.yaml':{'managementId':'map.spawns-test','data':{}},
            'field_waypoints/test-field.yaml':{'managementId':'map.waypoints-test','data':{}}}
        with current_test_case.open_runtime_connection() as current_database_connection:
            initialize_map_seed_bundle(current_database_connection,{'documents':current_fixture_documents,'buildingProperties':{}})
        current_server_socket=socket.socket()
        current_server_socket.bind(('127.0.0.1',0))
        current_service_port=current_server_socket.getsockname()[1]
        with patch.dict(os.environ, {'ASSET_SERVICE_ALLOWED_HOSTS':'localhost,127.0.0.1'}):
            current_http_application=create_asset_service(current_test_case.open_runtime_connection)
        current_server_value=uvicorn.Server(uvicorn.Config(current_http_application,log_level='error',ws='none'))
        current_server_thread=threading.Thread(target=current_server_value.run,kwargs={'sockets':[current_server_socket]},daemon=True)
        current_server_thread.start()
        try:
            current_start_deadline=time.monotonic()+10
            while not current_server_value.started:
                if not current_server_thread.is_alive() or time.monotonic()>current_start_deadline:
                    raise RuntimeError('격리 HTTP API 시작 실패')
                time.sleep(0.05)
            with tempfile.TemporaryDirectory() as current_directory_name:
                current_wrong_token_path=Path(current_directory_name)/'wrong-token'
                current_wrong_token_path.write_text('isolated-wrong-token')
                current_wrong_token_path.chmod(0o600)
                current_environment_values=os.environ.copy()
                current_environment_values.update(ASSET_HTTP_ISOLATED_TEST='1',
                    ASSET_HTTP_WRONG_TOKEN_FILE=str(current_wrong_token_path),
                    SLIME_CONTENT_SERVICE_ORIGIN='http://127.0.0.1:'+str(current_service_port))
                current_test_result=subprocess.run([os.environ.get('ASSET_TEST_WORKFLOW_PYTHON',str(current_workflow_root/'.venv/bin/python')),'-m','unittest',
                    'workflow.tests.test_asset_service_http','-v'],cwd=current_workflow_root,env=current_environment_values,
                    capture_output=True,text=True,timeout=25)
                current_test_case.assertEqual(current_test_result.returncode,0,current_test_result.stdout+current_test_result.stderr)
        finally:
            current_server_value.should_exit=True
            current_server_thread.join(timeout=10)
            current_server_socket.close()
            current_test_case.assertFalse(current_server_thread.is_alive(),'격리 API 종료 실패')

    @unittest.skipUnless(os.environ.get('ASSET_TEST_WORKFLOW_ROOT') and os.environ.get('ASSET_TEST_LEGACY_BACKEND_ROOT'), '관리도구와 기존 백엔드 경로를 명시해야 합니다.')
    def test_legacy_backend_waypoint_management_over_real_http(current_test_case):
        import socket
        import subprocess
        import sys
        import threading
        import time
        import uvicorn
        current_backend_root=Path(os.environ['ASSET_TEST_LEGACY_BACKEND_ROOT']).resolve()
        current_workflow_root=Path(os.environ['ASSET_TEST_WORKFLOW_ROOT']).resolve()
        with current_test_case.open_runtime_connection() as current_database_connection:
            current_database_connection.execute("UPDATE content.billboard_assets SET metadata='{\"modeling\":{}}'::jsonb WHERE asset_id='test-grass'")
        sys.path.insert(0,str(current_backend_root))
        current_test_case.addCleanup(sys.path.remove,str(current_backend_root))
        from app import content_internal_api
        current_server_socket=socket.socket()
        current_server_socket.bind(('127.0.0.1',0))
        current_service_port=current_server_socket.getsockname()[1]
        current_server_value=uvicorn.Server(uvicorn.Config(content_internal_api.CONTENT_INTERNAL_API_APP,log_level='error',ws='none'))
        current_server_thread=threading.Thread(target=current_server_value.run,kwargs={'sockets':[current_server_socket]},daemon=True)
        try:
            with patch.object(content_internal_api,'connect',current_test_case.open_runtime_connection),patch.object(content_internal_api,'read_internal_service_secret',return_value='isolated-test-service-token'):
                current_server_thread.start()
                current_start_deadline=time.monotonic()+10
                while not current_server_value.started:
                    if not current_server_thread.is_alive() or time.monotonic()>current_start_deadline:
                        raise RuntimeError('격리 기존 콘텐츠 API 시작 실패')
                    time.sleep(0.05)
                current_environment_values=os.environ.copy()
                current_environment_values.update(ASSET_HTTP_LEGACY_TEST='1',SLIME_CONTENT_SERVICE_ORIGIN='http://127.0.0.1:'+str(current_service_port))
                current_workflow_python=os.environ.get('ASSET_TEST_WORKFLOW_PYTHON',str(current_workflow_root/'.venv/bin/python'))
                current_test_result=subprocess.run([current_workflow_python,'-m','unittest','workflow.tests.test_asset_service_http.LegacyAssetServiceHttpTests','-v'],cwd=current_workflow_root,env=current_environment_values,capture_output=True,text=True,timeout=25)
                current_test_case.assertEqual(current_test_result.returncode,0,current_test_result.stdout+current_test_result.stderr)
                from concurrent.futures import ThreadPoolExecutor, TimeoutError
                from threading import Event
                from urllib.error import HTTPError
                from urllib.request import Request, urlopen
                import json
                current_glow_record={'id':'legacy-concurrent-glow','name':'동시 변경 검증','image':'assets/sprites/effects/test.png','renderer':'billboard-glow','columns':4,'rows':2,'frames':8,'alignment':{'texture':'test-grass','key':'legacy-concurrent-glow','alpha':0.5,'target':[0,0,1,1],'frames':[[0,0,1,1]]*8}}
                current_started_event=Event()
                def post_legacy_reviewed_effect(current_revision_value):
                    current_request_value=Request('http://127.0.0.1:'+str(current_service_port)+'/internal/v1/content/effects/reviewed',data=json.dumps({'effect':current_glow_record,'expectedBillboardRevision':current_revision_value}).encode(),headers={'Authorization':'Bearer isolated-test-service-token','Content-Type':'application/json'},method='POST')
                    current_started_event.set()
                    try:
                        with urlopen(current_request_value,timeout=5) as current_response_value:
                            return current_response_value.status
                    except HTTPError as current_http_error:
                        try:
                            return current_http_error.code
                        finally:
                            current_http_error.close()
                current_test_case.assertEqual(post_legacy_reviewed_effect(True),422)
                current_started_event.clear()
                with ThreadPoolExecutor(max_workers=1) as current_executor_pool:
                    with current_test_case.open_runtime_connection() as current_database_connection:
                        current_database_connection.execute('SELECT current_generation FROM content.generations WHERE singleton=true FOR UPDATE')
                        current_response_future=current_executor_pool.submit(post_legacy_reviewed_effect,1)
                        current_test_case.assertTrue(current_started_event.wait(3))
                        with current_test_case.assertRaises(TimeoutError):
                            current_response_future.result(timeout=0.2)
                        current_database_connection.execute("UPDATE content.billboard_assets SET asset_revision=asset_revision+1 WHERE asset_id='test-grass'")
                        current_database_connection.execute('UPDATE content.generations SET current_generation=current_generation+1 WHERE singleton=true')
                    current_test_case.assertEqual(current_response_future.result(timeout=5),409)
                with current_test_case.open_runtime_connection() as current_database_connection:
                    current_test_case.assertIsNone(current_database_connection.execute("SELECT asset_id FROM content.effect_assets WHERE asset_id='legacy-concurrent-glow'").fetchone())
                    current_database_connection.execute("UPDATE content.billboard_assets SET retired=true WHERE asset_id='test-grass'")
                current_test_case.assertEqual(post_legacy_reviewed_effect(2),409)
        finally:
            current_server_value.should_exit=True
            if current_server_thread.ident is not None:
                current_server_thread.join(timeout=10)
            current_server_socket.close()
            current_test_case.assertFalse(current_server_thread.is_alive(),'격리 기존 API 종료 실패')

    @unittest.skipUnless(os.environ.get('ASSET_TEST_WORKFLOW_ROOT'), '관리도구 저장소가 필요합니다.')
    def test_registration_file_recovery(current_test_case):
        """격리 PostgreSQL과 HTTP에서 등록 거절, 발행 중단 및 재시도를 검증한다."""
        import base64
        import io
        import yaml
        from PIL import Image
        from asset_service.registration_store import reference_tables
        from asset_service.registrations import TABLE, expand_entries, read_catalog
        from asset_service.ledger_publisher import export_committed_tables

        current_workflow_root = os.environ['ASSET_TEST_WORKFLOW_ROOT']
        sys.path.insert(0, current_workflow_root)
        current_test_case.addCleanup(sys.path.remove, current_workflow_root)
        from workflow.common import asset_registrations as editor
        from workflow.domains.map_assets.building_editor import execute_building_lifecycle
        from workflow.maintenance.resize_map_sprite_sources import resize_registered_sources

        test_migrations.AssetDatabaseMigrationTests.setUp(current_test_case)
        apply_asset_migrations(current_test_case.current_database_connection)
        current_asset_root, original_image_path, current_lock_path, current_content_generation = (
            current_test_case.prepare_registration_files()
        )
        current_test_case.start_registration_server(current_asset_root)

        pending_registration_path = current_asset_root / '.local/content-ledger/registration-pending.json'
        new_building_image = Image.new('RGBA', (8, 8))
        new_building_image.putpixel((1, 1), (10, 20, 30, 255))
        new_image_buffer = io.BytesIO()
        new_building_image.save(new_image_buffer, format='PNG')
        current_registration_request = dict(
            texture='town-new-v1',
            generation=current_content_generation,
            requestId='new-building',
            imageBase64=base64.b64encode(new_image_buffer.getvalue()).decode(),
            properties=dict(anchorX=0.5, anchorY=1),
        )
        new_image_path = original_image_path.parent / 'town-new-v1.png'
        submit_original_registration = editor.submit_registration

        def reject_registration_manifest(current_repository_root, current_request_payload):
            submit_original_registration(
                current_repository_root, dict(current_request_payload, manifest='0' * 64)
            )

        original_file_contents = original_image_path.read_bytes(), current_lock_path.read_bytes()
        with patch.object(editor, 'submit_registration', side_effect=reject_registration_manifest):
            with current_test_case.assertRaisesRegex(ValueError, 'DB 등록 거절'):
                execute_building_lifecycle(current_registration_request, 'register')
            current_test_case.assertFalse(new_image_path.exists())
            with current_test_case.assertRaisesRegex(ValueError, 'DB 등록 거절'):
                resize_registered_sources(current_asset_root, current_asset_root)
            current_test_case.assertEqual(
                original_file_contents, (original_image_path.read_bytes(), current_lock_path.read_bytes())
            )
            current_test_case.assertFalse(pending_registration_path.exists())
        with patch(
            'asset_service.ledger_publisher.publish_table_files', side_effect=OSError('건물 발행 중단')
        ):
            with current_test_case.assertRaises(editor.RegistrationPending):
                execute_building_lifecycle(current_registration_request, 'register')
            current_test_case.assertEqual(new_image_path.read_bytes(), new_image_buffer.getvalue())
            current_test_case.assertTrue(pending_registration_path.is_file())
        export_committed_tables(current_test_case.open_runtime_connection, current_asset_root)
        with patch.object(editor, 'submit_registration') as duplicate_registration_request:
            current_test_case.assertTrue(
                execute_building_lifecycle(current_registration_request, 'register')['saved']
            )
            current_test_case.assertFalse(pending_registration_path.exists())
            duplicate_registration_request.assert_not_called()
        export_committed_tables(current_test_case.open_runtime_connection, current_asset_root)
        with patch('asset_service.ledger_publisher.publish_table_files', side_effect=OSError('발행 중단')):
            with current_test_case.assertRaises(editor.RegistrationPending):
                resize_registered_sources(current_asset_root, current_asset_root)
            current_test_case.assertTrue(pending_registration_path.is_file())
        export_committed_tables(current_test_case.open_runtime_connection, current_asset_root)
        current_test_case.assertTrue(editor.recover_registration(current_asset_root))
        current_test_case.assertFalse(pending_registration_path.exists())
        with patch.object(editor, 'submit_registration') as duplicate_registration_request:
            resize_registered_sources(current_asset_root, current_asset_root)
            duplicate_registration_request.assert_not_called()
        with current_test_case.open_runtime_connection() as current_database_connection:
            current_reference_tables = reference_tables(current_database_connection)
            current_registration_rows = expand_entries(
                current_reference_tables[TABLE], current_reference_tables
            )
            current_test_case.assertEqual(
                current_registration_rows, read_catalog(current_asset_root)['assets']
            )
            current_test_case.assertEqual(
                current_database_connection.execute(
                    'SELECT count(*) AS n FROM content.ledger_changes'
                ).fetchone()['n'],
                0,
            )
        current_test_case.assertEqual(len(current_registration_rows), 2)
        for current_registration_entry in current_registration_rows:
            current_test_case.assertEqual(
                current_registration_entry['sha256'],
                hashlib.sha256(
                    (current_asset_root / current_registration_entry['path']).read_bytes()
                ).hexdigest(),
            )
        current_test_case.assertEqual(
            yaml.safe_load(current_lock_path.read_bytes())['files'][0]['sha256'],
            hashlib.sha256(original_image_path.read_bytes()).hexdigest(),
        )
        with Image.open(original_image_path) as resized_building_image:
            current_test_case.assertEqual(resized_building_image.size, (512, 256))

    def verify_building_anchor_retry(current_test_case, current_asset_root: Path) -> dict:
        """중복 저장과 오래된 세대 거절을 확인하고 폐기 요청에 쓸 최신 목록을 반환한다."""
        from workflow.domains.map_assets import building_editor
        from workflow.domains.hermes_agent import building_operations
        from workflow.domains.hermes_agent.delegation_store import HermesDelegationStore
        from workflow.domains.hermes_agent.service import HermesServiceManager
        from workflow.domains.map_assets import resize
        from workflow.common.management_gateway import ManagementCommandGateway, execute_management_command
        from gateway.server import create_gateway_request_handler
        from http.server import ThreadingHTTPServer

        current_image_path = current_asset_root / 'assets/buildings/town-http-test-v1.png'
        registered_image_metadata = {
            'width': 8,
            'height': 8,
            'sha256': hashlib.sha256(current_image_path.read_bytes()).hexdigest(),
        }
        current_registry_records = {'assets/buildings/town-http-test-v1.png': registered_image_metadata}
        current_hermes_manager = HermesServiceManager(
            current_asset_root / 'hermes-jobs', current_asset_root / 'hermes-sessions'
        )
        current_gateway_service = ManagementCommandGateway(
            {
                'hermes-agent': current_hermes_manager.handle_hermes_request,
                'map-assets': resize.handle_map_resize_request,
            }
        )
        current_gateway_server = ThreadingHTTPServer(
            ('127.0.0.1', 0), create_gateway_request_handler(current_gateway_service.handle)
        )
        current_gateway_server.emit_gateway_trace = lambda *gateway_trace_values: None
        current_gateway_thread = threading.Thread(target=current_gateway_server.serve_forever, daemon=True)
        current_gateway_thread.start()
        current_gateway_origin = 'http://127.0.0.1:' + str(current_gateway_server.server_port)
        try:
            with (
                patch.dict(
                    os.environ,
                    {
                        'SLIME_MANAGEMENT_GATEWAY_URL': current_gateway_origin,
                        'SLIME_CONTENT_STORAGE': 'database',
                    },
                ),
                patch.object(resize, 'RESIZE_STORAGE_DIRECTORY', current_asset_root / 'resize-locks'),
                patch.object(
                    building_editor,
                    'load_registered_tiles',
                    return_value=(current_asset_root, current_registry_records),
                ),
                patch.object(
                    building_editor,
                    'resolve_registered_asset',
                    return_value=(current_image_path, registered_image_metadata),
                ),
                patch.object(
                    building_operations,
                    'HermesDelegationStore',
                    return_value=HermesDelegationStore(current_asset_root / 'receipts'),
                ),
            ):
                current_catalog_record = execute_management_command(
                    'hermes-agent',
                    'hermes-building-catalog',
                    {'query': 'town-http-test-v1'},
                    current_gateway_origin,
                )
                current_properties_value = current_catalog_record['items'][0]['display_properties']
                current_draft_record = {
                    'texture': 'town-http-test-v1',
                    'generation': current_catalog_record['generation'],
                    'expected': current_properties_value,
                    'properties': {**current_properties_value, 'anchorX': 0.6},
                }
                current_review_record = execute_management_command(
                    'hermes-agent',
                    'hermes-building-preview',
                    {'draft': current_draft_record},
                    current_gateway_origin,
                )
                current_save_payload = {
                    'request_id': 'building_anchor_http',
                    'draft': current_draft_record,
                    'review_sha256': current_review_record['review_sha256'],
                }
                current_save_record = execute_management_command(
                    'hermes-agent', 'hermes-building-save', current_save_payload, current_gateway_origin
                )
                current_test_case.assertEqual(current_save_record['state'], 'completed')
                current_test_case.assertTrue(
                    execute_management_command(
                        'hermes-agent', 'hermes-building-save', current_save_payload, current_gateway_origin
                    )['duplicate']
                )
                with current_test_case.assertRaisesRegex(ValueError, '세대'):
                    execute_management_command(
                        'hermes-agent',
                        'hermes-building-preview',
                        {'draft': current_draft_record},
                        current_gateway_origin,
                    )
                current_updated_catalog = execute_management_command(
                    'hermes-agent',
                    'hermes-building-catalog',
                    {'query': 'town-http-test-v1'},
                    current_gateway_origin,
                )
                current_test_case.assertEqual(
                    current_updated_catalog['items'][0]['display_properties']['anchorX'], 0.6
                )
        finally:
            current_gateway_server.shutdown()
            current_gateway_thread.join(timeout=5)
            current_gateway_server.server_close()
            current_test_case.assertFalse(current_gateway_thread.is_alive(), '격리 게이트웨이 종료 실패')
        return current_updated_catalog

    def start_registration_server(current_test_case, current_asset_root: Path) -> None:
        """격리 API 서버를 테스트 종료 시 소켓보다 먼저 닫는다."""
        import socket
        import time
        import uvicorn

        current_server_socket = current_test_case.current_resource_stack.enter_context(socket.socket())
        current_server_socket.bind(('127.0.0.1', 0))
        current_test_case.current_resource_stack.enter_context(
            patch.dict(
                os.environ,
                SLIME_ASSETS_ROOT=str(current_asset_root),
                SLIME_CONTENT_STORAGE='database',
                ASSET_SERVICE_ALLOWED_HOSTS='127.0.0.1',
                SLIME_CONTENT_SERVICE_ORIGIN='http://127.0.0.1:'
                + str(current_server_socket.getsockname()[1]),
            )
        )
        current_asset_application = create_asset_service(
            current_test_case.open_runtime_connection, current_asset_root
        )
        current_asset_server = uvicorn.Server(
            uvicorn.Config(current_asset_application, log_level='error', ws='none')
        )
        current_server_thread = threading.Thread(
            target=current_asset_server.run, kwargs={'sockets': [current_server_socket]}, daemon=True
        )
        current_server_thread.start()
        current_test_case.addCleanup(current_server_thread.join, 10)
        current_test_case.addCleanup(setattr, current_asset_server, 'should_exit', True)
        server_start_deadline = time.monotonic() + 10
        while not current_asset_server.started:
            current_test_case.assertTrue(
                current_server_thread.is_alive() and time.monotonic() < server_start_deadline
            )
            time.sleep(0.05)

    def prepare_registration_files(current_test_case) -> tuple[Path, Path, Path, int]:
        """등록과 발행을 마친 뒤 재시도 대조용 파일 경로와 기준 세대를 돌려준다."""
        import yaml
        from PIL import Image
        from asset_service.registration_store import update_entries
        from asset_service.ledger_publisher import export_committed_tables

        current_asset_root = Path(
            current_test_case.current_resource_stack.enter_context(tempfile.TemporaryDirectory())
        )
        original_image_path = current_asset_root / 'assets/buildings/town-large-v1.png'
        original_image_path.parent.mkdir(parents=True)
        Image.new('RGBA', (800, 400)).save(original_image_path)
        billboard_catalog_path = current_asset_root / 'assets/billboards/catalog.yaml'
        billboard_catalog_path.parent.mkdir()
        billboard_catalog_path.write_text('families: {}\nbillboards: []\n')
        relative_image_path = original_image_path.relative_to(current_asset_root).as_posix()
        original_image_digest = hashlib.sha256(original_image_path.read_bytes()).hexdigest()
        original_registration_row = dict(
            managementId='large',
            version='v1',
            path=relative_image_path,
            width=800,
            height=400,
            sha256=original_image_digest,
            source={},
        )
        current_lock_path = current_asset_root / 'sprite-assets.lock.yaml'
        current_lock_path.write_text(
            yaml.safe_dump(
                dict(
                    schema_version=1,
                    repository='slime-assets',
                    files=[
                        dict(
                            path=relative_image_path,
                            source_path=relative_image_path,
                            sha256=original_image_digest,
                        )
                    ],
                )
            )
        )
        with current_test_case.open_runtime_connection() as current_database_connection:
            update_entries(
                current_database_connection, [], [original_registration_row], root=current_asset_root
            )
            current_content_generation = current_database_connection.execute(
                'SELECT current_generation FROM content.generations'
            ).fetchone()['current_generation']
        export_committed_tables(current_test_case.open_runtime_connection, current_asset_root)
        return current_asset_root, original_image_path, current_lock_path, current_content_generation

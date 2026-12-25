"""격리 DB에서 기존 API의 편집·원장 전달 및 인증 경계를 검증한다."""

from contextlib import ExitStack
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import psycopg
from psycopg.rows import dict_row
from fastapi.testclient import TestClient
from database.migrate import apply_asset_migrations, read_asset_database_secret
from database import test_migrations
from asset_service.api_test_fixtures import should_seed_billboards
from asset_service.api import create_asset_service, ASSET_REQUEST_MAXIMUM_BYTES
from asset_service.content_asset_seed import initialize_billboard_seed_bundle
from asset_service.connection import validate_asset_runtime_connection
from asset_service.api_billboard_cases import BillboardApiCases
from asset_service.api_map_cases import MapEditingApiCases
from asset_service.api_effect_cases import EffectRegistrationApiCases
from asset_service.api_delivery_cases import LedgerDeliveryApiCases
from asset_service.api_workflow_cases import WorkflowIntegrationApiCases


class AssetServiceApiTests(
    BillboardApiCases,
    MapEditingApiCases,
    EffectRegistrationApiCases,
    LedgerDeliveryApiCases,
    WorkflowIntegrationApiCases,
    unittest.TestCase,
):
    """공통 DB 준비와 인증 경계 검사. 기존 unittest 선택 경로를 유지한다."""

    setUpClass = classmethod(test_migrations.AssetDatabaseMigrationTests.setUpClass.__func__)
    tearDownClass = classmethod(test_migrations.AssetDatabaseMigrationTests.tearDownClass.__func__)

    def setUp(current_test_case):
        test_migrations.AssetDatabaseMigrationTests.setUp(current_test_case)
        apply_asset_migrations(current_test_case.current_database_connection)
        current_test_case.current_resource_stack = ExitStack()
        current_test_case.addCleanup(current_test_case.current_resource_stack.close)
        current_directory_name = current_test_case.current_resource_stack.enter_context(tempfile.TemporaryDirectory())
        current_token_path = Path(current_directory_name)/'service-token'
        current_token_path.write_text('isolated-test-service-token')
        current_token_path.chmod(0o600)
        current_test_case.current_resource_stack.enter_context(patch.dict(os.environ,{
            'ASSET_DB_STAGE':'local','ASSET_SERVICE_ALLOWED_HOSTS':'localhost',
            'SLIME_CONTENT_SERVICE_SECRET_FILE':str(current_token_path)}))
        current_test_case.current_property_values = {'anchorX':0.0,'anchorY':0.0,'groundFootprintColumns':1,
            'groundFootprintRows':1,'displayHeight':128.0,'billboardBlocksMovement':False,
            'billboardAnchorMode':'tile-intersection','shadowOffsetColumn':0.0,'shadowOffsetRow':0.0,
            'shadowScaleX':1.0,'shadowScaleY':1.0,'shadowCoordinateVersion':2,'shadowSizeVersion':2}
        if not should_seed_billboards(current_test_case):
            return
        with current_test_case.open_runtime_connection() as current_database_connection:
            initialize_billboard_seed_bundle(current_database_connection,{'types':{'vegetation':'자연물'},'assets':[{
                'assetId':'test-grass','assetType':'vegetation','name':'검증 풀','properties':current_test_case.current_property_values,'metadata':{},
                'image':{'imageId':'image.test-grass','version':'v1','path':'assets/billboards/test-grass.png',
                    'sha256':'a'*64,'width':128,'height':128,'publishedPath':'/assets/test-grass.png'}}]})

    def open_runtime_connection(current_test_case):
        current_database_connection = psycopg.connect(host='127.0.0.1',port=int(os.environ['ASSET_TEST_DATABASE_PORT']),
            user='asset_test_owner',dbname='slime_assets_local',password=read_asset_database_secret(os.environ['ASSET_TEST_PASSWORD_FILE']),row_factory=dict_row)
        current_database_connection.execute('SET ROLE asset_content_writer')
        current_database_connection.commit()
        return current_database_connection

    def open_asset_test_client(current_test_case):
        return TestClient(create_asset_service(current_test_case.open_runtime_connection),base_url='http://localhost',
            headers={'Authorization':'Bearer isolated-test-service-token'})

    def test_ambiguous_edit_json_rejected_before_write(self):
        with self.open_asset_test_client() as client, patch(
            'asset_service.api.register_content_effect_asset', return_value={}
        ) as write:
            for raw in ('{"id":"one","id":"two"}', '{"alignment":{"alpha":1e400}}', '{"alpha":NaN}'):
                with self.subTest(raw=raw):
                    response = client.post('/internal/v1/content/effects', content=raw,
                                           headers={'Content-Type': 'application/json'})
                    self.assertEqual(response.status_code, 422, response.text)
            response = client.post('/internal/v1/content/seed/maps', content='{"a":1,"a":2}',
                                   headers={'Content-Type': 'application/json'})
            self.assertIn('중복', response.json()['detail'])
            write.assert_not_called()

    def test_duplicate_registration_fields_are_rejected_before_write(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch('asset_service.api.TableLedgerWorker'),
            patch('asset_service.registration_store.apply_registration_request') as apply,
            patch('asset_service.ledger_publisher.export_committed_tables') as publish,
            TestClient(
                create_asset_service(self.open_runtime_connection, Path(directory)),
                base_url='http://localhost',
                headers={'Authorization': 'Bearer isolated-test-service-token'},
            ) as client,
        ):
            for fields in ('"after":[],"after":[]', '"after":[{"source":{"id":1,"id":2}}]'):
                raw = '{"before":[],"manifest":"' + 'a' * 64 + '",' + fields + '}'
                response = client.post(
                    '/internal/v1/content/registrations', content=raw, headers={'Content-Type': 'application/json'}
                )
                self.assertEqual(response.status_code, 422, response.text)
                self.assertIn('중복', response.json()['detail'])
            apply.assert_not_called()
            publish.assert_not_called()

    def test_registration_rechecks_manifest_path_after_commit(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch('asset_service.api.TableLedgerWorker'),
            patch('asset_service.registration_store.apply_registration_request') as apply,
            patch('asset_service.ledger_publisher.export_committed_tables') as publish,
            TestClient(
                create_asset_service(self.open_runtime_connection, Path(directory)),
                base_url='http://localhost',
                headers={'Authorization': 'Bearer isolated-test-service-token'},
            ) as client,
        ):
            root = Path(directory)
            manifest = root / 'ledger/manifest.yaml'
            manifest.parent.mkdir()
            manifest.write_bytes(b'original')

            def replace_after_export(*args):
                original = manifest.rename(root / 'moved.yaml')
                manifest.symlink_to(original)

            publish.side_effect = replace_after_export
            response = client.post(
                '/internal/v1/content/registrations',
                json=dict(before=[], after=[], manifest='a' * 64),
            )
            self.assertEqual(response.status_code, 503, response.text)
            self.assertIn('커밋 완료', response.json()['detail'])
            apply.assert_called_once()
            publish.assert_called_once()

    def test_origin_validation_preserves_local_clients(self):
        with self.open_asset_test_client() as client:
            path = '/internal/v1/content/types'
            for origin in ('http://localhost', 'https://localhost/'):
                with self.subTest(origin=origin):
                    self.assertEqual(client.get(path, headers={'Origin': origin}).status_code, 200)
            for origin in ('https://[', 'http://localhost/other', 'https://localhost?query=1'):
                with self.subTest(origin=origin):
                    self.assertEqual(client.get(path, headers={'Origin': origin}).status_code, 403)

    def test_auth_host_origin_and_size_rejected(current_test_case):
        with current_test_case.open_asset_test_client() as current_api_client:
            current_route_path='/internal/v1/content/types'
            current_test_case.assertEqual(current_api_client.get(current_route_path,headers={'Authorization':'wrong'}).status_code,401)
            current_test_case.assertEqual(current_api_client.get(current_route_path,headers={'Host':'invalid.example'}).status_code,400)
            current_test_case.assertEqual(current_api_client.get(current_route_path,headers={'Origin':'https://invalid.example'}).status_code,403)
            current_test_case.assertEqual(current_api_client.patch('/internal/v1/content/billboards/test-grass',content=b'x'*(ASSET_REQUEST_MAXIMUM_BYTES+1)).status_code,413)
            current_test_case.assertEqual(current_api_client.patch('/internal/v1/content/billboards/test-grass',json={'unknown':True}).status_code,422)

    def test_production_startup_rejected(current_test_case):
        with patch.dict(os.environ,{'ASSET_DB_STAGE':'prod'}),current_test_case.assertRaisesRegex(ValueError,'local/dev'):
            with current_test_case.open_asset_test_client():
                pass

    def test_owner_connection_rejected(current_test_case):
        with current_test_case.open_runtime_connection() as current_database_connection:
            current_database_connection.execute('RESET ROLE')
            with current_test_case.assertRaisesRegex(ValueError,'관리자 DB 역할'):
                validate_asset_runtime_connection(current_database_connection)

    def test_local_loopback_access_without_token(current_test_case):
        with patch.dict(os.environ, {'ASSET_SERVICE_AUTH_MODE':'local-loopback'}):
            with TestClient(create_asset_service(current_test_case.open_runtime_connection),base_url='http://localhost',client=('127.0.0.1',50000)) as current_api_client:
                current_test_case.assertEqual(current_api_client.get('/internal/v1/content/types').status_code,200)
                current_test_case.assertEqual(current_api_client.get('/internal/v1/content/types',headers={'Origin':'https://other.example'}).status_code,403)
            with TestClient(create_asset_service(current_test_case.open_runtime_connection),base_url='http://localhost',client=('192.0.2.1',50000)) as current_api_client:
                current_test_case.assertEqual(current_api_client.get('/internal/v1/content/types').status_code,403)
        with patch.dict(os.environ, {'ASSET_SERVICE_AUTH_MODE':'local-loopback','ASSET_DB_STAGE':'dev'}):
            with current_test_case.assertRaisesRegex(ValueError,'local 개발'):
                with current_test_case.open_asset_test_client():
                    pass

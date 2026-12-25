"""스냅샷 발행과 자동 전달 검사. test_api의 공통 격리 DB 환경을 사용한다."""

import hashlib
import tempfile
from pathlib import Path
from fastapi.testclient import TestClient
from asset_service.api import create_asset_service


class LedgerDeliveryApiCases:
    def test_overlapping_export_transactions_cannot_start_two_runs(self):
        from asset_service.content_asset_store import ContentRevisionConflict
        from asset_service.content_snapshots import begin_content_snapshot_export

        with self.open_runtime_connection() as stale:
            stale.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
            # 두 요청이 같은 DB 상태를 읽은 뒤 한쪽이 먼저 발행 잠금을 얻는 순서를 재현한다.
            stale.execute('SELECT current_generation FROM content.generations').fetchone()
            with self.open_runtime_connection() as first:
                first.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
                run = begin_content_snapshot_export(first, True)
            with self.assertRaises(ContentRevisionConflict):
                begin_content_snapshot_export(stale, True)
            stale.rollback()
        with self.open_runtime_connection() as check:
            active = check.execute("SELECT run_id FROM content.snapshot_runs WHERE state='running'").fetchall()
            self.assertEqual([str(row['run_id']) for row in active], [run['runId']])

    def test_expired_snapshot_cannot_advance_generation(self):
        base = '/internal/v1/content/snapshots'
        with self.open_asset_test_client() as client:
            run = client.post(base + '/export?replay=true').json()
            self.assertEqual(client.post(base + '/export?replay=true').status_code, 409)
            with self.open_runtime_connection() as connection:
                connection.execute(
                    "UPDATE content.snapshot_runs SET lease_expires_at=now()-interval '1 second' WHERE run_id=%s",
                    (run['runId'],),
                )
            status = client.get('/internal/v1/content/status').json()
            self.assertTrue(status['latestSnapshot']['leaseExpired'])
            completion = {'payloadHash': run['payloadHash'], 'manifestHash': 'a' * 64}
            path = base + '/' + run['runId'] + '/complete'
            self.assertEqual(client.post(path, json=completion).status_code, 409)
            after = client.get('/internal/v1/content/status').json()
            self.assertEqual(after['snapshotGeneration'], status['snapshotGeneration'])
            retry = client.post(base + '/export?replay=true').json()
            self.assertNotEqual(retry['runId'], run['runId'])
            self.assertEqual(client.post(path, json=completion).status_code, 409)

    def test_snapshot_terminal_retries_preserve_first_result(self):
        base = '/internal/v1/content/snapshots'
        with self.open_asset_test_client() as client:
            error = {'message': 'first failure'}
            missing = base + '/00000000-0000-0000-0000-000000000000/fail'
            self.assertEqual(client.post(missing, json=error).status_code, 422)
            run = client.post(base + '/export?replay=true').json()
            path = base + '/' + run['runId']
            for message in ('first failure', 'later failure'):
                self.assertEqual(client.post(path + '/fail', json={'message': message}).json(), {'failed': True})
            status = client.get('/internal/v1/content/status').json()['latestSnapshot']
            self.assertEqual(status['error'], 'first failure')
            completion = {'payloadHash': run['payloadHash'], 'manifestHash': 'a' * 64}
            self.assertEqual(client.post(path + '/complete', json=completion).status_code, 409)

            retry = client.post(base + '/export?replay=true').json()
            path = base + '/' + retry['runId']
            completion['payloadHash'] = retry['payloadHash']
            for _ in range(2):
                self.assertTrue(client.post(path + '/complete', json=completion).json()['completed'])
            self.assertEqual(client.post(path + '/fail', json=error).status_code, 409)
            completion['manifestHash'] = 'b' * 64
            self.assertEqual(client.post(path + '/complete', json=completion).status_code, 409)

    def test_unknown_metadata_prevents_export_commit(current_test_case):
        current_test_case.current_database_connection.execute("UPDATE content.billboard_assets SET metadata='{" + '"privateEditor":"internal"' + "}'::jsonb")
        with current_test_case.open_asset_test_client() as current_api_client:
            current_test_case.assertEqual(current_api_client.post('/internal/v1/content/snapshots/export',json={}).status_code,422)
        current_test_case.assertEqual(current_test_case.current_database_connection.execute('SELECT count(*) FROM content.snapshot_runs').fetchone()[0],0)

    def test_monster_spawn_export_rejected(current_test_case):
        current_test_case.current_database_connection.execute("""INSERT INTO content.map_documents
            VALUES('monster_spawns/index.yaml','private-spawns',1,'{}','{}',false)""")
        with current_test_case.open_asset_test_client() as current_api_client:
            current_test_case.assertEqual(current_api_client.post('/internal/v1/content/snapshots/export',json={}).status_code,422)
        current_test_case.assertEqual(current_test_case.current_database_connection.execute('SELECT count(*) FROM content.snapshot_runs').fetchone()[0],0)

    def test_completed_ledger_can_be_explicitly_replayed(current_test_case):
        with current_test_case.open_asset_test_client() as current_api_client:
            current_export_record=current_api_client.post('/internal/v1/content/snapshots/export',json={}).json()
            current_test_case.assertEqual(current_api_client.post('/internal/v1/content/snapshots/'+current_export_record['runId']+'/complete',json={
                'payloadHash':current_export_record['payloadHash'],'manifestHash':current_export_record['payloadHash']}).status_code,200)
            current_test_case.assertFalse(current_api_client.post('/internal/v1/content/snapshots/export',json={}).json()['needed'])
            current_replay_record=current_api_client.post('/internal/v1/content/snapshots/export?replay=true',json={}).json()
            current_test_case.assertTrue(current_replay_record['needed'])
            current_test_case.assertEqual(current_replay_record['payload'],current_export_record['payload'])
            current_test_case.assertNotEqual(current_replay_record['runId'],current_export_record['runId'])
            current_test_case.assertEqual(current_api_client.post('/internal/v1/content/snapshots/export?replay=true',json={}).status_code,409)

    def test_automatic_ledger_after_api_edit(current_test_case):
        import struct
        import time
        from asset_service.table_ledger import read_ledger_manifest, load_ledger_table
        with tempfile.TemporaryDirectory() as current_directory_name:
            current_repository_root = Path(current_directory_name)
            current_image_path = current_repository_root/'assets/billboards/test-grass.png'
            current_image_path.parent.mkdir(parents=True)
            current_image_path.write_bytes(b'\x89PNG\r\n\x1a\n'+b'\0'*8+struct.pack('>II',128,128))
            current_test_case.current_database_connection.execute('UPDATE content.image_versions SET image_sha256=%s',
                (hashlib.sha256(current_image_path.read_bytes()).hexdigest(),))
            with TestClient(create_asset_service(current_test_case.open_runtime_connection,current_repository_root),
                    base_url='http://localhost',headers={'Authorization':'Bearer isolated-test-service-token'}) as current_api_client:
                current_save_response=current_api_client.patch('/internal/v1/content/billboards/test-grass',json={
                    'requestId':'auto-export','expectedRevision':1,'properties':current_test_case.current_property_values | {'anchorY':0.5}})
                current_test_case.assertEqual(current_save_response.status_code,200,current_save_response.text)
                for current_wait_index in range(150):
                    current_status=current_api_client.get('/internal/v1/content/status').json()['tableLedger']
                    if not current_status['pending_transactions']:
                        break
                    time.sleep(0.04)
                current_test_case.assertEqual(current_status['pending_transactions'],0)
                current_ledger_root=current_repository_root/'ledger'
                current_descriptors=read_ledger_manifest(current_ledger_root)
                current_asset_rows=load_ledger_table(current_ledger_root,'billboard_assets',current_descriptors['billboard_assets'])
                current_test_case.assertEqual(current_asset_rows[('test-grass',)][5],2)

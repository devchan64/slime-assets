"""격리 PostgreSQL에서 시작 동기화·충돌·롤백을 검증한다."""
from copy import deepcopy
import os
import unittest

import psycopg
from psycopg.rows import dict_row
from database.migrate import apply_asset_migrations, read_asset_database_secret
from database import test_migrations
from asset_service.content_asset_store import ContentRevisionConflict
from asset_service.ledger_sync import synchronize_ledger_bundle


class LedgerStartupSyncTests(unittest.TestCase):
    setUpClass = classmethod(test_migrations.AssetDatabaseMigrationTests.setUpClass.__func__)
    tearDownClass = classmethod(test_migrations.AssetDatabaseMigrationTests.tearDownClass.__func__)

    def setUp(current_test_case):
        test_migrations.AssetDatabaseMigrationTests.setUp(current_test_case)
        apply_asset_migrations(current_test_case.current_database_connection)
        current_test_case.current_seed_bundle = {'billboards': {'types': {'vegetation': '자연물'}, 'assets': [{
            'assetId': 'test-grass', 'assetType': 'vegetation', 'name': '검증 풀', 'metadata': {},
            'image': {'imageId': 'image.test-grass', 'version': 'v1', 'path': 'assets/billboards/test-grass.png',
                      'sha256': 'a'*64, 'width': 128, 'height': 128, 'publishedPath': '/assets/test-grass.png'},
            'properties': {'anchorX': 0.48, 'anchorY': 0.79, 'groundFootprintColumns': 1, 'groundFootprintRows': 1,
                           'displayHeight': 128.0, 'billboardBlocksMovement': False, 'billboardAnchorMode': 'tile-intersection',
                           'shadowOffsetColumn': 0.0, 'shadowOffsetRow': 0.0, 'shadowScaleX': 1.0, 'shadowScaleY': 1.0,
                           'shadowCoordinateVersion': 2, 'shadowSizeVersion': 2}}]},
            'maps': {'documents': {'city_layouts/index.yaml': {'managementId': 'map.index', 'data': {'cities': []}}},
                     'buildingProperties': {'test-building': {'anchorX': 0.48, 'anchorY': 0.79, 'displayWidthAdjustment': -93, 'displayHeightAdjustment': 0}}},
            'effects': [{'id': 'test-effect', 'name': '효과', 'image': 'assets/sprites/effects/test.png',
                         'renderer': 'swarm', 'columns': 1, 'rows': 1, 'frames': 1}]}

    def open_runtime_connection(current_test_case):
        current_database_connection = psycopg.connect(host='127.0.0.1', port=int(os.environ['ASSET_TEST_DATABASE_PORT']),
            user='asset_test_owner', dbname='slime_assets_local', password=read_asset_database_secret(os.environ['ASSET_TEST_PASSWORD_FILE']), row_factory=dict_row)
        current_database_connection.execute('SET ROLE asset_content_writer')
        current_database_connection.commit()
        return current_database_connection

    def execute_startup_sync(current_test_case, current_seed_bundle=None):
        with current_test_case.open_runtime_connection() as current_database_connection:
            return synchronize_ledger_bundle(current_database_connection, current_seed_bundle or current_test_case.current_seed_bundle, lambda: None)

    def test_startup_rechecks_battlefields_when_only_properties_change(self):
        current_field_data = dict(
            columns=4,
            rows=3,
            terrain=['gggg'] * 3,
            obstacleLayout='explicit',
            allySpawns=[[0, 0], [1, 0], [0, 1], [1, 1]],
            enemySpawns=[[0, 0], [2, 2], [3, 1], [2, 1]],
            objects=[
                dict(
                    id='grass',
                    kind='billboard',
                    role='scenery',
                    textureKey='test-grass',
                    position=dict(column=2, row=0),
                )
            ],
        )
        current_field_path = 'terrain/battlefields/example.yaml'
        self.current_seed_bundle['maps']['documents'][current_field_path] = dict(
            managementId='map.example', data=current_field_data
        )
        with self.assertRaisesRegex(ValueError, '대칭'):
            self.execute_startup_sync()
        current_database_query = self.current_database_connection.execute
        self.assertEqual(
            current_database_query('SELECT count(*) FROM content.map_documents').fetchone(), (0,)
        )
        self.assertEqual(
            current_database_query('SELECT count(*) FROM content.billboard_assets').fetchone(), (0,)
        )

        current_field_data['enemySpawns'][0] = [3, 2]
        current_initial_result = self.execute_startup_sync()
        current_asset_properties = self.current_seed_bundle['billboards']['assets'][0]['properties']
        current_asset_properties['billboardBlocksMovement'] = True
        with self.assertRaisesRegex(ValueError, '통행 장식'):
            self.execute_startup_sync()
        self.assertEqual(
            current_database_query(
                'SELECT asset_revision, blocks_movement FROM content.billboard_assets '
                'JOIN content.billboard_properties USING(asset_id)'
            ).fetchone(),
            (1, False),
        )
        self.assertEqual(
            current_database_query('SELECT count(*) FROM content.change_receipts').fetchone(), (1,)
        )
        current_asset_properties['billboardBlocksMovement'] = False
        current_retry_result = self.execute_startup_sync()
        self.assertEqual(current_retry_result['generation'], current_initial_result['generation'])
        self.assertEqual(current_retry_result['changes'], [])

    def test_map_identifier_swap_is_atomic_and_repeatable(self):
        documents = self.current_seed_bundle['maps']['documents']
        first, second = 'map_names/alpha.yaml', 'map_names/beta.yaml'
        documents[first] = {'managementId': 'map.alpha', 'data': {'name': 'A'}}
        documents[second] = {'managementId': 'map.beta', 'data': {'name': 'B'}}
        self.execute_startup_sync()
        documents[first], documents[second] = documents[second], documents[first]
        result = self.execute_startup_sync()
        self.assertEqual(result['changes'], ['map:' + first, 'map:' + second])
        self.assertEqual(self.execute_startup_sync()['changes'], [])
        with self.open_runtime_connection() as connection:
            rows = connection.execute(
                'SELECT document_path,management_id,document_revision FROM content.map_documents'
            ).fetchall()
        by_path = {row['document_path']: row for row in rows}
        for path in (first, second):
            self.assertEqual(by_path[path]['management_id'], documents[path]['managementId'])
            self.assertEqual(by_path[path]['document_revision'], result['generation'])

    def test_initial_repeat_update_and_revert(current_test_case):
        current_first_result = current_test_case.execute_startup_sync()
        current_test_case.assertEqual(current_first_result['generation'], 2)
        current_test_case.assertEqual(current_test_case.execute_startup_sync()['changes'], [])
        current_modified_bundle = deepcopy(current_test_case.current_seed_bundle)
        current_modified_bundle['billboards']['assets'][0]['properties']['anchorY'] = 0.5
        current_modified_bundle['maps']['documents']['city_layouts/index.yaml']['data']['cities'] = ['new-city']
        current_modified_bundle['effects'][0]['name'] = '수정 효과'
        current_test_case.assertEqual(current_test_case.execute_startup_sync(current_modified_bundle)['generation'], 3)
        current_test_case.assertEqual(current_test_case.execute_startup_sync(current_modified_bundle)['changes'], [])
        current_test_case.assertEqual(current_test_case.execute_startup_sync()['generation'], 4)
        current_test_case.assertEqual(current_test_case.current_database_connection.execute('SELECT asset_revision FROM content.billboard_assets').fetchone()[0], 3)

    def test_pending_edit_blocks_even_unchanged_ledger(current_test_case):
        current_test_case.execute_startup_sync()
        current_test_case.current_database_connection.execute('UPDATE content.generations SET current_generation=3')
        with current_test_case.assertRaisesRegex(ContentRevisionConflict, '미반영'):
            current_test_case.execute_startup_sync()
        current_test_case.assertEqual(current_test_case.current_database_connection.execute('SELECT count(*) FROM content.change_receipts').fetchone()[0], 1)

    def test_changed_migration_default_blocks_initial_sync(current_test_case):
        current_test_case.current_database_connection.execute("UPDATE content.building_properties SET anchor_y=0.7 WHERE asset_id='ward-tower-v1'")
        with current_test_case.assertRaisesRegex(ContentRevisionConflict, '미반영'):
            current_test_case.execute_startup_sync()

    def test_effect_sync_preserves_animation_and_rejects_path_change(self):
        effect = self.current_seed_bundle['effects'][0]
        effect.update(animation='assets/sprites/effects/test.animation.json', animationData={'fps': 6})
        self.execute_startup_sync()
        effect.pop('animationData')
        effect['name'] = '새 이름'
        self.assertEqual(self.execute_startup_sync()['changes'], ['effect:test-effect'])
        self.assertNotIn('animationData', effect)
        self.assertEqual(self.execute_startup_sync()['changes'], [])
        effect['animation'] = 'assets/sprites/effects/other.animation.json'
        with self.assertRaisesRegex(ValueError, '애니메이션'):
            self.execute_startup_sync()
        with self.open_runtime_connection() as connection:
            row = connection.execute('SELECT document FROM content.effect_assets').fetchone()
            self.assertEqual(row['document']['animationData'], {'fps': 6})
            self.assertEqual(row['document']['name'], '새 이름')

    def test_invalid_effect_rolls_back_prior_updates(current_test_case):
        current_test_case.execute_startup_sync()
        current_modified_bundle = deepcopy(current_test_case.current_seed_bundle)
        current_modified_bundle['billboards']['assets'][0]['name'] = '롤백 대상'
        current_modified_bundle['effects'][0]['frames'] = 2
        with current_test_case.assertRaises(ValueError):
            current_test_case.execute_startup_sync(current_modified_bundle)
        current_test_case.assertEqual(current_test_case.execute_startup_sync()['changes'], [])

    def test_immutable_image_conflict_rolls_back(current_test_case):
        current_test_case.execute_startup_sync()
        current_modified_bundle = deepcopy(current_test_case.current_seed_bundle)
        current_modified_bundle['billboards']['assets'][0]['image']['sha256'] = 'b'*64
        with current_test_case.assertRaisesRegex(ContentRevisionConflict, '불변'):
            current_test_case.execute_startup_sync(current_modified_bundle)
        current_test_case.assertEqual(current_test_case.execute_startup_sync()['changes'], [])

    def test_dry_run_and_source_change_roll_back(current_test_case):
        current_initial_generation = current_test_case.current_database_connection.execute('SELECT current_generation FROM content.generations').fetchone()[0]
        with current_test_case.open_runtime_connection() as current_database_connection:
            synchronize_ledger_bundle(current_database_connection, current_test_case.current_seed_bundle, lambda: None)
            current_database_connection.rollback()
        current_test_case.assertEqual(current_test_case.current_database_connection.execute('SELECT current_generation FROM content.generations').fetchone()[0], current_initial_generation)
        def reject_changed_source():
            raise ValueError('원장 변경')
        with current_test_case.assertRaisesRegex(ValueError, '원장 변경'):
            with current_test_case.open_runtime_connection() as current_database_connection:
                synchronize_ledger_bundle(current_database_connection, current_test_case.current_seed_bundle, reject_changed_source)
        current_test_case.assertEqual(current_test_case.current_database_connection.execute('SELECT count(*) FROM content.billboard_assets').fetchone()[0], 0)
        current_test_case.assertEqual(current_test_case.current_database_connection.execute('SELECT current_generation FROM content.generations').fetchone()[0], current_initial_generation)

    def test_final_verification_failure_rolls_back_combined_changes_before_retry(self):
        initial_sync_result = self.execute_startup_sync()
        initial_database_state = self.read_committed_sync_state()
        modified_seed_bundle = deepcopy(self.current_seed_bundle)
        modified_seed_bundle['billboards']['assets'][0]['properties']['anchorY'] = 0.5
        modified_seed_bundle['maps']['documents']['city_layouts/index.yaml']['data']['cities'] = ['new-city']
        modified_seed_bundle['maps']['buildingProperties']['test-building']['anchorX'] = 0.6
        modified_seed_bundle['effects'][0]['name'] = '수정 효과'

        def reject_changed_source():
            raise ValueError('최종 원장 검증 실패')

        with self.assertRaisesRegex(ValueError, '최종 원장 검증 실패'):
            with self.open_runtime_connection() as current_database_connection:
                synchronize_ledger_bundle(current_database_connection, modified_seed_bundle, reject_changed_source)
        self.assertEqual(self.read_committed_sync_state(), initial_database_state)

        retried_sync_result = self.execute_startup_sync(modified_seed_bundle)
        self.assertEqual(retried_sync_result['generation'], initial_sync_result['generation'] + 1)
        self.assertCountEqual(retried_sync_result['changes'], [
            'billboard:test-grass', 'map:city_layouts/index.yaml',
            'building:test-building', 'effect:test-effect',
        ])
        committed_database_state = self.read_committed_sync_state()
        self.assertEqual(committed_database_state['receipt_count'], initial_database_state['receipt_count'] + 1)
        repeated_sync_result = self.execute_startup_sync(modified_seed_bundle)
        self.assertEqual(repeated_sync_result['changes'], [])
        self.assertEqual(repeated_sync_result['generation'], retried_sync_result['generation'])
        self.assertEqual(self.read_committed_sync_state(), committed_database_state)

    def read_committed_sync_state(self) -> dict:
        """별도 연결에서 단일 행으로 구성한 각 검증 대상과 접수 건수를 읽는다."""
        with self.current_database_connection.cursor(row_factory=dict_row) as current_state_cursor:
            current_state_cursor.execute("""
                SELECT (SELECT to_jsonb(g) FROM content.generations g) AS generation,
                       (SELECT to_jsonb(a) FROM content.billboard_assets a) AS billboard,
                       (SELECT to_jsonb(p) FROM content.billboard_properties p) AS properties,
                       (SELECT to_jsonb(m) FROM content.map_documents m) AS map_document,
                       (SELECT to_jsonb(b) FROM content.building_properties b) AS building,
                       (SELECT to_jsonb(e) FROM content.effect_assets e) AS effect,
                       (SELECT count(*) FROM content.change_receipts) AS receipt_count
            """)
            return current_state_cursor.fetchone()

    def test_removal_retires_and_readdition_advances_revision(current_test_case):
        current_test_case.execute_startup_sync()
        current_modified_bundle = deepcopy(current_test_case.current_seed_bundle)
        current_modified_bundle['billboards']['assets'] = []
        current_modified_bundle['maps']['documents'] = {}
        current_modified_bundle['maps']['buildingProperties'] = {}
        current_modified_bundle['effects'] = []
        current_test_case.execute_startup_sync(current_modified_bundle)
        current_test_case.assertEqual(current_test_case.current_database_connection.execute('SELECT retired FROM content.billboard_assets').fetchone()[0], True)
        current_test_case.assertEqual(current_test_case.current_database_connection.execute('SELECT count(*) FROM content.image_versions').fetchone()[0], 1)
        current_test_case.execute_startup_sync()
        current_test_case.assertEqual(current_test_case.current_database_connection.execute('SELECT asset_revision FROM content.billboard_assets').fetchone()[0], 3)

    def test_startup_retirement_preserves_unused_bound_palette_entry(self):
        from psycopg.types.json import Jsonb
        from asset_service.map_palettes import encode_map_palette_document
        from asset_service.palette_store import verify_published_palette_documents

        current_map_path = 'city_layouts/garden.yaml'
        current_map_document = dict(
            managementId='map.garden', data=dict(terrainRows=['g'], rows=1, columns=1)
        )
        current_map_documents = self.current_seed_bundle['maps']['documents']
        current_map_documents[current_map_path] = current_map_document
        current_map_documents['field_tiles/codes.yaml'] = dict(managementId='map.codes', data={'g': 'grass'})
        current_initial_result = self.execute_startup_sync()
        current_tile_binding = dict(id='land', version=1)
        current_plant_binding = dict(id='plants', version=1)
        current_edit_document = encode_map_palette_document(
            current_map_document,
            'city',
            {'g': 'grass'},
            {('terrain', 'grass'): ('land', current_tile_binding, 'grass')},
        )
        current_edit_document['bindings']['plants'] = current_plant_binding
        with self.open_runtime_connection() as current_database_connection:
            for current_palette_version in (
                dict(
                    **current_tile_binding,
                    kind='tile',
                    entries=dict(grass=dict(layer='terrain', terrainId='grass')),
                ),
                dict(
                    **current_plant_binding,
                    kind='billboard',
                    entries=dict(grass=dict(textureKey='test-grass')),
                ),
            ):
                current_database_connection.execute(
                    'INSERT INTO content.palette_versions VALUES (%s, 1, %s)',
                    (current_palette_version['id'], Jsonb(current_palette_version)),
                )
            current_database_connection.execute(
                'INSERT INTO content.map_palette_documents VALUES (%s, %s)',
                (current_map_path, Jsonb(current_edit_document)),
            )
            verify_published_palette_documents(current_database_connection)

        self.current_seed_bundle['billboards']['assets'] = []
        current_map_documents['city_layouts/index.yaml']['data']['cities'] = ['garden']
        with self.assertRaisesRegex(ValueError, current_map_path):
            self.execute_startup_sync()
        with self.open_runtime_connection() as current_database_connection:
            from asset_service.content_map_documents import read_map_document_records

            current_asset_record = current_database_connection.execute(
                'SELECT retired,asset_revision FROM content.billboard_assets'
            ).fetchone()
            self.assertEqual(current_asset_record, dict(retired=False, asset_revision=1))
            current_saved_index = read_map_document_records(
                current_database_connection, 'city_layouts/index.yaml'
            )
            self.assertEqual(current_saved_index['data']['cities'], [])
            self.assertEqual(
                current_database_connection.execute(
                    'SELECT count(*) AS total FROM content.change_receipts'
                ).fetchone()['total'],
                1,
            )
            verify_published_palette_documents(current_database_connection)
            del current_edit_document['bindings']['plants']
            current_database_connection.execute(
                'UPDATE content.map_palette_documents SET document=%s WHERE document_path=%s',
                (Jsonb(current_edit_document), current_map_path),
            )
        current_retry_result = self.execute_startup_sync()
        self.assertIn('retire:test-grass', current_retry_result['changes'])
        self.assertEqual(current_retry_result['generation'], current_initial_result['generation'] + 1)
        self.assertEqual(self.execute_startup_sync()['changes'], [])

    def test_referenced_removal_and_running_export_rejected(current_test_case):
        current_test_case.current_seed_bundle['maps']['documents']['city_layouts/index.yaml']['data']['objects'] = [
            {'id': 'placed-grass', 'kind': 'billboard', 'textureKey': 'test-grass', 'position': {'column': 0, 'row': 0}}]
        current_test_case.execute_startup_sync()
        current_modified_bundle = deepcopy(current_test_case.current_seed_bundle)
        current_modified_bundle['billboards']['assets'] = []
        with current_test_case.assertRaisesRegex(ContentRevisionConflict, '사용 중'):
            current_test_case.execute_startup_sync(current_modified_bundle)
        from asset_service.content_snapshots import begin_content_snapshot_export
        with current_test_case.open_runtime_connection() as current_database_connection:
            begin_content_snapshot_export(current_database_connection, True)
        with current_test_case.assertRaisesRegex(ContentRevisionConflict, '출력 작업'):
            current_test_case.execute_startup_sync()

    def test_expired_export_recovery_follows_startup_transaction(self):
        from asset_service.content_snapshots import begin_content_snapshot_export

        baseline = self.execute_startup_sync()
        with self.open_runtime_connection() as connection:
            run = begin_content_snapshot_export(connection, True)
            connection.execute(
                "UPDATE content.snapshot_runs SET lease_expires_at=now()-interval '1 second' WHERE run_id=%s",
                (run['runId'],),
            )
        query = 'SELECT state FROM content.snapshot_runs WHERE run_id=%s'
        with self.open_runtime_connection() as connection:
            synchronize_ledger_bundle(connection, self.current_seed_bundle, lambda: None)
            connection.rollback()
            self.assertEqual(connection.execute(query, (run['runId'],)).fetchone()['state'], 'running')
        result = self.execute_startup_sync()
        self.assertEqual(result['generation'], baseline['generation'])
        self.assertEqual(result['changes'], [])
        with self.open_runtime_connection() as connection:
            self.assertEqual(connection.execute(query, (run['runId'],)).fetchone()['state'], 'failed')

    def test_building_adjustment_query_export_and_seed(current_test_case):
        from asset_service.content_runtime_documents import read_shared_property_document
        from asset_service.content_snapshots import begin_content_snapshot_export
        current_test_case.execute_startup_sync()
        with current_test_case.open_runtime_connection() as current_database_connection:
            current_property_values = read_shared_property_document(current_database_connection)['data']['test-building']
            current_test_case.assertEqual(current_property_values['displayWidthAdjustment'], -93)
            current_snapshot_values = begin_content_snapshot_export(current_database_connection, True)['payload']
            current_test_case.assertEqual(current_snapshot_values['buildingProperties']['test-building'], current_property_values)
            current_database_connection.rollback()

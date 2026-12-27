"""격리 DB에서 팔레트 등록의 세대 충돌과 재시도를 검증한다."""
import unittest
from asset_service import test_api


class MapPaletteApiTests(unittest.TestCase):
    setUpClass = classmethod(test_api.AssetServiceApiTests.setUpClass.__func__)
    tearDownClass = classmethod(test_api.AssetServiceApiTests.tearDownClass.__func__)
    setUp = test_api.AssetServiceApiTests.setUp
    open_runtime_connection = test_api.AssetServiceApiTests.open_runtime_connection
    open_asset_test_client = test_api.AssetServiceApiTests.open_asset_test_client

    def test_palette_generation_conflict(current_test_case):
        current_api_path = '/internal/v1/content/map-palettes'
        with current_test_case.open_asset_test_client() as current_api_client:
            current_seed_response = current_api_client.post('/internal/v1/content/seed/maps', json={
                'documents': {'field_tiles/codes.yaml': {'managementId': 'map.codes', 'data': {'g': 'grass'}}},
                'buildingProperties': {}})
            current_generation_number = current_seed_response.json()['generation']
            current_palette_record = dict(id='plants', version=1, kind='billboard', entries={'grass': {'textureKey': 'test-grass'}})
            current_request_payload = dict(expectedGeneration=current_generation_number, palette=current_palette_record)
            current_saved_response = current_api_client.post(current_api_path, json=current_request_payload)
            current_test_case.assertEqual(current_saved_response.json(), dict(created=True, generation=current_generation_number + 1))
            current_test_case.assertEqual(current_api_client.post(current_api_path, json=current_request_payload).json(),
                                          dict(created=False, generation=current_generation_number + 1))
            current_palette_record['version'] = 2
            current_test_case.assertEqual(current_api_client.post(current_api_path, json=current_request_payload).status_code, 409)
            current_request_payload['expectedGeneration'] += 1
            current_palette_record['entries']['grass']['textureKey'] = 'unknown'
            current_test_case.assertEqual(current_api_client.post(current_api_path, json=current_request_payload).status_code, 422)
            current_catalog_result = current_api_client.get(current_api_path).json()
            current_test_case.assertEqual(current_catalog_result['generation'], current_generation_number + 1)
            current_test_case.assertEqual([current_item['version'] for current_item in current_catalog_result['palettes']], [1])

    def test_map_palette_atomic_save(current_test_case):
        from asset_service.map_palettes import encode_map_palette_document
        current_document_path = 'city_layouts/example.yaml'
        current_map_document = dict(managementId='map.example', data=dict(terrainRows=['gg'], rows=1, columns=2))
        current_palette_record = dict(id='land', version=1, kind='tile', entries={'grass': dict(layer='terrain', terrainId='grass')})
        current_edit_record = encode_map_palette_document(current_map_document, 'city', {'g': 'grass'},
            {('terrain', 'grass'): ('base', dict(id='land', version=1), 'grass')})
        with current_test_case.open_asset_test_client() as current_api_client:
            current_seed_response = current_api_client.post('/internal/v1/content/seed/maps', json={
                'documents': {'field_tiles/codes.yaml': {'managementId': 'map.codes', 'data': {'g': 'grass'}},
                              current_document_path: current_map_document}, 'buildingProperties': {}})
            current_palette_path = '/internal/v1/content/map-palettes'
            current_generation_number = current_api_client.post(current_palette_path, json=dict(
                expectedGeneration=current_seed_response.json()['generation'], palette=current_palette_record)).json()['generation']
            current_map_change = dict(path=current_document_path, revision=1, document=current_map_document, paletteDocument=current_edit_record)
            current_request_payload = dict(expectedGeneration=current_generation_number, requestId='attach-land', documents=[current_map_change])
            current_save_path = '/internal/v1/content/map-changes'
            current_edit_record['document']['data']['columns'] = 3
            current_test_case.assertEqual(current_api_client.post(current_save_path, json=current_request_payload).status_code, 422)
            current_edit_record['document']['data']['columns'] = 2
            current_saved_response = current_api_client.post(current_save_path, json=current_request_payload)
            current_test_case.assertEqual(current_saved_response.status_code, 200, current_saved_response.text)
            current_test_case.assertEqual(current_api_client.post(current_save_path, json=current_request_payload).json(), current_saved_response.json())
            current_usage_records = current_api_client.get(current_palette_path + '?id=land&version=1').json()['usage']
            current_test_case.assertEqual(len(current_usage_records[current_document_path]['base.grass']), 2)
            current_edit_response = current_api_client.get('/internal/v1/content/map-palette-document',
                                                          params={'path': current_document_path})
            current_test_case.assertEqual(current_edit_response.json(), dict(generation=current_generation_number + 1,
                                                                            revision=2, paletteDocument=current_edit_record))
            del current_map_change['paletteDocument']
            current_map_change['revision'] = 2
            current_request_payload.update(expectedGeneration=current_generation_number + 1, requestId='legacy-save')
            current_test_case.assertEqual(current_api_client.post(current_save_path, json=current_request_payload).status_code, 409)
            current_map_change['preservePalette'] = True
            current_map_document['data']['terrainRows'] = ['gp']
            current_test_case.assertEqual(current_api_client.post(current_save_path, json=current_request_payload).status_code, 422)
            current_map_document['data']['columns'] = 3
            current_map_document['data']['terrainRows'] = ['ggg']
            current_saved_response = current_api_client.post(current_save_path, json=current_request_payload)
            current_test_case.assertEqual(current_saved_response.status_code, 200, current_saved_response.text)
            current_usage_records = current_api_client.get(current_palette_path + '?id=land&version=1').json()['usage']
            current_test_case.assertEqual(len(current_usage_records[current_document_path]['base.grass']), 3)

    def attach_garden_palette(current_test_case):
        from asset_service.content_map_documents import insert_map_document_records
        from asset_service.content_map_store import save_content_map_documents
        from asset_service.map_palettes import encode_map_palette_document
        from asset_service.palette_store import read_map_palette_catalog, register_map_palette_version
        current_document_path = 'city_layouts/garden.yaml'
        current_object_record = dict(id='plant', kind='decoration', textureKey='test-grass', position=dict(column=0, row=0))
        current_map_document = dict(managementId='map.garden', data=dict(terrainRows=['gg'], rows=1, columns=2,
                                                                      objects=[current_object_record]))
        current_tile_binding = dict(id='land', version=1)
        current_plant_binding = dict(id='plants', version=1)
        current_edit_document = encode_map_palette_document(current_map_document, 'city', {'g': 'grass'}, {
            ('terrain', 'grass'): ('land', current_tile_binding, 'grass'),
            ('billboard', 'test-grass'): ('plants', current_plant_binding, 'garden')})
        with current_test_case.open_runtime_connection() as current_database_connection:
            insert_map_document_records(current_database_connection, 'field_tiles/codes.yaml', dict(managementId='map.codes', data={'g':'grass'}))
            insert_map_document_records(current_database_connection, current_document_path, current_map_document)
            current_generation_number = read_map_palette_catalog(current_database_connection)['generation']
            for current_palette_record in (
                    dict(**current_tile_binding, kind='tile', entries=dict(grass=dict(layer='terrain', terrainId='grass'))),
                    dict(**current_plant_binding, kind='billboard', entries=dict(
                        wild=dict(textureKey='test-grass'), garden=dict(textureKey='test-grass')))):
                current_generation_number = register_map_palette_version(current_database_connection,
                    dict(expectedGeneration=current_generation_number, palette=current_palette_record))['generation']
            current_attach_result = save_content_map_documents(current_database_connection, dict(requestId='attach',
                expectedGeneration=current_generation_number, documents=[dict(path=current_document_path, revision=1,
                    document=current_map_document, paletteDocument=current_edit_document)]))
        return current_document_path, current_map_document, current_attach_result

    def test_retirement_requires_replacing_bound_palette(self):
        from asset_service.palette_store import verify_published_palette_documents

        current_document_path, current_map_document, current_attach_result = self.attach_garden_palette()
        current_edit_request = dict(assetId='test-grass', expectedRevision=1)
        with self.open_asset_test_client() as current_api_client:
            current_preview_result = current_api_client.post(
                '/internal/v1/content/retirement-preview', json=current_edit_request
            )
            current_edit_request.update(
                requestId='retire-plant', expectedGeneration=current_attach_result['generation']
            )
            current_retire_result = current_api_client.post(
                '/internal/v1/content/retirement', json=current_edit_request
            )
            for current_failed_result in (current_preview_result, current_retire_result):
                self.assertEqual(current_failed_result.status_code, 422, current_failed_result.text)
                self.assertIn(current_document_path, current_failed_result.json()['detail'])
            current_saved_asset = current_api_client.get('/internal/v1/content/billboards/test-grass').json()
            self.assertFalse(current_saved_asset['retired'])
            self.assertEqual(current_saved_asset['revision'], 1)
            current_saved_map = current_api_client.get(
                '/internal/v1/content/map-document', params={'path': current_document_path}
            )
            self.assertEqual(current_saved_map.json()['data'], current_map_document['data'])
            current_saved_status = current_api_client.get('/internal/v1/content/status').json()
            self.assertEqual(current_saved_status['generation'], current_attach_result['generation'])
        with self.open_runtime_connection() as current_database_connection:
            verify_published_palette_documents(current_database_connection)

    def test_unbound_palette_history_allows_retirement(self):
        with self.open_asset_test_client() as current_api_client:
            current_seed_result = current_api_client.post(
                '/internal/v1/content/seed/maps',
                json=dict(
                    documents={'field_tiles/codes.yaml': dict(managementId='map.codes', data={'g': 'grass'})},
                    buildingProperties={},
                ),
            )
            current_generation_number = current_seed_result.json()['generation']
            current_palette_request = dict(
                expectedGeneration=current_generation_number,
                palette=dict(
                    id='plants', version=1, kind='billboard', entries={'wild': {'textureKey': 'test-grass'}}
                ),
            )
            current_registered_palette = current_api_client.post(
                '/internal/v1/content/map-palettes', json=current_palette_request
            )
            self.assertEqual(current_registered_palette.status_code, 200, current_registered_palette.text)
            current_retire_request = dict(
                assetId='test-grass',
                expectedRevision=1,
                requestId='retire-unbound',
                expectedGeneration=current_registered_palette.json()['generation'],
            )
            current_retire_result = current_api_client.post(
                '/internal/v1/content/retirement', json=current_retire_request
            )
            self.assertEqual(current_retire_result.status_code, 200, current_retire_result.text)

    def test_moved_billboard_preserves_selected_alias(current_test_case):
        from asset_service.content_map_store import save_content_map_documents
        from asset_service.palette_store import read_map_palette_catalog

        current_document_path, current_map_document, current_attach_result = (
            current_test_case.attach_garden_palette()
        )
        current_object_record = current_map_document['data']['objects'][0]
        with current_test_case.open_runtime_connection() as current_database_connection:
            current_object_record['position']['column'] = 1
            current_move_request = dict(
                requestId='move',
                expectedGeneration=current_attach_result['generation'],
                documents=[
                    dict(
                        path=current_document_path,
                        revision=2,
                        document=current_map_document,
                        preservePalette=True,
                    )
                ],
            )
            save_content_map_documents(current_database_connection, current_move_request)
            current_usage_records = read_map_palette_catalog(current_database_connection, 'plants', 1)['usage'][current_document_path]
            current_test_case.assertEqual(current_usage_records, {'plants.garden': [dict(
                id='plant', layer='billboard', position=dict(column=1, row=0))]})
            current_object_record['id'] = 'new-plant'
            current_move_request.update(requestId='replace', expectedGeneration=current_attach_result['generation'] + 1)
            current_move_request['documents'][0]['revision'] = 3
            with current_test_case.assertRaisesRegex(ValueError, '하나로 결정'):
                save_content_map_documents(current_database_connection, current_move_request)


class PaletteInputTests(unittest.TestCase):
    def test_city_palette_does_not_depend_on_field_documents(self):
        from unittest.mock import patch
        from asset_service.palette_store import read_palette_terrain_codes

        with patch('asset_service.palette_store.read_map_document_records') as read:
            codes = read_palette_terrain_codes(None, 'city')
            self.assertEqual(codes, dict(
                d='dry-soil-branches', s='stone', g='grass', p='paving', w='water',
                h='shallow-water', q='deep-water', r='reed-bed', v='gravel', b='boulder',
            ))
            codes.clear()
            self.assertEqual(read_palette_terrain_codes(None, 'city')['r'], 'reed-bed')
            read.assert_not_called()

    def test_battle_palette_overrides_do_not_change_field_codes(self):
        from unittest.mock import patch
        from asset_service.palette_store import read_palette_terrain_codes, BATTLE_MAP_KIND, FIELD_MAP_KIND

        field = dict(r='reed-bed', g='grass')
        with patch('asset_service.palette_store.read_map_document_records', return_value=dict(data=field)):
            battle = read_palette_terrain_codes(None, BATTLE_MAP_KIND)
            self.assertEqual(battle, dict(g='grass', r='rock', t='thicket', e='reed-bed',
                                          y='tree-base', R='dry-soil-branches'))
            self.assertEqual(read_palette_terrain_codes(None, FIELD_MAP_KIND), dict(r='reed-bed', g='grass'))

    def test_palette_obstacle_names_do_not_replace_movement_tile_ids(self):
        from unittest.mock import patch
        from slime_engine.terrain_costs import battle_cost_surface, field_tile_at
        from asset_service.palette_store import read_palette_terrain_codes, BATTLE_MAP_KIND, FIELD_MAP_KIND

        source = dict(data=dict(r='reed-bed', g='grass'))
        with patch('asset_service.palette_store.read_map_document_records', return_value=source):
            field = read_palette_terrain_codes(None, FIELD_MAP_KIND)
            battle = read_palette_terrain_codes(None, BATTLE_MAP_KIND)
        self.assertEqual(field_tile_at({}, ['r'], field, dict(column=0, row=0)), 'reed-bed')
        self.assertEqual([battle[code] for code in 'rty'], ['rock', 'thicket', 'tree-base'])
        board = battle_cost_surface(dict(terrain=['rty']), 1, dict(boulder=None, wall=None))
        self.assertEqual(board['tiles'], [['boulder', 'wall', 'wall']])
        self.assertEqual(board['blocked'], [dict(column=x, row=0) for x in range(3)])

    def test_invalid_document_precedes_palette_lookup(self):
        from unittest.mock import Mock, patch
        from asset_service.content_map_store import prepare_map_changes

        db = Mock()
        db.execute.return_value.fetchone.return_value = dict(document_revision=1, has_palette=True)
        with patch('asset_service.content_map_store.reconcile_palette_edit') as reconcile:
            for document in (None, {}, dict(managementId='map.test', data={})):
                change = dict(path='terrain/battlefields/test.yaml', revision=1,
                              preservePalette=True, document=document)
                with self.subTest(document=document), self.assertRaises(ValueError):
                    prepare_map_changes(db, [change])
            reconcile.assert_not_called()

    def test_ambiguous_ground_keeps_original_document(self):
        from copy import deepcopy
        from asset_service.map_palettes import restore_palette_references

        slot = dict(position=dict(column=0, row=0), textureKey='grass')
        document = dict(data=dict(terrain=['g'], groundOverrides=[slot]))
        previous = dict(document=dict(data={}), bindings={}, terrainLegend={'g': 'land.grass'})
        choices = {('terrain', 'grass'): ['land.grass'], ('ground', 'grass'): ['land.a', 'land.b']}
        original = deepcopy(document)
        with self.assertRaisesRegex(ValueError, '하나로 결정'):
            restore_palette_references(document, previous, 'battle', {'g': 'grass'}, choices)
        self.assertEqual(document, original)
        previous['document']['data']['groundOverrides'] = [dict(position=slot['position'], entryRef='land.b')]
        restored = restore_palette_references(document, previous, 'battle', {'g': 'grass'}, choices)
        self.assertEqual(restored['document']['data']['groundOverrides'][0]['entryRef'], 'land.b')
        self.assertEqual(document, original)


class PaletteRegistrationLayerTests(unittest.TestCase):
    def test_alias_requires_matching_registration_and_preserves_cliff_name(self):
        from unittest.mock import Mock, patch
        from asset_service.palette_store import read_palette_registration_layers

        path = 'assets/tiles/terrain/blocked/mist-lake-silver-water-v1.png'
        alias = 'mist-lake-silver-water-v2'
        for management_id, expected_alias in [('image.terrain.' + alias, True), ('other', False)]:
            connection = Mock()
            registration = dict(management_id=management_id, document=dict(path=path, source={}))
            connection.execute.side_effect = [[], [registration]]
            with patch('asset_service.palette_store.read_map_document_records', return_value={'data': {}}):
                layers = read_palette_registration_layers(connection)
            self.assertEqual(alias in layers['ground'], expected_alias)
            self.assertEqual(layers['cliff'], {'mist-lake-silver-water-v1'})


class PaletteIndexTests(unittest.TestCase):
    def test_battlefield_subdirectory_is_required_only_for_battlefields(self):
        from unittest.mock import patch
        from asset_service.palette_migration import list_registered_palette_paths

        indexes = {
            'city_layouts/index.yaml': {'layouts': {'port': 'port.yaml'}},
            'field_tiles/index.yaml': {'maps': {'road': 'road.yaml'}},
            'terrain/index.yaml': {'battlefields': {'lake': 'battlefields/lake.yaml'}},
        }

        def read_test_index(connection, path):
            return {'data': {'includes': indexes[path]}}

        with patch('asset_service.palette_migration.read_map_document_records', read_test_index):
            self.assertEqual(list_registered_palette_paths(None), [
                'city_layouts/port.yaml', 'field_tiles/road.yaml', 'terrain/battlefields/lake.yaml',
            ])
            indexes['terrain/index.yaml']['battlefields']['lake'] = 'lake.yaml'
            with self.assertRaisesRegex(ValueError, '경로 불일치'):
                list_registered_palette_paths(None)

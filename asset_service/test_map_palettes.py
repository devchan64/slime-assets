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

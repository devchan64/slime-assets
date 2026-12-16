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

"""빌보드 속성·이미지·일괄 저장과 폐기 검사. test_api의 공통 격리 DB 환경을 사용한다."""

from unittest.mock import patch


class BillboardApiCases:
    def test_register_new_billboard(current_test_case):
        from psycopg.types.json import Jsonb
        current_image_record = dict(imageId='image.scenery.test-pot', version='v1',
            path='assets/billboards/test-pot.png', sha256='b'*64, width=256, height=256,
            publishedPath='/registered-assets/assets/billboards/test-pot.png')
        current_base_generation = current_test_case.current_database_connection.execute(
            'SELECT current_generation FROM content.generations WHERE singleton').fetchone()[0]
        current_request_payload = dict(requestId='register-test-pot', expectedGeneration=current_base_generation, asset=dict(
            assetId='test-pot', assetType='vegetation', name='검증 소품', image=current_image_record,
            properties=current_test_case.current_property_values, metadata={}))
        current_api_path = '/internal/v1/content/billboards'
        with current_test_case.open_asset_test_client() as current_api_client:
            current_missing_response = current_api_client.post(current_api_path, json=current_request_payload)
            current_test_case.assertEqual(current_missing_response.status_code, 422, current_missing_response.text)
            with current_test_case.open_runtime_connection() as current_database_connection:
                current_registration_document = {current_field_name: current_image_record[current_field_name] for current_field_name in ('path','sha256','width','height')}
                current_registration_document['source'] = {'operation':'test'}
                current_database_connection.execute(
                    'INSERT INTO content.asset_registrations VALUES (%s,%s,%s,%s)',
                    (current_image_record['imageId'], 'v1', 'billboard_assets.yaml', Jsonb(current_registration_document)))
            current_invalid_asset = current_request_payload['asset'] | {'image': current_image_record | {'width': 127}}
            current_test_case.assertEqual(current_api_client.post(
                current_api_path, json=current_request_payload | {'asset': current_invalid_asset}).status_code, 422)
            current_first_response = current_api_client.post(current_api_path, json=current_request_payload)
            current_test_case.assertEqual(current_first_response.status_code, 200, current_first_response.text)
            current_test_case.assertEqual(current_first_response.json()['generation'], current_base_generation + 1)
            current_test_case.assertEqual(current_api_client.post(
                current_api_path, json=current_request_payload).json(), current_first_response.json())
            current_duplicate_request = current_request_payload | {'requestId':'second-pot'}
            for current_expected_generation in (current_base_generation, current_base_generation + 1):
                current_test_case.assertEqual(current_api_client.post(current_api_path, json=current_duplicate_request |
                    {'expectedGeneration':current_expected_generation}).status_code, 409)
            current_saved_asset = current_api_client.get(current_api_path + '/test-pot').json()
            current_test_case.assertEqual(current_saved_asset['image'], current_image_record)
            for current_property_name, current_property_value in current_test_case.current_property_values.items():
                current_test_case.assertEqual(current_saved_asset['properties'][current_property_name], current_property_value)

    def test_billboard_retry_across_single_and_batch_routes(self):
        request = dict(requestId='shared-edit', expectedRevision=1, properties=self.current_property_values)
        path = '/internal/v1/content/billboards/test-grass'
        with self.open_asset_test_client() as client:
            saved = client.patch(path, json=request)
            self.assertEqual(saved.status_code, 200, saved.text)
            retry = client.post('/internal/v1/content/billboard-changes',
                                json={'changes': [dict(request, assetId='test-grass')]})
            self.assertEqual(retry.json()['changes'], [saved.json()])
            explicit = dict(request, properties=dict(self.current_property_values, shadowOpacity=0.4))
            self.assertEqual(client.patch(path, json=explicit).status_code, 409)
        receipt = self.current_database_connection.execute(
            'SELECT request_sha256 FROM content.change_receipts WHERE request_id=%s', ('shared-edit',)
        ).fetchone()
        # 기존 클라이언트가 그라데이션을 생략한 단건 요청의 저장 해시다.
        self.assertEqual(receipt[0], 'd19da52e8929549cd0ca41543d01ab78b2795f0685cadf6d57c176419c6f737a')

    def test_billboard_gradient_round_trip(current_test_case):
        with current_test_case.open_asset_test_client() as current_api_client:
            current_asset_path = '/internal/v1/content/billboards/test-grass'
            current_gradient_values = dict(shadowGradientStart=0.25, shadowLengthRatio=0.6, shadowOpacity=0)
            current_request_payload = dict(requestId='gradient-save', expectedRevision=1,
                properties=current_test_case.current_property_values | current_gradient_values)
            current_save_response = current_api_client.patch(current_asset_path, json=current_request_payload)
            current_test_case.assertEqual(current_save_response.status_code, 200, current_save_response.text)
            current_legacy_update = dict(requestId='legacy-update', expectedRevision=2,
                properties={key:value for key,value in current_test_case.current_property_values.items() if key not in current_gradient_values})
            current_test_case.assertEqual(current_api_client.patch(current_asset_path, json=current_legacy_update).status_code, 200)
            current_export_values = current_api_client.post('/internal/v1/content/snapshots/export',json={}).json()['payload']['assets'][0]['properties']
            current_test_case.assertLessEqual(current_gradient_values.items(), current_export_values.items())

    def test_edit_retry_conflict_and_export_completion(current_test_case):
        with current_test_case.open_asset_test_client() as current_api_client:
            current_test_case.assertEqual(current_api_client.get('/internal/v1/content/types').json(),{'types':{'vegetation':'자연물'}})
            current_request_payload={'requestId':'edit-one','expectedRevision':1,'properties':current_test_case.current_property_values | {'anchorY':0.5}}
            current_saved_response=current_api_client.patch('/internal/v1/content/billboards/test-grass',json=current_request_payload)
            current_test_case.assertEqual(current_saved_response.status_code,200,current_saved_response.text)
            current_test_case.assertEqual(current_api_client.patch('/internal/v1/content/billboards/test-grass',json=current_request_payload).json(),current_saved_response.json())
            current_test_case.assertEqual(current_api_client.patch('/internal/v1/content/billboards/test-grass',json=current_request_payload | {'requestId':'other'}).status_code,409)
            current_export_response=current_api_client.post('/internal/v1/content/snapshots/export',json={})
            current_test_case.assertEqual(current_export_response.status_code,200,current_export_response.text)
            current_export_record=current_export_response.json()
            current_test_case.assertEqual(current_export_record['payload']['assets'][0]['properties']['anchorY'],0.5)
            current_test_case.assertTrue(current_api_client.get('/internal/v1/content/status').json()['pending'])
            current_complete_response=current_api_client.post('/internal/v1/content/snapshots/'+current_export_record['runId']+'/complete',json={'payloadHash':current_export_record['payloadHash'],'manifestHash':current_export_record['payloadHash']})
            current_test_case.assertEqual(current_complete_response.status_code,200,current_complete_response.text)
            current_test_case.assertFalse(current_api_client.get('/internal/v1/content/status').json()['pending'])

    def test_batch_rejects_each_duplicate_before_saving(self):
        first = dict(assetId='test-grass', requestId='first', expectedRevision=1,
                     properties=self.current_property_values)
        with self.open_asset_test_client() as client, patch('asset_service.api.save_billboard_property_values') as save:
            cases = ((dict(first, requestId='second'), '에셋 ID'), (dict(first, assetId='other-grass'), '요청 ID'))
            for second, duplicate in cases:
                with self.subTest(asset=second['assetId'], request=second['requestId']):
                    response = client.post('/internal/v1/content/billboard-changes', json={'changes': [first, second]})
                    self.assertEqual(response.status_code, 422, response.text)
                    self.assertIn(duplicate, response.json()['detail'])
            save.assert_not_called()

    def test_batch_failure_rolls_back_and_retry_preserves_revision(current_test_case):
        current_change_record={'assetId':'test-grass','requestId':'batch-grass','expectedRevision':1,
            'properties':current_test_case.current_property_values | {'anchorY':0.6}}
        with current_test_case.open_asset_test_client() as current_api_client:
            current_failed_response=current_api_client.post('/internal/v1/content/billboard-changes',json={'changes':[
                current_change_record,current_change_record | {'assetId':'missing-grass','requestId':'batch-missing'}]})
            current_test_case.assertEqual(current_failed_response.status_code,422,current_failed_response.text)
            current_test_case.assertEqual(current_api_client.get('/internal/v1/content/billboards/test-grass').json()['revision'],1)
            current_test_case.assertEqual(current_api_client.post('/internal/v1/content/billboard-changes',json={'changes':[current_change_record,current_change_record]}).status_code,422)
            current_saved_response=current_api_client.post('/internal/v1/content/billboard-changes',json={'changes':[current_change_record]})
            current_test_case.assertEqual(current_saved_response.status_code,200,current_saved_response.text)
            current_test_case.assertEqual(current_api_client.post('/internal/v1/content/billboard-changes',json={'changes':[current_change_record]}).json(),current_saved_response.json())
            current_test_case.assertEqual(current_api_client.get('/internal/v1/content/billboards/test-grass').json()['revision'],2)

    def test_image_version_is_immutable_and_previous_image_remains(current_test_case):
        current_image_digest = 'b'*64
        current_image_path = 'assets/billboards/versions/'+current_image_digest+'.png'
        current_image_record={'imageId':'image.test-grass','version':'source-sha256-'+current_image_digest,
            'path':current_image_path,'sha256':current_image_digest,'width':128,'height':128,
            'publishedPath':'/assets/'+current_image_path}
        current_save_payload={'requestId':'image-change','expectedRevision':1,
            'properties':current_test_case.current_property_values,'image':current_image_record}
        with current_test_case.open_asset_test_client() as current_api_client:
            for invalid_image_change in ({'version':'v2'}, {'version':'v1'}, {'imageId':'image.other'}, {'sha256':'c'*64}):
                current_test_case.assertEqual(current_api_client.post('/internal/v1/content/billboards/test-grass/image',
                    json=current_save_payload | {'image':current_image_record | invalid_image_change}).status_code,422)
            current_saved_response=current_api_client.post('/internal/v1/content/billboards/test-grass/image',json=current_save_payload)
            current_test_case.assertEqual(current_saved_response.status_code,200,current_saved_response.text)
            current_test_case.assertEqual(current_api_client.post('/internal/v1/content/billboards/test-grass/image',json=current_save_payload).json(),current_saved_response.json())
            current_test_case.assertEqual(current_api_client.post('/internal/v1/content/billboards/test-grass/image',json=current_save_payload | {
                'requestId':'image-conflict','expectedRevision':2,'image':current_image_record | {'width':129}}).status_code,409)
            for current_image_digest in ('a'*64,'b'*64):
                current_test_case.assertEqual(current_api_client.get('/internal/v1/content/images/'+current_image_digest).status_code,200)
            current_test_case.assertEqual(current_api_client.get('/internal/v1/content/images/invalid').status_code,422)
            current_test_case.assertEqual(current_api_client.get('/internal/v1/content/billboards/test-grass').json()['revision'],2)

    def test_retirement_removes_placements_but_preserves_image(current_test_case):
        current_map_document={'managementId':'map.city.test','data':{'rows':['aa'], 'objects':[
            {'id':'grass-one','kind':'billboard','position':{'column':0,'row':0},'textureKey':'test-grass'},
            {'id':'grass-two','kind':'billboard','position':{'column':1,'row':0},'textureKey':'test-grass'}]}}
        with current_test_case.open_asset_test_client() as current_api_client:
            current_seed_response=current_api_client.post('/internal/v1/content/seed/maps',json={
                'documents':{'city_layouts/test.yaml':current_map_document},'buildingProperties':{}})
            current_test_case.assertEqual(current_seed_response.status_code,200,current_seed_response.text)
            property_document_url = '/internal/v1/content/map-document?path=sprite-display-properties.yaml'
            active_properties = current_api_client.get(property_document_url)
            current_test_case.assertEqual(active_properties.status_code, 200, active_properties.text)
            current_test_case.assertIn('test-grass', active_properties.json()['data'])
            current_preview_response=current_api_client.post('/internal/v1/content/retirement-preview',json={'assetId':'test-grass','expectedRevision':1})
            current_test_case.assertEqual(current_preview_response.status_code,200,current_preview_response.text)
            current_test_case.assertEqual(current_preview_response.json()['maps'][0]['removed'],2)
            current_retirement_payload={'assetId':'test-grass','expectedRevision':1,
                'expectedGeneration':current_preview_response.json()['expectedGeneration'],'requestId':'retire-grass'}
            current_test_case.assertEqual(current_api_client.post('/internal/v1/content/retirement',json=current_retirement_payload | {'expectedGeneration':0}).status_code,409)
            current_saved_response=current_api_client.post('/internal/v1/content/retirement',json=current_retirement_payload)
            current_test_case.assertEqual(current_saved_response.status_code,200,current_saved_response.text)
            current_test_case.assertEqual(current_api_client.post('/internal/v1/content/retirement',json=current_retirement_payload).json(),current_saved_response.json())
            changed_request = dict(current_retirement_payload, expectedRevision=2)
            conflict = current_api_client.post('/internal/v1/content/retirement', json=changed_request)
            current_test_case.assertEqual(conflict.status_code, 409)
            current_test_case.assertEqual(current_api_client.get('/internal/v1/content/map-document',params={'path':'city_layouts/test.yaml'}).json()['data']['objects'],[])
            remaining_properties = current_api_client.get(property_document_url)
            current_test_case.assertEqual(remaining_properties.status_code, 200, remaining_properties.text)
            expected_properties = active_properties.json()['data']
            del expected_properties['test-grass']
            current_test_case.assertEqual(remaining_properties.json()['data'], expected_properties)
            current_test_case.assertTrue(current_api_client.get('/internal/v1/content/billboards/test-grass').json()['retired'])
            current_test_case.assertEqual(current_api_client.get('/internal/v1/content/images/'+'a'*64).status_code,200)
            current_export_response=current_api_client.post('/internal/v1/content/snapshots/export',json={})
            current_test_case.assertEqual(current_export_response.json()['payload']['mapRevisions']['city_layouts/test.yaml'],2)

"""효과 등록과 빌보드 리비전 동시성 검사. test_api의 공통 격리 DB 환경을 사용한다."""


class EffectRegistrationApiCases:
    def test_effect_registration_and_waypoint_replacement_are_transactional(current_test_case):
        from uuid import uuid4
        from asset_service.content_effect_assets import hash_effect_asset_document
        current_effect_record={'id':'waypoint-test-old','name':'기존','image':'assets/sprites/effects/waypoint/old.png','animation':'assets/sprites/effects/waypoint/old.json','renderer':'waypoint-animation','columns':4,'rows':2,'frames':8}
        current_replacement_record={**current_effect_record,'id':'waypoint-test-new','name':'새 이펙트'}
        with current_test_case.open_asset_test_client() as current_api_client:
            current_registration_response=current_api_client.post('/internal/v1/content/effects',json=current_effect_record)
            current_test_case.assertEqual(current_registration_response.status_code,200,current_registration_response.text)
            current_test_case.assertEqual(current_api_client.post('/internal/v1/content/effects',json=current_effect_record).status_code,422)
            current_first_export=current_api_client.post('/internal/v1/content/snapshots/export',json={}).json()
            current_test_case.assertEqual(current_first_export['payload']['effects'],[current_effect_record])
            current_request_payload={'requestId':str(uuid4()),'expectedRevision':hash_effect_asset_document(current_effect_record),'effect':current_replacement_record}
            current_test_case.assertEqual(current_api_client.post('/internal/v1/content/effects/waypoint-test-old/replace',json={**current_request_payload,'requestId':12}).status_code,422)
            current_test_case.assertEqual(current_api_client.post('/internal/v1/content/effects/waypoint-test-old/replace',json={**current_request_payload,'effect':{**current_replacement_record,'alignment':{'texture':'test-texture','key':'test-key','alpha':0.5,'target':[0,0,1,1],'frames':[[0,0,1,1]]*8}}}).status_code,422)
            current_test_case.assertEqual(current_api_client.post('/internal/v1/content/effects',json={**current_replacement_record,'renderer':'fog'}).status_code,422)
            current_replacement_response=current_api_client.post('/internal/v1/content/effects/waypoint-test-old/replace',json=current_request_payload)
            current_test_case.assertEqual(current_replacement_response.status_code,200,current_replacement_response.text)
            current_test_case.assertEqual(current_api_client.post('/internal/v1/content/effects/waypoint-test-old/replace',json=current_request_payload).json(),current_replacement_response.json())
            current_test_case.assertEqual(current_api_client.post('/internal/v1/content/effects/waypoint-test-old/replace',json={**current_request_payload,'effect':{**current_replacement_record,'name':'다른 입력'}}).status_code,409)
            current_result_values=current_api_client.get('/internal/v1/content/effects').json()['effects']
            current_test_case.assertEqual(current_result_values,[current_replacement_record])
            current_complete_response=current_api_client.post('/internal/v1/content/snapshots/'+current_first_export['runId']+'/complete',json={'payloadHash':current_first_export['payloadHash'],'manifestHash':current_first_export['payloadHash']})
            current_test_case.assertEqual(current_complete_response.status_code,200,current_complete_response.text)
            current_test_case.assertTrue(current_api_client.get('/internal/v1/content/status').json()['pending'])
            current_second_export=current_api_client.post('/internal/v1/content/snapshots/export',json={}).json()
            current_test_case.assertEqual(current_second_export['payload']['effects'],[current_replacement_record])
            current_test_case.assertEqual(current_second_export['payload']['generation'],current_replacement_response.json()['generation'])
            current_complete_response=current_api_client.post('/internal/v1/content/snapshots/'+current_second_export['runId']+'/complete',json={'payloadHash':current_second_export['payloadHash'],'manifestHash':current_second_export['payloadHash']})
            current_test_case.assertEqual(current_complete_response.status_code,200,current_complete_response.text)
            current_test_case.assertFalse(current_api_client.get('/internal/v1/content/status').json()['pending'])

    def test_reviewed_effect_registration_checks_billboard_revision_in_transaction(current_test_case):
        current_alignment_values={'texture':'test-grass','key':'test-glow','alpha':0.5,'target':[0,0,1,1],'frames':[[0,0,1,1]]*8}
        current_effect_record={'id':'test-billboard-glow','name':'발광','image':'assets/sprites/effects/test.png','renderer':'billboard-glow','columns':4,'rows':2,'frames':8,'alignment':current_alignment_values}
        with current_test_case.open_asset_test_client() as current_api_client:
            current_saved_response=current_api_client.patch('/internal/v1/content/billboards/test-grass',json={'requestId':'effect-target-edit','expectedRevision':1,'properties':current_test_case.current_property_values | {'anchorY':0.5}})
            current_test_case.assertEqual(current_saved_response.status_code,200,current_saved_response.text)
            current_test_case.assertEqual(current_api_client.post('/internal/v1/content/effects/reviewed',json={'effect':current_effect_record,'expectedBillboardRevision':1}).status_code,409)
            current_test_case.assertEqual(current_api_client.get('/internal/v1/content/effects').json()['effects'],[])
            current_test_case.assertEqual(current_api_client.post('/internal/v1/content/effects/reviewed',json={'effect':current_effect_record,'expectedBillboardRevision':True}).status_code,422)
            current_test_case.assertEqual(current_api_client.post('/internal/v1/content/effects/reviewed',json={'effect':{**current_effect_record,'renderer':'fog'},'expectedBillboardRevision':2}).status_code,422)
            current_test_case.assertEqual(current_api_client.post('/internal/v1/content/effects/reviewed',json={'effect':{**current_effect_record,'alignment':{**current_alignment_values,'texture':'missing-billboard'}},'expectedBillboardRevision':2}).status_code,409)
            current_saved_response=current_api_client.post('/internal/v1/content/effects/reviewed',json={'effect':current_effect_record,'expectedBillboardRevision':2})
            current_test_case.assertEqual(current_saved_response.status_code,200,current_saved_response.text)
            current_test_case.assertEqual(current_api_client.get('/internal/v1/content/effects').json()['effects'],[current_effect_record])

    def test_reviewed_effect_registration_rejects_retired_target(current_test_case):
        current_effect_record={'id':'retired-glow','name':'발광','image':'assets/sprites/effects/test.png','renderer':'billboard-glow','columns':4,'rows':2,'frames':8,'alignment':{'texture':'test-grass','key':'retired-glow','alpha':0.5,'target':[0,0,1,1],'frames':[[0,0,1,1]]*8}}
        current_test_case.current_database_connection.execute("UPDATE content.billboard_assets SET retired=true WHERE asset_id='test-grass'")
        with current_test_case.open_asset_test_client() as current_api_client:
            current_response_value=current_api_client.post('/internal/v1/content/effects/reviewed',json={'effect':current_effect_record,'expectedBillboardRevision':1})
            current_test_case.assertEqual(current_response_value.status_code,409,current_response_value.text)
            current_test_case.assertEqual(current_api_client.get('/internal/v1/content/effects').json()['effects'],[])

    def test_reviewed_effect_registration_waits_for_concurrent_billboard_change(current_test_case):
        from concurrent.futures import ThreadPoolExecutor, TimeoutError
        from threading import Event
        current_alignment_values={'texture':'test-grass','key':'concurrent-glow','alpha':0.5,'target':[0,0,1,1],'frames':[[0,0,1,1]]*8}
        current_effect_record={'id':'concurrent-glow','name':'발광','image':'assets/sprites/effects/test.png','renderer':'billboard-glow','columns':4,'rows':2,'frames':8,'alignment':current_alignment_values}
        current_started_event=Event()
        def submit_reviewed_registration():
            with current_test_case.open_asset_test_client() as current_api_client:
                current_started_event.set()
                return current_api_client.post('/internal/v1/content/effects/reviewed',json={'effect':current_effect_record,'expectedBillboardRevision':1}).status_code
        with ThreadPoolExecutor(max_workers=1) as current_executor_pool:
            with current_test_case.open_runtime_connection() as current_database_connection:
                current_database_connection.execute('SELECT current_generation FROM content.generations WHERE singleton=true FOR UPDATE')
                current_response_future=current_executor_pool.submit(submit_reviewed_registration)
                current_test_case.assertTrue(current_started_event.wait(3))
                with current_test_case.assertRaises(TimeoutError):
                    current_response_future.result(timeout=0.2)
                current_database_connection.execute("UPDATE content.billboard_assets SET asset_revision=asset_revision+1 WHERE asset_id='test-grass'")
                current_database_connection.execute('UPDATE content.generations SET current_generation=current_generation+1 WHERE singleton=true')
            current_test_case.assertEqual(current_response_future.result(timeout=5),409)
        with current_test_case.open_asset_test_client() as current_api_client:
            current_test_case.assertEqual(current_api_client.get('/internal/v1/content/effects').json()['effects'],[])

    def test_effect_registration_rejects_concurrent_alignment_collisions(current_test_case):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        current_alignment_values={'texture':'test-texture','key':'test-key','alpha':0.5,'target':[0,0,1,1],'frames':[[0,0,1,1] for current_frame_index in range(8)]}
        current_effect_record={'id':'test-glow-one','name':'발광','image':'assets/sprites/effects/test.png','renderer':'fog','columns':4,'rows':2,'frames':8,'alignment':current_alignment_values}
        current_start_barrier=Barrier(2)
        def submit_effect_registration(current_submitted_record):
            with current_test_case.open_asset_test_client() as current_api_client:
                current_start_barrier.wait(timeout=10)
                return current_api_client.post('/internal/v1/content/effects',json=current_submitted_record).status_code
        with ThreadPoolExecutor(max_workers=2) as current_executor_pool:
            current_status_values=list(current_executor_pool.map(submit_effect_registration,[current_effect_record,{**current_effect_record,'id':'test-glow-two','alignment':{**current_alignment_values,'key':'other-key'}}]))
        current_test_case.assertEqual(sorted(current_status_values),[200,422])
        with current_test_case.open_asset_test_client() as current_api_client:
            current_key_collision={**current_effect_record,'id':'test-glow-three','alignment':{**current_alignment_values,'texture':'other-texture','key':'other-key' if current_status_values[1]==200 else 'test-key'}}
            current_test_case.assertEqual(current_api_client.post('/internal/v1/content/effects',json=current_key_collision).status_code,422)
            current_test_case.assertEqual(len(current_api_client.get('/internal/v1/content/effects').json()['effects']),1)

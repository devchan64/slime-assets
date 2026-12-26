"""원장 배치 계약과 로컬 재시작 대상 확인."""
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from asset_service.content_map_documents import split_map_document_records, validate_battlefield_registered_objects
from scripts import stop_asset_server


class StartupGuardTests(unittest.TestCase):
    def test_fog_survives_field_tile_edit(current_test_case):
        from asset_service.terrain_effects import validate_terrain_effect_records
        current_fog_record = dict(id='lake-fog', kind='fog', version=2, position=dict(column=7, row=7),
                                  color='#eef6ff', radius=2, intensity=0.38, periodMs=27200, height=16, seed=19)
        validate_terrain_effect_records([current_fog_record], 32, 32)
        for current_invalid_values in (dict(version=1), dict(radius=1.99), dict(count=3)):
            with current_test_case.subTest(change=current_invalid_values), current_test_case.assertRaises(ValueError):
                validate_terrain_effect_records([current_fog_record | current_invalid_values], 32, 32)
        del current_fog_record['position']
        with current_test_case.assertRaises(ValueError):
            validate_terrain_effect_records([current_fog_record | dict(objectId='reed')], 32, 32)

    def test_explicit_grid_uses_terrain_instead_of_obstacle_links(self):
        from asset_service.content_map_documents import battlefield_grid

        data = dict(columns=6, rows=2, obstacleLayout='explicit', terrain=['brtxyk', 'gReABC'],
                    objects=[dict(role='obstacle', blockedCells=[[0, 1]])])
        self.assertEqual(battlefield_grid(data), (6, 2, {(x, 0) for x in range(6)}))
        with self.assertRaisesRegex(ValueError, '필드 크기 불일치'):
            battlefield_grid(dict(data, rows=3, obstacleLayout='automatic'))

    def test_battlefield_metadata_preserves_spawn_order_for_large_units(self):
        from slime_engine.spawn import plan_formation, spawn_positions

        field = dict(columns=4, rows=3, terrain=['gggg'] * 3, obstacleLayout='explicit',
                     allySpawns=[[0, 0], [1, 0], [0, 1], [1, 1]],
                     enemySpawns=[[3, 2], [2, 2], [3, 1], [2, 1]])
        document = dict(managementId='sample', data=field)
        validate_battlefield_registered_objects(document, {})
        metadata, *_ = split_map_document_records('terrain/battlefields/sample.yaml', document)
        board = dict(columns=4, rows=3, blocked=[], **spawn_positions(metadata))
        self.assertEqual(board['enemySpawns'][0], dict(column=3, row=2))
        enemy = dict(side='enemy', sizeClass='large', position=board['enemySpawns'][0])
        ally = dict(side='ally', position=board['allySpawns'][0])
        self.assertEqual(plan_formation(board, [ally, enemy]), [(enemy, enemy['position']), (ally, ally['position'])])
        board['enemySpawns'][0]['column'] = 1
        self.assertEqual(field['enemySpawns'][0], [3, 2])

    def test_battlefield_split_preserves_target_order_at_minimum_range(self):
        from slime_engine.spawn import spawn_positions
        from slime_engine.targeting import preferred_target

        field = dict(columns=4, rows=3, terrain=['gggg'] * 3, obstacleLayout='explicit',
                     allySpawns=[[0, 0], [1, 0], [0, 1], [1, 1]],
                     enemySpawns=[[2, 1], [3, 1], [2, 2], [3, 2]])
        document = dict(managementId='sample', data=field)
        validate_battlefield_registered_objects(document, {})
        metadata, *_ = split_map_document_records('terrain/battlefields/sample.yaml', document)
        starts = spawn_positions(metadata)
        actor = dict(position=starts['allySpawns'][-1], range=[2, 2])
        enemies = [dict(position=pos) for pos in starts['enemySpawns']]
        self.assertEqual(preferred_target(actor, enemies)['position'], dict(column=3, row=1))
        self.assertEqual(metadata['enemySpawns'], [[2, 1], [3, 1], [2, 2], [3, 2]])

    def test_registered_terrain_and_large_enemy_limit_ally_routes(self):
        from slime_engine.battle_routes import battle_routes, occupied_cells
        from slime_engine.battlefield import explicit_movement_grid
        from slime_engine.spawn import spawn_positions

        field = dict(columns=4, rows=3, terrain=['gggg', 'gggg', 'gggg'], obstacleLayout='explicit',
                     elevations=['0022', '0000', '0000'],
                     allySpawns=[[0, 0], [1, 0], [0, 1], [1, 1]],
                     enemySpawns=[[3, 2], [2, 2], [3, 1], [2, 1]])
        validate_battlefield_registered_objects(dict(data=field), {})
        columns, rows, _, heights = explicit_movement_grid(field)
        board = dict(columns=columns, rows=rows, elevations=heights, **spawn_positions(field))
        enemy = dict(sizeClass='large', position=board['enemySpawns'][0])
        ally = dict(position=board['allySpawns'][0])
        occupied = occupied_cells(board, [], [enemy])
        reached = {(pos['column'], pos['row']) for _, pos, _ in battle_routes(board, ally, occupied)}
        self.assertEqual(reached, {(x, y) for x in range(2) for y in range(3)})
        self.assertEqual(field['elevations'], ['0022', '0000', '0000'])

    def test_ground_override_error_precedes_spawn_validation(self):
        field = dict(columns=4, rows=3, terrain=['gggg'] * 3, obstacleLayout='explicit',
                     groundOverrides=[{}], allySpawns=[], enemySpawns=[])
        with self.assertRaisesRegex(ValueError, '지면 외형'):
            validate_battlefield_registered_objects(dict(data=field), {})
        tile = dict(position=dict(column=0, row=0), textureKey='grass')
        field['groundOverrides'] = [dict(tile, textureKey='mist-lake-deep-water-v1')]
        with self.assertRaisesRegex(ValueError, '허용되지 않은 지면 외형'):
            validate_battlefield_registered_objects(dict(data=field), {})
        field['groundOverrides'] = [tile, tile]
        with self.assertRaisesRegex(ValueError, '지면 외형 좌표'):
            validate_battlefield_registered_objects(dict(data=field), {})
        field['groundOverrides'] = [tile]
        with self.assertRaisesRegex(ValueError, '스폰 후보 오류: allySpawns'):
            validate_battlefield_registered_objects(dict(data=field), {})

    def test_battlefield_registered_scenery_contract(current_test_case):
        current_object_record = dict(id='fern', kind='decoration', textureKey='fern', position=dict(column=2, row=1))
        current_document_record = dict(data=dict(columns=4, rows=3, terrain=['gggg'] * 3, obstacleLayout='explicit',
            allySpawns=[[0,0],[1,0],[0,1],[1,1]], enemySpawns=[[3,2],[2,2],[3,1],[2,1]], objects=[current_object_record]))
        current_property_record = dict(retired=False, footprint_columns=2, footprint_rows=1, blocks_movement=False)
        current_property_catalog = {'fern': current_property_record}
        validate_battlefield_registered_objects(current_document_record, current_property_catalog)
        for current_change_values in (dict(retired=True), dict(footprint_columns=None),
                                      dict(footprint_columns=3), dict(blocks_movement=True)):
            with current_test_case.subTest(change=current_change_values):
                with current_test_case.assertRaises(ValueError):
                    validate_battlefield_registered_objects(current_document_record,
                        {'fern': current_property_record | current_change_values})
        with current_test_case.assertRaises(ValueError):
            validate_battlefield_registered_objects(current_document_record, {})
        with current_test_case.assertRaisesRegex(ValueError, '지형과 필드 크기 불일치'):
            validate_battlefield_registered_objects({'data': current_document_record['data'] | {'terrain': ['gggg']}}, current_property_catalog)
        for current_invalid_values in (dict(obstacleLayout='automatic'), dict(bridges=[{}]), dict(enemySpawns=[[3,2],[2,2],[3,1],[0,2]])):
            with current_test_case.subTest(change=current_invalid_values), current_test_case.assertRaises(ValueError):
                validate_battlefield_registered_objects({'data': current_document_record['data'] | current_invalid_values}, current_property_catalog)
        for code in 'whqbrtxyk':
            with current_test_case.subTest(code=code), current_test_case.assertRaises(ValueError):
                validate_battlefield_registered_objects(dict(data=current_document_record['data'] |
                    dict(terrain=['ggg'+code,'gggg','gggg'])),current_property_catalog)
        with current_test_case.assertRaisesRegex(ValueError, '지면 외형'):
            validate_battlefield_registered_objects(dict(data=current_document_record['data'] |
                dict(groundOverrides=[dict(textureKey='mist-lake-deep-water-v1')])),current_property_catalog)
        current_object_record.update(role='obstacle',blockedCells=[[2,0]],position=dict(column=2,row=0))
        current_document_record['data']['terrain'][0]='ggbg'
        validate_battlefield_registered_objects(current_document_record,
            {'fern': current_property_record | {'blocks_movement': True}})

    def test_registered_obstacle_requires_unique_links_including_origin(self):
        from asset_service.content_map_documents import battlefield_obstacle_cells

        obstacle = dict(textureKey='rock', role='obstacle', position=dict(column=1, row=0))
        catalog = dict(rock=dict(retired=False, footprint_columns=2, footprint_rows=1, blocks_movement=False))
        blocked = {(1, 0), (2, 0)}
        for cells in ([], [[2, 0]], [[1, 0], [1, 0]], [[True, 0]]):
            with self.subTest(cells=cells), self.assertRaisesRegex(ValueError, '잘못된 차단 좌표'):
                battlefield_obstacle_cells(dict(obstacle, blockedCells=cells), catalog, 3, 1, blocked)
        partial = dict(obstacle, blockedCells=[[1, 0]])
        self.assertEqual(battlefield_obstacle_cells(partial, catalog, 3, 1, blocked), {(1, 0)})

    def test_registered_obstacle_coverage_is_local_to_each_validation(self):
        field = dict(columns=4, rows=3, terrain=['ggbb', 'gggg', 'gggg'], obstacleLayout='explicit',
                     allySpawns=[[0,0],[1,0],[0,1],[1,1]], enemySpawns=[[3,2],[2,2],[3,1],[2,1]])
        rock = dict(textureKey='rock', role='obstacle', position=dict(column=2, row=0), blockedCells=[[2, 0]])
        catalog = dict(rock=dict(retired=False, footprint_columns=2, footprint_rows=1, blocks_movement=False))
        for heights in (['0000'], ['0000', '0000', '00x0']):
            with self.subTest(heights=heights), self.assertRaisesRegex(ValueError, '지면 높이'):
                validate_battlefield_registered_objects(dict(data=dict(field, elevations=heights)), catalog)
        field['objects'] = [rock, rock]
        with self.assertRaisesRegex(ValueError, '중복된 장애물'):
            validate_battlefield_registered_objects(dict(data=field), catalog)
        field['objects'] = [rock]
        with self.assertRaisesRegex(ValueError, '표시가 없는'):
            validate_battlefield_registered_objects(dict(data=field), catalog)
        rock['blockedCells'].append([3, 0])
        validate_battlefield_registered_objects(dict(data=field), catalog)

    def test_battlefield_object_metadata(current_test_case):
        current_document_path = 'terrain/battlefields/example.yaml'
        current_object_record = dict(id='rock', kind='decoration', textureKey='rock',
                                     position=dict(column=0, row=0), role='obstacle', blockedCells=[[0, 0]])
        current_document_record = dict(managementId='example', data=dict(
            terrain=['bb'], obstacleLayout='explicit', objects=[current_object_record]))
        current_object_metadata = split_map_document_records(current_document_path, current_document_record)[4][0][-1]
        current_test_case.assertEqual(current_object_metadata, dict(kind='decoration', role='obstacle', blockedCells=[[0, 0]]))
        with current_test_case.assertRaisesRegex(ValueError, 'field_tiles/example'):
            split_map_document_records('field_tiles/example.yaml', current_document_record)
        for current_invalid_cells in ([], [[1, 0]], [[False, 0]], [[0, 0], [0, 0]], [[0, 0], [0, 1]], 'bad'):
            current_object_record['blockedCells'] = current_invalid_cells
            with current_test_case.assertRaises(ValueError):
                split_map_document_records(current_document_path, current_document_record)
        for current_invalid_role in ('scenery', 'unknown'):
            current_object_record.update(role=current_invalid_role, blockedCells=[[0, 0]])
            with current_test_case.assertRaises(ValueError):
                split_map_document_records(current_document_path, current_document_record)

    def test_registered_obstacle_size(current_test_case):
        current_object_record = dict(id='gate',kind='decoration',textureKey='gate',position=dict(column=0,row=0),
            role='obstacle',blockedCells=[[0,0],[2,1]])
        current_document_record = dict(managementId='gate',data=dict(terrain=['bbb','bbb'],obstacleLayout='explicit',
            objects=[current_object_record]))
        split_map_document_records('terrain/battlefields/gate.yaml',current_document_record,{'gate':(3,2)})
        with current_test_case.assertRaises(ValueError):
            split_map_document_records('terrain/battlefields/gate.yaml',current_document_record,{'gate':(2,2)})

    def test_map_save_rejects_blocked_cells_outside_registered_footprint(current_test_case):
        from asset_service.content_map_store import save_content_map_documents

        current_document_path = 'terrain/battlefields/example.yaml'
        current_document_record = {'managementId': 'example', 'data': {
            'columns': 4, 'rows': 3, 'terrain': ['ggbb','gggg','gggg'], 'obstacleLayout': 'explicit',
            'allySpawns': [[0,0],[1,0],[0,1],[1,1]], 'enemySpawns': [[3,2],[2,2],[3,1],[2,1]],
            'objects': [{'id': 'rock', 'kind': 'decoration', 'textureKey': 'rock',
                'position': {'column': 2, 'row': 0}, 'role': 'obstacle', 'blockedCells': [[2,0],[3,0]]}]}}
        current_request_record = {'requestId': 'footprint-check', 'expectedGeneration': 1,
            'documents': [{'path': current_document_path, 'revision': 1, 'document': current_document_record}]}
        current_database_connection = Mock()
        def execute_database_query(current_query_text, *current_query_parameters):
            current_query_result = Mock()
            if 'content.generations' in current_query_text:
                current_query_result.fetchone.return_value = {'current_generation': 1}
            elif 'content.change_receipts' in current_query_text:
                current_query_result.fetchone.return_value = None
            elif 'content.map_documents' in current_query_text:
                current_query_result.fetchone.return_value = {'management_id': 'example', 'document_revision': 1}
            elif 'content.billboard_assets' in current_query_text:
                current_query_result.fetchall.return_value = [{'asset_id': 'rock', 'retired': False,
                    'footprint_columns': 1, 'footprint_rows': 1, 'blocks_movement': True}]
            else:
                current_test_case.fail('검증 전에 DB 변경을 시도했습니다: ' + current_query_text)
            return current_query_result
        current_database_connection.execute.side_effect = execute_database_query
        with patch('asset_service.content_map_store.read_map_document_records', return_value=current_document_record):
            with current_test_case.assertRaisesRegex(ValueError, '잘못된 차단 좌표'):
                save_content_map_documents(current_database_connection, current_request_record)

    def test_battlefield_obstacles_cannot_share_blocked_cells(current_test_case):
        current_first_object = dict(id='first-rock', kind='decoration', textureKey='rock',
            position=dict(column=0, row=0), role='obstacle', blockedCells=[[0, 0], [1, 0]])
        current_second_object = dict(id='second-rock', kind='decoration', textureKey='rock',
            position=dict(column=1, row=0), role='obstacle', blockedCells=[[1, 0]])
        current_document_record = dict(managementId='example', data=dict(
            terrain=['bb'], obstacleLayout='explicit', objects=[current_first_object, current_second_object]))
        with current_test_case.assertRaisesRegex(ValueError, '다른 장애물과 차단 좌표 중복'):
            split_map_document_records('terrain/battlefields/example.yaml', current_document_record, {'rock': (2, 1)})
        current_first_object['blockedCells'] = [[0, 0]]
        current_test_case.assertEqual(len(split_map_document_records(
            'terrain/battlefields/example.yaml', current_document_record, {'rock': (2, 1)})[4]), 2)

    def test_refuse_changed_or_ambiguous_listener(current_test_case):
        for current_process_list in ([], [23, 24], [24]):
            with patch.object(stop_asset_server, 'find_asset_listener_process', return_value=current_process_list), \
                    patch.object(stop_asset_server.os, 'pidfd_open') as current_open_handle:
                with current_test_case.assertRaises(RuntimeError):
                    stop_asset_server.stop_asset_listener_process(8791, Path.cwd(), 23)
                current_open_handle.assert_not_called()

    def test_listener_replacement_after_open_cancels_signal(self):
        with patch.object(stop_asset_server, 'find_asset_listener_process', side_effect=[[23], [24]]), \
                patch.object(stop_asset_server.os, 'pidfd_open', return_value=42), \
                patch.object(stop_asset_server.signal, 'pidfd_send_signal') as send, \
                patch.object(stop_asset_server.os, 'close') as close:
            with self.assertRaisesRegex(RuntimeError, '변경'):
                stop_asset_server.stop_asset_listener_process(8791, Path.cwd(), 23)
            send.assert_not_called()
            close.assert_called_once_with(42)

    def test_disappearing_unrelated_descriptor_preserves_listener(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as folder:
            process_root = Path(folder)
            descriptors = process_root / 'fd'
            descriptors.mkdir()
            with patch.object(Path, 'iterdir', return_value=[descriptors / '7', descriptors / '8']), \
                    patch.object(stop_asset_server.os, 'readlink', side_effect=[FileNotFoundError(), 'socket:[123]']):
                self.assertTrue(stop_asset_server.process_owns_listener(process_root, {'socket:[123]'}))

    def test_restart_waits_for_original_process_exit(self):
        for events in ([(42, stop_asset_server.select.POLLIN)], [], [(42, stop_asset_server.select.POLLNVAL)]):
            with self.subTest(events=events), \
                    patch.object(stop_asset_server, 'find_asset_listener_process', return_value=[23]), \
                    patch.object(stop_asset_server.os, 'pidfd_open', return_value=42), \
                    patch.object(stop_asset_server.signal, 'pidfd_send_signal') as send, \
                    patch.object(stop_asset_server.select, 'poll') as poll, \
                    patch.object(stop_asset_server.os, 'close') as close:
                poll.return_value.poll.return_value = events
                if events == [(42, stop_asset_server.select.POLLIN)]:
                    stop_asset_server.stop_asset_listener_process(8791, Path.cwd(), 23)
                else:
                    with self.assertRaisesRegex(RuntimeError, '재시작을 중단'):
                        stop_asset_server.stop_asset_listener_process(8791, Path.cwd(), 23)
                send.assert_called_once_with(42, stop_asset_server.signal.SIGTERM)
                poll.return_value.register.assert_called_once_with(42, stop_asset_server.select.POLLIN)
                poll.return_value.poll.assert_called_once_with(60_000)
                close.assert_called_once_with(42)

    def test_database_start_requires_explicit_consent(current_test_case):
        from asset_service.ledger_sync import confirm_pending_database_start
        with patch('sys.stdin.isatty', return_value=False), patch('builtins.input') as current_prompt_input:
            current_test_case.assertFalse(confirm_pending_database_start())
            current_prompt_input.assert_not_called()
        with patch('sys.stdin.isatty', return_value=True), patch('builtins.input', side_effect=['', 'N', 'yes', EOFError]):
            current_test_case.assertFalse(confirm_pending_database_start())
            current_test_case.assertFalse(confirm_pending_database_start())
            current_test_case.assertTrue(confirm_pending_database_start())
            current_test_case.assertFalse(confirm_pending_database_start())


class AssetListenerProbeTests(unittest.TestCase):
    def test_invalid_port_never_reaches_socket(self):
        from scripts.probe_asset_server import parse_listen_port

        for invalid_port_text in ('', '0', '65536', '-1', '１２'):
            with self.assertRaises(ValueError):
                parse_listen_port(invalid_port_text)
        self.assertEqual(parse_listen_port('65535'), 65535)

    @patch('scripts.probe_asset_server.socket.socket')
    @patch('scripts.probe_asset_server.http.client.HTTPConnection')
    def test_busy_port_requires_valid_status(self, create_http_connection, create_probe_socket):
        from scripts.probe_asset_server import probe_asset_listener

        self.assertEqual(probe_asset_listener(8791), 0)
        create_http_connection.assert_not_called()
        create_probe_socket.return_value.__enter__.return_value.bind.side_effect = OSError()
        current_http_connection = create_http_connection.return_value
        current_http_response = current_http_connection.getresponse.return_value
        with patch.dict('os.environ', ASSET_SERVICE_AUTH_MODE='local-loopback'):
            for current_http_status, current_payload_bytes, expected_probe_status in (
                (200, b'{"generation":1,"pending":false}', 10),
                (200, b'{"generation":true,"pending":false}', 11),
                (200, b'{"generation":false,"pending":true}', 11),
                (200, b'{"generation":-1,"pending":false}', 11),
                (200, b'{"generation":"1","pending":true}', 11),
                (200, b'{"generation":1.0,"pending":false}', 11),
                (200, b'{"generation":0,"pending":0}', 11),
                (200, b'{"generation":0,"pending":true}', 10),
                (401, b'{"generation":1,"pending":false}', 11),
                (200, b'{}', 11),
                (200, b'broken', 11),
            ):
                current_http_connection.close.reset_mock()
                current_http_response.status = current_http_status
                current_http_response.read.return_value = current_payload_bytes
                self.assertEqual(probe_asset_listener(8791), expected_probe_status)
                current_http_connection.close.assert_called_once()
            current_http_connection.close.reset_mock()
            current_http_connection.request.assert_called_with('GET', '/internal/v1/content/status', headers={})
            current_http_connection.request.side_effect = TimeoutError()
            self.assertEqual(probe_asset_listener(8791), 11)
            current_http_connection.close.assert_called_once()
            create_http_connection.reset_mock()
        with patch.dict('os.environ', {}, clear=True):
            self.assertEqual(probe_asset_listener(8791), 11)
            create_http_connection.assert_not_called()

"""교량 양 끝의 경계와 상판 판정을 편집·복원 공통 계약으로 검사한다."""

from unittest import TestCase
from unittest.mock import patch

from slime_engine.terrain import field_elevations, permits_field_step

from asset_service import terrain_bridges as bridges


class TerrainBridgeTests(TestCase):
    def setUp(self):
        self.bridge = dict(
            id='crossing',
            material='stone',
            elevation=2,
            start=dict(column=0, row=0),
            end=dict(column=3, row=0),
        )

    def test_validated_bridge_keeps_endpoint_costs_and_uses_road_on_deck(self):
        from slime_engine.terrain_costs import field_tile_at

        source = dict(columns=4, rows=1, terrainMovementVersion=2, bridges=[self.bridge], elevations=['2002'])
        bridges.validate_map_bridges(source)
        codes = dict(g='grass', w='water', s='stone')
        tiles = [field_tile_at(source, ['gwws'], codes, dict(column=x, row=0)) for x in range(4)]
        self.assertEqual(tiles, ['grass', 'road', 'road', 'stone'])

    def test_validated_bridge_uses_deck_height_and_rejects_side_entry(self):
        source = dict(columns=4, rows=2, terrainMovementVersion=2,
                      bridges=[self.bridge], elevations=['2002', '2222'])
        bridges.validate_map_bridges(source)
        terrain = dict(source, elevations=field_elevations(source))
        deck = dict(column=1, row=0)
        side = dict(column=1, row=1)
        self.assertTrue(permits_field_step(terrain, self.bridge['start'], deck, walkable={(1, 0)}))
        self.assertFalse(permits_field_step(terrain, side, deck, walkable={(1, 0)}))
        self.assertEqual(source['elevations'], ['2002', '2222'])

    def test_outside_endpoint_rejected_before_enumerating_span(self):
        for reverse in (False, True):
            record = dict(self.bridge, end=dict(column=4, row=0))
            if reverse:
                record['start'], record['end'] = record['end'], record['start']
            bridge = bridges.TerrainBridgeDefinition.model_validate(record)
            with self.subTest(reverse=reverse), patch('slime_engine.bridges.enumerate_bridge_cells') as cells:
                with self.assertRaisesRegex(ValueError, '맵 범위'):
                    bridges.validate_bridge_geometry([bridge], [[2, 0, 0, 2]], 4, 1)
                cells.assert_not_called()

    def test_reverse_span_has_interior_deck_only(self):
        bridge = dict(self.bridge, start=dict(column=0, row=3), end=dict(column=0, row=0))
        surface = dict(bridges=[bridge])
        cells = bridges.enumerate_bridge_cells(bridge)
        self.assertEqual([cell['row'] for cell in cells], [3, 2, 1, 0])
        self.assertIsNone(bridges.find_bridge_surface(cells[0], surface))
        self.assertIs(bridges.find_bridge_surface(cells[1], surface), bridge)
        self.assertTrue(bridges.resolve_bridge_step(cells[0], cells[1], surface))
        self.assertFalse(bridges.resolve_bridge_step(cells[1], dict(column=1, row=2), surface))

    def test_field_import_and_edit_apply_the_same_height_rules_without_rewriting_rows(self):
        from asset_service.content_map_documents import split_map_document_records
        from asset_service.content_map_store import validate_map_field_changes

        path = 'terrain/maps/a.yaml'
        data = dict(columns=2, rows=1, terrainMovementVersion=2)
        document = dict(managementId='map', data=data)
        for heights in (None, [[-1, 0]], [[1, 21]], [['1', 2]], ['０１']):
            data['elevations'] = heights
            with self.subTest(heights=heights):
                with self.assertRaises(ValueError):
                    split_map_document_records(path, document)
                with self.assertRaises(ValueError):
                    validate_map_field_changes(path, document, document, {'management_id': 'map'})
        data['elevations'] = ['09']
        validate_map_field_changes(path, document, document, {'management_id': 'map'})
        _, formats, cells, _, _ = split_map_document_records(path, document)
        self.assertEqual(formats['elevations']['format'], 'string')
        self.assertEqual(cells[-1][-1], '9')
        self.assertEqual(data['elevations'], ['09'])

    def test_map_change_checks_heights_outside_bridge_without_rewriting_rows(self):
        from asset_service.content_map_store import validate_map_field_changes

        def validate(path, heights):
            data = dict(columns=2, rows=1, elevations=heights)
            document = dict(managementId='map', data=data)
            validate_map_field_changes(path, document, document, {'management_id': 'map'})
            self.assertIs(data['elevations'], heights)

        for path in ('terrain/maps/a.yaml', 'city_layouts/a.yaml'):
            validate(path, ['01'])
            for heights in (['0'], ['0x'], [[0, False]], [[0, 1.5]]):
                with self.subTest(path=path, heights=heights), self.assertRaises(ValueError):
                    validate(path, heights)
        validate('city_layouts/a.yaml', None)
        with self.assertRaises(ValueError):
            validate('terrain/maps/a.yaml', None)

    def test_editor_rejects_invalid_bridge_list_or_height_grid(self):
        from asset_service.content_map_store import validate_map_field_changes

        surface = dict(columns=4, rows=1, bridges=[self.bridge], elevations=[[2, 0, 0, 2]])
        before = dict(managementId='map', data=surface)
        for change in (
            dict(bridges=None),
            dict(bridges={}),
            dict(elevations=[[2, 0]]),
            dict(elevations=[[2, None, 0, 2]]),
            dict(elevations=[[2, False, 0, 2]]),
        ):
            after = dict(before, data={**surface, **change})
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_map_field_changes('terrain/maps/a.yaml', after, before, {'management_id': 'map'})

    def test_field_import_checks_bridge_before_splitting_height_rows(self):
        from asset_service.content_map_documents import split_map_document_records

        data = dict(columns=4, rows=1, terrainMovementVersion=2, elevations=['2002'], bridges=[self.bridge])
        document = dict(managementId='map', data=data)
        path = 'terrain/maps/a.yaml'
        for change in (dict(elevations=['2202']), dict(bridges=[self.bridge, self.bridge]),
                       dict(bridges=[dict(self.bridge, material='unknown')])):
            with self.subTest(change=change), self.assertRaises(ValueError):
                split_map_document_records(path, dict(document, data=dict(data, **change)))
        metadata, _, cells, _, _ = split_map_document_records(path, document)
        self.assertEqual(metadata['bridges'], [self.bridge])
        self.assertEqual(cells[1][-1], '0')

    def test_height_grid_preserves_string_rows_and_integer_rows(self):
        record = bridges.TerrainBridgeDefinition.model_validate(self.bridge)
        for grid in (['2002'], [[2, 0, 0, 2]]):
            bridges.validate_bridge_geometry([record], grid, 4, 1)

    def test_encounter_deck_preserves_reverse_order_and_excludes_endpoints(self):
        span = dict(start=dict(column=3, row=0), end=dict(column=0, row=0))
        self.assertEqual(list(bridges.bridge_deck_positions(span, 4, 1)), [(2, 0), (1, 0)])
        with self.assertRaises(ValueError):
            list(bridges.bridge_deck_positions(span, 3, 1))

    def test_bridge_requires_straight_span_with_interior(self):
        for bridge_end_position in (dict(column=0, row=0), dict(column=1, row=0), dict(column=2, row=1)):
            current_bridge_record = dict(self.bridge, end=bridge_end_position)
            with self.subTest(end=bridge_end_position), self.assertRaisesRegex(ValueError, '중간 상판'):
                bridges.TerrainBridgeDefinition.model_validate(current_bridge_record)
            with self.assertRaisesRegex(ValueError, '중간 상판'):
                list(bridges.bridge_deck_positions(current_bridge_record, 4, 2))

    def test_bridge_endpoints_and_deck_have_different_height_limits(self):
        current_bridge_record = bridges.TerrainBridgeDefinition.model_validate(self.bridge)
        bridges.validate_bridge_geometry([current_bridge_record], [[1, 1, 0, 3]], 4, 1)
        for current_height_row, expected_error_message in (
            ([0, 0, 0, 2], '진입점과 상판'),
            ([2, 0, 0, 4], '진입점과 상판'),
            ([2, 2, 0, 2], '아래 지면'),
            ([2, 0, 3, 2], '아래 지면'),
        ):
            with self.subTest(row=current_height_row), self.assertRaisesRegex(ValueError, expected_error_message):
                bridges.validate_bridge_geometry([current_bridge_record], [current_height_row], 4, 1)

    def test_deck_preserves_tower_occupancy_and_blocked_edges(self):
        from asset_service.map_ledger import encounter_blocked_cells
        from slime_engine.field import tower_cells
        from slime_engine.terrain import field_blocked_cells

        current_map_surface = dict(columns=4, rows=1, terrainMovementVersion=2, elevations=[[2, 0, 0, 2]],
                                   blocked=[[1, 0], [2, 0]], bridges=[self.bridge])
        self.assertEqual(encounter_blocked_cells(current_map_surface, 'crossing'), set())
        current_tower_record = dict(kind='ward-tower', position=dict(column=2, row=0))
        current_blocked_cells = field_blocked_cells(
            current_map_surface, ['gwwg'], dict(g='grass', w='water'),
            blocked_tiles={'water'}, occupied=tower_cells([current_tower_record]),
        )
        self.assertEqual(current_blocked_cells, {(2, 0)})
        current_walkable_cells = {(0, 0), (1, 0), (3, 0)}
        current_step_arguments = current_map_surface, self.bridge['start'], dict(column=1, row=0)
        self.assertTrue(permits_field_step(*current_step_arguments, walkable=current_walkable_cells))
        self.assertFalse(permits_field_step(
            *current_step_arguments, walkable=current_walkable_cells,
            blocked_edges={frozenset({(0, 0), (1, 0)})},
        ))
        self.assertEqual(current_map_surface['blocked'], [[1, 0], [2, 0]])

"""교량 양 끝의 경계와 상판 판정을 편집·복원 공통 계약으로 검사한다."""

from unittest import TestCase
from unittest.mock import patch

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

    def test_outside_endpoint_rejected_before_enumerating_span(self):
        for reverse in (False, True):
            record = dict(self.bridge, end=dict(column=4, row=0))
            if reverse:
                record['start'], record['end'] = record['end'], record['start']
            bridge = bridges.TerrainBridgeDefinition.model_validate(record)
            with self.subTest(reverse=reverse), patch.object(bridges, 'enumerate_bridge_cells') as cells:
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

    def test_height_grid_preserves_string_rows_and_integer_rows(self):
        record = bridges.TerrainBridgeDefinition.model_validate(self.bridge)
        for grid in (['2002'], [[2, 0, 0, 2]]):
            bridges.validate_bridge_geometry([record], grid, 4, 1)

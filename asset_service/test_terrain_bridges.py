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

"""신규 지역의 기존 월드 보존과 왕복 경로 검사."""
from unittest import TestCase
from asset_service.region_editor import require_extension, validate_region_routes


class RegionEditorTests(TestCase):
    def setUp(self):
        self.outbound = dict(id='go', target='hill', direction='east', targetWaypointId='back')
        self.inbound = dict(id='back', target='lake', direction='west', targetWaypointId='go')
        self.maps = dict(lake=dict(column=0, row=0), hill=dict(column=1, row=0))
        self.documents = {
            'world-map.yaml': dict(data=dict(maps=self.maps)),
            'city_layouts/index.yaml': dict(data=dict(includes=dict(layouts={}))),
            'field_waypoints/lake.yaml': dict(data=dict(connections=[self.outbound])),
            'field_waypoints/hill.yaml': dict(data=dict(connections=[self.inbound])),
        }

    def test_new_gate_requires_a_matching_return(self):
        validate_region_routes(self.documents, {'hill'})
        self.inbound['targetWaypointId'] = 'other'
        with self.assertRaisesRegex(ValueError, '귀환'):
            validate_region_routes(self.documents, {'hill'})

    def test_isolated_region(self):
        self.documents['field_waypoints/lake.yaml']['data']['connections'].clear()
        with self.assertRaisesRegex(ValueError, '진입'):
            validate_region_routes(self.documents, {'hill'})

    def test_wrong_direction_and_overlap(self):
        for column in (-1, 0):
            self.maps['hill']['column'] = column
            with self.subTest(column=column), self.assertRaises(ValueError):
                validate_region_routes(self.documents, {'hill'})

    def test_old_mapping_and_expected_set_are_preserved(self):
        old = dict(lake=1)
        require_extension(old, dict(lake=1, hill=2), {'hill'})
        for updated in (dict(hill=2), dict(lake=2, hill=2), dict(lake=1, hill=2, extra=3)):
            with self.subTest(updated=updated), self.assertRaises(ValueError):
                require_extension(old, updated, {'hill'})

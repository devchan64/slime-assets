"""검수 API가 반환할 문서 순서와 스냅샷 조회 범위를 검증한다."""

import unittest
from unittest.mock import Mock, patch

from asset_service import content_building_lifecycle as buildings
from asset_service import content_runtime_documents as runtime


class ReviewBundleTests(unittest.TestCase):
    def test_reads_each_document_once_in_response_order(self):
        base = ['field_tiles/index.yaml', 'city_layouts/index.yaml', 'sprite-display-properties.yaml']
        town = 'map_names/town.yaml'
        field = 'map_names/field.yaml'
        cases = {
            None: [field, town],
            'town': [town, 'city_layouts/town.yaml', field],
            'field': [
                field,
                'field_tiles/field.yaml',
                'terrain/maps/field.yaml',
                'map_spawns/field.yaml',
                'field_waypoints/field.yaml',
                'field_tiles/codes.yaml',
                town,
            ],
        }
        connection = Mock()
        connection.execute.return_value.fetchall.return_value = [
            {'document_path': field},
            {'document_path': town},
        ]
        index = {'data': {'includes': {'layouts': {'town': 'town.yaml'}}}}
        for selected, expected in cases.items():
            with (
                self.subTest(selected=selected),
                patch.object(runtime, 'read_map_document_records', return_value=index) as read_map,
                patch.object(runtime, 'read_shared_property_document') as read_shared,
            ):
                documents = runtime.read_review_document_bundle(connection, selected)
                self.assertEqual(list(documents), base + expected)
                self.assertEqual([call.args[1] for call in read_map.call_args_list], base[:2] + expected)
                read_shared.assert_called_once_with(connection)

    def test_invalid_selection_precedes_database_access(self):
        connection = Mock()
        with self.assertRaisesRegex(ValueError, '맵 ID'):
            runtime.read_review_document_bundle(connection, '../private')
        connection.execute.assert_not_called()

    def test_invalid_city_index_stops_review_and_retirement(self):
        for index in (
            None,
            {},
            {'data': {'includes': []}},
            *(
                {'data': {'includes': {'layouts': layouts}}}
                for layouts in ('town', [None], {'../town': 'town.yaml'})
            ),
        ):
            connection = Mock()
            with (
                self.subTest(index=index),
                patch.object(buildings, 'read_map_document_records', return_value=index),
                patch.object(runtime, 'read_runtime_map_document', return_value=index),
            ):
                with self.assertRaisesRegex(ValueError, '도시 맵 목록'):
                    runtime.read_review_document_bundle(connection, 'town')
                with self.assertRaisesRegex(ValueError, '도시 맵 목록'):
                    buildings.ensure_building_is_unused(connection, 'town-house-v1')
                connection.execute.assert_not_called()

"""검수 API가 반환할 문서 순서와 스냅샷 조회 범위를 검증한다."""

import sqlite3
import unittest
from unittest.mock import Mock, patch

from asset_service import content_building_lifecycle as buildings
from asset_service import content_runtime_documents as runtime


class ReviewBundleTests(unittest.TestCase):
    def test_runtime_properties_skip_retired_billboards_without_deleting_history(self):
        # 맵 발행본은 폐기된 빌보드를 제외한다. 속성 이력은 폐기 후에도 남는다.
        connection = sqlite3.connect(':memory:')
        self.addCleanup(connection.close)
        connection.row_factory = sqlite3.Row
        connection.executescript("""
            ATTACH DATABASE ':memory:' AS content;
            CREATE TABLE content.billboard_assets(asset_id TEXT PRIMARY KEY, retired BOOLEAN);
            CREATE TABLE content.billboard_properties(asset_id TEXT PRIMARY KEY, display_height INTEGER);
            CREATE TABLE content.building_properties(asset_id TEXT PRIMARY KEY, display_height INTEGER);
            INSERT INTO content.billboard_assets VALUES ('active', FALSE), ('retired', TRUE);
            INSERT INTO content.billboard_properties VALUES ('active', 42), ('retired', 55);
            INSERT INTO content.building_properties VALUES ('inn', 128);
        """)
        with (
            patch.object(runtime, 'decode_billboard_property_record', side_effect=dict),
            patch.object(runtime, 'decode_building_property_record', side_effect=dict),
        ):
            document = runtime.read_runtime_map_document(connection, 'sprite-display-properties.yaml')
        self.assertEqual(document['data'], {
            'active': {'asset_id': 'active', 'display_height': 42},
            'inn': {'asset_id': 'inn', 'display_height': 128},
        })
        self.assertEqual(connection.execute('SELECT count(*) FROM content.billboard_properties').fetchone()[0], 2)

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

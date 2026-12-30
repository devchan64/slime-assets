"""맵 원장과 편집 DB의 문서 분해·복원 경계를 검사한다."""

from copy import deepcopy
from unittest import TestCase

from asset_service.content_map_documents import split_map_document_records


class MapDocumentRecordTests(TestCase):
    def test_flat_city_accepts_first_valid_elevation_grid_only(self):
        from asset_service.content_map_store import validate_map_field_changes

        current_city_path = 'city_layouts/sample.yaml'
        flat_city_document = dict(
            managementId='sample', data=dict(cityId='sample', columns=2, rows=1, terrainRows=['gp'])
        )
        stored_city_record = dict(management_id='sample')
        raised_city_document = deepcopy(flat_city_document)
        raised_city_document['data']['elevations'] = [[0, 1]]
        validate_map_field_changes(
            current_city_path, raised_city_document, flat_city_document, stored_city_record
        )
        _, current_grid_formats, current_grid_cells, _, _ = split_map_document_records(
            current_city_path, raised_city_document
        )
        self.assertEqual(current_grid_formats['elevations'], dict(format='list', columns=2, rows=1))
        self.assertIn(('elevations', 1, 0, 1), current_grid_cells)
        for invalid_city_change in (
            dict(elevations=None), dict(elevations=[[1]]), dict(elevations=[[0, 21]]),
            dict(elevations=[[0, 1]], unknownField=True),
        ):
            with self.subTest(change=invalid_city_change), self.assertRaises(ValueError):
                validate_map_field_changes(
                    current_city_path, dict(flat_city_document, data=flat_city_document['data'] | invalid_city_change),
                    flat_city_document, stored_city_record,
                )
        with self.assertRaises(ValueError):
            validate_map_field_changes(
                current_city_path, flat_city_document, raised_city_document, stored_city_record
            )
        for other_map_path in ('city_layouts/index.yaml', 'field_tiles/sample.yaml'):
            with self.subTest(path=other_map_path), self.assertRaises(ValueError):
                validate_map_field_changes(
                    other_map_path, raised_city_document, flat_city_document, stored_city_record
                )

    def test_city_import_and_edit_require_the_same_registered_grid(self):
        from asset_service.content_map_store import validate_map_field_changes

        path = 'city_layouts/sample.yaml'
        source = dict(cityId='sample', columns=2, rows=1, terrainRows=['gw'])
        before = dict(managementId='sample', data=source)
        previous = dict(management_id='sample')
        for changes in (dict(terrainRows=['gx']), dict(terrainRows=['g']), dict(rows=2),
                        dict(elevations=['01']), dict(elevations=[[0, 21]]), dict(elevations=[[0, '2']])):
            candidate = dict(before, data=dict(source, **changes))
            with self.subTest(changes=changes):
                with self.assertRaises(ValueError):
                    split_map_document_records(path, candidate)
                with self.assertRaises(ValueError):
                    validate_map_field_changes(path, candidate, candidate, previous)
        validate_map_field_changes(path, before, before, previous)
        _, formats, cells, _, _ = split_map_document_records(path, before)
        self.assertNotIn('elevations', formats)
        self.assertEqual(cells[-1], ('terrainRows', 1, 0, 'w'))
        self.assertNotIn('elevations', before['data'])

    def setUp(self):
        self.path = 'field_tiles/sample.yaml'
        self.document = {'managementId': 'map.sample', 'data': {'rows': ['ab', 'cd']}}

    def test_billboard_fields_keep_the_api_and_database_contract(self):
        from asset_service.content_asset_contracts import BILLBOARD_PROPERTY_COLUMN_NAMES, BillboardPropertyValues
        from asset_service.content_asset_store import BATTLEFIELD_PLACEMENT_PROPERTIES
        from asset_service.content_map_documents import MAP_SHARED_PROPERTY_FIELDS

        self.assertEqual(BATTLEFIELD_PLACEMENT_PROPERTIES, (
            'groundFootprintColumns', 'groundFootprintRows', 'billboardBlocksMovement',
        ))
        self.assertEqual(MAP_SHARED_PROPERTY_FIELDS, set(BillboardPropertyValues.model_fields))
        self.assertEqual(MAP_SHARED_PROPERTY_FIELDS, set(BILLBOARD_PROPERTY_COLUMN_NAMES))

    def test_map_id_requires_nonempty_text(self):
        for identifier in (None, '', True, 1):
            with self.subTest(identifier=identifier), self.assertRaisesRegex(ValueError, '식별자'):
                split_map_document_records(self.path, dict(self.document, managementId=identifier))

    def test_grid_and_object_presence_preserve_input(self):
        self.document['data']['objects'] = []
        original = deepcopy(self.document)
        metadata, formats, cells, present, objects = split_map_document_records(self.path, self.document)
        self.assertEqual(self.document, original)
        self.assertEqual(metadata, {})
        self.assertEqual(formats, {'rows': dict(format='string', columns=2, rows=2)})
        self.assertEqual(cells[2], ('rows', 0, 1, 'c'))
        self.assertTrue(present)
        self.assertEqual(objects, [])

    def read_grid(self, grid_format, cells):
        from unittest.mock import Mock
        from asset_service.content_map_documents import read_map_document_records

        connection = Mock()
        result = connection.execute.return_value
        result.fetchone.return_value = dict(
            document_metadata={},
            management_id='map.sample',
            grid_formats={'rows': grid_format},
            object_field_present=False,
        )
        result.fetchall.return_value = [
            dict(tile_row=row, tile_column=column, cell_value=value) for row, column, value in cells
        ]
        return read_map_document_records(connection, self.path)['data']['rows']

    def test_grid_rejects_invalid_coordinates_and_formats(self):
        grid = dict(format='string', columns=2, rows=1)
        valid = [(0, 0, 'a'), (0, 1, 'b')]
        self.assertEqual(self.read_grid(grid, valid), ['ab'])
        for descriptor, cells in (
            (dict(grid, format='unknown'), valid),
            (dict(grid, rows=True), valid),
            (grid, [(0, 0, 'a'), (0, 2, 'b')]),
            (grid, [(0, 0, 'a'), (0, 0, 'b')]),
            (grid, [(0, 0, 'aa'), (0, 1, 'b')]),
            (grid, [(0, 0, 1), (0, 1, 'b')]),
        ):
            with self.subTest(descriptor=descriptor, cells=cells), self.assertRaises(ValueError):
                self.read_grid(descriptor, cells)

    def test_database_cannot_override_placement_columns_with_metadata(self):
        from unittest.mock import Mock
        from asset_service.content_map_documents import read_map_document_records

        connection = Mock()
        result = connection.execute.return_value
        result.fetchone.return_value = dict(
            document_metadata={}, management_id='map.sample', grid_formats={}, object_field_present=True
        )
        row = dict(
            object_id='tree',
            object_order=0,
            tile_column=1,
            tile_row=2,
            asset_id='oak',
            object_metadata={'kind': 'billboard'},
        )
        result.fetchall.return_value = [row]
        restored = read_map_document_records(connection, self.path)['data']['objects']
        self.assertEqual(
            restored, [dict(id='tree', position=dict(column=1, row=2), kind='billboard', textureKey='oak')]
        )
        for change in (
            dict(object_order=1),
            dict(object_metadata={'id': 'other'}),
            dict(object_metadata={'position': None}),
            dict(object_metadata={'textureKey': 'other'}),
        ):
            result.fetchall.return_value = [dict(row, **change)]
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, 'sample.yaml'):
                read_map_document_records(connection, self.path)

    def test_ward_tower_texture_can_be_omitted_but_must_be_valid_when_present(self):
        tower = dict(id='tower', kind='ward-tower', position=dict(column=0, row=0))
        self.document['data']['objects'] = [tower]
        self.assertIsNone(split_map_document_records(self.path, self.document)[4][0][2])
        for value in (False, None, '', '../bad'):
            tower['textureKey'] = value
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'textureKey'):
                split_map_document_records(self.path, self.document)
        tower['textureKey'] = 'ward-tower-v1'
        self.assertEqual(split_map_document_records(self.path, self.document)[4][0][2], 'ward-tower-v1')

    def test_duplicate_management_id_fails_before_database_access(self):
        from unittest.mock import Mock
        from asset_service.content_map_seed import initialize_map_seed_bundle
        from asset_service.ledger_sync import synchronize_ledger_bundle
        from asset_service.map_ledger import split_map_tables

        documents = {self.path: self.document, 'field_tiles/second.yaml': deepcopy(self.document)}
        seed = dict(documents=documents, buildingProperties={})
        connection = Mock()
        conflict = 'sample.yaml.*second.yaml'
        with self.assertRaisesRegex(ValueError, conflict):
            split_map_tables({path: dict(doc, revision=1) for path, doc in documents.items()})
        with self.assertRaisesRegex(ValueError, conflict):
            initialize_map_seed_bundle(connection, seed)
        with self.assertRaisesRegex(ValueError, conflict):
            synchronize_ledger_bundle(connection, {'maps': seed}, Mock())
        connection.execute.assert_not_called()


class MapPlacementLookupTests(TestCase):
    def test_retired_assets_are_checked_once_in_placement_order_before_insert(self):
        from unittest.mock import MagicMock
        from asset_service.content_map_documents import insert_map_document_records

        connection = MagicMock()
        connection.execute.return_value.fetchall.return_value = [{'asset_id': 'a'}, {'asset_id': 'z'}]
        placements = [
            {
                'id': f'item-{index}',
                'kind': 'billboard',
                'textureKey': key,
                'position': {'column': index, 'row': 0},
            }
            for index, key in enumerate(('active', 'z', 'active', 'a'))
        ]
        document = {'managementId': 'map.sample', 'data': {'objects': placements}}
        with self.assertRaisesRegex(ValueError, '폐기.*z'):
            insert_map_document_records(connection, 'city_layouts/sample.yaml', document)
        connection.execute.assert_called_once()
        self.assertEqual(connection.execute.call_args.args[1], (['active', 'z', 'a'],))
        connection.cursor.assert_not_called()

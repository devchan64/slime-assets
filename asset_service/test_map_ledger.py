"""맵별 파일 소유권과 데이터 복원 검증."""
from copy import deepcopy
from unittest import TestCase

from asset_service.map_ledger import (
    assemble_map_documents, decode_map_files, encode_map_files, split_map_tables,
)


def build_map_fixture():
    current_document_values = {
        'terrain/index.yaml': {'includes': {'maps': {'lake': 'maps/lake.yaml'},
                                             'battlefields': {'shore': 'battlefields/shore.yaml'}}},
        'field_tiles/lake.yaml': {'rows': ['ab']},
        'terrain/maps/lake.yaml': {'elevations': [[0, 1]], 'rows': 1, 'columns': 2},
        'map_names/town.yaml': {'ko': '마을'},
        'city_layouts/town.yaml': {'objects': [], 'terrainRows': ['aa']},
        'terrain/battlefields/spare.yaml': {'terrain': ['aa']},
        'terrain/battlefields/shore.yaml': {
            'terrain': ['ab'], 'obstacleLayout': 'explicit',
            'objects': [{'id': 'rock', 'textureKey': 'stone', 'kind': 'billboard',
                         'role': 'obstacle', 'blockedCells': [[1, 0]], 'position': {'column': 1, 'row': 0}}]},
        'battlefield_encounters.yaml': {
            'version': 1, 'maps': {'lake': 'sea'}, 'terrains': {'sea': {'battlefields': ['shore']}},
            'mapBattlefields': {'lake': ['shore']}, 'mapRegions': {'lake': {'rows': ['xx'], 'regions': {
                'x': {'name': '해안', 'battlefields': ['shore']}}}}},
    }
    return {current_document_path: {'revision': 3, 'managementId': current_document_path, 'data': current_document_data}
            for current_document_path, current_document_data in current_document_values.items()}


class MapLedgerTests(TestCase):
    def test_map_owner_round_trip(self):
        current_map_documents = build_map_fixture()
        current_map_tables = split_map_tables(current_map_documents)
        current_map_files = encode_map_files(current_map_tables)
        self.assertEqual(assemble_map_documents(decode_map_files(current_map_files)), current_map_documents)
        self.assertIn('maps/battlefields/spare.yaml', current_map_files)
        self.assertIn(b'map_names/town.yaml', current_map_files['maps/cities/town.yaml'])
        self.assertIn(b'mapRegions', current_map_files['maps/encounters/lake.yaml'])
        current_modified_documents = deepcopy(current_map_documents)
        current_modified_documents['terrain/maps/lake.yaml']['data']['elevations'][0][0] = 2
        current_modified_files = encode_map_files(split_map_tables(current_modified_documents))
        self.assertEqual({current_file_name for current_file_name in current_map_files
                          if current_map_files[current_file_name] != current_modified_files[current_file_name]},
                         {'maps/outdoor/lake.yaml'})

    def test_reject_invalid_map_references(self):
        current_map_documents = build_map_fixture()
        current_map_documents['battlefield_encounters.yaml']['data']['mapBattlefields']['lake'] = ['spare']
        with self.assertRaisesRegex(ValueError, '전투 필드 참조'):
            encode_map_files(split_map_tables(current_map_documents))
        del current_map_documents['terrain/maps/lake.yaml']
        with self.assertRaisesRegex(ValueError, '인덱스 참조'):
            encode_map_files(split_map_tables(current_map_documents))

    def test_reject_unregistered_region_candidate(self):
        current_map_documents = build_map_fixture()
        current_region_data = current_map_documents['battlefield_encounters.yaml']['data']['mapRegions']['lake']
        current_region_data['regions']['x']['battlefields'] = ['spare']
        with self.assertRaisesRegex(ValueError, '조우 구역과 야외'):
            encode_map_files(split_map_tables(current_map_documents))

    def test_reject_corrupt_map_files(self):
        current_map_tables = split_map_tables(build_map_fixture())
        current_map_files = encode_map_files(current_map_tables)
        current_owner_path = 'maps/outdoor/lake.yaml'
        with self.assertRaisesRegex(ValueError, '중복'):
            decode_map_files({**current_map_files, current_owner_path: current_map_files[current_owner_path] * 2})
        current_map_files['maps/outdoor/other.yaml'] = current_map_files.pop(current_owner_path)
        with self.assertRaisesRegex(ValueError, '소유자'):
            decode_map_files(current_map_files)
        current_map_tables['map_grid_cells'].popitem()
        with self.assertRaisesRegex(ValueError, '셀 누락'):
            encode_map_files(current_map_tables)

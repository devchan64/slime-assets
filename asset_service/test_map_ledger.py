"""맵별 파일 소유권과 데이터 복원 검증."""
from copy import deepcopy
from unittest import TestCase

from asset_service.map_ledger import (
    validate_map_references, assemble_map_documents, decode_map_files, encode_map_files, split_map_tables,
)


def build_map_fixture():
    current_document_values = {
        'terrain/index.yaml': {'includes': {'maps': {'lake': 'maps/lake.yaml'},
                                             'battlefields': {'shore': 'battlefields/shore.yaml', 'shore-two': 'battlefields/shore-two.yaml'}}},
        'field_tiles/lake.yaml': {'rows': ['ab']},
        'terrain/maps/lake.yaml': {'elevations': [[0, 1]], 'rows': 1, 'columns': 2},
        'map_names/town.yaml': {'ko': '마을'},
        'city_layouts/town.yaml': {'objects': [], 'terrainRows': ['aa']},
        'terrain/battlefields/spare.yaml': {'terrain': ['aa']},
        'terrain/battlefields/shore-two.yaml': {'terrain': ['aa']},
        'terrain/battlefields/shore.yaml': {
            'terrain': ['ab'], 'obstacleLayout': 'explicit',
            'objects': [{'id': 'rock', 'textureKey': 'stone', 'kind': 'billboard',
                         'role': 'obstacle', 'blockedCells': [[1, 0]], 'position': {'column': 1, 'row': 0}}]},
        'battlefield_encounters.yaml': {
            'version': 1, 'maps': {'lake': 'sea'}, 'terrains': {'sea': {'battlefields': ['shore']}},
            'mapBattlefields': {'lake': ['shore', 'shore-two']}, 'mapRegions': {'lake': {'rows': ['xx'], 'regions': {
                'x': {'name': '해안', 'battlefields': ['shore', 'shore-two']}}}}},
    }
    return {current_document_path: {'revision': 3, 'managementId': current_document_path, 'data': current_document_data}
            for current_document_path, current_document_data in current_document_values.items()}


class MapLedgerTests(TestCase):
    def test_reject_non_text_index_keys(self):
        for group, identifier in (('maps', 1), (2, 'lake')):
            with self.subTest(group=group, identifier=identifier):
                documents = build_map_fixture()
                documents['terrain/index.yaml']['data']['includes'] = {group: {identifier: 'maps/lake.yaml'}}
                with self.assertRaisesRegex(ValueError, '인덱스'):
                    validate_map_references(documents)

    def test_encounter_rejects_outside_or_invalid_obstacles(self):
        for change in (
            dict(blocked=[[2, 0]]), dict(blocked=[[0, 1]]), dict(blocked=None),
            dict(bridges=None), dict(bridges=[dict(start=dict(column=0,row=0), end=dict(column=2,row=0))]),
        ):
            documents = build_map_fixture()
            documents['terrain/maps/lake.yaml']['data'].update(change)
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, 'lake'):
                validate_map_references(documents)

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
        current_region_data['regions']['x']['battlefields'] = ['spare', 'shore-two']
        with self.assertRaisesRegex(ValueError, '조우 구역과 야외'):
            encode_map_files(split_map_tables(current_map_documents))

    def test_reject_wrong_region_candidate_count(self):
        current_map_documents = build_map_fixture()
        current_region_data = current_map_documents['battlefield_encounters.yaml']['data']['mapRegions']['lake']
        for current_candidate_list in (['shore'], ['shore', 'shore-two', 'spare']):
            current_region_data['regions']['x']['battlefields'] = current_candidate_list
            with self.assertRaisesRegex(ValueError, '조우 구역 전투 필드 목록 오류'):
                encode_map_files(split_map_tables(current_map_documents))

    def test_reject_missing_regions_or_unsupported_encounter_version(self):
        for current_invalid_change in ('missing', 'partial', 'version'):
            current_map_documents = build_map_fixture()
            current_encounter_data = current_map_documents['battlefield_encounters.yaml']['data']
            if current_invalid_change == 'missing':
                del current_encounter_data['mapRegions']
            elif current_invalid_change == 'partial':
                current_encounter_data['mapRegions'].clear()
            else:
                current_encounter_data['version'] = 2
            with self.assertRaisesRegex(ValueError, '조우 문서 형식 오류|조우 야외 필드 목록 불일치'):
                encode_map_files(split_map_tables(current_map_documents))

    def test_region_coverage_respects_blocked_cells_and_bridge_deck(self):
        current_map_documents = build_map_fixture()
        current_map_surface = current_map_documents['terrain/maps/lake.yaml']['data']
        current_map_surface.update(columns=4, elevations=[[0, 0, 0, 0]], blocked=[[1, 0], [2, 0]])
        current_region_data = current_map_documents['battlefield_encounters.yaml']['data']['mapRegions']['lake']
        current_region_data['rows'] = ['x..x']
        encode_map_files(split_map_tables(current_map_documents))
        current_region_data['rows'] = ['xxxx']
        with self.assertRaisesRegex(ValueError, '통행 가능 셀 불일치'):
            encode_map_files(split_map_tables(current_map_documents))
        current_map_surface['bridges'] = [{'start': {'column': 0, 'row': 0}, 'end': {'column': 3, 'row': 0}}]
        encode_map_files(split_map_tables(current_map_documents))
        current_region_data['rows'] = ['x.xx']
        with self.assertRaisesRegex(ValueError, '통행 가능 셀 불일치'):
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

    def test_malformed_shared_encounter_document_is_rejected_before_merge(self):
        from asset_service.ledger_yaml import dump_yaml

        files = encode_map_files(split_map_tables(build_map_fixture()))
        for document in (None, [], {'data': None}, {'data': []}):
            with self.subTest(document=document), self.assertRaisesRegex(ValueError, '공용 조우'):
                shared = dump_yaml({'battlefield_encounters.yaml': document})
                decode_map_files({**files, 'maps/shared/encounters.yaml': shared})

    def test_encounter_dimensions_require_positive_integers(self):
        for change in (dict(rows=True), dict(columns=2.0), dict(rows=1.0)):
            documents = build_map_fixture()
            documents['terrain/maps/lake.yaml']['data'].update(change)
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, '격자.*lake'):
                validate_map_references(documents)

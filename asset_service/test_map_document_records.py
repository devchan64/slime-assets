"""맵 원장과 편집 DB의 문서 분해·복원 경계를 검사한다."""
from copy import deepcopy
from unittest import TestCase

from asset_service.content_map_documents import split_map_document_records


class MapDocumentRecordTests(TestCase):
    def setUp(self):
        self.path = 'field_tiles/sample.yaml'
        self.document = {'managementId': 'map.sample', 'data': {'rows': ['ab', 'cd']}}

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

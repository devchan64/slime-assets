"""카탈로그와 원장의 연결 오류를 DB 동기화 전에 식별한다."""

from unittest import TestCase
from unittest.mock import Mock

from asset_service.ledger_source import AssetLedgerSource


class LedgerCatalogTests(TestCase):
    def read_effects(self, rows):
        source = Mock(current_tracked_paths={'ledger/effect_assets.yaml'})
        source.read_ledger_document.side_effect = [
            dict(
                schema_version=1,
                category='effects',
                name='효과',
                effects=[dict(id='guide', animation='guide.json')],
            ),
            dict(rows=rows),
        ]
        return AssetLedgerSource.read_effect_records(source)

    def test_animation_requires_unique_matching_document(self):
        row = ['guide', dict(animation='guide.json', animationData=dict(clips=[]))]
        self.assertEqual(self.read_effects([row])[0]['animationData'], dict(clips=[]))
        for rows in (
            None,
            [],
            [row, row],
            [['guide']],
            [['guide', {}]],
            [['guide', dict(animation='other')]],
        ):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                self.read_effects(rows)

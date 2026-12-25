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

    def test_missing_billboard_links_fail_before_image_read(self):
        source = object.__new__(AssetLedgerSource)
        source.read_ledger_document = Mock()
        source.read_ledger_bytes = Mock()
        index = dict(catalog_files={'trees': 'catalogs/trees.yaml'})
        asset = dict(
            texture_key='oak',
            family='tree',
            asset_ref=dict(management_id='oak', version='v1'),
            source_file={},
            modeling={},
            map_references=[],
        )
        for families in ({}, {'tree': dict(name='나무', review_category='trees')}):
            source.read_ledger_document.return_value = dict(
                schema_version=1, category='trees', families=families, billboards=[asset]
            )
            with self.subTest(families=families), self.assertRaisesRegex(ValueError, 'oak'):
                AssetLedgerSource.read_billboard_records(source, index, {}, {'oak': {}})
        source.read_ledger_bytes.assert_not_called()

    def test_invalid_catalog_maps_precede_registration_read(self):
        source = object.__new__(AssetLedgerSource)
        source.read_registration_tables = Mock()
        index = dict(
            schema_version=2,
            description='',
            scope='',
            reference_contract={},
            placement_guidance={},
            review_categories={},
            review_category_guidance={},
            modeling_contract={},
            catalog_files={},
        )
        for change, data in ((dict(catalog_files=[]), {}), (dict(review_categories=None), {}), ({}, [])):
            source.read_ledger_document = Mock(
                side_effect=[index | change, dict(managementId='map', data=data)]
            )
            with self.subTest(change=change, data=data), self.assertRaises(ValueError):
                source.build_ledger_bundle()
        source.read_registration_tables.assert_not_called()

    def test_repeated_read_keeps_first_hash_when_file_changes(self):
        from pathlib import Path
        import subprocess
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as root:
            subprocess.run(['git', 'init', '-q', root], check=True)
            path = Path(root) / 'catalog.yaml'
            path.write_bytes(b'name: first')
            subprocess.run(['git', '-C', root, 'add', path.name], check=True)
            source = AssetLedgerSource(root)
            source.read_ledger_bytes(path.name)
            first_hashes = source.current_file_hashes.copy()
            self.assertEqual(source.read_ledger_bytes(path.name), b'name: first')
            path.write_bytes(b'name: second')
            with self.assertRaisesRegex(ValueError, path.name):
                source.read_ledger_bytes(path.name)
            self.assertEqual(source.current_file_hashes, first_hashes)

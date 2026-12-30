from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from asset_service.map_import_base import added_region_paths, matches_published_region_base
from asset_service.map_ledger import split_map_tables
from asset_service.ledger_publisher import ledger_file_hashes
from asset_service.registrations import TABLE, attach_sections
from asset_service.table_ledger import build_map_files, PUBLIC_TABLE_LAYOUTS


class MapImportBaseTests(TestCase):
    def setUp(self):
        self.old = {'world-map.yaml': dict(revision=3, managementId='world', data={'maps': {'lake': 1}})}
        self.new = deepcopy(self.old)
        self.new['world-map.yaml']['revision'] += 1
        self.new['world-map.yaml']['data']['maps']['pass'] = 2
        self.new['map_names/pass.yaml'] = dict(revision=1, managementId='pass', data={'ko': '고갯길'})

    def test_rejects_replacement_and_revision_gap(self):
        for change in (dict(revision=5), dict(managementId='other'), dict(data={'maps': {'lake': 2}})):
            with self.subTest(change=change):
                candidate = deepcopy(self.new)
                candidate['world-map.yaml'].update(change)
                self.assertFalse(added_region_paths(self.old, candidate))

    def test_connections_are_append_only(self):
        self.old['world-map.yaml']['data']['connections'] = ['lake']
        self.new['world-map.yaml']['data']['connections'] = ['lake', 'pass']
        self.assertTrue(added_region_paths(self.old, self.new))
        self.new['world-map.yaml']['data']['connections'].reverse()
        self.assertFalse(added_region_paths(self.old, self.new))

    def test_only_exact_previous_manifest_allows_version_change(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)

            def build(documents, version):
                tables = split_map_tables(documents)
                descriptors, files = build_map_files(tables)
                rows = {}
                for name, doc in documents.items():
                    key = doc['managementId'], version
                    owner = 'maps/world/world-map.yaml' if name == 'world-map.yaml' else 'maps/outdoor/pass.yaml'
                    rows[key] = [*key, owner, {'path': 'assets/maps/' + name}]
                meta = {name: {'count': 0, 'files': {}} for name in PUBLIC_TABLE_LAYOUTS}
                meta.update(descriptors)
                attach_sections(root, meta, files, rows)
                return tables | {TABLE: rows}, meta

            database, old_meta = build(self.old, 'v1')
            incoming, meta = build(self.new, 'main')
            published = ledger_file_hashes(old_meta)['manifest.yaml']
            self.assertTrue(matches_published_region_base(root, meta, incoming, database, published))
            self.assertFalse(matches_published_region_base(root, meta, incoming, database, '0' * 64))
            incoming[TABLE].clear()
            self.assertFalse(matches_published_region_base(root, meta, incoming, database, published))

"""등록 원본 경로를 보관 버전으로 넘길 때의 DB 반영 순서 검증."""
import unittest
from unittest.mock import MagicMock

from asset_service.ledger_import import apply_table_changes
from asset_service.table_ledger import PUBLIC_TABLE_LAYOUTS


class RegistrationOrderTests(unittest.TestCase):
    def test_release_original_path_before_archive_insert(self):
        previous = {name: {} for name in PUBLIC_TABLE_LAYOUTS}
        active = ('image.scenery.test-v1', 'v1')
        archive = (active[0], 'archive-sha256-test')
        original = {'path': 'assets/billboards/test-v1.png'}
        owner = 'billboard_assets.yaml'
        previous['asset_registrations'][active] = [*active, owner, original]
        updated = dict(previous)
        updated['asset_registrations'] = {
            archive: [*archive, owner, original],
            active: [*active, owner, {'image': 'dimensions'}],
        }
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        keys = []
        cursor.executemany.side_effect = lambda query, rows: keys.extend(tuple(row[:2]) for row in rows)
        apply_table_changes(connection, previous, updated)
        self.assertEqual(keys, [active, archive])

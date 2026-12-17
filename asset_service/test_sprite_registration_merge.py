"""서로 다른 등록과 충돌을 세 방향 병합에서 구분한다."""
import unittest

from asset_service.ledger_import import LedgerMergeConflict, merge_table_records
from asset_service.table_ledger import encode_ledger_value, hash_ledger_bytes


class SpriteRegistrationMergeTests(unittest.TestCase):
    def test_preserves_independent_story_and_sprite_additions(self):
        original_row = ['original', 'v1', 'catalog/story.yaml', {'path': 'original.webp'}]
        story_row = ['story', 'v1', 'catalog/story.yaml', {'path': 'story.webp'}]
        sprite_row = ['sprite', 'v1', 'actors/companion-mire.yaml', {'path': 'attack.png'}]
        original_key, story_key, sprite_key = ('original', 'v1'), ('story', 'v1'), ('sprite', 'v1')
        baseline_hashes = {original_key: hash_ledger_bytes(encode_ledger_value(original_row))}
        merged_rows = merge_table_records('asset_registrations', baseline_hashes,
                                         {original_key: original_row, sprite_key: sprite_row},
                                         {original_key: original_row, story_key: story_row})
        self.assertEqual(merged_rows, {original_key: original_row, story_key: story_row, sprite_key: sprite_row})

    def test_rejects_different_values_for_same_new_registration(self):
        same_key = ('sprite', 'v1')
        with self.assertRaises(LedgerMergeConflict):
            merge_table_records('asset_registrations', {}, {same_key: ['database']}, {same_key: ['file']})


if __name__ == '__main__':
    unittest.main()

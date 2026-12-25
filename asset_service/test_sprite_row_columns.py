"""시트·프로필·동작 연결의 열 위치를 실제 공개 원장 레이아웃과 대조한다."""

from unittest import TestCase

from asset_service.sprite_row_columns import SpriteBindingColumn, SpriteProfileColumn, SpriteSheetColumn
from asset_service.table_ledger import PUBLIC_TABLE_LAYOUTS


class SpriteRowColumnTests(TestCase):
    def test_column_names_follow_storage_order(self):
        for current_table_name, current_column_type in (
            ('sprite_profiles', SpriteProfileColumn),
            ('sprite_sheet_versions', SpriteSheetColumn),
            ('sprite_action_bindings', SpriteBindingColumn),
        ):
            with self.subTest(table=current_table_name):
                expected_column_names = PUBLIC_TABLE_LAYOUTS[current_table_name][1].split()
                self.assertEqual(len(current_column_type), len(expected_column_names))
                for current_column_index, expected_column_name in enumerate(expected_column_names):
                    self.assertEqual(current_column_type(current_column_index).name.lower(), expected_column_name)

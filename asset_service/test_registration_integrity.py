"""등록 검증에 필요한 시트 복원 조회의 범위와 재사용을 검사한다."""

from unittest import TestCase
from unittest.mock import Mock, patch

from asset_service import registration_integrity as integrity


class RegistrationSourceTests(TestCase):
    def test_sheet_loads_only_frame_clip_and_marker_tables(self):
        rows = {('bird', 'main'): ['bird', 'main', 'owner', {'sheet': ['bird', 'main']}]}
        references = {'sprite_sheet_versions': {}, 'image_versions': {}}
        with patch.object(integrity, 'read_public_table', return_value={}) as read:
            tables = integrity.registration_source_tables(Mock(), rows, references)
        expected = {'sprite_frames', 'sprite_clips', 'sprite_clip_frames', 'sprite_markers'}
        self.assertEqual({call.args[1] for call in read.call_args_list}, expected)
        self.assertEqual(set(tables), expected | references.keys())
        self.assertEqual(set(references), {'sprite_sheet_versions', 'image_versions'})

    def test_no_extra_queries_for_files_or_already_loaded_tables(self):
        with patch.object(integrity, 'read_public_table') as read:
            references = {}
            files = {('icon', 'main'): ['icon', 'main', 'owner', {'path': 'assets/icon.png'}]}
            self.assertIs(integrity.registration_source_tables(Mock(), files, references), references)
            self.assertIs(integrity.registration_source_tables(None, files, references), references)
            read.assert_not_called()

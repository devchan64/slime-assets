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

    def test_invalid_and_retired_sheets_skip_detail_queries(self):
        key = ('bird', 'main')
        data = dict(sheet=list(key), source={'lifecycle_status': 'retired'})
        rows = {key: [*key, 'owner', data]}
        read = Mock()
        with self.assertRaises(ValueError):
            integrity.verify_registration_sources(None, rows, {}, read_rows=read)
        read.assert_not_called()
        sheet = [*key, *key, 'assets/bird.animation.json', {}, 'a' * 64, 'b' * 64, 6, False]
        integrity.verify_registration_sources(None, rows, {'sprite_sheet_versions': {key: sheet}}, read_rows=read)
        read.assert_not_called()

    def test_only_requested_surviving_entries_require_source_files(self):
        keys = [('bird', 'main'), ('tree', 'main')]
        rows = {key: [*key, 'owner', {}] for key in keys}
        entries = [dict(managementId=name, version=version, source={}, sha256='a' * 64)
                   for name, version in keys]
        with patch.object(integrity, 'registration_source_digest', return_value='a' * 64) as digest:
            integrity.verify_active_sources(
                None, entries, rows, {}, selected_keys={keys[0], ('deleted', 'main')}
            )
            digest.assert_called_once_with(None, entries[0], {}, {})

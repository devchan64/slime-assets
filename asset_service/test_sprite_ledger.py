"""시트 분해 단계에서 DB 제약과 실패 시 호출자의 행 상태를 확인한다."""

from unittest import TestCase

from asset_service.sprite_ledger import split_sprite_sheet
from asset_service.table_ledger import PUBLIC_TABLE_LAYOUTS


class SpriteLedgerTests(TestCase):
    def setUp(self):
        self.tables = {name: {} for name in PUBLIC_TABLE_LAYOUTS}
        self.entries = (
            dict(managementId='image', version='main', path='assets/a.png', sha256='a' * 64),
            dict(path='assets/a.animation.json', sha256='b' * 64),
            {},
        )
        self.rect = dict(x=0, y=0, width=4, height=4)
        self.frame = dict(frameId='a', rect=self.rect, anchor=dict(x=2, y=3))
        self.step = dict(frameId='a', durationMs=167)
        self.clip = dict(
            clipId='idle',
            action='idle',
            direction='down_right',
            loop=True,
            nextClipId=None,
            frames=[self.step],
        )
        self.sheet = dict(
            animationId='actor.idle',
            version='main',
            sheet=dict(width=4, height=4),
            frames=[self.frame],
            clips=[self.clip],
        )

    def test_invalid_frame_geometry(self):
        for change in (dict(x=-1), dict(width=0), dict(height=-1), dict(y=False), dict(width=3.5), dict(x=1)):
            frame = dict(self.frame, rect={**self.rect, **change})
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, '프레임'):
                split_sprite_sheet(self.tables, dict(self.sheet, frames=[frame]), self.entries)

    def test_invalid_playback_time(self):
        for value in (0, -1, True, 2.5):
            clip = dict(self.clip, frames=[dict(self.step, durationMs=value)])
            with self.subTest(duration=value), self.assertRaisesRegex(ValueError, '재생 시간'):
                split_sprite_sheet(self.tables, dict(self.sheet, clips=[clip]), self.entries)
        for fps in (0, 1001, True):
            with self.subTest(fps=fps), self.assertRaisesRegex(ValueError, 'FPS'):
                split_sprite_sheet(self.tables, dict(self.sheet, fps=fps), self.entries)

    def test_invalid_second_frame_leaves_no_rows_and_can_retry(self):
        broken = dict(self.frame, frameId='b', rect=dict(self.rect, x=-1))
        with self.assertRaises(ValueError):
            split_sprite_sheet(self.tables, dict(self.sheet, frames=[self.frame, broken]), self.entries)
        self.assertFalse(any(self.tables.values()))
        split_sprite_sheet(self.tables, self.sheet, self.entries)
        split_sprite_sheet(self.tables, self.sheet, self.entries)
        self.assertEqual(len(self.tables['sprite_frames']), 1)

    def test_conflict_in_last_table_preserves_prior_rows(self):
        from copy import deepcopy

        key = ('actor.idle', 'main', 'idle', 0)
        self.tables['sprite_clip_frames'][key] = [*key, 'a', 200]
        previous = deepcopy(self.tables)
        with self.assertRaisesRegex(ValueError, '등록 키 중복'):
            split_sprite_sheet(self.tables, self.sheet, self.entries)
        self.assertEqual(self.tables, previous)

    def test_internal_versions_require_same_history_format_as_public_entries(self):
        for history in ('bad/path', 'a' * 81, 7):
            image = dict(self.entries[0], version=f'main-edit-{history}')
            entries = (image, self.entries[1], {'sheetHistoryId': history})
            with self.subTest(history=history), self.assertRaises(ValueError):
                split_sprite_sheet(self.tables, dict(self.sheet, historyId=history), entries)

    def test_clip_and_marker_references_must_resolve_before_merge(self):
        marker = dict(clipId='idle', frameIndex=0, type='hit')
        for change in (
            dict(clips=[dict(self.clip, frames=[dict(self.step, frameId='missing')])]),
            dict(clips=[dict(self.clip, loop=False, nextClipId='missing')]),
            dict(frames=[dict(self.frame, frameId=[])]),
            dict(clips=[dict(self.clip, clipId={})]),
            dict(clips=[dict(self.clip, nextClipId='idle')]),
            dict(markers=[dict(marker, frameIndex=1)]),
            dict(markers=[dict(marker, frameIndex=False)]),
            dict(markers=[dict(marker, clipId='missing')]),
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                split_sprite_sheet(self.tables, dict(self.sheet, **change), self.entries)
        self.assertFalse(any(self.tables.values()))

    def test_next_clip_can_appear_later_in_sheet(self):
        start = dict(self.clip, clipId='start', action='start', loop=False, nextClipId='idle')
        split_sprite_sheet(self.tables, dict(self.sheet, clips=[start, self.clip]), self.entries)
        self.assertEqual(len(self.tables['sprite_clips']), 2)

    def test_malformed_sheet_reports_validation_error_without_rows(self):
        for sheet in (
            None,
            {},
            dict(self.sheet, frames=[None]),
            dict(self.sheet, clips=None),
            dict(self.sheet, sheet={'width': 0, 'height': 4}, frames=[]),
            dict(self.sheet, frames=[dict(self.frame, rect=None)]),
            dict(self.sheet, frames=[dict(self.frame, anchor={})]),
            dict(self.sheet, clips=[dict(self.clip, frames=[None])]),
            dict(self.sheet, markers=[None]),
        ):
            with self.subTest(sheet=sheet), self.assertRaises(ValueError):
                split_sprite_sheet(self.tables, sheet, self.entries)
        self.assertFalse(any(self.tables.values()))

    def test_clip_and_marker_constraints_match_database(self):
        for change in (
            dict(clips=[dict(self.clip, loop=1)]),
            dict(clips=[dict(self.clip, direction='side')]),
            dict(clips=[dict(self.clip, action=None)]),
            dict(clips=[self.clip, dict(self.clip, clipId='another')]),
            dict(markers=[dict(clipId='idle', frameIndex=0, type='unknown')]),
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                split_sprite_sheet(self.tables, dict(self.sheet, **change), self.entries)
        self.assertFalse(any(self.tables.values()))

    def test_same_action_in_another_direction_is_allowed(self):
        other = dict(self.clip, clipId='other', direction='down_left')
        markers = [dict(clipId='other', frameIndex=0, type=kind) for kind in ('hit', 'hurtStart')]
        split_sprite_sheet(
            self.tables, dict(self.sheet, clips=[self.clip, other], markers=markers), self.entries
        )
        self.assertEqual(len(self.tables['sprite_markers']), 2)

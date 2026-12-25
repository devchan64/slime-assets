"""이펙트 목록의 입력 오류는 DB 변경 전에 알린다."""

from unittest import TestCase
from unittest.mock import Mock

from asset_service.content_effect_assets import seed_effect_asset_records


class EffectSeedTests(TestCase):
    def setUp(self):
        self.effect = dict(
            id='spark',
            name='불꽃',
            image='assets/sprites/effects/spark.png',
            renderer='swarm',
            columns=1,
            rows=1,
            frames=1,
        )

    def test_invalid_later_effect_precedes_database_access(self):
        for invalid in (self.effect, {}, dict(self.effect, id='other', frames=2)):
            with self.subTest(invalid=invalid):
                connection = Mock()
                connection.execute.return_value.fetchone.return_value = None
                with self.assertRaises(ValueError):
                    seed_effect_asset_records(connection, [self.effect, invalid])
                connection.execute.assert_not_called()

    def test_alignment_rejects_out_of_range_numbers_without_float_conversion(self):
        from asset_service.content_effect_assets import validate_effect_alignment_values

        alignment = dict(texture='tree', key='glow', alpha=1, target=[0, 0, 1, 1], frames=[[0, 0, 1, 1]])
        self.assertEqual(validate_effect_alignment_values(alignment, 1), alignment)
        for value in (True, -1, 10**400, float('nan'), float('inf')):
            for change in (dict(alpha=value), dict(target=[0, 0, value, 1]), dict(frames=[[0, 0, 1, value]])):
                with self.subTest(change=change), self.assertRaises(ValueError):
                    validate_effect_alignment_values(alignment | change, 1)

    def test_new_effect_paths_are_checked_before_database_lock(self):
        from asset_service.content_effect_assets import (
            register_content_effect_asset,
            replace_waypoint_effect_asset,
        )

        waypoint = dict(
            self.effect,
            renderer='waypoint-animation',
            columns=4,
            rows=2,
            frames=8,
            animation='assets/sprites/effects/spark.json',
        )
        for field in ('image', 'animation'):
            invalid = waypoint | {field: 'assets/sprites/effects/../invalid'}
            connection = Mock()
            request = dict(
                requestId='00000000-0000-0000-0000-000000000001', expectedRevision='a' * 64, effect=invalid
            )
            with self.subTest(field=field):
                with self.assertRaisesRegex(ValueError, '경로'):
                    register_content_effect_asset(connection, invalid)
                with self.assertRaisesRegex(ValueError, '경로'):
                    replace_waypoint_effect_asset(connection, 'old', request)
                connection.execute.assert_not_called()

    def test_invalid_alignment_request_precedes_generation_lock(self):
        from asset_service.content_effect_assets import save_effect_alignment_values

        connection = Mock()
        for payload in (None, [], {}, dict(expectedRevision='old', requestId='invalid', alignment={})):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                save_effect_alignment_values(connection, 'glow', payload)
        connection.execute.assert_not_called()

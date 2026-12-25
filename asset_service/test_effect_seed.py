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

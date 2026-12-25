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

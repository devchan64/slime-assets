"""지형 색상과 이펙트 수치의 입력 경계를 확인한다."""

from unittest import TestCase

from asset_service.terrain_ambient import validate_terrain_ambient_tint
from asset_service.terrain_effects import validate_terrain_effect_fields


class TerrainEffectTests(TestCase):
    def setUp(self):
        self.effect = dict(
            version=1,
            id='lamp',
            kind='glow',
            color='#aA00FF',
            radius=1,
            intensity=0.5,
            periodMs=300,
            height=0,
            seed=0,
            objectId='lamp-post',
        )

    def test_color_contract_matches_ambient_tint(self):
        validate_terrain_ambient_tint({})
        validate_terrain_ambient_tint({'ambientTint': self.effect['color']})
        validate_terrain_effect_fields(self.effect, set())
        for color in (None, 123, '#abc', '#11223344', '#12345g', '#abcdef\n'):
            with self.subTest(color=color):
                with self.assertRaises(ValueError):
                    validate_terrain_ambient_tint({'ambientTint': color})
                with self.assertRaises(ValueError):
                    validate_terrain_effect_fields(dict(self.effect, color=color), set())

    def test_rejected_value_does_not_reserve_identifier(self):
        for value in (10**400, True, float('inf'), float('nan'), -1):
            with self.subTest(value=value):
                identifiers = set()
                with self.assertRaisesRegex(ValueError, 'radius'):
                    validate_terrain_effect_fields(dict(self.effect, radius=value), identifiers)
                self.assertEqual(identifiers, set())
                validate_terrain_effect_fields(self.effect, identifiers)
                with self.assertRaisesRegex(ValueError, '중복'):
                    validate_terrain_effect_fields(self.effect, identifiers)

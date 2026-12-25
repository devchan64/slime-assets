"""맵 지형·식생과 이펙트에 사용하는 RGB 색상 계약."""

import re

TERRAIN_AMBIENT_FIELD = 'ambientTint'
TERRAIN_RGB_PATTERN = re.compile(r'#[0-9a-fA-F]{6}')


def is_terrain_color(value):
    return isinstance(value, str) and TERRAIN_RGB_PATTERN.fullmatch(value) is not None


def validate_terrain_ambient_tint(current_map_record):
    if TERRAIN_AMBIENT_FIELD in current_map_record and not is_terrain_color(
        current_map_record[TERRAIN_AMBIENT_FIELD]
    ):
        raise ValueError('ambientTint는 #RRGGBB 색상이어야 합니다.')

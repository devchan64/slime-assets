"""DB 행의 열 이름과 위치. 기존 짧은 행도 필요한 열만 읽고 목록 형식으로 저장한다."""

from enum import IntEnum


class SpriteProfileColumn(IntEnum):
    PROFILE_ID = 0
    ACTOR_KIND = 1
    DISPLAY_NAME = 2
    ARTWORK_DIRECTION = 3
    RETIRED = 4
    HEIGHT_PERCENT = 5


class SpriteSheetColumn(IntEnum):
    ANIMATION_ID = 0
    SHEET_VERSION = 1
    IMAGE_ID = 2
    IMAGE_VERSION = 3
    METADATA_PATH = 4
    SOURCE_METADATA = 5
    METADATA_SHA256 = 6
    SOURCE_SHA256 = 7
    FPS = 8
    HAS_MARKERS = 9


class SpriteBindingColumn(IntEnum):
    PROFILE_ID = 0
    CONTEXT = 1
    ACTION = 2
    ANIMATION_ID = 3
    SHEET_VERSION = 4
    CLIP_ID = 5
    PLAYBACK_FPS = 6
    BODY_HEIGHT = 7
    SCALE_RATIO = 8
    FIXED_FRAME_INDEX = 9


BINDING_SHEET_COLUMNS = slice(SpriteBindingColumn.ANIMATION_ID, SpriteBindingColumn.CLIP_ID)
SHEET_IMAGE_COLUMNS = slice(SpriteSheetColumn.IMAGE_ID, SpriteSheetColumn.METADATA_PATH)
PROFILE_DIRECTION_AND_RETIREMENT = slice(SpriteProfileColumn.ARTWORK_DIRECTION, SpriteProfileColumn.HEIGHT_PERCENT)

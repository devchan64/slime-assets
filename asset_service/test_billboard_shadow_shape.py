"""그림자 형태를 모르는 편집기의 재저장과 명시적 변경을 구분한다."""
import unittest
from unittest.mock import MagicMock

from asset_service.content_asset_contracts import BILLBOARD_PROPERTY_COLUMN_NAMES
from asset_service.content_asset_store import prepare_billboard_edit, update_billboard_properties

BASE_DISPLAY_PROPERTIES = dict(
    anchorX=0, anchorY=0, groundFootprintColumns=1, groundFootprintRows=1, displayHeight=50,
    billboardBlocksMovement=False, shadowOffsetColumn=0, shadowOffsetRow=0, shadowScaleX=1, shadowScaleY=1,
    shadowCoordinateVersion=2, shadowSizeVersion=2,
)


def prepare_shadow_edit(**current_shape_values):
    return prepare_billboard_edit('test-grass', dict(requestId='shape', expectedRevision=1,
        properties=BASE_DISPLAY_PROPERTIES | current_shape_values), 'test', None)


class BillboardShadowShapeTests(unittest.TestCase):
    def test_preserve_omitted_shape_and_gradient(self):
        current_database_connection = MagicMock()
        current_saved_values = dict(BASE_DISPLAY_PROPERTIES, shadowShape='circle', shadowOpacity=.26,
                                    shadowGradientStart=.5, shadowLengthRatio=.5)
        current_database_connection.execute.return_value.fetchone.return_value = {
            column: current_saved_values.get(field) for field, column in BILLBOARD_PROPERTY_COLUMN_NAMES.items()
        }
        current_legacy_edit = prepare_shadow_edit()
        current_explicit_edit = prepare_shadow_edit(shadowShape='rectangle')
        self.assertNotEqual(current_legacy_edit.original_request_hash, current_explicit_edit.original_request_hash)
        for current_edit_request, expected_shadow_shape in ((current_legacy_edit, 'circle'), (current_explicit_edit, 'rectangle')):
            current_before_values, current_after_values = update_billboard_properties(
                current_database_connection, 'test-grass', current_edit_request.validated_save_request,
                current_edit_request.omitted_shadow_fields)
            self.assertEqual(current_before_values, current_saved_values)
            self.assertEqual(current_after_values, dict(current_saved_values, shadowShape=expected_shadow_shape))
            self.assertEqual(current_database_connection.execute.call_args.args[1][-2], expected_shadow_shape)

    def test_reject_unknown_shape(self):
        with self.assertRaises(ValueError):
            prepare_shadow_edit(shadowShape='triangle')

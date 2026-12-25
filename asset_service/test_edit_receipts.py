"""세대가 바뀌어도 최초 응답은 재사용하고 영수증은 덮어쓰지 않는다."""

from unittest import TestCase
from unittest.mock import Mock

from asset_service.edit_receipts import ContentRevisionConflict, lock_asset_edit, record_asset_edit


class EditReceiptTests(TestCase):
    def test_retry_precedes_stale_generation_and_cannot_record_again(self):
        connection = Mock()
        response = {'generation': 3}
        connection.execute.return_value.fetchone.side_effect = [
            {'current_generation': 5},
            {'request_sha256': 'a' * 64, 'response_values': response},
        ]
        edit = lock_asset_edit(connection, 'retry', 'a' * 64, conflict_message='요청 충돌')
        edit.require_generation(2, '세대 충돌')
        self.assertEqual(edit.previous_response, response)
        with self.assertRaises(ValueError):
            record_asset_edit(
                connection, edit, editor='test', before={}, after={}, response={'generation': 6}
            )
        self.assertEqual(connection.execute.call_count, 2)

    def test_wrong_response_generation_fails_before_write(self):
        connection = Mock()
        connection.execute.return_value.fetchone.side_effect = [{'current_generation': 5}, None]
        edit = lock_asset_edit(connection, 'new', 'b' * 64, conflict_message='요청 충돌')
        with self.assertRaises(ContentRevisionConflict):
            edit.require_generation(4, '세대 충돌')
        with self.assertRaises(ValueError):
            record_asset_edit(
                connection, edit, editor='test', before={}, after={}, response={'generation': 5}
            )
        self.assertEqual(connection.execute.call_count, 2)

    def test_missing_generation_only_allows_existing_receipt(self):
        from asset_service.edit_receipts import lock_generation_edit

        connection = Mock()
        receipt = {'request_sha256': 'a' * 64, 'response_values': {'generation': 2}}
        connection.execute.return_value.fetchone.side_effect = [None, receipt, None, None]
        edit = lock_generation_edit(connection, 'retry', 'a' * 64, 1, stale_message='세대 충돌')
        self.assertEqual(edit.previous_response, receipt['response_values'])
        with self.assertRaisesRegex(ContentRevisionConflict, '세대 충돌'):
            lock_generation_edit(connection, 'new', 'b' * 64, 1, stale_message='세대 충돌')

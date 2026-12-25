"""프로필 편집 결과와 세대 증가가 같은 트랜잭션에서 일어나는지 확인한다."""

from unittest import TestCase
from unittest.mock import Mock

from asset_service.actor_height import edit_actor_height


class ActorHeightTests(TestCase):
    def setUp(self):
        self.connection = Mock()
        self.connection.execute.return_value.fetchone.return_value = dict(
            actor_kind='companion',
            display_name='손님',
            artwork_direction='down_right',
            height_percent=100,
            retired=False,
        )

    def test_existing_profile_no_change_or_conflict_never_writes(self):
        self.assertFalse(edit_actor_height(self.connection, 'guest', 100, 100))
        with self.assertRaisesRegex(ValueError, '검토 이후'):
            edit_actor_height(self.connection, 'guest', 110, 95)
        self.assertEqual(self.connection.execute.call_count, 2)
        for call in self.connection.execute.call_args_list:
            self.assertIn('FOR UPDATE', call.args[0])

    def test_changed_height_advances_one_generation(self):
        self.assertTrue(edit_actor_height(self.connection, 'guest', 110, 100))
        read, update, advance = self.connection.execute.call_args_list
        self.assertIn('FOR UPDATE', read.args[0])
        self.assertEqual(update.args[1], (110, 'guest'))
        self.assertIn('UPDATE content.generations', advance.args[0])

    def test_new_companion_uses_registered_direction(self):
        self.assertTrue(edit_actor_height(self.connection, 'guest', 110, None, '손님'))
        insert, advance = self.connection.execute.call_args_list
        self.assertEqual(insert.args[1], ['guest', 'companion', '손님', 'down_right', False, 110])
        self.assertIn('UPDATE content.generations', advance.args[0])

    def test_invalid_companion_inputs_never_write(self):
        for identifier, name in ((None, '손님'), ('guest', 1), ('a' * 65, '손님'), ('guest', ' 손님')):
            with self.subTest(identifier=identifier, name=name), self.assertRaises(ValueError):
                edit_actor_height(self.connection, identifier, 100, None, name)
        self.connection.execute.assert_not_called()

import unittest
from unittest.mock import Mock, patch

from asset_service.sprite_inbox import apply_sprite_delivery
from asset_service.table_ledger import PUBLIC_TABLE_LAYOUTS


class CompanionSpriteDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.old = {name: {} for name in PUBLIC_TABLE_LAYOUTS}
        self.old['sprite_profiles'][('mire',)] = ['mire', 'companion', '미레', 'down_right', False]
        self.old['sprite_action_bindings'][('mire', 'story', 'idle')] = [
            'mire', 'story', 'idle', 'character.mire.field', 'v1', 'idle.down_right', 3, '674', '1', None]
        self.new = {name: {} for name in PUBLIC_TABLE_LAYOUTS}
        self.new['sprite_sheet_versions'][('character.mire.idle', 'v1')] = ['new']
        self.delivery = ({'metadata': 'assets/characters/mire/animations/idle/idle-v1.animation.json', 'before': None},
                         self.new, {'clips': [{'action': 'idle', 'clipId': 'idle.down_right'}]},
                         {'replaceBinding': ['mire', 'story', 'idle'],
                          'expectedBinding': self.old['sprite_action_bindings'][('mire', 'story', 'idle')].copy(),
                          'referenceBodyHeight': 600})

    def test_registers_new_immutable_version_and_rebinds(self):
        with patch('asset_service.sprite_inbox.read_public_table', side_effect=lambda db, name: self.old[name]), \
             patch('asset_service.sprite_inbox.apply_table_changes') as apply:
            apply_sprite_delivery(Mock(), self.delivery)
        row = apply.call_args.args[2]['sprite_action_bindings'][('mire', 'story', 'idle')]
        self.assertEqual(row[3:7], ['character.mire.idle', 'v1', 'idle.down_right', 6])
        self.assertEqual(row[7], '600')

    def test_requires_explicit_existing_companion_binding(self):
        self.delivery[3]['replaceBinding'] = ['other', 'story', 'idle']
        with patch('asset_service.sprite_inbox.read_public_table', side_effect=lambda db, name: self.old[name]), \
             patch('asset_service.sprite_inbox.apply_table_changes') as apply:
            with self.assertRaises(ValueError):
                apply_sprite_delivery(Mock(), self.delivery)
            apply.assert_not_called()

    def test_creates_attack_binding_and_rejects_stale_review(self):
        self.delivery[0]['metadata'] = 'assets/characters/mire/animations/attack/attack-v1.animation.json'
        self.new['sprite_sheet_versions'] = {('character.mire.attack', 'v1'): ['new']}
        self.delivery[2]['clips'] = [{'action': 'attack', 'clipId': 'attack.down_right'}]
        self.delivery[3].update(replaceBinding=['mire', 'battle', 'attack'], expectedBinding=None)
        with patch('asset_service.sprite_inbox.read_public_table', side_effect=lambda db, name: self.old[name]), \
             patch('asset_service.sprite_inbox.apply_table_changes') as apply:
            apply_sprite_delivery(Mock(), self.delivery)
            self.assertEqual(apply.call_args.args[2]['sprite_action_bindings'][('mire', 'battle', 'attack')],
                             ['mire', 'battle', 'attack', 'character.mire.attack', 'v1', 'attack.down_right', 6, '600', '1', None])
            self.old['sprite_action_bindings'][('mire', 'battle', 'attack')] = ['concurrent']
            with self.assertRaisesRegex(Exception, '변경'):
                apply_sprite_delivery(Mock(), self.delivery)


if __name__ == '__main__':
    unittest.main()

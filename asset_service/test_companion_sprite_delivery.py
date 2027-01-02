import unittest
from unittest.mock import Mock, patch

from asset_service.ledger_import import LedgerMergeConflict
from asset_service.sprite_inbox import apply_sprite_delivery
from asset_service.table_ledger import PUBLIC_TABLE_LAYOUTS


class CompanionSpriteDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.old = {name: {} for name in PUBLIC_TABLE_LAYOUTS}
        self.old['sprite_profiles'][('mire',)] = ['mire', 'companion', '미레', 'down_right', False, 100]
        self.old['sprite_action_bindings'][('mire', 'story', 'idle')] = [
            'mire', 'story', 'idle', 'character.mire.field', 'v1', 'idle.down_right', 3, '674', '1', None]
        self.new = {name: {} for name in PUBLIC_TABLE_LAYOUTS}
        self.new['sprite_sheet_versions'][('character.mire.idle', 'v1')] = ['new']
        self.delivery = ({'metadata': 'assets/characters/mire/animations/idle/idle-v1.animation.json', 'before': None},
                         self.new, {'clips': [{'action': 'idle', 'clipId': 'idle.down_right'}]},
                         {'replaceBinding': ['mire', 'story', 'idle'],
                          'expectedBinding': self.old['sprite_action_bindings'][('mire', 'story', 'idle')].copy(),
                          'referenceBodyHeight': 600})

    def test_missing_or_ambiguous_previous_sheet_stops_binding_changes(self):
        message = self.delivery[0]
        message.update(before='old', beforeSource='source')
        animation = 'character.mire.idle'
        with (
            patch('asset_service.sprite_inbox.read_public_table', side_effect=lambda db, name: self.old[name]),
            patch('asset_service.sprite_inbox.apply_table_changes') as apply,
        ):
            for versions in ((), ('old-a', 'old-b')):
                self.old['sprite_sheet_versions'] = {
                    (animation, version): [animation, version, 'image', 'v1', message['metadata'], {}, 'old', 'source']
                    for version in versions
                }
                with self.subTest(versions=versions), self.assertRaises(LedgerMergeConflict):
                    apply_sprite_delivery(Mock(), self.delivery)
            apply.assert_not_called()

    def test_replacement_preserves_unspecified_height_and_rejects_invalid_values(self):
        message, _, _, source = self.delivery
        message.update(before='old', beforeSource='source')
        animation = 'character.mire.field'
        self.old['sprite_sheet_versions'][animation, 'v1'] = [
            animation, 'v1', 'image', 'v1', message['metadata'], {}, 'old', 'source'
        ]
        self.new['sprite_sheet_versions'] = {(animation, 'v2'): ['new']}
        with (
            patch('asset_service.sprite_inbox.read_public_table', side_effect=lambda db, name: self.old[name]),
            patch('asset_service.sprite_inbox.apply_table_changes') as apply,
        ):
            for value in (0, -1, False, float('inf')):
                source['referenceBodyHeight'] = value
                with self.subTest(value=value), self.assertRaises(ValueError):
                    apply_sprite_delivery(Mock(), self.delivery)
            apply.assert_not_called()
            source.pop('referenceBodyHeight')
            apply_sprite_delivery(Mock(), self.delivery)
            bindings = apply.call_args.args[2]['sprite_action_bindings']
            self.assertEqual(bindings['mire', 'story', 'idle'][7], '674')

    def test_reconfirm_v1_checks_both_source_and_active_binding(self):
        key = ('mire', 'story', 'idle')
        animation = 'character.mire.idle'
        message = self.delivery[0]
        message.update(before='old', beforeSource='source', reconfirmCompanion=True)
        original = [animation, 'v1', 'image', 'v1', message['metadata'], {}, 'old', 'source']
        self.old['sprite_sheet_versions'][animation, 'v1'] = original
        self.old['sprite_action_bindings'][key][3:5] = [animation, 'v2']
        self.delivery[3]['expectedBinding'] = self.old['sprite_action_bindings'][key].copy()
        self.new['sprite_sheet_versions'] = {(animation, 'v1.edit-new'): ['new']}
        with patch('asset_service.sprite_inbox.read_public_table', side_effect=lambda db, name: self.old[name]), patch('asset_service.sprite_inbox.apply_table_changes') as apply:
            apply_sprite_delivery(Mock(), self.delivery)
            tables = apply.call_args.args[2]
            self.assertEqual(tables['sprite_action_bindings'][key][3:5], [animation, 'v1.edit-new'])
            self.assertEqual(tables['sprite_sheet_versions'][animation, 'v1'], original)
            message['beforeSource'] = 'stale'
            with self.assertRaises(LedgerMergeConflict):
                apply_sprite_delivery(Mock(), self.delivery)
            message['beforeSource'] = 'source'
            self.old['sprite_action_bindings'][key][4] = 'changed'
            with self.assertRaises(LedgerMergeConflict):
                apply_sprite_delivery(Mock(), self.delivery)
            apply.assert_called_once()

    def test_first_idle_creates_profile_and_rejects_conflict(self):
        self.old['sprite_action_bindings'].clear()
        self.delivery[3].update(newProfileName='미레', expectedBinding=None)
        with patch('asset_service.sprite_inbox.read_public_table', side_effect=lambda db, name: self.old[name]), patch('asset_service.sprite_inbox.apply_table_changes') as apply:
            with self.assertRaises(LedgerMergeConflict):
                apply_sprite_delivery(Mock(), self.delivery)
            self.old['sprite_profiles'].clear()
            apply_sprite_delivery(Mock(), self.delivery)
        tables = apply.call_args.args[2]
        self.assertEqual(tables['sprite_profiles'][('mire',)], ['mire', 'companion', '미레', 'down_right', False, 100])
        self.assertEqual(tables['sprite_action_bindings'][('mire', 'story', 'idle')][6], 6)

    def test_first_idle_preserves_left_facing_artwork(self):
        self.old['sprite_action_bindings'].clear()
        self.old['sprite_profiles'].clear()
        self.delivery[3].update(newProfileName='투항 경비', expectedBinding=None)
        clip = self.delivery[2]['clips'][0]
        with patch('asset_service.sprite_inbox.read_public_table', side_effect=lambda db, name: self.old[name]), patch('asset_service.sprite_inbox.apply_table_changes') as apply:
            clip.update(direction='up_left', clipId='idle.up_left')
            with self.assertRaises(ValueError):
                apply_sprite_delivery(Mock(), self.delivery)
            apply.assert_not_called()
            clip.update(direction='down_left', clipId='idle.down_left')
            apply_sprite_delivery(Mock(), self.delivery)
        tables = apply.call_args.args[2]
        self.assertEqual(tables['sprite_profiles'][('mire',)][3], 'down_left')
        self.assertEqual(tables['sprite_action_bindings'][('mire', 'story', 'idle')][5], 'idle.down_left')

    def test_first_idle_keeps_profile_height(self):
        self.old['sprite_action_bindings'].clear()
        self.old['sprite_profiles'][('mire',)][5] = 99
        self.delivery[3]['expectedBinding'] = None
        with patch('asset_service.sprite_inbox.read_public_table', side_effect=lambda db, name: self.old[name]), patch('asset_service.sprite_inbox.apply_table_changes') as apply:
            apply_sprite_delivery(Mock(), self.delivery)
        updated_actor_tables = apply.call_args.args[2]
        self.assertEqual(updated_actor_tables['sprite_profiles'][('mire',)][5], 99)
        self.assertIn(('mire', 'story', 'idle'), updated_actor_tables['sprite_action_bindings'])

    def test_player_walk_keeps_height_and_requires_idle_and_empty_walk(self):
        self.old['sprite_profiles'][('mire',)][1] = 'player'
        self.old['sprite_profiles'][('mire',)][5] = 103
        key = ('mire', 'field', 'walk')
        idle = ('mire', 'field', 'idle')
        self.delivery[0]['metadata'] = 'assets/characters/mire/animations/walk/walk-main.animation.json'
        self.new['sprite_sheet_versions'] = {('character.mire.walk', 'main'): ['new']}
        self.delivery[2].update(fps=6, clips=[dict(action='walk', direction='down_right',
                                                  loop=True, clipId='walk.down_right')])
        self.delivery[3].update(replaceBinding=list(key), expectedBinding=None)
        bindings = self.old['sprite_action_bindings']
        with patch('asset_service.sprite_inbox.read_public_table', side_effect=lambda db, name: self.old[name]), \
             patch('asset_service.sprite_inbox.apply_table_changes') as apply:
            with self.assertRaises(LedgerMergeConflict):
                apply_sprite_delivery(Mock(), self.delivery)
            bindings[idle] = [*idle, *bindings.pop(('mire', 'story', 'idle'))[3:]]
            apply_sprite_delivery(Mock(), self.delivery)
            tables = apply.call_args.args[2]
            self.assertEqual(tables['sprite_profiles'][('mire',)][5], 103)
            self.assertEqual(tables['sprite_action_bindings'][key][3:6], ['character.mire.walk', 'main', 'walk.down_right'])
            bindings[key] = tables['sprite_action_bindings'][key]
            with self.assertRaises(LedgerMergeConflict):
                apply_sprite_delivery(Mock(), self.delivery)
            apply.assert_called_once()

    def test_player_rest_requires_single_shot_and_keeps_field_idle(self):
        self.old['sprite_profiles'][('mire',)][1] = 'player'
        bindings = self.old['sprite_action_bindings']
        idle = ('mire', 'field', 'idle')
        bindings[idle] = [*idle, *bindings.pop(('mire', 'story', 'idle'))[3:]]
        key = ('mire', 'field', 'rest')
        self.delivery[0]['metadata'] = 'assets/characters/mire/animations/rest/rest-main.animation.json'
        self.new['sprite_sheet_versions'] = {('character.mire.rest', 'main'): ['new']}
        clip = dict(action='rest', direction='down_right', loop=True, clipId='rest.down_right')
        self.delivery[2].update(fps=6, clips=[clip])
        self.delivery[3].update(replaceBinding=list(key), expectedBinding=None)
        with patch('asset_service.sprite_inbox.read_public_table', side_effect=lambda db, name: self.old[name]), \
             patch('asset_service.sprite_inbox.apply_table_changes') as apply:
            with self.assertRaises(ValueError):
                apply_sprite_delivery(Mock(), self.delivery)
            apply.assert_not_called()
            clip['loop'] = False
            apply_sprite_delivery(Mock(), self.delivery)
        result = apply.call_args.args[2]['sprite_action_bindings']
        self.assertEqual(result[idle], bindings[idle])
        self.assertEqual(result[key][3:6], ['character.mire.rest', 'main', 'rest.down_right'])

    def test_rest_uses_story_binding(self):
        self.delivery[0]['metadata'] = 'assets/characters/mire/animations/rest/rest-main.animation.json'
        self.new['sprite_sheet_versions'] = {('character.mire.rest', 'main'): ['new']}
        self.delivery[2]['clips'] = [dict(action='rest', clipId='rest.down_right', loop=False)]
        self.delivery[3].update(replaceBinding=['mire', 'story', 'rest'], expectedBinding=None)
        with patch('asset_service.sprite_inbox.read_public_table', side_effect=lambda db, name: self.old[name]), \
             patch('asset_service.sprite_inbox.apply_table_changes') as apply:
            apply_sprite_delivery(Mock(), self.delivery)
        self.assertIn(('mire', 'story', 'rest'), apply.call_args.args[2]['sprite_action_bindings'])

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

    def test_retired_companion_cannot_receive_attack(self):
        self.prepare_attack_delivery()
        self.old['sprite_profiles'][('mire',)][4] = True
        with patch('asset_service.sprite_inbox.read_public_table', side_effect=lambda db, name: self.old[name]), patch('asset_service.sprite_inbox.apply_table_changes') as apply:
            with self.assertRaisesRegex(ValueError, '퇴역'):
                apply_sprite_delivery(Mock(), self.delivery)
            apply.assert_not_called()

    def test_first_walk_preserves_idle_and_rejects_stale_review(self):
        self.delivery[0]['metadata'] = 'assets/characters/mire/animations/walk/walk-v1.animation.json'
        self.new['sprite_sheet_versions'] = {('character.mire.walk', 'v1'): ['new']}
        self.delivery[2]['clips'] = [{'action': 'walk', 'clipId': 'walk.down_right'}]
        key = ('mire', 'story', 'walk')
        self.delivery[3].update(replaceBinding=list(key), expectedBinding=None)
        with patch('asset_service.sprite_inbox.read_public_table', side_effect=lambda db, name: self.old[name]), patch('asset_service.sprite_inbox.apply_table_changes') as apply:
            apply_sprite_delivery(Mock(), self.delivery)
            rows = apply.call_args.args[2]['sprite_action_bindings']
            self.assertEqual(rows[('mire', 'story', 'idle')][3], 'character.mire.field')
            self.assertEqual(rows[key][3:7], ['character.mire.walk', 'v1', 'walk.down_right', 6])
            self.old['sprite_action_bindings'][key] = rows[key]
            with self.assertRaises(LedgerMergeConflict):
                apply_sprite_delivery(Mock(), self.delivery)
            apply.assert_called_once()

    def prepare_attack_delivery(self):
        self.delivery[0]['metadata'] = 'assets/characters/mire/animations/attack/attack-v1.animation.json'
        self.new['sprite_sheet_versions'] = {('character.mire.attack', 'v1'): ['new']}
        self.delivery[2]['clips'] = [{'action': 'attack', 'clipId': 'attack.down_right'}]
        self.delivery[3].update(replaceBinding=['mire', 'battle', 'attack'], expectedBinding=None)

    def test_hurt_uses_battle_binding(self):
        self.delivery[0]['metadata'] = 'assets/characters/mire/animations/hurt/hurt-main.animation.json'
        self.new['sprite_sheet_versions'] = {('character.mire.hurt', 'main'): ['new']}
        self.delivery[2]['clips'] = [{'action': 'hurt', 'clipId': 'hurt.down_right'}]
        self.delivery[3].update(replaceBinding=['mire', 'battle', 'hurt'], expectedBinding=None)
        with patch('asset_service.sprite_inbox.read_public_table', side_effect=lambda db, name: self.old[name]), \
             patch('asset_service.sprite_inbox.apply_table_changes') as apply:
            apply_sprite_delivery(Mock(), self.delivery)
            self.assertEqual(apply.call_args.args[2]['sprite_action_bindings'][('mire', 'battle', 'hurt')],
                             ['mire', 'battle', 'hurt', 'character.mire.hurt', 'main', 'hurt.down_right', 6, '600', '1', None])

    def test_first_attack_requires_explicit_empty_binding(self):
        self.prepare_attack_delivery()
        del self.delivery[3]['expectedBinding']
        with patch('asset_service.sprite_inbox.read_public_table', side_effect=lambda db, name: self.old[name]), \
             patch('asset_service.sprite_inbox.apply_table_changes') as apply_table_update:
            with self.assertRaisesRegex(ValueError, 'expectedBinding'):
                apply_sprite_delivery(Mock(), self.delivery)
            apply_table_update.assert_not_called()

    def test_creates_attack_binding_and_rejects_stale_review(self):
        self.prepare_attack_delivery()
        with patch('asset_service.sprite_inbox.read_public_table', side_effect=lambda db, name: self.old[name]), \
             patch('asset_service.sprite_inbox.apply_table_changes') as apply:
            apply_sprite_delivery(Mock(), self.delivery)
            self.assertEqual(apply.call_args.args[2]['sprite_action_bindings'][('mire', 'battle', 'attack')],
                             ['mire', 'battle', 'attack', 'character.mire.attack', 'v1', 'attack.down_right', 6, '600', '1', None])
            current_attack_key = ('mire', 'battle', 'attack')
            current_attack_row = apply.call_args.args[2]['sprite_action_bindings'][current_attack_key]
            self.old['sprite_action_bindings'][current_attack_key] = current_attack_row
            apply.reset_mock()
            with self.assertRaisesRegex(LedgerMergeConflict, '변경'):
                apply_sprite_delivery(Mock(), self.delivery)
            apply.assert_not_called()
            self.delivery[3]['expectedBinding'] = current_attack_row.copy()
            self.new['sprite_sheet_versions'] = {('character.mire.attack', 'v2'): ['replacement']}
            self.delivery[0]['metadata'] = 'assets/characters/mire/animations/attack/attack-v2.animation.json'
            apply_sprite_delivery(Mock(), self.delivery)
            self.assertEqual(apply.call_args.args[2]['sprite_action_bindings'][current_attack_key][4], 'v2')


class ConfirmedSheetHistoryTests(unittest.TestCase):
    def test_public_v1_round_trip_keeps_both_images_and_sheets(self):
        from hashlib import sha256
        from asset_service.animation_projection import canonical_animation, restore_animation
        from asset_service.registrations import split_entries, expand_entries
        from asset_service.sprite_ledger import split_sprite_sheet
        tables = {name: {} for name in PUBLIC_TABLE_LAYOUTS}
        prefix = 'assets/characters/mire/animations/attack/attack-v1'
        doc = dict(animationId='character.mire.attack', version='v1', sheet=dict(width=4, height=4),
                   frames=[dict(frameId='a', rect=dict(x=0,y=0,width=4,height=4),anchor=dict(x=2,y=3))],
                   clips=[dict(clipId='attack', action='attack', direction='down_right', loop=False,
                               nextClipId=None, frames=[dict(frameId='a', durationMs=167)])],
                   markers=[dict(clipId='attack', frameIndex=0, type='hit')])
        for history in (None, 'job-2'):
            source = {'repository': 'local'}
            if history:
                doc['historyId'] = history
                source['sheetHistoryId'] = history
            raw = canonical_animation(doc)
            entries = [dict(managementId='a', version='v1', path=prefix+'.png', source=source,
                            sha256=('a' if history else 'b')*64),
                       dict(managementId='b', version='v1', path=prefix+'.animation.json', source=source,
                            sha256=sha256(raw).hexdigest())]
            split_sprite_sheet(tables, doc, [*entries, source])
            rows = split_entries(entries, tables)
            self.assertEqual(expand_entries(rows, tables), entries)
            self.assertEqual(restore_animation(tables, tables['sprite_sheet_versions'][tuple(rows['b','v1'][3]['sheet'])]), raw)
        self.assertEqual(len(tables['image_versions']), 2)
        self.assertEqual(len(tables['sprite_sheet_versions']), 2)
        with self.assertRaisesRegex(ValueError, '이력'):
            split_sprite_sheet(tables, dict(doc, historyId='wrong'), [*entries, source])


if __name__ == '__main__':
    unittest.main()

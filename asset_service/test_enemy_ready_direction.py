from unittest import TestCase
from unittest.mock import Mock, patch

from asset_service.ledger_import import LedgerMergeConflict
from asset_service.sprite_inbox import apply_sprite_delivery
from asset_service.table_ledger import PUBLIC_TABLE_LAYOUTS


class EnemyReadyDirectionTests(TestCase):
    def test_ready_mirror_updates_profile_and_binding_together(self):
        old = {name: {} for name in PUBLIC_TABLE_LAYOUTS}
        new = {name: {} for name in PUBLIC_TABLE_LAYOUTS}
        key = ('guard', 'battle', 'ready')
        path = 'assets/sprites/monsters/registered/guard/ready-v1/sheet.animation.json'
        animation = 'monster.guard.ready'
        old['sprite_profiles'][('guard',)] = ['guard', 'monster', 'guard', 'down_right', False]
        old['sprite_sheet_versions'][(animation, 'v1')] = [animation, 'v1', '', '', path, {}, 'old', 'source']
        old['sprite_action_bindings'][key] = [
            *key,
            animation,
            'v1',
            'ready.down_right',
            None,
            '192',
            '1',
            None,
        ]
        new['sprite_sheet_versions'][(animation, 'v1.edit')] = ['new']
        delivery = (
            {'metadata': path, 'before': 'old', 'beforeSource': 'source', 'faceEnemyLeft': True},
            new,
            {
                'frames': [{'rect': {'height': 256}}],
                'clips': [{'action': 'ready', 'direction': 'down_left', 'clipId': 'ready.down_left'}],
            },
            {},
        )
        with (
            patch('asset_service.sprite_inbox.read_public_table', side_effect=lambda db, name: old[name]),
            patch('asset_service.sprite_inbox.apply_table_changes') as apply,
        ):
            clip = delivery[2]['clips'][0]
            for target, field, value in (
                (delivery[2], 'markers', [{'frameIndex': 0}]),
                (clip, 'nextClipId', 'attack.down_left'),
            ):
                with self.subTest(field=field), patch.dict(target, {field: value}):
                    with self.assertRaises(LedgerMergeConflict):
                        apply_sprite_delivery(Mock(), delivery)
                    apply.assert_not_called()
            apply_sprite_delivery(Mock(), delivery)
            tables = apply.call_args.args[2]
            self.assertEqual(tables['sprite_profiles'][('guard',)][3], 'down_left')
            self.assertEqual(tables['sprite_action_bindings'][key][4:6], ['v1.edit', 'ready.down_left'])
            old['sprite_action_bindings'][('guard', 'field', 'idle')] = [
                'guard',
                'field',
                'idle',
                'idle',
                'v1',
            ]
            with self.assertRaises(LedgerMergeConflict):
                apply_sprite_delivery(Mock(), delivery)
            apply.assert_called_once()

    def test_mirror_rejects_detached_sheet_before_writing(self):
        old = {name: {} for name in PUBLIC_TABLE_LAYOUTS}
        new = {name: {} for name in PUBLIC_TABLE_LAYOUTS}
        path = 'assets/sprites/monsters/registered/guard/ready-v1/sheet.animation.json'
        animation = 'monster.guard.ready'
        old['sprite_sheet_versions'][animation, 'v1'] = [animation, 'v1', '', '', path, {}, 'old', 'source']
        new['sprite_sheet_versions'][animation, 'v2'] = ['new']
        delivery = (
            {'metadata': path, 'before': 'old', 'beforeSource': 'source', 'faceEnemyLeft': True},
            new,
            {
                'frames': [{'rect': {'height': 256}}],
                'clips': [{'action': 'ready', 'direction': 'down_left', 'clipId': 'ready.down_left'}],
            },
            {},
        )
        with (
            patch('asset_service.sprite_inbox.read_public_table', side_effect=lambda db, name: old[name]),
            patch('asset_service.sprite_inbox.apply_table_changes') as apply,
        ):
            with self.assertRaises(LedgerMergeConflict):
                apply_sprite_delivery(Mock(), delivery)
            apply.assert_not_called()

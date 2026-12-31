"""편집기 접수 기록의 검사와 커밋 이후 삭제 순서를 확인한다."""

from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

from asset_service import sprite_inbox


class SpriteInboxTests(TestCase):
    def test_garam_parry_sheet_uses_player_binding(self):
        parry_metadata_path = "assets/characters/garam/animations/light-leather/parry/parry-main.animation.json"
        self.assertEqual(sprite_inbox.PLAYER_ACTION_BY_PATH[parry_metadata_path], "parry")

    def test_garam_hurt_sheet_uses_player_binding(self):
        path = "assets/characters/garam/animations/light-leather/hurt/hurt-main.animation.json"
        self.assertEqual(sprite_inbox.PLAYER_ACTION_BY_PATH[path], "hurt")

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.marker = self.root / '.local/content-ledger/sprite-ready.json'
        self.marker.parent.mkdir(parents=True)
        prefix = 'assets/sprites/effects/test'
        image = self.root / (prefix + '.png')
        image.parent.mkdir(parents=True)
        image.write_bytes(b'image')
        animation = b'{\n  "frames": []\n}\n'
        entries = [
            dict(
                managementId=name,
                version='main',
                path=prefix + suffix,
                sha256=sha256(raw).hexdigest(),
                source={},
            )
            for name, suffix, raw in [('image', '.png', b'image'), ('metadata', '.animation.json', animation)]
        ]
        self.delivery = dict(
            metadata=entries[1]['path'],
            animationText=animation.decode(),
            before=None,
            after=entries[1]['sha256'],
            registrations=entries,
            previousRegistrations=[],
        )

    def test_invalid_delivery_preserves_marker_without_opening_connection(self):
        for change in (
            dict(metadata=None),
            dict(animationText=1),
            dict(previousRegistrations={}),
            dict(registrations=None),
            dict(before=False),
            dict(after=None),
        ):
            with self.subTest(change=change):
                raw = json.dumps({**self.delivery, **change}).encode()
                self.marker.write_bytes(raw)
                connect = Mock()
                with self.assertRaises(ValueError):
                    sprite_inbox.consume_locked_sprite_delivery(connect, self.root)
                connect.assert_not_called()
                self.assertEqual(self.marker.read_bytes(), raw)

    def test_effect_accepts_inline_and_file_animation(self):
        self.marker.write_text(json.dumps(self.delivery))
        inline = sprite_inbox.read_sprite_delivery(self.root, self.marker)
        (self.root / self.delivery['metadata']).write_bytes(self.delivery.pop('animationText').encode())
        self.marker.write_text(json.dumps(self.delivery))
        saved = sprite_inbox.read_sprite_delivery(self.root, self.marker)
        self.assertEqual(inline[1:], saved[1:])
        self.assertEqual(saved[2], {'frames': []})

    def test_marker_survives_commit_failure_until_successful_retry(self):
        from contextlib import contextmanager
        from unittest.mock import patch

        self.marker.write_text(json.dumps(self.delivery))
        attempts = []

        @contextmanager
        def connect():
            yield Mock()
            self.assertTrue(self.marker.exists())
            attempts.append('commit')
            if len(attempts) == 1:
                raise RuntimeError('commit failed')

        with (
            patch.object(sprite_inbox, 'apply_sprite_delivery'),
            patch('asset_service.registration_store.reference_tables', return_value={}),
            patch('asset_service.registration_store.update_entries') as update,
        ):
            with self.assertRaisesRegex(RuntimeError, 'commit failed'):
                sprite_inbox.consume_locked_sprite_delivery(connect, self.root)
            self.assertTrue(self.marker.exists())
            sprite_inbox.consume_locked_sprite_delivery(connect, self.root)
            self.assertFalse(self.marker.exists())
            self.assertEqual(update.call_count, 2)
            self.assertEqual(update.call_args.kwargs['previous_tables'], {})

    def test_non_object_animation_rejected_even_with_matching_hash(self):
        raw = b'[]\n'
        digest = sha256(raw).hexdigest()
        self.delivery.update(animationText=raw.decode(), after=digest)
        self.delivery['registrations'][1]['sha256'] = digest
        self.marker.write_text(json.dumps(self.delivery))
        with self.assertRaisesRegex(ValueError, '객체'):
            sprite_inbox.read_sprite_delivery(self.root, self.marker)

    def test_duplicate_fields_stop_delivery_before_database_access(self):
        raw = json.dumps(self.delivery)
        animation = '{"frames":[],"frames":[]}'
        digest = sha256(animation.encode()).hexdigest()
        self.delivery.update(animationText=animation, after=digest)
        self.delivery['registrations'][1]['sha256'] = digest
        for payload in (
            '{"before":"invalid",' + raw[1:],
            raw.replace('"source": {}', '"source": {"id":1,"id":2}'),
            json.dumps(self.delivery),
        ):
            with self.subTest(payload=payload):
                self.marker.write_text(payload)
                connect = Mock()
                with self.assertRaisesRegex(ValueError, '중복'):
                    sprite_inbox.consume_locked_sprite_delivery(connect, self.root)
                connect.assert_not_called()
                self.assertEqual(self.marker.read_text(), payload)

    def test_replaced_marker_survives_previous_delivery_commit(self):
        from contextlib import contextmanager
        from unittest.mock import patch

        self.marker.write_text(json.dumps(self.delivery))
        replacement = json.dumps({**self.delivery, 'before': 'a' * 64}).encode()

        @contextmanager
        def connect():
            yield Mock()
            self.marker.write_bytes(replacement)

        with (
            patch.object(sprite_inbox, 'apply_sprite_delivery'),
            patch('asset_service.registration_store.reference_tables', return_value={}),
            patch('asset_service.registration_store.update_entries') as update,
        ):
            sprite_inbox.consume_locked_sprite_delivery(connect, self.root)
            update.assert_called_once()
            self.assertEqual(self.marker.read_bytes(), replacement)

    def test_edit_requires_source_digest_and_boolean_options(self):
        record = dict(
            self.delivery,
            metadata='assets/characters/test.animation.json',
            before='a' * 64,
            sourceMetadata={},
        )
        for change in (
            {},
            {'beforeSource': None},
            {'beforeSource': 'bad'},
            {'beforeSource': 'b' * 64, 'faceEnemyLeft': 'false'},
            {'beforeSource': 'b' * 64, 'reconfirmCompanion': 1},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                sprite_inbox.validate_sprite_delivery_record(record | change)
        sprite_inbox.validate_sprite_delivery_record(record | {'beforeSource': 'b' * 64})
        sprite_inbox.validate_sprite_delivery_record(record | {'before': None, 'beforeSource': None})

    def test_edit_options_require_existing_sheet_of_matching_kind(self):
        monster = 'assets/sprites/monsters/registered/guard/ready-v1/sheet.animation.json'
        companion = 'assets/characters/mire/animations/idle/idle-v1.animation.json'
        existing = dict(self.delivery, before='a' * 64, beforeSource='b' * 64, sourceMetadata={})
        for option, path in (('faceEnemyLeft', monster), ('reconfirmCompanion', companion)):
            valid = dict(existing, metadata=path, **{option: True})
            sprite_inbox.validate_sprite_delivery_record(valid)
            for change in (
                {'before': None},
                {'metadata': self.delivery['metadata']},
                {'faceEnemyLeft': True, 'reconfirmCompanion': True},
            ):
                with self.subTest(option=option, change=change), self.assertRaises(ValueError):
                    sprite_inbox.validate_sprite_delivery_record(valid | change)


class FirstPlayerIdleTests(TestCase):
    def setUp(self):
        tables = dict(sprite_profiles={}, sprite_action_bindings={})
        self.edit = sprite_inbox.SpriteBindingEdit(
            dict(metadata='assets/characters/sample/animations/idle/idle-main.animation.json'),
            dict(sprite_profiles={}, sprite_action_bindings={}),
            dict(animationId='character.sample.idle', version='main', fps=6,
                 clips=[dict(action='idle', direction='down_right', clipId='idle.down_right')]),
            dict(newPlayerHeightPercent=103, newProfileName='예시', expectedBinding=None,
                 replaceBinding=['sample', 'field', 'idle'], referenceBodyHeight=243),
            tables, ('character.sample.idle', 'main'),
        )

    def test_untranslated_name_leaves_profile_and_binding_empty(self):
        self.edit.current_source_data['newProfileName'] = 'sample'
        with self.assertRaisesRegex(ValueError, '프로필'):
            sprite_inbox.prepare_first_player_idle(self.edit)
        self.assertFalse(any(self.edit.current_table_rows.values()))

    def test_separate_player_and_field_binding(self):
        sprite_inbox.prepare_first_player_idle(self.edit)
        rows = self.edit.current_table_rows
        self.assertEqual(rows['sprite_profiles'][('sample',)], ['sample', 'player', '예시', 'down_right', False, 103])
        binding = rows['sprite_action_bindings'][('sample', 'field', 'idle')]
        self.assertEqual(binding[3:8], ['character.sample.idle', 'main', 'idle.down_right', 6, '243'])

    def test_existing_profile_is_not_replaced(self):
        self.edit.previous_database_tables['sprite_profiles'][('sample',)] = ['sample', 'companion']
        with self.assertRaises(sprite_inbox.LedgerMergeConflict):
            sprite_inbox.prepare_first_player_idle(self.edit)
        self.assertFalse(any(self.edit.current_table_rows.values()))

    def test_invalid_body_height_leaves_no_partial_profile(self):
        self.edit.current_source_data['referenceBodyHeight'] = 0
        with self.assertRaises(ValueError):
            sprite_inbox.prepare_first_player_idle(self.edit)
        self.assertFalse(any(self.edit.current_table_rows.values()))

"""편집기 접수 기록의 검사와 커밋 이후 삭제 순서를 확인한다."""

from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

from asset_service import sprite_inbox


class SpriteInboxTests(TestCase):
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

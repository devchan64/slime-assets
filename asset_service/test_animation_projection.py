"""DB 없이 실행하는 복원기도 시트와 효과에 같은 경로 규칙을 적용한다."""

from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from asset_service.animation_projection import canonical_animation, project_ledger
from asset_service.ledger_yaml import dump_yaml


class AnimationProjectionTests(TestCase):
    def write_effect_ledger(self, root, animation_path):
        effect = dict(animation=animation_path, animationData={'frames': []})
        raw = dump_yaml({'rows': [['effect', effect]]})
        (root / 'effect_assets.yaml').write_bytes(raw)
        manifest = {
            'actors': {},
            'schemaVersion': 3,
            'tables': {
                'image_versions': {'files': {}},
                'effect_assets': {'files': {'effect_assets.yaml': sha256(raw).hexdigest()}},
            },
        }
        manifest['generation'] = sha256(canonical_animation(manifest)).hexdigest()
        (root / 'manifest.yaml').write_bytes(dump_yaml(manifest))

    def test_invalid_effect_paths_are_rejected(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for path in (
                None,
                'other/a.animation.json',
                'assets/../a.animation.json',
                'assets/a.json',
                'assets//a.animation.json',
                'assets/./a.animation.json',
            ):
                with self.subTest(path=path):
                    self.write_effect_ledger(root, path)
                    with self.assertRaisesRegex(ValueError, '애니메이션 경로'):
                        project_ledger(root)

    def test_valid_effect_is_projected(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = 'assets/sprites/effects/a.animation.json'
            self.write_effect_ledger(root, path)
            self.assertEqual(list(project_ledger(root)), [path])

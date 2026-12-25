"""DB 없이 실행하는 복원기도 시트와 효과에 같은 경로 규칙을 적용한다."""

from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from asset_service.animation_projection import canonical_animation, effect_bytes, project_ledger
from asset_service.ledger_yaml import dump_yaml


class AnimationProjectionTests(TestCase):
    def write_effect_ledger(self, root, animation_path, versions=None):
        if versions is None:
            versions = [{'frames': []}]
        rows = [
            [f'effect-{index}', dict(animation=animation_path, animationData=data)]
            for index, data in enumerate(versions)
        ]
        raw = dump_yaml({'rows': rows})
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

    def test_same_path_keeps_each_effect_digest(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = 'assets/sprites/effects/a.animation.json'
            versions = [{'frames': [], 'fps': fps} for fps in (6, 12)]
            self.write_effect_ledger(root, path, versions)
            originals = [effect_bytes(data) for data in versions]
            expected = {sha256(raw).hexdigest(): raw.decode() for raw in originals}
            self.assertEqual(project_ledger(root)[path], expected)

    def test_invalid_effect_sources_fail_before_projection(self):
        from asset_service.animation_projection import effect_animation_versions

        path = 'assets/effect.animation.json'
        row = ['spark', dict(animation=path, animationData={})]
        for table in (
            None,
            {},
            dict(rows=[row, row]),
            dict(rows=[['spark', dict(animation=path)]]),
            dict(rows=[['spark', dict(animation=path, animationData=[])]]),
        ):
            with self.subTest(table=table), self.assertRaises(ValueError):
                list(effect_animation_versions(table))

    def test_duplicate_actor_sources_rejected_before_rendering(self):
        from asset_service.animation_projection import actor_animation_versions

        image = ['bird', 'main', 'assets/bird.png', 'a' * 64, 20, 20, '/bird.png']
        sheet = ['fly', 'main', 'bird', 'main', 'assets/fly.animation.json', {}, 'a' * 64, 'b' * 64, 6, False]
        for images, sheets in (([image, image], []), ([image], [sheet, sheet]), ([image[:2]], [])):
            document = dict(image_versions=dict(rows=images), sprite_sheet_versions=dict(rows=sheets))
            with self.subTest(images=images, sheets=sheets), self.assertRaises(ValueError):
                list(actor_animation_versions(document, {}))

    def test_invalid_frame_or_missing_image_reports_source(self):
        from asset_service.animation_projection import actor_animation_versions

        path = 'assets/fly.animation.json'
        sheet = ['fly', 'main', 'bird', 'main', path, {}, 'a' * 64, 'b' * 64, 6, False]
        document = dict(
            image_versions=dict(rows=[]),
            sprite_sheet_versions=dict(rows=[sheet]),
            sprite_clips=dict(rows=[]),
            sprite_markers=dict(rows=[]),
            sprite_clip_frames=dict(rows=[]),
        )
        frame = ['fly', 'main', 'one', 0, 0, 0, 20, 20, '0', '0']
        for frames, message in (
            ([frame[:4]], 'sprite_frames'),
            ([frame, frame], 'sprite_frames'),
            ([], path),
        ):
            document['sprite_frames'] = dict(rows=frames)
            with self.subTest(frames=frames), self.assertRaisesRegex(ValueError, message):
                list(actor_animation_versions(document, {}))

    def test_legacy_sheet_preserves_decimal_anchors_and_late_fields(self):
        import json
        from asset_service.animation_projection import animation_bytes, restore_animation

        frame = dict(frameId='one', rect=dict(x=0, y=0, width=20, height=20), anchor=dict(x=1.0, y=2))
        clip = dict(
            clipId='fly',
            action='fly',
            direction='left',
            loop=True,
            nextClipId=None,
            frames=[dict(frameId='one', durationMs=150)],
        )
        original = dict(
            animationId='bird',
            version='main',
            sheet=dict(width=20, height=20),
            frames=[frame],
            fps=6,
            clips=[clip],
            markers=[],
        )
        key = ['bird', 'main']
        tables = {
            'image_versions': {tuple(key): [*key, 'assets/bird.png', 'a' * 64, 20, 20, '/bird.png']},
            'sprite_frames': {0: [*key, 'one', 0, 0, 0, 20, 20, '1', '2']},
            'sprite_clips': {0: [*key, 'fly', 0, 'fly', 'left', True, None]},
            'sprite_clip_frames': {0: [*key, 'fly', 0, 'one', 150]},
            'sprite_markers': {},
        }
        for raw in (animation_bytes(original), json.dumps(original).encode(), canonical_animation(original)):
            sheet = [*key, *key, 'assets/bird.animation.json', {}, sha256(raw).hexdigest(), 'b' * 64, 6, True]
            self.assertEqual(restore_animation(tables, sheet), raw)

    def test_invalid_manifest_rejected_before_projection_files(self):
        from asset_service.ledger_yaml import load_yaml

        with TemporaryDirectory() as directory:
            root = Path(directory)
            self.write_effect_ledger(root, 'assets/spark.animation.json')
            path = root / 'manifest.yaml'
            original = path.read_bytes()
            for table, value in (
                ('image_versions', None),
                ('image_versions', {'files': {'missing.yaml': 'bad'}}),
                ('effect_assets', {'files': {}}),
                ('other', {'files': {'effect_assets.yaml': '0' * 64}}),
            ):
                manifest = load_yaml(original)
                manifest.pop('generation')
                manifest['tables'][table] = value
                manifest['generation'] = sha256(canonical_animation(manifest)).hexdigest()
                path.write_bytes(dump_yaml(manifest))
                with self.subTest(table=table, value=value), self.assertRaises(ValueError):
                    project_ledger(root)

    def test_manifest_link_is_rejected_even_with_matching_content(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            self.write_effect_ledger(root, 'assets/spark.animation.json')
            manifest = root / 'manifest.yaml'
            original = manifest.rename(root / 'other.yaml')
            manifest.symlink_to(original)
            with self.assertRaisesRegex(ValueError, 'manifest.yaml'):
                project_ledger(root)

    def test_changed_manifest_discards_projection(self):
        from unittest.mock import patch
        from asset_service import animation_projection

        with TemporaryDirectory() as directory:
            root = Path(directory)
            self.write_effect_ledger(root, 'assets/spark.animation.json')
            original = animation_projection.effect_animation_versions

            def change_generation(effects):
                yield from original(effects)
                self.write_effect_ledger(root, 'assets/next.animation.json')

            with patch.object(animation_projection, 'effect_animation_versions', change_generation):
                with self.assertRaisesRegex(ValueError, '세대 변경'):
                    project_ledger(root)
            self.assertEqual(list(project_ledger(root)), ['assets/next.animation.json'])

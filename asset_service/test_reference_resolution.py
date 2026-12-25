"""고정 버전의 팔레트와 이전 빌보드 이미지 경로 선택 규칙을 검증한다."""

from unittest import TestCase

from asset_service.content_asset_seed import ContentImageSeed
from asset_service.ledger_import import resolve_billboard_source
from asset_service.map_palettes import resolve_palette_entry


class AssetReferenceResolutionTests(TestCase):
    def test_billboard_alias_requires_unregistered_matching_image(self):
        previous_image_path = 'assets/billboards/tree-v2.png'
        original_image_path = 'assets/billboards/tree-v1.png'
        previous_image_row = ['tree', 'v2', previous_image_path, 'a' * 64, 20, 30, '/tree.png']
        original_image_row = ['tree', 'v1', original_image_path, *previous_image_row[3:]]
        current_image_seed = ContentImageSeed(
            imageId='tree', version='v2', path=previous_image_path, sha256='a' * 64,
            width=20, height=30, publishedPath='/tree.png',
        )

        def select_image_path(is_registered_version: bool) -> str:
            return resolve_billboard_source(
                previous_image_row, current_image_seed, {previous_image_path: original_image_row},
                is_registered_version=is_registered_version,
            )

        self.assertEqual(select_image_path(False), original_image_path)
        self.assertEqual(select_image_path(True), previous_image_path)
        for current_field_index, conflicting_field_value in ((3, 'b' * 64), (4, 21), (5, 31)):
            original_image_row[current_field_index] = conflicting_field_value
            self.assertEqual(select_image_path(False), previous_image_path)
            original_image_row[current_field_index] = previous_image_row[current_field_index]
        self.assertEqual(select_image_path(False), original_image_path)

    def test_palette_lookup_requires_bound_version_and_layer(self):
        current_map_bindings = {'plants': {'id': 'field', 'version': 2}}
        current_palette_versions = {
            ('field', 2): dict(kind='tile', entries={'grass': dict(layer='ground', textureKey='green')})
        }
        with self.assertRaisesRegex(ValueError, '레이어'):
            resolve_palette_entry(current_map_bindings, current_palette_versions, 'plants.grass', 'cliff')
        with self.assertRaisesRegex(ValueError, '참조 누락'):
            resolve_palette_entry(current_map_bindings, current_palette_versions, 'plants.missing', 'ground')
        self.assertEqual(
            resolve_palette_entry(current_map_bindings, current_palette_versions, 'plants.grass', 'ground'),
            'green',
        )

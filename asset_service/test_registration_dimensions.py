"""등록 해시가 정확해도 이미지 크기가 다르면 쓰기 전에 거절한다."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from asset_service.registration_integrity import verify_registration_sources


class RegistrationDimensionTests(unittest.TestCase):
    def test_active_image_dimensions_match_file(self):
        # 회귀 사례인 960×540을 파일 교체와 무관하게 두 형식으로 고정한다.
        lossy_image_header = b'RIFF\x16\0\0\0WEBPVP8 \x0a\0\0\0' + bytes.fromhex('0000009d012ac0031c02')
        lossless_image_header = b'RIFF\x12\0\0\0WEBPVP8L\x05\0\0\0/' + (959 + (539 << 14)).to_bytes(4, 'little')
        self.check_registration_dimensions(lossy_image_header, 'webp', 960, 540)
        self.check_registration_dimensions(lossless_image_header, 'webp', 960, 540)

    def test_png_and_extended_webp_dimensions(self):
        # 헤더 검증에 필요한 첫 청크까지만 구성한다.
        current_png_header = b'\x89PNG\r\n\x1a\n\0\0\0\rIHDR' + bytes.fromhex('0000010100000002')
        current_webp_header = b'RIFF\x16\0\0\0WEBPVP8X\x0a\0\0\0' + bytes.fromhex('00000000000100010000')
        self.check_registration_dimensions(current_png_header, 'png', 257, 2)
        self.check_registration_dimensions(current_webp_header, 'webp', 257, 2)

    def check_registration_dimensions(self, current_image_bytes, current_image_extension, expected_image_width,
                                      expected_image_height):
        with TemporaryDirectory() as temporary_asset_directory:
            temporary_asset_root = Path(temporary_asset_directory)
            relative_image_path = 'assets/sample.' + current_image_extension
            current_image_path = temporary_asset_root / relative_image_path
            current_image_path.parent.mkdir()
            current_image_path.write_bytes(current_image_bytes)
            current_image_record = dict(path=relative_image_path, sha256=sha256(current_image_bytes).hexdigest(),
                                        source={}, width=expected_image_width, height=expected_image_height)
            current_registration_rows = {('sample', 'main'): ['sample', 'main', 'catalog/sample.yaml', current_image_record]}
            verify_registration_sources(temporary_asset_root, current_registration_rows, {})
            current_image_record['height'] += 100
            with self.assertRaisesRegex(ValueError, '등록 이미지 규격 불일치'):
                verify_registration_sources(temporary_asset_root, current_registration_rows, {})
            current_image_record['source'] = {'lifecycle_status': 'retired'}
            verify_registration_sources(temporary_asset_root, current_registration_rows, {})

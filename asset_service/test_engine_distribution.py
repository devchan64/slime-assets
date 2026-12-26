"""에셋 서비스가 저장소에 포함된 엔진을 사용하는지 DB 연결 없이 확인한다."""

from hashlib import sha256
from pathlib import Path
from unittest import TestCase

from slime_engine import terrain as engine_terrain_module
from slime_engine.verify_install import verify_installation

from asset_service import terrain_bridges as asset_bridge_module

ASSET_SERVICE_DIRECTORY = Path(__file__).resolve().parent
ENGINE_VENDOR_DIRECTORY = ASSET_SERVICE_DIRECTORY.parent / 'vendor'
ENGINE_CHECKSUM_FILE = ENGINE_VENDOR_DIRECTORY / 'SHA256SUMS'
SERVICE_REQUIREMENTS_FILE = ASSET_SERVICE_DIRECTORY / 'requirements.txt'


class EngineDistributionTests(TestCase):
    def test_installed_engine_matches_pinned_wheel(self):
        expected_wheel_digest, engine_wheel_filename = ENGINE_CHECKSUM_FILE.read_text(encoding='ascii').split()
        engine_wheel_path = ENGINE_VENDOR_DIRECTORY / engine_wheel_filename
        self.assertEqual(list(ENGINE_VENDOR_DIRECTORY.glob('*.whl')), [engine_wheel_path])
        self.assertEqual(sha256(engine_wheel_path.read_bytes()).hexdigest(), expected_wheel_digest)
        self.assertIn(f'./vendor/{engine_wheel_filename}', SERVICE_REQUIREMENTS_FILE.read_text().splitlines())
        # 지형과 함께 배포되는 비용·경로 모듈까지 설치본 전체를 대조한다.
        verify_installation(ENGINE_VENDOR_DIRECTORY)


    def test_bridge_exports_use_installed_engine(self):
        self.assertIs(asset_bridge_module.enumerate_bridge_cells, engine_terrain_module.enumerate_bridge_cells)
        self.assertIs(asset_bridge_module.find_bridge_surface, engine_terrain_module.find_bridge_surface)
        self.assertIs(asset_bridge_module.resolve_bridge_step, engine_terrain_module.resolve_bridge_step)

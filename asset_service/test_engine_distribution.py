"""에셋 서비스가 저장소에 포함된 엔진을 사용하는지 DB 연결 없이 확인한다."""

from hashlib import sha256
from pathlib import Path
from unittest import TestCase
from zipfile import ZipFile

from slime_engine import terrain as engine_terrain_module

from asset_service import terrain_bridges as asset_bridge_module

ASSET_SERVICE_DIRECTORY = Path(__file__).resolve().parent
ENGINE_VENDOR_DIRECTORY = ASSET_SERVICE_DIRECTORY.parent / 'vendor'
ENGINE_CHECKSUM_FILE = ENGINE_VENDOR_DIRECTORY / 'SHA256SUMS'
SERVICE_REQUIREMENTS_FILE = ASSET_SERVICE_DIRECTORY / 'requirements.txt'
ENGINE_TERRAIN_SOURCE = 'slime_engine/terrain.py'


class EngineDistributionTests(TestCase):
    def test_installed_terrain_matches_pinned_wheel(self):
        expected_wheel_digest, engine_wheel_filename = ENGINE_CHECKSUM_FILE.read_text(encoding='ascii').split()
        engine_wheel_path = ENGINE_VENDOR_DIRECTORY / engine_wheel_filename
        self.assertEqual(list(ENGINE_VENDOR_DIRECTORY.glob('*.whl')), [engine_wheel_path])
        self.assertEqual(sha256(engine_wheel_path.read_bytes()).hexdigest(), expected_wheel_digest)
        self.assertIn(f'./vendor/{engine_wheel_filename}', SERVICE_REQUIREMENTS_FILE.read_text().splitlines())
        with ZipFile(engine_wheel_path) as engine_wheel_archive:
            self.assertEqual(Path(engine_terrain_module.__file__).read_bytes(),
                             engine_wheel_archive.read(ENGINE_TERRAIN_SOURCE))

    def test_bridge_exports_use_installed_engine(self):
        self.assertIs(asset_bridge_module.enumerate_bridge_cells, engine_terrain_module.enumerate_bridge_cells)
        self.assertIs(asset_bridge_module.find_bridge_surface, engine_terrain_module.find_bridge_surface)
        self.assertIs(asset_bridge_module.resolve_bridge_step, engine_terrain_module.resolve_bridge_step)

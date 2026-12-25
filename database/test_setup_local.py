"""실제 DB와 컨테이너를 건드리지 않고 초기화 대상의 경계를 검사한다."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from database import setup_local


class LocalSetupTargetTests(unittest.TestCase):
    def test_local_setup_target_boundaries(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            runtime_path = root / 'runtime'
            owner_path = root / 'owner'
            data_path = root / 'data'
            environment = {
                'ASSET_DB_STAGE': 'local',
                'ASSET_DB_HOST': '127.0.0.1',
                'ASSET_DB_PORT': '25432',
                'ASSET_DB_NAME': 'slime_assets_local',
                'ASSET_DB_USER': 'asset_runtime',
                'ASSET_DB_PASSWORD_FILE': str(runtime_path),
            }
            with patch.multiple(
                setup_local, ASSET_LOCAL_DATA_PATH=data_path, ASSET_OWNER_SECRET_PATH=owner_path
            ):
                self.assertEqual(
                    setup_local.validate_local_setup_target(environment), ('asset_runtime', runtime_path)
                )
                for key, value in (
                    ('ASSET_DB_STAGE', None),
                    ('ASSET_DB_HOST', 'localhost'),
                    ('ASSET_DB_PORT', '5432'),
                    ('ASSET_DB_USER', 'asset_database_owner'),
                    ('ASSET_DB_PASSWORD_FILE', str(owner_path)),
                ):
                    with self.subTest(key=key), self.assertRaises(ValueError):
                        candidate = environment.copy()
                        if value is None:
                            del candidate[key]
                        else:
                            candidate[key] = value
                        setup_local.validate_local_setup_target(candidate)
                self.assertEqual(list(root.iterdir()), [])
                data_path.mkdir()
                with self.assertRaisesRegex(ValueError, '복구'):
                    setup_local.validate_local_setup_target(environment)

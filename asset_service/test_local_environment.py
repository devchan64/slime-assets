"""임시 저장소에서 DB 선택 우선순위와 오류 후 재시도를 확인한다."""

import os
from pathlib import Path
from subprocess import CalledProcessError
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from asset_service.local_environment import load_local_environment


class LocalEnvironmentTests(TestCase):
    def test_explicit_configuration_overrides_shell_after_full_validation(self) -> None:
        with TemporaryDirectory() as temporary_root_name, patch.dict(os.environ, ASSET_DB_PORT='45432',
                                                                    ASSET_SERVICE_ENV_FILE='custom.env'):
            current_asset_root = Path(temporary_root_name)
            current_environment_path = current_asset_root / 'custom.env'
            default_environment_path = current_asset_root / '.local/asset-service.env'
            default_environment_path.parent.mkdir()
            default_environment_path.write_text('ASSET_DB_PORT=25432\n')
            with self.assertRaises(CalledProcessError):
                load_local_environment(current_asset_root)
            current_environment_path.write_text('ASSET_DB_PORT=35432\nASSET_DB_PORT=25432\n')
            with self.assertRaises(CalledProcessError):
                load_local_environment(current_asset_root)
            self.assertEqual(os.environ['ASSET_DB_PORT'], '45432')
            current_environment_path.write_text('ASSET_DB_PORT=35432\nASSET_DB_PASSWORD_FILE=secret x=y\n')
            load_local_environment(current_asset_root)
            self.assertEqual(os.environ['ASSET_DB_PORT'], '35432')
            self.assertEqual(os.environ['ASSET_DB_PASSWORD_FILE'], str(current_asset_root / 'secret x=y'))
            del os.environ['ASSET_SERVICE_ENV_FILE']
            load_local_environment(current_asset_root)
            self.assertEqual(os.environ['ASSET_DB_PORT'], '25432')

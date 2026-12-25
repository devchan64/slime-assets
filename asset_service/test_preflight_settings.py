"""임시 비밀 파일로 실행기와 API의 설정 오류를 대조한다."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient

from asset_service import api
from scripts.check_asset_settings import check_asset_settings


class PreflightSettingsTests(TestCase):
    def test_preflight_matches_startup_before_worker_or_database_access(self):
        with TemporaryDirectory() as temporary_secret_directory:
            current_secret_file = Path(temporary_secret_directory) / 'fixture'
            current_secret_file.write_text('local-fixture')
            current_secret_file.chmod(0o600)
            current_environment_values = dict(
                ASSET_DB_STAGE='local', ASSET_DB_HOST='127.0.0.1', ASSET_DB_PORT='25432',
                ASSET_DB_NAME='slime_assets_local', ASSET_DB_USER='asset_test_runtime',
                ASSET_DB_PASSWORD_FILE=str(current_secret_file), ASSET_API_LISTEN_PORT='8791',
                SLIME_CONTENT_SERVICE_SECRET_FILE=str(current_secret_file),
            )
            with patch.dict(os.environ, current_environment_values, clear=True):
                check_asset_settings()
                for invalid_setting_values, expected_error_message in (
                    ({'ASSET_SERVICE_AUTH_MODE': 'misspelled'}, '인증 모드'),
                    ({'ASSET_DELIVERY_GATEWAY_PORT': '65536'}, 'GATEWAY_PORT'),
                    ({'ASSET_DELIVERY_GATEWAY_PORT': 'not-an-integer'}, 'GATEWAY_PORT'),
                ):
                    with self.subTest(settings=invalid_setting_values), patch.dict(os.environ, invalid_setting_values):
                        with self.assertRaisesRegex(ValueError, expected_error_message):
                            check_asset_settings()
                        with patch.object(api, 'open_asset_service_connection') as open_database_connection:
                            with self.assertRaisesRegex(ValueError, expected_error_message):
                                with TestClient(api.create_asset_service()):
                                    self.fail('잘못된 설정으로 기동됨')
                            open_database_connection.assert_not_called()
                os.environ['ASSET_SERVICE_AUTH_MODE'] = 'local-loopback'
                del os.environ['SLIME_CONTENT_SERVICE_SECRET_FILE']
                check_asset_settings()

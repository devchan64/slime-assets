"""에셋 환경별 연결 대상과 로컬 기본값을 실제 접속 없이 검사한다."""

from unittest import TestCase

from database.migrate import read_asset_configuration


class AssetConfigurationTests(TestCase):
    def setUp(self):
        self.settings = {
            'ASSET_DB_HOST': '127.0.0.1',
            'ASSET_DB_PORT': '25432',
            'ASSET_DB_USER': 'asset_runtime',
            'ASSET_DB_NAME': 'slime_assets_local',
            'ASSET_DB_PASSWORD_FILE': 'unused',
        }

    def test_stage_database_and_tls_contract(self):
        self.assertEqual(read_asset_configuration(self.settings)['SSLMODE'], 'disable')
        for stage, mode in (('local', 'disable'), ('dev', 'verify-full'), ('prod', 'verify-full')):
            with self.subTest(stage=stage):
                settings = dict(self.settings, ASSET_DB_STAGE=stage, ASSET_DB_NAME='slime_assets_' + stage)
                self.assertEqual(read_asset_configuration(settings)['SSLMODE'], mode)
                with self.assertRaises(ValueError):
                    read_asset_configuration(dict(settings, ASSET_DB_NAME='game'))

    def test_invalid_stage_host_and_port_rejected(self):
        for change in (
            {'ASSET_DB_PORT': 25432},
            {'ASSET_DB_STAGE': ''},
            {'ASSET_DB_STAGE': 'other'},
            {'ASSET_DB_HOST': 'remote'},
            {'ASSET_DB_PORT': '65536'},
            {'ASSET_DB_PORT': '0'},
            {'ASSET_DB_PORT': ' 80'},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                read_asset_configuration({**self.settings, **change})

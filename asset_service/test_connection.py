"""편집 서비스의 접속 대상과 권한 검사를 실제 DB 연결 없이 확인한다."""

from unittest import TestCase
from unittest.mock import patch

from asset_service import connection


class AssetConnectionTests(TestCase):
    def test_stage_is_checked_against_same_settings_as_database(self):
        settings = {
            'ASSET_DB_STAGE': 'prod',
            'ASSET_DB_NAME': 'slime_assets_prod',
            'ASSET_DB_HOST': 'localhost',
            'ASSET_DB_PORT': '5432',
            'ASSET_DB_USER': 'runtime',
            'ASSET_DB_PASSWORD_FILE': 'unused',
        }
        read_settings = connection.read_asset_configuration

        def change_stage_after_read(environment):
            values = read_settings(environment)
            connection.os.environ['ASSET_DB_STAGE'] = 'local'
            return values

        with (
            patch.dict(connection.os.environ, settings),
            patch.object(connection, 'read_asset_configuration', side_effect=change_stage_after_read),
            patch.object(connection, 'read_asset_database_secret') as secret,
            patch.object(connection.psycopg, 'connect') as connect,
        ):
            with self.assertRaisesRegex(ValueError, 'local/dev'):
                connection.open_asset_service_connection()
            secret.assert_not_called()
            connect.assert_not_called()


class RuntimePermissionTests(TestCase):
    def setUp(self):
        self.role = dict(
            database_name='slime_assets_dev',
            rolsuper=False,
            rolcreatedb=False,
            rolcreaterole=False,
            rolreplication=False,
            rolbypassrls=False,
        )
        self.permissions = dict(can_write=True, can_create=False)

    def validate_connection_rows(self, *rows):
        from unittest.mock import Mock

        database = Mock()
        database.execute.return_value.fetchone.side_effect = rows
        connection.validate_asset_runtime_connection(database)

    def test_editor_requires_known_role_and_permissions(self):
        self.validate_connection_rows(self.role, None, self.permissions)
        for role in (
            None,
            {},
            dict(self.role, rolsuper=None),
            dict(self.role, rolcreatedb=True),
            dict(self.role, database_name='slime_assets_prod'),
        ):
            with self.subTest(role=role), self.assertRaises(ValueError):
                self.validate_connection_rows(role, None, self.permissions)
        for permissions in (
            None,
            {},
            dict(can_write=True, can_create=None),
            dict(can_write=False, can_create=False),
            dict(can_write=True, can_create=True),
        ):
            with self.subTest(permissions=permissions), self.assertRaises(ValueError):
                self.validate_connection_rows(self.role, None, permissions)

    def test_game_schema_stops_validation_before_permissions(self):
        with self.assertRaisesRegex(ValueError, '스키마'):
            self.validate_connection_rows(self.role, {'nspname': 'game'})

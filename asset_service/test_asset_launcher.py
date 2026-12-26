"""실제 서비스와 Docker를 호출하지 않고 실행기의 재시작 경계를 검증한다."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase


class AssetLauncherTests(TestCase):
    def test_invalid_engine_pin_stops_before_venv_creation(self) -> None:
        source = Path(__file__).resolve().parents[1]
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ('scripts', 'vendor'):
                shutil.copytree(source / name, root / name)
            requirements = root / 'asset_service/requirements.txt'
            requirements.parent.mkdir()
            requirements.write_text('./vendor/slime_engine-old-py3-none-any.whl\n')
            result = subprocess.run(
                ['bash', 'scripts/asset.sh', 'dev', 'install'], cwd=root,
                env=dict(PATH=os.defpath, ASSET_BOOTSTRAP_PYTHON=sys.executable),
                capture_output=True, text=True, timeout=15,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('엔진 경로', result.stdout + result.stderr)
            self.assertFalse((root / '.local/venvs/asset-service').exists())

    def run_isolated_launcher(self, *command_line_arguments: str, database_host_name: str = 'localhost',
                              listener_probe_status: int = 10, engine_check_status: int = 0,
                              stale_engine_pin: bool = False) -> subprocess.CompletedProcess[str]:
        with TemporaryDirectory() as temporary_root_name:
            temporary_asset_root = Path(temporary_root_name)
            source_script_directory = Path(__file__).resolve().parents[1] / 'scripts'
            shutil.copytree(source_script_directory, temporary_asset_root / 'scripts')
            source = source_script_directory.parent
            shutil.copytree(source / 'vendor', temporary_asset_root / 'vendor')
            requirements = temporary_asset_root / 'asset_service/requirements.txt'
            requirements.parent.mkdir()
            shutil.copyfile(source / 'asset_service/requirements.txt', requirements)
            if stale_engine_pin:
                requirements.write_text('./vendor/slime_engine-old-py3-none-any.whl\n')
            mock_python_path = temporary_asset_root / 'mock-python'
            mock_python_path.write_text(
                '#!/bin/bash\n'
                'if [[ "$4" == vendor/engine_distribution.py ]]; then exec "$TEST_PYTHON" "$@"; fi\n'
                'if [[ "$4" == slime_engine.verify_install ]]; then echo ENGINE_CHECK; exit "$ENGINE_STATUS"; fi\n'
                'case "$2" in\n'
                '  scripts.check_asset_settings) exit 0 ;;\n'
                '  scripts.probe_asset_server) echo PROBED; exit "$PROBE_STATUS" ;;\n'
                'esac\n'
                'if [[ "$4" == --identify ]]; then echo IDENTIFIED >&2; echo 123; exit 0; fi\n'
                'echo UNEXPECTED_CALL; exit 99\n'
            )
            mock_python_path.chmod(0o700)
            # 잘못된 순서로 Compose에 도달해도 실제 DB에 접근하지 않는다.
            (temporary_asset_root / 'docker').symlink_to(mock_python_path)
            current_environment_path = temporary_asset_root / 'fixture.env'
            current_environment_path.write_text(
                f'ASSET_DB_HOST={database_host_name}\nASSET_DB_USER=fixture\n'
                'ASSET_DB_PASSWORD_FILE=secret\nASSET_PYTHON_EXECUTABLE=mock-python\n'
            )
            return subprocess.run(
                ['bash', 'scripts/asset.sh', *command_line_arguments], cwd=temporary_asset_root,
                env=dict(PATH=f'{temporary_asset_root}:{os.defpath}', ASSET_SERVICE_ENV_FILE=str(current_environment_path),
                         TEST_PYTHON=sys.executable, PROBE_STATUS=str(listener_probe_status), ENGINE_STATUS=str(engine_check_status)),
                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15,
            )

    def test_stale_pin_stops_before_running_installed_engine(self) -> None:
        for command in (('dev', 'setup'), ('dev', 'check'), ('dev', 'start'), ('service', 'start')):
            with self.subTest(command=command):
                result = self.run_isolated_launcher(*command, database_host_name='127.0.0.1', stale_engine_pin=True)
                output = result.stdout + result.stderr
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('엔진 경로', output)
                self.assertNotIn('ENGINE_CHECK', output)
                self.assertNotIn('PROBED', output)
                self.assertNotIn('UNEXPECTED_CALL', output)

    def test_engine_mismatch_stops_before_database_and_listener(self) -> None:
        for current_start_command in (('dev', 'setup'), ('dev', 'check'), ('service', 'start')):
            with self.subTest(command=current_start_command):
                current_start_result = self.run_isolated_launcher(*current_start_command, engine_check_status=1)
                current_execution_output = current_start_result.stdout + current_start_result.stderr
                self.assertNotEqual(current_start_result.returncode, 0)
                self.assertIn('ENGINE_CHECK', current_execution_output)
                self.assertNotIn('PROBED', current_execution_output)
                self.assertNotIn('UNEXPECTED_CALL', current_execution_output)

    def test_compose_target_checked_before_listener_probe(self) -> None:
        for current_start_command in (('dev', 'start'), ('service', 'start', '--start-db'), ('dev', 'check', '--start-db')):
            with self.subTest(command=current_start_command):
                current_start_result = self.run_isolated_launcher(*current_start_command)
                self.assertEqual(current_start_result.returncode, 2, current_start_result)
                self.assertIn('127.0.0.1:25432', current_start_result.stdout)
                self.assertNotIn('PROBED', current_start_result.stdout)
                self.assertNotIn('UNEXPECTED_CALL', current_start_result.stdout)

    def test_unknown_listener_stops_before_process_lookup(self) -> None:
        for current_probe_status, expected_exit_code in ((11, 1), (10, 0)):
            with self.subTest(probe=current_probe_status):
                current_start_result = self.run_isolated_launcher(
                    'service', 'start', listener_probe_status=current_probe_status
                )
                self.assertEqual(current_start_result.returncode, expected_exit_code, current_start_result)
                self.assertEqual('IDENTIFIED' in current_start_result.stdout, current_probe_status == 10)
                self.assertNotIn('UNEXPECTED_CALL', current_start_result.stdout)

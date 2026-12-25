"""로컬 등록 CLI와 보조 워커가 실행기와 같은 DB 설정을 사용하도록 한다."""

import os
from pathlib import Path
import subprocess

from asset_service.local_asset_paths import ASSET_ENVIRONMENT_PATH

SERVICE_ENVIRONMENT_VARIABLE = 'ASSET_SERVICE_ENV_FILE'
ENVIRONMENT_LOADER_SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/asset_environment.sh'


def load_local_environment(current_repository_root: Path) -> None:
    """파일 전체를 검증한 뒤에만 셸 값을 덮어쓴다. 명시한 파일이 없으면 DB 접근 전에 중단한다."""
    configured_environment_file = os.environ.get(SERVICE_ENVIRONMENT_VARIABLE)
    selected_environment_path = current_repository_root / (configured_environment_file or ASSET_ENVIRONMENT_PATH)
    # 기존 CLI의 환경변수 전용 호출은 기본 파일이 없는 경우에만 유지한다.
    if not configured_environment_file and not os.path.lexists(selected_environment_path):
        return
    parsed_environment_output = subprocess.check_output(
        ['bash', ENVIRONMENT_LOADER_SCRIPT, selected_environment_path, current_repository_root],
        cwd=current_repository_root,
    )
    validated_environment_values = dict(
        os.fsdecode(current_setting_pair).split('=', 1)
        for current_setting_pair in parsed_environment_output.split(b'\0')
        if current_setting_pair
    )
    os.environ.update(validated_environment_values)

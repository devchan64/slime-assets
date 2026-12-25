"""워크플로 의존성이 있는 검사는 해당 저장소의 Python과 작업 디렉터리에서 실행한다."""

from pathlib import Path

INTEGRATION_CASE_DIRECTORY = Path(__file__).parent
MAP_SAVE_PROGRAM = INTEGRATION_CASE_DIRECTORY / 'save_map_changes.py'
MAP_RECOVERY_PROGRAM = INTEGRATION_CASE_DIRECTORY / 'recover_map_changes.py'
MAP_RECEIPT_PROGRAM = INTEGRATION_CASE_DIRECTORY / 'check_map_receipt.py'
BATTLEFIELD_PUBLICATION_PROGRAM = INTEGRATION_CASE_DIRECTORY / 'publish_battlefield_changes.py'


def read_integration_program(current_program_path: Path) -> str:
    """python -c로 실행해 워크플로 모듈을 작업 디렉터리에서 찾는다. 최적화로 검사가 생략되면 실패한다."""
    return "if not __debug__: raise RuntimeError('통합 검사에는 Python 최적화를 끄세요.')\n" + current_program_path.read_text(encoding='utf-8')

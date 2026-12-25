"""외부 저장소가 없는 환경에서도 별도 프로세스의 검사 누락을 감지한다."""

import unittest

from asset_service import integration_cases


class IntegrationProgramTests(unittest.TestCase):
    def test_optimized_python_stops_before_workflow_imports(self) -> None:
        for current_program_path in (
            integration_cases.MAP_SAVE_PROGRAM,
            integration_cases.MAP_RECOVERY_PROGRAM,
            integration_cases.MAP_RECEIPT_PROGRAM,
            integration_cases.BATTLEFIELD_PUBLICATION_PROGRAM,
        ):
            with self.subTest(program=current_program_path.name):
                current_program_text = integration_cases.read_integration_program(current_program_path)
                optimized_program_code = compile(
                    current_program_text, str(current_program_path), 'exec', optimize=1
                )
                with self.assertRaisesRegex(RuntimeError, '최적화'):
                    exec(optimized_program_code, {'__name__': __name__})

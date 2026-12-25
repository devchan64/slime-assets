"""개발 API 지원 표와 실제 라우트의 메서드·경로를 DB 없이 비교한다."""

from pathlib import Path
import re
import unittest

from asset_service.api import ASSET_INTERNAL_API_APP

SERVICE_README_PATH = Path(__file__).with_name('README.md')
CONTENT_API_PREFIX = '/internal/v1/content'
DOCUMENTED_ROUTE_ROW = re.compile(r'^\| ([A-Z]+) `(/[^`]+)` \|', re.MULTILINE)
ROUTE_PARAMETER_PATTERN = re.compile(r'\{[^}]+\}')


def normalize_route_path(current_route_path: str) -> str:
    """문서용 쿼리 예시와 매개변수 이름을 제외하고 경로의 위치와 개수는 보존한다."""
    return ROUTE_PARAMETER_PATTERN.sub('{}', current_route_path.partition('?')[0])


class ApiDocumentationTests(unittest.TestCase):
    def test_supported_routes_match_without_duplicates(self):
        documented_route_list = [
            (current_http_method, CONTENT_API_PREFIX + normalize_route_path(current_route_path))
            for current_http_method, current_route_path in DOCUMENTED_ROUTE_ROW.findall(
                SERVICE_README_PATH.read_text(encoding='utf-8')
            )
        ]
        registered_route_list = [
            (current_http_method, normalize_route_path(current_api_route.path))
            for current_api_route in ASSET_INTERNAL_API_APP.routes
            for current_http_method in current_api_route.methods
        ]
        self.assertEqual(len(set(documented_route_list)), len(documented_route_list))
        self.assertCountEqual(documented_route_list, registered_route_list)

"""통합 검사가 직접 최초 시드를 적재할 때는 공통 빌보드 삽입을 생략한다."""

EMPTY_CATALOG_MARKER = 'requires_empty_catalog'


def requires_empty_catalog(current_test_method):
    setattr(current_test_method, EMPTY_CATALOG_MARKER, True)
    return current_test_method


def should_seed_billboards(current_test_case) -> bool:
    selected_test_method = getattr(current_test_case, current_test_case._testMethodName, None)
    return not getattr(selected_test_method, EMPTY_CATALOG_MARKER, False)

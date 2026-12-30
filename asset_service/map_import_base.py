"""신규 지역 추가 전의 마지막 발행본을 DB와 작업 원장으로 재현한다."""

from asset_service.ledger_publisher import build_changed_files, ledger_file_hashes
from asset_service.map_ledger import MAP_DOCUMENTS_TABLE, MAP_TABLE_NAMES, assemble_map_documents
from asset_service.registrations import MAP_ASSET_PREFIX, TABLE, attach_sections
from asset_service.table_ledger import LEDGER_MANIFEST_NAME, encode_ledger_value


def preserves_existing_data(previous, candidate):
    """기존 설정은 그대로 두고 인덱스 키와 연결 목록 뒤쪽만 늘릴 수 있다."""
    if isinstance(previous, dict):
        return isinstance(candidate, dict) and all(
            key in candidate and preserves_existing_data(value, candidate[key])
            for key, value in previous.items()
        )
    if isinstance(previous, list):
        return (
            isinstance(candidate, list)
            and encode_ledger_value(previous) == encode_ledger_value(candidate[:len(previous)])
        )
    return encode_ledger_value(previous) == encode_ledger_value(candidate)


def added_region_paths(previous, candidate):
    """기존 문서 삭제·교체 또는 리비전 건너뛰기가 있으면 기준 복구를 거절한다."""
    if not previous.keys() < candidate.keys():
        return set()
    changed = set()
    for path, document in candidate.items():
        old = previous.get(path)
        if old == document:
            continue
        if old is None:
            if document['revision'] != 1:
                return set()
        elif (
            old['managementId'] != document['managementId']
            or document['revision'] != old['revision'] + 1
            or not preserves_existing_data(old['data'], document['data'])
        ):
            return set()
        changed.add(MAP_ASSET_PREFIX + path)
    return changed


def matches_published_region_base(root, descriptors, incoming, database, published_hash):
    """맵 외 변경이 없고 DB의 맵·등록부로 재구성한 전체 매니페스트가 일치해야 한다."""
    if database.keys() != incoming.keys() or not MAP_TABLE_NAMES <= incoming.keys():
        return False
    if not database[MAP_DOCUMENTS_TABLE].keys() < incoming[MAP_DOCUMENTS_TABLE].keys():
        return False
    if any(incoming[name] != database[name] for name in incoming.keys() - MAP_TABLE_NAMES - {TABLE}):
        return False
    paths = added_region_paths(assemble_map_documents(database), assemble_map_documents(incoming))
    if not paths:
        return False
    registered = set()
    for key in incoming[TABLE].keys() | database[TABLE].keys():
        old, new = database[TABLE].get(key), incoming[TABLE].get(key)
        if old == new:
            continue
        for row in (old, new):
            if row and row[-1].get('path') not in paths:
                return False
        if new:
            registered.add(new[-1]['path'])
    if registered != paths:
        return False
    candidate, files = build_changed_files(descriptors, MAP_TABLE_NAMES, database.__getitem__)
    attach_sections(root, candidate, files, database[TABLE])
    return ledger_file_hashes(candidate)[LEDGER_MANIFEST_NAME] == published_hash

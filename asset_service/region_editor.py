"""검증된 맵 묶음에서 신규 지역과 진입로만 등록한다. 발행과 소비자 동기화는 커밋 뒤에 수행한다."""
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from slime_engine.layout import CONNECTIONS, TARGET, DIRECTION, OPPOSITE_DIRECTION, matches_direction
from slime_engine.geometry import point
from asset_service.asset_edit_contracts import MANAGEMENT_GATEWAY_EDITOR, PENDING_SNAPSHOT_STATE
from asset_service.content_map_documents import (
    CITY_LAYOUT_DIRECTORY, FIELD_WAYPOINT_DIRECTORY, MAP_NAME_DIRECTORY, MAP_SPAWN_DIRECTORY,
    TERRAIN_DOCUMENT_PREFIX, FIELD_TILE_PREFIX, read_map_document_records,
)
from asset_service.content_map_store import prepare_map_changes, validate_related_map_documents, write_map_changes
from asset_service.edit_receipts import ContentRevisionConflict, lock_generation_edit, record_asset_edit
from asset_service.ledger_publisher import lock_published_manifest
from asset_service.ledger_yaml import LEDGER_DIRECTORY, load_yaml
from asset_service.map_ledger import (
    ENCOUNTER_DOCUMENT_PATH, ENCOUNTER_FIELD_NAMES, MAP_INDEX_FILENAME, MAP_FILE_SUFFIX,
    TERRAIN_INDEX_DIRECTORY, assemble_map_documents, validate_map_references,
)
from asset_service.registration_store import update_entries
from asset_service.registrations import MAP_ASSET_PREFIX, canonical, read_catalog
from asset_service.table_ledger import read_ledger_manifest, load_map_tables

WORLD = 'world-map.yaml'
DATA = 'data'
MAPS = 'maps'
INCLUDES = 'includes'
LAYOUTS = 'layouts'
REVISION = 'revision'
VERSION = 'version'
DOCUMENT_PATH = 'document_path'
EDGE_ID = 'id'
RETURN_ID = 'targetWaypointId'
DIGEST = 'sha256'
PATH = 'path'
RELEASE = 'main'
CONFLICT = '지역 등록 전 원장 세대가 변경되었습니다.'
FIELD_GROUPS = (FIELD_TILE_PREFIX.rstrip('/'), FIELD_WAYPOINT_DIRECTORY, MAP_SPAWN_DIRECTORY)
REVISION_QUERY = 'SELECT document_path,document_revision FROM content.map_documents'


def documents(root: Path) -> dict:
    ledger = root / LEDGER_DIRECTORY
    return assemble_map_documents(load_map_tables(ledger, read_ledger_manifest(ledger)))


def require_extension(old: dict, new: dict, keys: set) -> None:
    if new.keys() - old.keys() != keys or any(new.get(k) != v or k not in new for k, v in old.items()):
        raise ValueError('기존 항목 또는 추가 대상이 일치하지 않습니다.')


def check_index(before, after, directory, group, additions):
    path = f'{directory}/{MAP_INDEX_FILENAME}'
    original, proposed = before[path][DATA], after[path][DATA]
    old_groups, new_groups = original[INCLUDES], proposed[INCLUDES]
    require_extension(old_groups[group], new_groups[group], additions)
    if original | {INCLUDES: old_groups | {group: new_groups[group]}} != proposed:
        raise ValueError(f'색인 범위 밖 변경 {path}')


def validate_region_routes(after: dict, new: set[str]) -> None:
    """기존 지도에서 추가 지역으로 진입하고 같은 출구로 돌아올 수 있어야 한다."""
    world = after[WORLD][DATA][MAPS]
    if len({point(node) for node in world.values()}) != len(world):
        raise ValueError('월드맵 좌표 중복')
    cities = after[CITY_LAYOUT_DIRECTORY + '/' + MAP_INDEX_FILENAME][DATA][INCLUDES][LAYOUTS]
    routes = {}
    for region in world:
        directory = CITY_LAYOUT_DIRECTORY if region in cities else FIELD_WAYPOINT_DIRECTORY
        routes[region] = after[f'{directory}/{region}{MAP_FILE_SUFFIX}'][DATA][CONNECTIONS]
    reached = set(world) - new
    pending = list(reached)
    for region in pending:
        for edge in routes[region]:
            destination = edge[TARGET]
            if destination not in routes:
                raise ValueError('등록되지 않은 목적지')
            if destination not in reached:
                reached.add(destination)
                pending.append(destination)
            if region not in new and destination not in new:
                continue
            direction = edge[DIRECTION]
            if direction not in OPPOSITE_DIRECTION or not matches_direction(world[region], world[destination], direction):
                raise ValueError('월드맵 출구 방향 오류')
            reverse = [back for back in routes[destination]
                       if back[TARGET] == region and back[DIRECTION] == OPPOSITE_DIRECTION[direction]
                       and back.get(RETURN_ID, edge[EDGE_ID]) == edge[EDGE_ID]
                       and edge.get(RETURN_ID, back[EDGE_ID]) == back[EDGE_ID]]
            if len(reverse) != 1:
                raise ValueError('신규 지역의 귀환 출구 불일치')
    if new - reached:
        raise ValueError('진입할 수 없는 신규 지역')


def validate_extension(before: dict, after: dict) -> set[str]:
    """기존 색인의 키는 유지하고 기존 필드에는 신규 지역으로 나가는 출구만 덧붙인다."""
    if before.keys() - after.keys():
        raise ValueError('기존 맵 삭제')
    new = after[WORLD][DATA][MAPS].keys() - before[WORLD][DATA][MAPS].keys()
    cities = {k for k in new if f'{CITY_LAYOUT_DIRECTORY}/{k}{MAP_FILE_SUFFIX}' in after}
    fields = new - cities
    expected = {f'{MAP_NAME_DIRECTORY}/{k}{MAP_FILE_SUFFIX}' for k in new}
    expected.update(f'{CITY_LAYOUT_DIRECTORY}/{k}{MAP_FILE_SUFFIX}' for k in cities)
    expected.update(f'{TERRAIN_DOCUMENT_PREFIX}{k}{MAP_FILE_SUFFIX}' for k in fields)
    expected.update(f'{group}/{k}{MAP_FILE_SUFFIX}' for k in fields for group in FIELD_GROUPS)
    if not fields or after.keys() - before.keys() != expected:
        raise ValueError('신규 지역 문서 목록 불일치')
    indexes = {MAP_NAME_DIRECTORY: new, TERRAIN_INDEX_DIRECTORY: fields, CITY_LAYOUT_DIRECTORY: cities}
    indexes.update(dict.fromkeys(FIELD_GROUPS, fields))
    for directory, keys in indexes.items():
        check_index(before, after, directory, LAYOUTS if directory == CITY_LAYOUT_DIRECTORY else MAPS, keys)
    shared = {f'{d}/{MAP_INDEX_FILENAME}' for d in indexes}
    for path, groups, keys in ((WORLD, (MAPS,), new), (ENCOUNTER_DOCUMENT_PATH, ENCOUNTER_FIELD_NAMES, fields)):
        old, updated = before[path][DATA], after[path][DATA]
        for group in groups:
            require_extension(old[group], updated[group], keys)
        if old | {group: updated[group] for group in groups} != updated:
            raise ValueError(f'공용 문서 범위 밖 변경 {path}')
        shared.add(path)
    changed = {path for path in after if before.get(path) != after[path]}
    for path in changed:
        if after[path][REVISION] != before.get(path, {}).get(REVISION, 0) + 1:
            raise ValueError(f'맵 리비전 오류 {path}')
        if path in expected or path in shared:
            continue
        if not path.startswith(FIELD_WAYPOINT_DIRECTORY + '/'):
            raise ValueError(f'기존 지역 변경 {path}')
        old, updated = before[path][DATA], after[path][DATA]
        exits = updated[CONNECTIONS][len(old[CONNECTIONS]):]
        if (not exits or any(edge[TARGET] not in new for edge in exits)
                or old | {CONNECTIONS: old[CONNECTIONS] + exits} != updated):
            raise ValueError(f'기존 출구 변경 {path}')
    validate_map_references(after)
    validate_region_routes(after, new)
    return changed


def map_entries(root: Path) -> dict:
    return {row[PATH].removeprefix(MAP_ASSET_PREFIX): row for row in read_catalog(root)['assets']
            if row[PATH].startswith(MAP_ASSET_PREFIX)}


@dataclass
class RegionBatch:
    previous: dict
    proposed: dict
    registrations: list
    replacements: list
    digest: str


def prepare_batch(root: Path, candidate: Path) -> RegionBatch:
    """파일과 소유 원장의 본문이 같은 변경만 고른다. 다른 작업의 등록 행은 넘기지 않는다."""
    before, after = documents(root), documents(candidate)
    changed = validate_extension(before, after)
    current, staged = map_entries(root), map_entries(candidate)
    previous, proposed = {}, {}
    registrations, replacements = [], []
    for path in sorted(changed):
        entry = staged[path]
        if path in before:
            original = current[path]
            source = root / original[PATH]
            if source.is_symlink() or sha256(source.read_bytes()).hexdigest() != original[DIGEST]:
                raise ContentRevisionConflict(path)
            if original | {DIGEST: entry[DIGEST]} != entry:
                raise ValueError(f'기존 등록 정보 변경 {path}')
            registrations.append(original)
            previous[path] = before[path]
        elif path in current or (root / entry[PATH]).exists() or entry[VERSION] != RELEASE:
            raise ValueError(f'신규 경로 충돌 {path}')
        source = candidate / entry[PATH]
        if source.resolve() != candidate.resolve() / entry[PATH]:
            raise ValueError(f'후보 링크 오류 {path}')
        body = source.read_bytes()
        document = load_yaml(body)
        if sha256(body).hexdigest() != entry[DIGEST] or document | {REVISION: after[path][REVISION]} != after[path]:
            raise ValueError(f'후보 본문 불일치 {path}')
        replacements.append(entry)
        proposed[path] = document
    digest = sha256(canonical([previous, proposed, registrations, replacements])).hexdigest()
    return RegionBatch(previous, proposed, registrations, replacements, digest)


def register_regions(connection, root, candidate, batch, *, generation, manifest, request_id):
    """호출자의 단일 트랜잭션에 맵, 등록 행과 영수증을 남긴다. 같은 요청 재전송은 최초 응답을 반환한다."""
    source = [batch.previous, batch.proposed, batch.registrations, batch.replacements]
    if sha256(canonical(source)).hexdigest() != batch.digest:
        raise ContentRevisionConflict('검증 이후 등록 요청이 달라졌습니다.')
    digest = sha256(canonical([generation, manifest, batch.digest])).hexdigest()
    edit = lock_generation_edit(connection, request_id, digest, generation, stale_message=CONFLICT)
    if edit.previous_response is not None:
        return edit.previous_response
    if lock_published_manifest(connection, root, conflict_message=CONFLICT) != manifest:
        raise ContentRevisionConflict(CONFLICT)
    existing = {row[DOCUMENT_PATH] for row in connection.execute(REVISION_QUERY)}
    if (batch.proposed.keys() - batch.previous.keys()) & existing:
        raise ContentRevisionConflict('신규 지역이 이미 존재합니다.')
    requests = [dict(path=path, document=batch.proposed[path], revision=old[REVISION])
                for path, old in batch.previous.items()]
    before, _, revisions, palettes = prepare_map_changes(connection, requests)
    for path, document in before.items():
        if document | {REVISION: revisions[path] - 1} != batch.previous[path]:
            raise ContentRevisionConflict(path)
    for path in batch.proposed.keys() - existing:
        revisions[path] = 1
    validate_related_map_documents(connection, batch.proposed)
    write_map_changes(connection, batch.proposed, revisions, palettes)
    for path, document in batch.proposed.items():
        if read_map_document_records(connection, path) != document:
            raise ValueError(f'맵 저장 후 복원 오류 {path}')
    update_entries(connection, batch.registrations, batch.replacements, root=candidate)
    result = dict(saved=True, generation=edit.next_generation, revisions=revisions, snapshot=PENDING_SNAPSHOT_STATE)
    record_asset_edit(connection, edit, editor=MANAGEMENT_GATEWAY_EDITOR,
                      before=before, after=batch.proposed, response=result)
    return result

"""기존 등록 문서를 검사하고 모든 소유자 원장을 임시 디렉터리에서 복원 검증한다."""

from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from asset_service.local_asset_paths import PENDING_SPRITE_FILES
from asset_service.ledger_yaml import ASSET_MANIFEST_PATH, LEDGER_MANIFEST_NAME, load_yaml
from asset_service.registrations import (
    TABLE,
    IMAGE_VERSION_TABLE,
    is_retired_registration,
    attach_sections,
    read_catalog,
    split_entries,
    validate_entries,
)
from asset_service.table_ledger import build_ledger_manifest, read_ledger_manifest
from asset_service.ledger_publisher import ledger_file_hashes, verify_ledger_tree


LEDGER_DIRECTORY = Path(ASSET_MANIFEST_PATH).parent
LEGACY_REGISTRY_VERSION = 1
SPRITE_TABLE_PREFIX = 'sprite_'
BACKGROUND_CATALOG_PATH = 'assets/audio/map-bgm.yaml'


HOME_PREFIX = '/home/'
GENERATED_IMAGE_DIRECTORY = 'generated_images/'
GENERATED_IMAGE_MARKER = '/.codex/' + GENERATED_IMAGE_DIRECTORY


def normalize_generated_source(source):
    """사용자 홈 경로는 해시로만 남기고 생성 이미지의 상대 경로를 보존한다."""
    path = source.get('path')
    if not isinstance(path, str) or not path.startswith(HOME_PREFIX):
        return
    _, marker, filename = path.partition(GENERATED_IMAGE_MARKER)
    if marker:
        source['original_path_sha256'] = sha256(path.encode()).hexdigest()
        source['path'] = GENERATED_IMAGE_DIRECTORY + filename


def background_tracks(catalog):
    maps = catalog.get('maps') if isinstance(catalog, dict) else None
    if not isinstance(maps, dict):
        raise ValueError('배경음 카탈로그 형식 오류')
    for variants in maps.values():
        if not isinstance(variants, dict):
            raise ValueError('배경음 변형 목록 형식 오류')
        for track in variants.values():
            if not isinstance(track, dict) or not isinstance(track.get('path'), str):
                raise ValueError('배경음 트랙 형식 오류')
            yield track


def reconcile_background_catalog(root, registrations):
    """모든 트랙의 등록 정보와 파일이 일치한 뒤에만 메모리의 카탈로그 해시를 갱신한다."""
    catalog = registrations.get(BACKGROUND_CATALOG_PATH)
    if catalog is None:
        raise ValueError('배경음 카탈로그 등록 누락')
    raw = (root / BACKGROUND_CATALOG_PATH).read_bytes()
    for track in background_tracks(load_yaml(raw)):
        path = track['path']
        reference = registrations.get(path)
        if (
            reference is None
            or reference['managementId'] != track.get('management_id')
            or reference['version'] != track.get('version')
            or reference['sha256'] != track.get('sha256')
            or sha256((root / path).read_bytes()).hexdigest() != reference['sha256']
        ):
            raise ValueError('배경음 트랙 등록 불일치 ' + path)
    digest = sha256(raw).hexdigest()
    if catalog['sha256'] != digest:
        catalog['source']['previous_catalog_sha256'] = catalog['sha256']
        catalog['sha256'] = digest


def migrate_entries(root, raw):
    source = load_yaml(raw)
    if (
        not isinstance(source, dict)
        or set(source) != {'schema_version', 'assets'}
        or type(source['schema_version']) is not int
        or source['schema_version'] != LEGACY_REGISTRY_VERSION
        or not isinstance(source['assets'], list)
    ):
        raise ValueError('등록부 문서 형식 오류')
    entries = validate_entries(source['assets'])
    for entry in entries:
        normalize_generated_source(entry['source'])
    reconcile_background_catalog(root, {entry['path']: entry for entry in entries})
    return sorted(entries, key=lambda entry: (entry['managementId'], entry['version']))


def collect_legacy_hashes(descriptors, actors):
    """공유 파일은 모든 소유자가 같은 해시를 선언해야 한다. 병합 전에 원본 선언끼리 대조한다."""
    originals = {}
    file_groups = [actors]
    for descriptor in descriptors.values():
        if not isinstance(descriptor, dict):
            raise ValueError('이관 원장 테이블 형식 오류')
        file_groups.append(descriptor.get('files'))
    for files in file_groups:
        if not isinstance(files, dict):
            raise ValueError('이관 원장 파일 목록 형식 오류')
        for path, digest in files.items():
            if not isinstance(digest, str):
                raise ValueError('이관 원장 해시 형식 오류 ' + path)
            if path == LEDGER_MANIFEST_NAME or originals.setdefault(path, digest) != digest:
                raise ValueError('이관 원장 해시 충돌 ' + path)
    return originals


def read_conversion_baseline(old):
    """구 스키마를 읽은 시점의 바이트로 기준을 고정해 이후 파일 교체를 감지한다."""
    manifest_bytes = (old / LEDGER_MANIFEST_NAME).read_bytes()
    manifest = load_yaml(manifest_bytes)
    if not isinstance(manifest, dict) or not isinstance(manifest.get('tables'), dict):
        raise ValueError('이관 원장 매니페스트 형식 오류')
    descriptors = manifest['tables']
    if TABLE in descriptors:
        raise ValueError('이미 이관한 원장입니다.')
    actors = manifest.get('actors', {})
    originals = collect_legacy_hashes(descriptors, actors)
    for name in descriptors:
        if name.startswith(SPRITE_TABLE_PREFIX) or name == IMAGE_VERSION_TABLE:
            if 'actors' not in manifest:
                raise ValueError('이관 원장 배우 목록 누락')
            descriptors[name]['files'].update(actors)
    originals[LEDGER_MANIFEST_NAME] = sha256(manifest_bytes).hexdigest()
    verify_ledger_tree(old, originals)
    return descriptors, originals


def verify_active_assets(root, entries, animations):
    """복원된 경로는 등록 해시로 버전을 찾는다. 불일치 시 디스크 파일로 대체하지 않는다."""
    for entry in entries:
        path = entry['path']
        if is_retired_registration(entry):
            continue
        if path in animations:
            if entry['sha256'] not in animations[path]:
                raise ValueError('애니메이션 해시 불일치 ' + path)
        elif sha256((root / path).read_bytes()).hexdigest() != entry['sha256']:
            raise ValueError('활성 에셋 해시 불일치 ' + path)


def prepare_conversion(root, entries, tables, target):
    from asset_service.animation_projection import project_ledger

    old = root / LEDGER_DIRECTORY
    descriptors, originals = read_conversion_baseline(old)
    rows = split_entries(entries, tables)
    files = {}
    attach_sections(old, descriptors, files, rows)
    files[LEDGER_MANIFEST_NAME] = build_ledger_manifest(descriptors)
    staged_ledger = target / LEDGER_DIRECTORY
    for name in ledger_file_hashes(descriptors):
        output = staged_ledger / name
        output.parent.mkdir(exist_ok=True, parents=True)
        output.write_bytes(files[name] if name in files else (old / name).read_bytes())
    verify_ledger_tree(staged_ledger, ledger_file_hashes(read_ledger_manifest(staged_ledger)))
    if read_catalog(target)['assets'] != entries:
        raise ValueError('등록부 원장 전수 비교 실패')
    animations = project_ledger(staged_ledger)
    verify_active_assets(root, entries, animations)
    return originals, rows


def convert(root, path, connect):
    """원장 교환 후 DB 커밋이 실패하면 원장을 되돌린다. 커밋 후 원본이 바뀌면 두 파일을 보존한다."""
    from asset_service.ledger_import import apply_table_changes
    from asset_service.ledger_publisher import lock_asset_ledger, exchange_ledger_directories
    from asset_service.registration_store import reference_tables
    from asset_service.table_ledger import read_public_table

    with lock_asset_ledger(root) as lock, TemporaryDirectory(dir=lock) as temp, connect() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL SERIALIZABLE')
        state = conn.execute(
            'SELECT published_hash, EXISTS(SELECT FROM content.ledger_changes) AS pending '
            'FROM content.ledger_sync_state WHERE singleton FOR UPDATE'
        ).fetchone()
        tables = reference_tables(conn)
        if tables[TABLE] or state['pending'] or any((lock / name).exists() for name in PENDING_SPRITE_FILES):
            raise ValueError('원장 변경 또는 이전 이관 내역 확인 필요')
        raw = path.read_bytes()
        entries = migrate_entries(root, raw)
        target = Path(temp)
        originals, rows = prepare_conversion(root, entries, tables, target)
        if originals[LEDGER_MANIFEST_NAME] != state['published_hash']:
            raise ValueError('발행 원장 불일치')
        apply_table_changes(conn, tables, {**tables, TABLE: rows})
        if read_public_table(conn, TABLE) != rows:
            raise ValueError('등록 DB 전수 대조 실패')
        conn.execute(
            'DELETE FROM content.ledger_changes WHERE transaction_id=pg_current_xact_id() AND table_name=%s',
            (TABLE,),
        )
        digest = sha256((target / ASSET_MANIFEST_PATH).read_bytes()).hexdigest()
        conn.execute(
            'UPDATE content.ledger_sync_state SET published_hash=%s,last_error=NULL WHERE singleton',
            (digest,),
        )
        verify_ledger_tree(root / LEDGER_DIRECTORY, originals)
        if raw != path.read_bytes():
            raise ValueError('이관 중 등록부 변경')
        staged_ledger = target / LEDGER_DIRECTORY
        published_ledger = root / LEDGER_DIRECTORY
        exchange_ledger_directories(staged_ledger, published_ledger)
        try:
            if read_catalog(root)['assets'] != entries:
                raise ValueError('발행 후 등록 정보 불일치')
            conn.commit()
        except BaseException:
            exchange_ledger_directories(staged_ledger, published_ledger)
            raise
        if raw != path.read_bytes():
            raise ValueError('원본 변경으로 삭제 중단')
        path.unlink()
        return len(rows)

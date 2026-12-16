"""기존 등록 문서를 검사하고 모든 소유자 원장을 임시 디렉터리에서 복원 검증한다."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from asset_service.ledger_yaml import load_yaml
from asset_service.registrations import TABLE, attach_sections, read_catalog, split_entries, validate_entries
from asset_service.table_ledger import build_ledger_manifest, read_ledger_manifest
from asset_service.ledger_publisher import ledger_file_hashes, verify_ledger_tree


def migrate_entries(root, raw):
    source = load_yaml(raw)
    if set(source) != {'schema_version','assets'} or source['schema_version'] != 1:
        raise ValueError('등록부 문서 형식 오류')
    entries = validate_entries(source['assets'])
    paths = {entry['path']:entry for entry in entries}
    for entry in entries:
        provenance = entry['source']
        path = provenance.get('path', '')
        if isinstance(path, str) and path.startswith('/home/') and '/.codex/generated_images/' in path:
            provenance['original_path_sha256'] = sha256(path.encode()).hexdigest()
            provenance['path'] = 'generated_images/' + path.split('/.codex/generated_images/')[1]
    bgm = paths['assets/audio/map-bgm.yaml']
    catalog = (root / bgm['path']).read_bytes()
    for variants in load_yaml(catalog)['maps'].values():
        for track in variants.values():
            reference = paths[track['path']]
            if (reference['managementId'] != track['management_id'] or reference['version'] != track['version']
                    or reference['sha256'] != track['sha256'] or sha256((root / track['path']).read_bytes()).hexdigest() != track['sha256']):
                raise ValueError('배경음 트랙 등록 불일치')
    if bgm['sha256'] != sha256(catalog).hexdigest():
        bgm['source']['previous_catalog_sha256'] = bgm['sha256']
        bgm['sha256'] = sha256(catalog).hexdigest()
    return sorted(entries, key=lambda entry: (entry['managementId'], entry['version']))


def prepare_conversion(root, entries, tables, target):
    from asset_service.animation_projection import project_ledger
    old = root / 'ledger'
    manifest = load_yaml((old / 'manifest.yaml').read_bytes())
    descriptors = manifest['tables']
    if TABLE in descriptors:
        raise ValueError('이미 이관한 원장입니다.')
    for name in descriptors:
        if name.startswith('sprite_') or name == 'image_versions':
            descriptors[name]['files'].update(manifest['actors'])
    originals = {path:digest for item in descriptors.values() for path,digest in item['files'].items()}
    originals['manifest.yaml'] = sha256((old / 'manifest.yaml').read_bytes()).hexdigest()
    verify_ledger_tree(old, originals)
    rows = split_entries(entries, tables)
    files = {}
    attach_sections(old, descriptors, files, rows)
    files['manifest.yaml'] = build_ledger_manifest(descriptors)
    for name in ledger_file_hashes(descriptors):
        output = target / 'ledger' / name
        output.parent.mkdir(exist_ok=True, parents=True)
        output.write_bytes(files[name] if name in files else (old / name).read_bytes())
    verify_ledger_tree(target/'ledger', ledger_file_hashes(read_ledger_manifest(target/'ledger')))
    if read_catalog(target)['assets'] != entries:
        raise ValueError('등록부 원장 전수 비교 실패')
    animations = project_ledger(target/'ledger')
    for entry in entries:
        path = entry['path']
        if entry['source'].get('lifecycle_status') == 'retired':
            continue
        if path in animations:
            if entry['sha256'] not in animations[path]:
                raise ValueError('애니메이션 해시 불일치 ' + path)
        elif sha256((root / path).read_bytes()).hexdigest() != entry['sha256']:
            raise ValueError('활성 에셋 해시 불일치 ' + path)
    return originals, rows


def convert(root, path, connect):
    from asset_service.ledger_import import apply_table_changes
    from asset_service.ledger_publisher import lock_asset_ledger, exchange_ledger_directories
    from asset_service.registration_store import reference_tables
    from asset_service.table_ledger import read_public_table
    with lock_asset_ledger(root) as lock, TemporaryDirectory(dir=lock) as temp, connect() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL SERIALIZABLE')
        state = conn.execute('SELECT published_hash, EXISTS(SELECT FROM content.ledger_changes) AS pending '
                             'FROM content.ledger_sync_state WHERE singleton FOR UPDATE').fetchone()
        tables = reference_tables(conn)
        if tables[TABLE] or state['pending'] or any((lock / name).exists() for name in ('sprite-ready.json','sprite-update-pending.json')):
            raise ValueError('원장 변경 또는 이전 이관 내역 확인 필요')
        raw = path.read_bytes()
        entries = migrate_entries(root, raw)
        target = Path(temp)
        originals, rows = prepare_conversion(root, entries, tables, target)
        if originals['manifest.yaml'] != state['published_hash']:
            raise ValueError('발행 원장 불일치')
        apply_table_changes(conn, tables, {**tables, TABLE:rows})
        if read_public_table(conn, TABLE) != rows:
            raise ValueError('등록 DB 전수 대조 실패')
        conn.execute('DELETE FROM content.ledger_changes WHERE transaction_id=pg_current_xact_id() AND table_name=%s', (TABLE,))
        digest = sha256((target/'ledger/manifest.yaml').read_bytes()).hexdigest()
        conn.execute('UPDATE content.ledger_sync_state SET published_hash=%s,last_error=NULL WHERE singleton', (digest,))
        verify_ledger_tree(root/'ledger', originals)
        if raw != path.read_bytes():
            raise ValueError('이관 중 등록부 변경')
        exchange_ledger_directories(target/'ledger', root/'ledger')
        try:
            if read_catalog(root)['assets'] != entries:
                raise ValueError('발행 후 등록 정보 불일치')
            conn.commit()
        except BaseException:
            exchange_ledger_directories(target/'ledger', root/'ledger')
            raise
        if raw != path.read_bytes():
            raise ValueError('원본 변경으로 삭제 중단')
        path.unlink()
        return len(rows)

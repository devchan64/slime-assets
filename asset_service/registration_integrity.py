"""등록 쓰기와 발행에서 같은 원본·논리 경로 계약을 검증한다."""
from hashlib import file_digest, sha256

from asset_service.animation_projection import effect_bytes, restore_animation
from asset_service.image_dimensions import verify_image_dimensions
from asset_service.registrations import expand_entries
from asset_service.table_ledger import IMMUTABLE_TABLE_NAMES, read_public_table, resolve_ledger_path


def verify_registration_sources(root, rows, tables, connection=None):
    """편집 트랜잭션에서는 변경 행만, 발행 시에는 등록 테이블 전체를 검사한다."""
    if connection is not None and any('sheet' in row[3] for row in rows.values()):
        tables = dict(tables)
        for name in IMMUTABLE_TABLE_NAMES - {'sprite_sheet_versions', 'image_versions'}:
            tables[name] = read_public_table(connection, name)
    for entry in expand_entries(rows, tables):
        if entry['source'].get('lifecycle_status') == 'retired':
            continue
        path = entry['path']
        data = rows[entry['managementId'], entry['version']][3]
        if 'sheet' in data:
            sheet = tables['sprite_sheet_versions'][tuple(data['sheet'])]
            actual = sha256(restore_animation(tables, sheet)).hexdigest()
        elif 'effect' in data:
            effect = tables['effect_assets'][(data['effect'],)][1]
            actual = sha256(effect_bytes(effect['animationData'])).hexdigest()
        elif path.endswith('.animation.json'):
            raise ValueError('논리 애니메이션 참조 누락 ' + path)
        else:
            source = resolve_ledger_path(root, path)
            if not source.is_file():
                raise ValueError('등록 원본 누락 ' + path)
            with source.open('rb') as stream:
                verify_image_dimensions(stream, entry)
                actual = file_digest(stream, 'sha256').hexdigest()
        if actual != entry['sha256']:
            raise ValueError('등록 원본 SHA-256 불일치 ' + path)

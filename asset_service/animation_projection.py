"""원장의 정규화된 행에서 애니메이션을 복원한다. 외부 도구에서도 PyYAML로 같은 형식을 읽는다."""

import hashlib
import json
import re
from itertools import product

SPRITE_FRAME_TABLE = 'sprite_frames'
SPRITE_CLIP_TABLE = 'sprite_clips'
CLIP_FRAME_TABLE = 'sprite_clip_frames'
SPRITE_MARKER_TABLE = 'sprite_markers'
IMAGE_VERSION_TABLE = 'image_versions'
SPRITE_SHEET_TABLE = 'sprite_sheet_versions'
EFFECT_ASSET_TABLE = 'effect_assets'
ANIMATION_DOCUMENT_SUFFIX = '.animation.json'
ANIMATION_ASSET_PREFIX = 'assets/'
EFFECT_LEDGER_FILENAME = EFFECT_ASSET_TABLE + '.yaml'


REGISTRATION_SOURCE_LAYOUTS = {
    IMAGE_VERSION_TABLE: (
        2,
        'image_id image_version source_path image_sha256 image_width image_height published_path',
    ),
    SPRITE_SHEET_TABLE: (
        2,
        'animation_id sheet_version image_id image_version metadata_path source_metadata metadata_sha256 source_sha256 fps has_markers',
    ),
    EFFECT_ASSET_TABLE: (1, 'asset_id document'),
}

ANIMATION_DETAIL_LAYOUTS = {
    SPRITE_FRAME_TABLE: (
        3,
        'animation_id sheet_version frame_id frame_order rect_x rect_y width height anchor_x anchor_y',
    ),
    SPRITE_CLIP_TABLE: (
        3,
        'animation_id sheet_version clip_id clip_order action direction loop next_clip_id',
    ),
    CLIP_FRAME_TABLE: (4, 'animation_id sheet_version clip_id frame_index frame_id duration_ms'),
    SPRITE_MARKER_TABLE: (5, 'animation_id sheet_version clip_id frame_index marker_type marker_order'),
}
SOURCE_LAYOUTS = REGISTRATION_SOURCE_LAYOUTS | ANIMATION_DETAIL_LAYOUTS

PUBLIC_SHEET_VERSIONS = ('main', 'v1')
SHEET_EDIT_SEPARATOR = '.edit-'
IMAGE_EDIT_SEPARATOR = '-edit-'
SHEET_HISTORY_PATTERN = re.compile(r'[A-Za-z0-9_-]{1,80}')
SHEET_EDIT_PREFIXES = tuple(label + SHEET_EDIT_SEPARATOR for label in PUBLIC_SHEET_VERSIONS)


def sheet_history_versions(label, history):
    """같은 작업에서 생성한 시트와 이미지의 내부 버전을 순서대로 반환한다."""
    if (
        label not in PUBLIC_SHEET_VERSIONS
        or not isinstance(history, str)
        or not SHEET_HISTORY_PATTERN.fullmatch(history)
    ):
        raise ValueError('시트 이력 ID 오류')
    return label + SHEET_EDIT_SEPARATOR + history, label + IMAGE_EDIT_SEPARATOR + history


def restore_sheet_identity(sheet):
    identity = dict(animationId=sheet[0], version=sheet[1])
    if 'sheetHistoryId' in sheet[5]:
        history = sheet[5]['sheetHistoryId']
        label = sheet[1].partition(SHEET_EDIT_SEPARATOR)[0]
        if (sheet[1], sheet[3]) != sheet_history_versions(label, history):
            raise ValueError('시트 이력 불일치 ' + sheet[4])
        identity.update(version=label, historyId=history)
    return identity


def validate_animation_path(path):
    if (
        not isinstance(path, str)
        or not path.startswith(ANIMATION_ASSET_PREFIX)
        or not path.endswith(ANIMATION_DOCUMENT_SUFFIX)
        or any(part in ('', '.', '..') for part in path.split('/'))
        or '\\' in path
    ):
        raise ValueError('애니메이션 경로 오류')


def animation_bytes(data):
    return (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + '\n').encode()


def canonical_animation(data):
    return json.dumps(
        data, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(',', ':')
    ).encode()


def ordered_sheet_rows(tables, name, key, order=3):
    return sorted(
        (row for row in tables[name].values() if row[: len(key)] == key),
        key=lambda row: row[order],
    )


def restore_frame(row, decimal_x: bool, decimal_y: bool) -> dict:
    def coordinate(value, decimals):
        return float(value) if decimals or '.' in value else int(value)

    return dict(
        frameId=row[2],
        rect=dict(x=row[4], y=row[5], width=row[6], height=row[7]),
        anchor=dict(x=coordinate(row[8], decimal_x), y=coordinate(row[9], decimal_y)),
    )


def restore_clip(row, sequence, late_frames: bool) -> dict:
    clip = dict(clipId=row[2], action=row[4], direction=row[5])
    playback = dict(loop=row[6], nextClipId=row[7])
    frames = dict(frames=sequence)
    return clip | playback | frames if late_frames else clip | frames | playback


def animation_encodings(document):
    """채택본과 과거 발행본의 JSON 서식을 순서대로 시도한다."""
    yield animation_bytes(document)
    yield json.dumps(document).encode()
    yield canonical_animation(document)


def restore_animation(tables, sheet):
    """필드 순서와 좌표 표기까지 등록 해시와 일치하는 원본만 반환한다."""
    key = sheet[:2]
    image_key = tuple(sheet[2:4])
    if not all(isinstance(part, str) and part for part in image_key):
        raise ValueError(f'시트 이미지 키 오류: {sheet[4]}')
    image = tables[IMAGE_VERSION_TABLE].get(image_key)
    if image is None:
        raise ValueError(f'시트 이미지 누락: {sheet[4]} {image_key}')
    size = dict(width=image[4], height=image[5])
    frames = ordered_sheet_rows(tables, SPRITE_FRAME_TABLE, key)
    clips = ordered_sheet_rows(tables, SPRITE_CLIP_TABLE, key)
    sequences = {
        clip[2]: [
            dict(frameId=row[4], durationMs=row[5])
            for row in ordered_sheet_rows(tables, CLIP_FRAME_TABLE, clip[:3])
        ]
        for clip in clips
    }
    markers = [
        dict(clipId=row[2], frameIndex=row[3], type=row[4])
        for row in ordered_sheet_rows(tables, SPRITE_MARKER_TABLE, key, 5)
    ]
    identity = restore_sheet_identity(sheet)
    fps = {} if sheet[8] is None else dict(fps=sheet[8])
    for decimal_x, decimal_y in product((False, True), repeat=2):
        geometry = dict(sheet=size, frames=[restore_frame(row, decimal_x, decimal_y) for row in frames])
        for late_fps, late_frames in product((False, True), repeat=2):
            result = identity | geometry | fps if late_fps else identity | fps | geometry
            result['clips'] = [restore_clip(row, sequences[row[2]], late_frames) for row in clips]
            if sheet[9]:
                result['markers'] = markers
            for candidate in animation_encodings(result):
                if hashlib.sha256(candidate).hexdigest() == sheet[6]:
                    return candidate
    raise ValueError('애니메이션 복원 해시 불일치 ' + sheet[4])


def effect_bytes(data):
    # JSONB가 객체 키를 재정렬해도 기존 등록 해시를 재현한다.
    order = 'animationId version fps sheet frameId rect anchor x y width height clipId action direction frames durationMs loop nextClipId clips markers frameIndex type'.split()

    def ordered(value):
        if isinstance(value, list):
            return list(map(ordered, value))
        if isinstance(value, dict):
            return {key: ordered(value[key]) for key in sorted(value, key=order.index)}
        return value

    return animation_bytes(ordered(data))


def valid_source_key(table: str, key: tuple) -> bool:
    """클립 프레임과 마커의 네 번째 키는 문자열 ID가 아닌 프레임 번호다."""
    for position, value in enumerate(key):
        if table in (CLIP_FRAME_TABLE, SPRITE_MARKER_TABLE) and position == 3:
            if type(value) is not int or value < 0:
                return False
        elif not isinstance(value, str) or not value:
            return False
    return True


def index_source_rows(index: dict, table: str, document: dict, name: str) -> None:
    """같은 소유 범위의 중복 키는 파일 순서에 따라 결과가 바뀌므로 거부한다."""
    location = table if name == table else f'{name} {table}'
    key_size, columns = SOURCE_LAYOUTS[table]
    if not isinstance(document, dict) or not isinstance(document.get('rows'), list):
        raise ValueError(f'에셋 참조 행 목록 오류: {location}')
    width = len(columns.split())
    for number, row in enumerate(document['rows'], start=1):
        if (
            not isinstance(row, list)
            or len(row) != width
            or not valid_source_key(table, tuple(row[:key_size]))
        ):
            raise ValueError(f'에셋 참조 행 오류: {location} {number}행')
        key = tuple(row[:key_size])
        if key in index:
            raise ValueError(f'에셋 참조 중복: {location} {key}')
        index[key] = row


def actor_animation_versions(document, shared_images):
    """배우별 이미지는 공용 이미지보다 우선하되 같은 범위의 중복은 허용하지 않는다."""
    if not isinstance(document, dict):
        raise ValueError('배우 원장 문서 오류')
    images = {}
    sheets = {}
    index_source_rows(images, IMAGE_VERSION_TABLE, document.get(IMAGE_VERSION_TABLE), IMAGE_VERSION_TABLE)
    index_source_rows(sheets, SPRITE_SHEET_TABLE, document.get(SPRITE_SHEET_TABLE), SPRITE_SHEET_TABLE)
    if not sheets:
        return
    tables = {IMAGE_VERSION_TABLE: shared_images | images}
    for name in ANIMATION_DETAIL_LAYOUTS:
        tables[name] = {}
        index_source_rows(tables[name], name, document.get(name), name)
    for sheet in sheets.values():
        path = sheet[4]
        validate_animation_path(path)
        yield path, sheet[6], restore_animation(tables, sheet).decode()


def index_effect_documents(table: dict) -> dict[str, dict]:
    """중복 행을 덮어쓰면 다른 애니메이션을 가져올 수 있어 색인 생성 중에 거부한다."""
    rows = table.get('rows') if isinstance(table, dict) else None
    if not isinstance(rows, list):
        raise ValueError('이펙트 원장 행 목록 오류')
    documents = {}
    for row in rows:
        if not isinstance(row, list) or len(row) != 2:
            raise ValueError('이펙트 원장 행 형식 오류')
        asset_id, document = row
        if not isinstance(asset_id, str) or not asset_id or not isinstance(document, dict):
            raise ValueError('이펙트 원장 ID·문서 오류')
        if asset_id in documents:
            raise ValueError(f'이펙트 원장 ID 중복: {asset_id}')
        documents[asset_id] = document
    return documents


def effect_animation_versions(effects):
    """서로 다른 이펙트가 같은 경로를 쓰면 각 버전의 원본 해시를 유지한다."""
    for asset_id, effect in index_effect_documents(effects).items():
        if 'animation' not in effect:
            continue
        path = effect['animation']
        validate_animation_path(path)
        if not isinstance(effect.get('animationData'), dict):
            raise ValueError(f'이펙트 애니메이션 데이터 오류: {asset_id}')
        raw = effect_bytes(effect['animationData'])
        yield path, hashlib.sha256(raw).hexdigest(), raw.decode()


def project_ledger(root):
    """검증한 원장에서 경로와 SHA-256별 JSON을 복원한다. 하나라도 실패하면 결과를 반환하지 않는다."""
    if __package__:
        from .ledger_yaml import (
            collect_ledger_file_hashes,
            load_yaml,
            read_verified_ledger_bytes,
            read_verified_manifest,
            verify_manifest_unchanged,
        )
    else:
        from runpy import run_path
        from pathlib import Path

        yaml_helpers = run_path(str(Path(__file__).with_name('ledger_yaml.py')))
        collect_ledger_file_hashes = yaml_helpers['collect_ledger_file_hashes']
        load_yaml = yaml_helpers['load_yaml']
        read_verified_ledger_bytes = yaml_helpers['read_verified_ledger_bytes']
        read_verified_manifest = yaml_helpers['read_verified_manifest']
        verify_manifest_unchanged = yaml_helpers['verify_manifest_unchanged']
    manifest, original = read_verified_manifest(root)
    collect_ledger_file_hashes(manifest['tables'], manifest['actors'])

    def read_document(name, digest):
        return load_yaml(read_verified_ledger_bytes(root, name, digest))

    result = project_animation_documents(manifest, read_document)
    verify_manifest_unchanged(root, original)
    return result


def project_animation_documents(manifest: dict, read_document) -> dict:
    """공용 이미지부터 읽고 배우와 이펙트의 같은 경로에 여러 버전을 보존한다."""
    tables = manifest['tables']
    if IMAGE_VERSION_TABLE not in tables or EFFECT_ASSET_TABLE not in tables:
        raise ValueError('애니메이션 복원에 필요한 이미지·이펙트 테이블 누락')
    image_files = tables[IMAGE_VERSION_TABLE]['files']
    effect_files = tables[EFFECT_ASSET_TABLE]['files']
    if EFFECT_LEDGER_FILENAME not in effect_files:
        raise ValueError(f'이펙트 원장 파일 누락: {EFFECT_LEDGER_FILENAME}')

    shared_images = {}
    for name, digest in image_files.items():
        index_source_rows(shared_images, IMAGE_VERSION_TABLE, read_document(name, digest), name)
    result = {}
    for name, actor_digest in manifest['actors'].items():
        document = read_document(name, actor_digest)
        for path, digest, text in actor_animation_versions(document, shared_images):
            result.setdefault(path, {})[digest] = text
    name = EFFECT_LEDGER_FILENAME
    effects = read_document(name, effect_files[name])
    for path, digest, text in effect_animation_versions(effects):
        result.setdefault(path, {})[digest] = text
    return result


if __name__ == '__main__':
    from pathlib import Path

    print(json.dumps(project_ledger(Path(__file__).resolve().parents[1] / 'ledger'), ensure_ascii=False))

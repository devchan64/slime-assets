"""Git 원장 전용 YAML 직렬화. 해시 계산용 정규화와 분리한다."""

from hashlib import sha256
import json
import re
from pathlib import Path
from textwrap import indent
import yaml


LEDGER_MANIFEST_NAME = 'manifest.yaml'
LEDGER_DIRECTORY = 'ledger'
ASSET_MANIFEST_PATH = f'{LEDGER_DIRECTORY}/{LEDGER_MANIFEST_NAME}'
LEDGER_SCHEMA_VERSION = 3
MANIFEST_GENERATION_FIELD = 'generation'
LEDGER_MANIFEST_FIELDS = frozenset(('actors', 'tables', MANIFEST_GENERATION_FIELD, 'schemaVersion'))


class LedgerLoader(yaml.CSafeLoader):
    def construct_mapping(self, node, deep=False):
        result = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, str) or key in result:
                raise ValueError('원장의 키는 중복 없는 문자열이어야 합니다.')
            result[key] = self.construct_object(value_node, deep=deep)
        return result


class LedgerDumper(yaml.CSafeDumper):
    def ignore_aliases(self, data):
        return True


def dump_yaml(value):
    return yaml.dump(
        value,
        Dumper=LedgerDumper,
        allow_unicode=True,
        sort_keys=True,
        default_flow_style=False,
        indent=2,
        width=1000000,
    ).encode()


def load_yaml(raw):
    try:
        return yaml.load(raw, Loader=LedgerLoader)
    except yaml.YAMLError as error:
        raise ValueError('원장 YAML 형식 오류') from error


def load_manifest_document(raw):
    """구조를 먼저 확인한다. DB 가져오기는 테이블 복원 후 매니페스트 전체 바이트까지 비교한다."""
    manifest = load_yaml(raw)
    if (
        not isinstance(manifest, dict)
        or manifest.keys() != LEDGER_MANIFEST_FIELDS
        or type(manifest['schemaVersion']) is not int
        or manifest['schemaVersion'] != LEDGER_SCHEMA_VERSION
        or not isinstance(manifest['actors'], dict)
        or not isinstance(manifest['tables'], dict)
        or not isinstance(manifest[MANIFEST_GENERATION_FIELD], str)
    ):
        raise ValueError('원장 매니페스트 구조 오류')
    return manifest


def resolve_ledger_path(current_ledger_root, current_relative_path):
    """읽기와 발행에 사용할 경로를 검사한다. 아직 생성하지 않은 파일도 허용한다."""
    root = Path(current_ledger_root)
    relative = Path(current_relative_path)
    target = root / relative
    resolved = target.resolve()
    if relative.is_absolute() or resolved != target.absolute() or not resolved.is_relative_to(root.resolve()):
        raise ValueError(f'원장 경로 이탈 또는 링크 {current_relative_path}')
    return target


def read_verified_ledger_bytes(root, name: str, digest: str) -> bytes:
    """등록 부록을 분리하기 전에 파일 전체를 매니페스트와 대조한다."""
    raw = resolve_ledger_path(root, name).read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError(f'원장 파일 해시 불일치 {name}')
    return raw


def read_verified_manifest(ledger_root):
    """파일만 읽는 소비자에게 세대 검증을 마친 문서와 같은 시점의 원본을 반환한다."""
    raw = resolve_ledger_path(ledger_root, LEDGER_MANIFEST_NAME).read_bytes()
    manifest = load_manifest_document(raw)
    payload = {key: value for key, value in manifest.items() if key != MANIFEST_GENERATION_FIELD}
    encoded = json.dumps(
        payload, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(',', ':')
    ).encode()
    if sha256(encoded).hexdigest() != manifest[MANIFEST_GENERATION_FIELD]:
        raise ValueError('원장 매니페스트 해시 오류')
    return manifest, raw


def verify_manifest_unchanged(root, original: bytes) -> None:
    """여러 파일을 읽는 도중 매니페스트가 교체되면 결과를 폐기하고 처음부터 다시 읽는다."""
    if resolve_ledger_path(root, LEDGER_MANIFEST_NAME).read_bytes() != original:
        raise ValueError('원장 읽기 중 세대 변경')


def is_ledger_digest(value):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value) is not None


def collect_ledger_file_hashes(descriptors, actors):
    """공유 파일은 모든 소유자가 같은 해시를 선언해야 한다. 병합 전에 원본 선언끼리 대조한다."""
    originals = {}
    file_groups = [actors]
    for descriptor in descriptors.values():
        if not isinstance(descriptor, dict):
            raise ValueError('원장 테이블 형식 오류')
        file_groups.append(descriptor.get('files'))
    for files in file_groups:
        if not isinstance(files, dict):
            raise ValueError('원장 파일 목록 형식 오류')
        for path, digest in files.items():
            if not is_ledger_digest(digest):
                raise ValueError('원장 해시 형식 오류 ' + path)
            if path == LEDGER_MANIFEST_NAME or originals.setdefault(path, digest) != digest:
                raise ValueError('원장 해시 충돌 ' + path)
    return originals


def table_yaml(columns, rows):
    # 대형 격자도 한 번에 수천 행만 YAML 노드로 만든다.
    parts = ['columns:\n', indent(dump_yaml(columns).decode(), '  '), 'rows:\n' if rows else 'rows: []\n']
    for start in range(0, len(rows), 2048):
        parts.append(indent(dump_yaml(rows[start : start + 2048]).decode(), '  '))
    return ''.join(parts).encode()


def table_rows(raw, columns):
    header = table_yaml(columns, []).removesuffix(b' []\n')
    if raw == header + b' []\n':
        return
    if not raw.startswith(header + b'\n  - - '):
        raise ValueError('테이블 열 또는 행 구조 오류')
    # 최상위 행 경계에서만 분리한다. 내부 배열과 문자열은 더 깊게 들여쓴다.
    start = len(header) + 1
    while start < len(raw):
        end = raw.find(b'\n  - - ', start + 256 * 1024)
        end = len(raw) if end < 0 else end + 1
        batch = load_yaml(raw[start:end])
        if not isinstance(batch, list) or any(
            not isinstance(row, list) or len(row) != len(columns) for row in batch
        ):
            raise ValueError('원장 행 형식 오류')
        yield from batch
        start = end

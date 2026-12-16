"""Git 원장 전용 YAML 직렬화. 해시 계산용 정규화와 분리한다."""
from textwrap import indent
import yaml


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
    return yaml.dump(value, Dumper=LedgerDumper, allow_unicode=True, sort_keys=True,
                     default_flow_style=False, indent=2, width=1000000).encode()


def load_yaml(raw):
    try:
        return yaml.load(raw, Loader=LedgerLoader)
    except yaml.YAMLError as error:
        raise ValueError('원장 YAML 형식 오류') from error


def table_yaml(columns, rows):
    # 대형 격자도 한 번에 수천 행만 YAML 노드로 만든다.
    parts = ['columns:\n', indent(dump_yaml(columns).decode(), '  '), 'rows:\n' if rows else 'rows: []\n']
    for start in range(0, len(rows), 2048):
        parts.append(indent(dump_yaml(rows[start:start+2048]).decode(), '  '))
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
        if not isinstance(batch, list) or any(not isinstance(row, list) or len(row) != len(columns) for row in batch):
            raise ValueError('원장 행 형식 오류')
        yield from batch
        start = end

"""발행 전환 기록과 편집기 접수 JSON의 공통 입력 검사."""

import json


def load_ledger_json(raw: str | bytes, document_name: str):
    """중첩 객체에서도 앞선 필드를 조용히 덮어쓰지 않도록 중복 키를 거부한다."""
    def unique_fields(pairs):
        fields = {}
        for key, value in pairs:
            if key in fields:
                raise ValueError(f'{document_name} 필드 중복 {key}')
            fields[key] = value
        return fields

    return json.loads(raw, object_pairs_hook=unique_fields)

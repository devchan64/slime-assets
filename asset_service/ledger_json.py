"""발행 전환 기록과 편집기 접수 JSON의 공통 입력 검사."""

import json
import math


def load_ledger_json(raw: str | bytes, document_name: str):
    """중첩된 필드에서도 중복 키와 원장에 기록할 수 없는 비유한 수를 거부한다."""

    def unique_fields(pairs):
        fields = {}
        for key, value in pairs:
            if key in fields:
                raise ValueError(f'{document_name} 필드 중복 {key}')
            fields[key] = value
        return fields

    def finite_float(token: str) -> float:
        value = float(token)
        if not math.isfinite(value):
            raise ValueError(f'{document_name} 숫자 범위 오류')
        return value

    return json.loads(
        raw, object_pairs_hook=unique_fields, parse_float=finite_float, parse_constant=finite_float
    )

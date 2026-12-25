"""원장 CLI의 JSON 응답 계약. 시작 상태의 대기 여부와 병합 후 대기 테이블을 구분한다."""

from typing import Literal, TypedDict


EXCLUDED_FILES_FIELD = 'excluded'


class WaitingForPublication(TypedDict):
    pending: Literal[True]


class RecoveringPublicationState(TypedDict):
    recovering: Literal[True]


class LocalPublicationState(TypedDict):
    localOutput: str
    pending: bool


class CompletedLedgerImport(TypedDict):
    commit: str
    changes: list[str]
    pending: list[str]
    checkOnly: bool


class PartialLedgerPublication(TypedDict):
    excluded: list[str]
    pending: list[str]


LedgerImportResult = CompletedLedgerImport | PartialLedgerPublication
LedgerStartupResult = WaitingForPublication | RecoveringPublicationState | LocalPublicationState | CompletedLedgerImport

"""테이블 간 참조를 읽기 전에 개별 설명의 구조를 검사한다."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import json
from asset_service.table_ledger import (
    LEDGER_MANIFEST_NAME,
    LEDGER_SCHEMA_VERSION,
    PUBLIC_TABLE_LAYOUTS,
    read_ledger_manifest,
)


class ManifestValidationTests(TestCase):
    def test_missing_map_files_rejected_before_layout_detection(self):
        tables = {name: {'files': {}, 'sha256': '0' * 64, 'count': 0} for name in PUBLIC_TABLE_LAYOUTS}
        # 정렬하지 않은 YAML에서 맵 셀 설명이 먼저 도착하는 경우다.
        tables = {'map_grid_cells': tables['map_grid_cells'], **tables}
        del tables['map_documents']['files']
        manifest = {
            'actors': {},
            'generation': '0' * 64,
            'schemaVersion': LEDGER_SCHEMA_VERSION,
            'tables': tables,
        }
        with TemporaryDirectory() as directory:
            (Path(directory) / LEDGER_MANIFEST_NAME).write_text(json.dumps(manifest), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, '원장 테이블 설명 오류'):
                read_ledger_manifest(directory)

    def test_readers_reject_invalid_manifest_before_loading_tables(self):
        from asset_service.animation_projection import project_ledger
        from asset_service.registrations import read_catalog

        with TemporaryDirectory() as directory:
            root = Path(directory)
            ledger = root / 'ledger'
            ledger.mkdir()
            for raw in (b'[]', b'{}', b'actors: {}\ntables: {}\nschemaVersion: 3\ngeneration: stale'):
                (ledger / LEDGER_MANIFEST_NAME).write_bytes(raw)
                for reader, location in (
                    (read_catalog, root),
                    (project_ledger, ledger),
                    (read_ledger_manifest, ledger),
                ):
                    with self.subTest(reader=reader.__name__, raw=raw), self.assertRaises(ValueError):
                        reader(location)

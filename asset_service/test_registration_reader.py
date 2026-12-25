"""소유 파일의 등록 항목이 잘못되면 등록부를 구성하기 전에 거부한다."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from asset_service.registrations import read_rows


class RegistrationReaderTests(TestCase):
    def read_test_appendix(self, raw):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            name = 'entries.yaml'
            (root / name).write_bytes(raw)
            descriptor = {'files': {name: sha256(raw).hexdigest()}, 'count': 0, 'sha256': sha256().hexdigest()}
            manifest = {'actors': {}, 'tables': {'asset_registrations': descriptor}}
            return read_rows(root, manifest)

    def test_invalid_registration_identity_reports_owner(self):
        for entry in ('null', '{}', '{managementId: a}', '{managementId: [], version: main}',
                      '{managementId: a, version: 1}', '{managementId: a, version: ""}'):
            with self.subTest(entry=entry), self.assertRaisesRegex(ValueError, 'entries.yaml'):
                self.read_test_appendix(f'registrations:\n  - {entry}\n'.encode())

    def test_yaml_alias_is_reported_as_duplicate(self):
        with self.assertRaisesRegex(ValueError, '등록 키 중복'):
            self.read_test_appendix(b'registrations:\n  - &item {managementId: a, version: main}\n  - *item\n')

    def test_actor_hash_cannot_be_overwritten_by_table(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            name = 'entries.yaml'
            (root / name).write_bytes(b'{}')
            descriptor = {'files': {name: sha256(b'{}').hexdigest()}, 'count': 0, 'sha256': sha256().hexdigest()}
            manifest = {'actors': {name: '0' * 64}, 'tables': {'asset_registrations': descriptor}}
            with self.assertRaisesRegex(ValueError, '해시 충돌 entries.yaml'):
                read_rows(root, manifest)

    def test_invalid_descriptor_precedes_file_reads(self):
        valid = dict(files={}, count=0, sha256=sha256().hexdigest())
        with TemporaryDirectory() as directory:
            for descriptor in (None, {}, dict(valid, count=False), dict(valid, files={'missing.yaml': 'bad'})):
                tables = {} if descriptor is None else {'asset_registrations': descriptor}
                with self.subTest(descriptor=descriptor), self.assertRaises(ValueError):
                    read_rows(Path(directory), dict(tables=tables, actors={}))

    def test_invalid_source_rows_report_owner(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            name = 'effect_assets.yaml'
            for raw in (b'null', b'rows: null', b'rows: [[[], {}]]', b'rows: [[spark]]',
                        b'rows: [[spark, {}], [spark, {}]]'):
                (root / name).write_bytes(raw)
                descriptor = dict(files={name: sha256(raw).hexdigest()}, count=0, sha256=sha256().hexdigest())
                manifest = dict(actors={}, tables={'asset_registrations': descriptor})
                with self.subTest(raw=raw), self.assertRaisesRegex(ValueError, name):
                    read_rows(root, manifest, include_sources=True)

    def test_invalid_references_identify_registration(self):
        from asset_service.registrations import expand_entries

        key = ('tree', 'main')
        tables = dict(image_versions={}, sprite_sheet_versions={}, effect_assets={})
        for reference in (dict(sheet='ab'), dict(sheet=[[], 'main']), dict(effect='missing'),
                          dict(image='original'), dict(effect='a', sheet=['a', 'main'])):
            rows = {key: [*key, 'entries.yaml', dict(source={}, **reference)]}
            with self.subTest(reference=reference), self.assertRaisesRegex(ValueError, 'tree'):
                expand_entries(rows, tables)

    def test_registration_key_must_match_row_before_expansion(self):
        from asset_service.registrations import expand_entries

        key = ('tree', 'main')
        data = dict(path='assets/tree.png', sha256='a' * 64, source={})
        for row in (['other', 'main', 'entries.yaml', data], [*key, 'entries.yaml', None], [*key]):
            with self.subTest(row=row), self.assertRaises(ValueError):
                expand_entries({key: row}, {})

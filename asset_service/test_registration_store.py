"""편집 요청이 원자적으로 적용되는지 DB 쓰기 직전까지 검사한다."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from asset_service.registration_store import update_entries
from asset_service.registrations import TABLE, expand_entries, split_entries
from asset_service.table_ledger import PUBLIC_TABLE_LAYOUTS


class RegistrationEditTests(unittest.TestCase):
    def setUp(current_test_case):
        temporary_asset_directory = TemporaryDirectory()
        current_test_case.addCleanup(temporary_asset_directory.cleanup)
        current_test_case.asset_repository_root = Path(temporary_asset_directory.name)
        (current_test_case.asset_repository_root / 'assets').mkdir()
        current_test_case.original_asset_entries = []
        for current_asset_identifier in ('first', 'second', 'other'):
            relative_asset_path = f'assets/{current_asset_identifier}.txt'
            current_asset_bytes = current_asset_identifier.encode()
            (current_test_case.asset_repository_root / relative_asset_path).write_bytes(current_asset_bytes)
            current_test_case.original_asset_entries.append(dict(
                managementId=current_asset_identifier, version='main', path=relative_asset_path,
                sha256=sha256(current_asset_bytes).hexdigest(), source={},
            ))

    def apply_registration_edit(current_test_case, database_asset_entries, requested_asset_entries):
        current_asset_tables = {current_table_name: {} for current_table_name in PUBLIC_TABLE_LAYOUTS}
        current_asset_tables[TABLE] = split_entries(database_asset_entries, current_asset_tables)
        with patch('asset_service.registration_store.reference_tables', return_value=current_asset_tables), \
                patch('asset_service.ledger_import.apply_table_changes') as apply_database_changes:
            try:
                update_entries(Mock(), current_test_case.original_asset_entries[:2], requested_asset_entries,
                               root=current_test_case.asset_repository_root)
            except ValueError:
                apply_database_changes.assert_not_called()
                raise
            apply_database_changes.assert_called_once()
            updated_asset_tables = apply_database_changes.call_args.args[2]
            return expand_entries(updated_asset_tables[TABLE], updated_asset_tables)

    def test_update_delete_and_replay_keep_unrelated_edit(current_test_case):
        first_asset_entry, second_asset_entry, other_asset_entry = current_test_case.original_asset_entries
        updated_asset_entry = dict(first_asset_entry, name='수정')
        unrelated_asset_entry = dict(other_asset_entry, name='별도 작업')
        expected_asset_entries = [updated_asset_entry, unrelated_asset_entry]
        for database_asset_entries in ([first_asset_entry, second_asset_entry, unrelated_asset_entry],
                                       expected_asset_entries):
            actual_asset_entries = current_test_case.apply_registration_edit(database_asset_entries, [updated_asset_entry])
            current_test_case.assertEqual(actual_asset_entries, expected_asset_entries)

    def test_partial_replay_or_stale_edit_rejected_before_write(current_test_case):
        first_asset_entry, second_asset_entry, _ = current_test_case.original_asset_entries
        updated_asset_entry = dict(first_asset_entry, name='수정')
        for conflicting_asset_entry in (updated_asset_entry, dict(first_asset_entry, name='다른 수정')):
            with current_test_case.assertRaisesRegex(ValueError, '다른 편집'):
                current_test_case.apply_registration_edit([conflicting_asset_entry, second_asset_entry],
                                                          [updated_asset_entry])

    def test_unchanged_entry_deleted_elsewhere_stays_deleted(self):
        first, second, _ = self.original_asset_entries
        updated = dict(first, name='수정')
        for current in ([first], [updated]):
            with self.subTest(current=current):
                self.assertEqual(self.apply_registration_edit(current, [updated, second]), [updated])

    def test_invalid_edit_lists_rejected_before_lock(self):
        for invalid in ({}, '', None, False):
            for before, after in ((self.original_asset_entries, invalid), (invalid, [])):
                with self.subTest(before=before, after=after):
                    connection = Mock()
                    with self.assertRaisesRegex(ValueError, '등록 편집 요청'):
                        update_entries(connection, before, after, root=self.asset_repository_root)
                    connection.execute.assert_not_called()

    def test_manifest_optional_only_for_local_request(self):
        from asset_service.registration_store import validate_registration_request

        changes = {'before': [], 'after': []}
        validate_registration_request(changes, require_manifest=False)
        with self.assertRaises(ValueError):
            validate_registration_request(changes, require_manifest=True)
        validate_registration_request(dict(changes, manifest='a' * 64), require_manifest=True)
        for invalid in (None, [], {}, dict(changes, after={})):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                validate_registration_request(invalid, require_manifest=False)

    def test_edit_requires_same_published_file_and_request_generation(self):
        from asset_service.registration_store import apply_registration_request

        root = self.asset_repository_root
        manifest = root / 'ledger/manifest.yaml'
        manifest.parent.mkdir()
        manifest.write_bytes(b'current')
        digest = sha256(manifest.read_bytes()).hexdigest()
        connection = Mock()
        for state, requested in ((None, digest), ({'published_hash': 'old'}, digest),
                                 ({'published_hash': digest}, 'old'), ({'published_hash': digest}, None)):
            with self.subTest(state=state, requested=requested), patch('asset_service.registration_store.update_entries') as write:
                connection.execute.return_value.fetchone.return_value = state
                with self.assertRaisesRegex(ValueError, '세대 변경'):
                    apply_registration_request(connection, root, dict(before=[], after=[], manifest=requested))
                write.assert_not_called()
        for changes in (dict(before=[], after=[]), dict(before=[], after=[], manifest=digest)):
            with patch('asset_service.registration_store.update_entries') as write:
                connection.execute.return_value.fetchone.return_value = {'published_hash': digest}
                apply_registration_request(connection, root, changes)
                write.assert_called_once_with(connection, [], [], root=root)


class LocalRegistrationInputTests(unittest.TestCase):
    def test_duplicate_input_stops_before_database_connection(self):
        from io import StringIO
        from asset_service import registration_store as store

        root = Path(store.__file__).resolve().parents[1]
        environment = {store.ASSET_STAGE_VARIABLE: store.ASSET_LOCAL_STAGE,
                       store.ASSET_HOST_VARIABLE: store.ASSET_LOCAL_HOST}
        for raw in ('{"before":[],"after":[{}],"after":[]}',
                    '{"before":[],"after":[{"source":{"id":1,"id":2}}]}'):
            with (
                self.subTest(raw=raw),
                patch.object(Path, 'cwd', return_value=root),
                patch.object(store, 'load_local_environment'),
                patch.dict('os.environ', environment),
                patch('sys.stdin', StringIO(raw)),
                patch('sys.stderr', new_callable=StringIO) as errors,
                patch('asset_service.connection.open_asset_service_connection',
                      side_effect=AssertionError('DB 연결 전 검사 누락')) as connect,
                self.assertRaises(SystemExit) as stopped,
            ):
                store.save_local_changes()
            self.assertEqual(stopped.exception.code, 3)
            self.assertIn('중복', errors.getvalue())
            connect.assert_not_called()

    def test_nonfinite_numbers_rejected_in_nested_source(self):
        from asset_service.registration_store import parse_registration_request

        for token in ('NaN', 'Infinity', '-Infinity', '1e400', '-1e400'):
            raw = '{"before":[],"after":[{"source":{"offset":' + token + '}}]}'
            with self.subTest(token=token), self.assertRaisesRegex(ValueError, '등록 편집 요청'):
                parse_registration_request(raw, require_manifest=False)

    def test_local_manifest_typo_cannot_bypass_generation_check(self):
        from asset_service.registration_store import validate_registration_request

        changes = dict(before=[], after=[])
        for extra in (dict(manfiest='a' * 64), dict(manifest=None), dict(manifest='bad'),
                      dict(manifest='a' * 64, unknown=True)):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                validate_registration_request(changes | extra, require_manifest=False)

    def test_publication_failure_after_commit_is_not_a_registration_rejection(self) -> None:
        from io import StringIO
        from asset_service import registration_store as store

        current_asset_root = Path(store.__file__).resolve().parents[1]
        with (
            patch.object(Path, 'cwd', return_value=current_asset_root),
            patch.object(store, 'load_local_environment'),
            patch.dict('os.environ', ASSET_DB_STAGE='local', ASSET_DB_HOST='127.0.0.1'),
            patch('sys.stdin', StringIO('{"before":[],"after":[]}')),
            patch('asset_service.connection.open_asset_service_connection') as open_database_connection,
            patch.object(store, 'apply_registration_request') as apply_registration_request,
            patch('asset_service.ledger_publisher.export_committed_tables', side_effect=ValueError('발행 중단')),
            self.assertRaisesRegex(ValueError, '발행 중단'),
        ):
            store.save_local_changes()
        apply_registration_request.assert_called_once()
        open_database_connection.return_value.__exit__.assert_called_once_with(None, None, None)

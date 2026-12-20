"""원장 입력의 추적·경로·YAML 보호 경계 검증."""
from pathlib import Path
import subprocess
import tempfile
import unittest
import yaml
from asset_service.ledger_source import AssetLedgerSource, LedgerUniqueLoader


class LedgerSourceBoundaryTests(unittest.TestCase):
    def test_duplicate_and_nonstring_keys_rejected(current_test_case):
        for current_document_text in ('name: first\nname: second\n', '1: value\n', 'root:\n  name: first\n  name: second\n'):
            with current_test_case.assertRaises(ValueError):
                yaml.load(current_document_text, Loader=LedgerUniqueLoader)

    def test_untracked_missing_and_symlink_rejected(current_test_case):
        with tempfile.TemporaryDirectory() as current_directory_name:
            current_repository_root = Path(current_directory_name)
            subprocess.run(['git', 'init', '-q', current_directory_name], check=True)
            current_source_path = current_repository_root / 'ledger.yaml'
            current_source_path.write_text('name: tracked\n')
            with current_test_case.assertRaisesRegex(ValueError, 'Git 추적'):
                AssetLedgerSource(current_repository_root).read_ledger_document('ledger.yaml')
            subprocess.run(['git', '-C', current_directory_name, 'add', 'ledger.yaml'], check=True)
            current_ledger_source = AssetLedgerSource(current_repository_root)
            current_test_case.assertEqual(current_ledger_source.read_ledger_document('ledger.yaml'), {'name': 'tracked'})
            current_source_path.unlink()
            with current_test_case.assertRaises(FileNotFoundError):
                current_ledger_source.read_ledger_document('ledger.yaml')
            current_external_path = current_repository_root / 'outside.yaml'
            current_external_path.write_text('name: outside\n')
            current_source_path.symlink_to(current_external_path)
            with current_test_case.assertRaisesRegex(ValueError, '일반 파일'):
                current_ledger_source.read_ledger_document('ledger.yaml')


class RepositoryLedgerTests(unittest.TestCase):
    def test_repository_ledger_hashes_and_sources(self):
        """DB 연결 없이 작업 트리의 원장 파일·테이블·등록부를 함께 검증한다."""
        from asset_service.ledger_publisher import ledger_file_hashes, verify_ledger_tree
        from asset_service.registrations import read_catalog
        from asset_service.table_ledger import load_actor_tables, read_ledger_manifest

        current_repository_root = Path(__file__).resolve().parents[1]
        current_ledger_root = current_repository_root / 'ledger'
        current_table_descriptors = read_ledger_manifest(current_ledger_root)
        verify_ledger_tree(current_ledger_root, ledger_file_hashes(current_table_descriptors))
        load_actor_tables(current_ledger_root, current_table_descriptors)
        read_catalog(current_repository_root)

    def test_confirmed_assets_keep_previous_registration_and_recoverable_bytes(self):
        from hashlib import sha256
        from asset_service.registrations import read_catalog

        root = Path(__file__).resolve().parents[1]
        assets = {entry['path']: entry for entry in read_catalog(root)['assets']}
        previous_versions = {
            'assets/ui/animation-labels.yaml': '30.pursuer-attack',
            'assets/ui/guard-centers.yaml': 'v2',
            'assets/ui/web-public/favicon.ico': 'v2',
            'assets/tiles/terrain/blocked/cliff-rock-face-v1.png': 'v3-user-edit-20261019',
            'assets/tiles/terrain/road/ochre-pebble-road-v1.png': 'v2-128-restored',
        }
        for actor in ('daon', 'doyun', 'mire', 'mugyeom', 'seorin', 'serk', 'yuna'):
            previous_versions[f'assets/story/portraits/{actor}-face-v1.webp'] = 'v2'
        for path, version in previous_versions.items():
            with self.subTest(path=path):
                active = assets[path]
                self.assertEqual(active['version'], 'v1')
                self.assertNotEqual(active['source'].get('lifecycle_status'), 'retired')
                history = [row for row in assets.values()
                           if row['managementId'] == active['managementId'] and row['version'] == version]
                self.assertEqual(len(history), 1)
                archived = history[0]
                self.assertEqual(archived['source']['lifecycle_status'], 'retired')
                self.assertEqual(archived['source']['original_path'], path)
                self.assertNotEqual(archived['path'], path)
                for row in (active, archived):
                    self.assertEqual(sha256((root / row['path']).read_bytes()).hexdigest(), row['sha256'])

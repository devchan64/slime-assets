"""전용 PostgreSQL에서 커밋 통지와 파일 원장의 원자성을 검증한다."""
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
import unittest
from unittest.mock import patch

from asset_service import test_ledger_sync
from asset_service.ledger_publisher import export_committed_tables
from asset_service.ledger_worker import TableLedgerWorker
from asset_service.table_ledger import read_ledger_manifest, load_ledger_table, PUBLIC_TABLE_LAYOUTS


class TableLedgerTests(unittest.TestCase):
    setUpClass = classmethod(test_ledger_sync.LedgerStartupSyncTests.setUpClass.__func__)
    tearDownClass = classmethod(test_ledger_sync.LedgerStartupSyncTests.tearDownClass.__func__)
    open_runtime_connection = test_ledger_sync.LedgerStartupSyncTests.open_runtime_connection

    def setUp(current_test_case):
        test_ledger_sync.LedgerStartupSyncTests.setUp(current_test_case)
        current_temporary_directory = TemporaryDirectory()
        current_test_case.addCleanup(current_temporary_directory.cleanup)
        current_test_case.repository_root = Path(current_temporary_directory.name)
        current_test_case.ledger_root = current_test_case.repository_root / 'ledger'

    def export_pending_changes(current_test_case):
        return export_committed_tables(current_test_case.open_runtime_connection, current_test_case.repository_root)

    def wait_for_delivery(current_test_case):
        current_timeout_limit = monotonic() + 6
        while monotonic() < current_timeout_limit:
            if current_test_case.current_database_connection.execute('SELECT count(*) FROM content.ledger_changes').fetchone()[0] == 0:
                return
            sleep(0.03)
        current_test_case.fail('커밋한 변경이 원장에 반영되지 않았습니다.')

    def test_automatic_generation_and_rollback(current_test_case):
        with TableLedgerWorker(current_test_case.open_runtime_connection, current_test_case.repository_root):
            with current_test_case.open_runtime_connection() as current_database_connection:
                current_database_connection.execute("INSERT INTO content.asset_types VALUES ('discard','취소')")
                current_database_connection.rollback()
                current_test_case.assertFalse(current_test_case.ledger_root.exists())
                current_database_connection.execute("INSERT INTO content.asset_types VALUES ('tree','나무')")
                current_database_connection.execute("INSERT INTO content.sprite_profiles VALUES ('bird','monster','새','down_left',false)")
            current_test_case.wait_for_delivery()
            current_table_descriptors = read_ledger_manifest(current_test_case.ledger_root)
            current_test_case.assertEqual(set(current_table_descriptors), set(PUBLIC_TABLE_LAYOUTS))
            current_test_case.assertEqual(current_table_descriptors['sprite_profiles']['count'], 1)
            current_test_case.assertEqual(current_table_descriptors['asset_types']['count'], 1)
            current_manifest_path = current_test_case.ledger_root / 'manifest.yaml'
            previous_manifest_inode = current_manifest_path.stat().st_ino
            previous_profile_inode = (current_test_case.ledger_root / 'actors/monster-bird.yaml').stat().st_ino
            with current_test_case.open_runtime_connection() as current_database_connection:
                current_database_connection.execute("UPDATE content.asset_types SET display_name='나무'")
            current_test_case.wait_for_delivery()
            current_test_case.assertEqual(previous_manifest_inode, current_manifest_path.stat().st_ino)
            for current_change_index in range(8):
                current_test_case.current_database_connection.execute(
                    'UPDATE content.asset_types SET display_name=%s', ('종류'+str(current_change_index),))
            current_test_case.wait_for_delivery()
            current_table_descriptors = read_ledger_manifest(current_test_case.ledger_root)
            current_type_records = load_ledger_table(current_test_case.ledger_root, 'asset_types', current_table_descriptors['asset_types'])
            current_test_case.assertEqual(current_type_records[('tree',)][1], '종류7')
            current_test_case.assertEqual(previous_profile_inode, (current_test_case.ledger_root / 'actors/monster-bird.yaml').stat().st_ino)
            current_test_case.current_database_connection.execute('DELETE FROM content.asset_types')
            current_test_case.wait_for_delivery()
            current_test_case.assertEqual(read_ledger_manifest(current_test_case.ledger_root)['asset_types']['count'], 0)

    def test_interrupted_publication_and_external_edit(current_test_case):
        current_test_case.current_database_connection.execute("INSERT INTO content.asset_types VALUES ('tree','나무')")
        current_test_case.export_pending_changes()
        current_test_case.current_database_connection.execute("UPDATE content.asset_types SET display_name='수목'")
        with patch('asset_service.ledger_publisher.exchange_ledger_directories', side_effect=OSError('쓰기 중단')):
            with current_test_case.assertRaises(OSError):
                current_test_case.export_pending_changes()
        current_test_case.assertTrue(current_test_case.export_pending_changes())
        current_type_path = current_test_case.ledger_root / 'asset_types.yaml'
        current_type_path.write_text('미커밋 편집')
        current_test_case.current_database_connection.execute('DELETE FROM content.asset_types')
        with current_test_case.assertRaisesRegex(ValueError, '변경 또는 손상'):
            current_test_case.export_pending_changes()
        current_test_case.assertEqual(current_type_path.read_text(), '미커밋 편집')
        current_test_case.assertEqual(current_test_case.current_database_connection.execute(
            'SELECT count(*) FROM content.ledger_changes').fetchone()[0], 1)

    def commit_test_ledger(current_test_case):
        import subprocess
        for current_git_arguments in (['init','-q'], ['add','ledger'], ['-c','user.name=Fixture','-c','user.email=fixture@example.invalid',
                '-c','commit.gpgSign=false','commit','-qm','test(ledger): 격리 동기화 검증']):
            subprocess.run(['git','-c','core.hooksPath=/dev/null',*current_git_arguments],
                           cwd=current_test_case.repository_root,check=True)

    def test_startup_check_and_failed_import_preserve_database(self):
        """커밋 원장 검사와 마지막 기준 기록 실패 모두 실제 복원 전에 DB를 그대로 둔다."""
        from asset_service import ledger_import, ledger_startup

        current_database_connection = self.current_database_connection
        current_database_connection.execute("INSERT INTO content.asset_types VALUES ('tree','나무')")
        self.export_pending_changes()
        self.commit_test_ledger()
        test_ledger_sync.LedgerStartupSyncTests.setUp(self)

        def read_committed_state():
            return current_database_connection.execute("""
                SELECT (SELECT jsonb_agg(t) FROM content.asset_types t),
                       (SELECT jsonb_agg(s) FROM content.ledger_sync_state s),
                       (SELECT jsonb_agg(c) FROM content.ledger_changes c),
                       (SELECT jsonb_agg(g) FROM content.generations g),
                       (SELECT count(*) FROM content.change_receipts)
            """).fetchone()

        def synchronize_test_ledger(*, check_only_mode):
            return ledger_startup.synchronize_table_startup(
                self.open_runtime_connection, self.repository_root, check_only_mode=check_only_mode
            )

        initial_database_state = read_committed_state()
        current_check_result = synchronize_test_ledger(check_only_mode=True)
        self.assertEqual(current_check_result['changes'], ['asset_types'])
        self.assertTrue(current_check_result['checkOnly'])
        self.assertEqual(read_committed_state(), initial_database_state)

        with patch.object(ledger_import, 'record_import_baseline', side_effect=OSError('기준 기록 실패')):
            with self.assertRaisesRegex(OSError, '기준 기록 실패'):
                synchronize_test_ledger(check_only_mode=False)
        self.assertEqual(read_committed_state(), initial_database_state)

        self.assertEqual(synchronize_test_ledger(check_only_mode=False)['changes'], ['asset_types'])
        restored_database_state = read_committed_state()
        self.assertEqual(restored_database_state[0], [{'asset_type': 'tree', 'display_name': '나무'}])
        for check_only_mode in (True, False):
            self.assertEqual(synchronize_test_ledger(check_only_mode=check_only_mode)['changes'], [])
            self.assertEqual(read_committed_state(), restored_database_state)

    def test_git_restore_merge_and_conflict(current_test_case):
        from asset_service.ledger_import import import_committed_ledger, LedgerMergeConflict
        from asset_service.ledger_publisher import publish_table_files, lock_asset_ledger
        from asset_service.table_ledger import build_table_files
        current_database_connection = current_test_case.current_database_connection
        current_database_connection.execute("INSERT INTO content.asset_types VALUES ('a','가'),('b','나')")
        current_test_case.export_pending_changes()
        current_test_case.commit_test_ledger()
        original_manifest_bytes = (current_test_case.ledger_root/'manifest.yaml').read_bytes()
        test_ledger_sync.LedgerStartupSyncTests.setUp(current_test_case)
        def import_test_ledger():
            return import_committed_ledger(current_test_case.open_runtime_connection, current_test_case.repository_root)
        current_test_case.assertEqual(import_test_ledger()['changes'], ['asset_types'])
        current_test_case.assertEqual(import_test_ledger()['changes'], [])
        current_database_connection.execute('UPDATE content.asset_types SET display_name=display_name')
        current_test_case.assertFalse(current_test_case.export_pending_changes())
        current_test_case.assertEqual(original_manifest_bytes, (current_test_case.ledger_root/'manifest.yaml').read_bytes())

        def publish_remote_changes(current_first_label, current_second_label):
            previous_table_descriptors = read_ledger_manifest(current_test_case.ledger_root)
            current_table_descriptor, current_table_files = build_table_files('asset_types', {
                ('a',): ['a', current_first_label], ('b',): ['b', current_second_label]})
            with lock_asset_ledger(current_test_case.repository_root) as current_lock_directory:
                publish_table_files(current_test_case.repository_root, current_lock_directory, previous_table_descriptors,
                    previous_table_descriptors | {'asset_types': current_table_descriptor}, current_table_files)
            current_test_case.commit_test_ledger()

        current_database_connection.execute("UPDATE content.asset_types SET display_name='로컬' WHERE asset_type='a'")
        publish_remote_changes('가','원격')
        current_test_case.assertEqual(import_test_ledger()['pending'], ['asset_types'])
        current_test_case.assertEqual(current_database_connection.execute(
            'SELECT display_name FROM content.asset_types ORDER BY asset_type').fetchall(), [('로컬',), ('원격',)])
        publish_remote_changes('충돌','갱신')
        with current_test_case.assertRaises(LedgerMergeConflict):
            import_test_ledger()
        current_test_case.assertEqual(current_database_connection.execute(
            'SELECT display_name FROM content.asset_types ORDER BY asset_type').fetchall(), [('로컬',), ('원격',)])

    @unittest.skipUnless(__import__('os').environ.get('ASSET_TEST_LEDGER_SOURCE_ROOT'), '전체 원장 경로 필요')
    def test_full_clone_and_reexport(current_test_case):
        import os
        import shutil
        import subprocess
        from asset_service.ledger_import import collect_source_hashes, import_committed_ledger
        current_source_root = Path(os.environ['ASSET_TEST_LEDGER_SOURCE_ROOT']).resolve(strict=True)
        current_fixture_root = current_test_case.repository_root
        shutil.copytree(current_source_root/'ledger', current_test_case.ledger_root)
        current_descriptors = read_ledger_manifest(current_test_case.ledger_root)
        current_source_records = {current_table_name:load_ledger_table(current_test_case.ledger_root,
            current_table_name,current_descriptors[current_table_name]) for current_table_name in ('image_versions','sprite_sheet_versions','effect_assets','asset_registrations')}
        for current_relative_path in collect_source_hashes(current_source_root,current_source_records):
            current_target_path = current_fixture_root/current_relative_path
            current_target_path.parent.mkdir(exist_ok=True,parents=True)
            shutil.copyfile(current_source_root/current_relative_path,current_target_path)
        subprocess.run(['git','init','-q'],cwd=current_fixture_root,check=True)
        subprocess.run(['git','add','assets'],cwd=current_fixture_root,check=True)
        current_test_case.commit_test_ledger()
        with TemporaryDirectory() as current_clone_directory:
            current_clone_root = Path(current_clone_directory)
            subprocess.run(['git','-c','core.hooksPath=/dev/null','clone','--no-local','-q',
                            str(current_fixture_root),str(current_clone_root)],check=True)
            import_committed_ledger(current_test_case.open_runtime_connection,current_clone_root)
            with current_test_case.open_runtime_connection() as current_database_connection:
                for current_table_name in PUBLIC_TABLE_LAYOUTS:
                    current_database_connection.execute('INSERT INTO content.ledger_changes(table_name) VALUES (%s)',(current_table_name,))
            current_test_case.assertFalse(export_committed_tables(current_test_case.open_runtime_connection,current_clone_root))
            current_test_case.assertEqual(current_descriptors,read_ledger_manifest(current_clone_root/'ledger'))

    def test_crash_after_exchange_and_simultaneous_commits(current_test_case):
        from concurrent.futures import ThreadPoolExecutor
        from asset_service.ledger_publisher import sync_ledger_directory
        current_database_connection = current_test_case.current_database_connection
        current_database_connection.execute("INSERT INTO content.asset_types VALUES ('first','초기')")
        current_test_case.export_pending_changes()
        current_database_connection.execute("UPDATE content.asset_types SET display_name='변경'")
        def fail_last_sync(current_directory_path):
            if current_directory_path==current_test_case.repository_root:
                raise OSError('교환 직후 중단')
            sync_ledger_directory(current_directory_path)
        with patch('asset_service.ledger_publisher.sync_ledger_directory',side_effect=fail_last_sync):
            with current_test_case.assertRaises(OSError):
                current_test_case.export_pending_changes()
        current_test_case.assertFalse(current_test_case.export_pending_changes())
        def insert_concurrent_record(current_record_index):
            with current_test_case.open_runtime_connection() as current_runtime_connection:
                current_runtime_connection.execute('INSERT INTO content.asset_types VALUES (%s,%s)',
                    ('asset-'+str(current_record_index),'동시 편집'))
        with TableLedgerWorker(current_test_case.open_runtime_connection,current_test_case.repository_root):
            with ThreadPoolExecutor(max_workers=4) as current_executor:
                list(current_executor.map(insert_concurrent_record,range(15)))
            current_test_case.wait_for_delivery()
        current_table_descriptor = read_ledger_manifest(current_test_case.ledger_root)['asset_types']
        current_test_case.assertEqual(current_table_descriptor['count'],16)
        current_test_case.assertEqual(load_ledger_table(current_test_case.ledger_root,'asset_types',current_table_descriptor)[('first',)][1],'변경')

    def test_sprite_registration_edit_and_replay(current_test_case):
        import json
        import struct
        from asset_service.sprite_inbox import consume_sprite_delivery
        from asset_service.table_ledger import hash_ledger_bytes, read_public_table
        current_fixture_root = current_test_case.repository_root
        current_asset_prefix = 'assets/sprites/monsters/registered/bird/idle-v1/'
        current_asset_root = current_fixture_root/current_asset_prefix
        current_asset_root.mkdir(parents=True)
        current_ready_path = current_fixture_root/'.local/content-ledger/sprite-ready.json'
        current_ready_path.parent.mkdir(parents=True)
        current_archive_root = current_fixture_root/'assets/versions'
        current_archive_root.mkdir(parents=True)
        current_animation_record = {'animationId':'monster.bird.idle','version':'v1','sheet':{'width':8,'height':8},
            'frames':[{'frameId':'cell','rect':{'x':0,'y':0,'width':8,'height':8},'anchor':{'x':4,'y':7}}],
            'clips':[{'clipId':'waiting','action':'idle','direction':'down_left','loop':True,'nextClipId':None,
                      'frames':[{'frameId':'cell','durationMs':120}]}],
            'markers':[{'clipId':'waiting','frameIndex':0,'type':'hit'}]}
        previous_metadata_hash = None
        previous_entries = []
        for current_version_name in ('v1','v1.edit-1'):
            current_animation_record['version']=current_version_name
            current_registry_entries=[]
            for current_file_name,current_file_bytes in {
                    'sheet.png':b'\x89PNG\r\n\x1a\n'+b'\0'*8+struct.pack('>II',8,8)+current_version_name.encode(),
                    'sheet.animation.json':json.dumps(current_animation_record).encode()}.items():
                current_file_path=current_asset_root/current_file_name
                if current_file_path.exists():
                    previous_file_bytes=current_file_path.read_bytes()
                    (current_archive_root/(hash_ledger_bytes(previous_file_bytes)+current_file_path.suffix)).write_bytes(previous_file_bytes)
                if current_file_name == 'sheet.png':
                    current_file_path.write_bytes(current_file_bytes)
                current_registry_entries.append({'path':current_asset_prefix+current_file_name,'version':current_version_name,
                    'managementId':'bird.'+current_file_name,'source':{},'sha256':hash_ledger_bytes(current_file_bytes)})
            current_metadata_hash=current_registry_entries[1]['sha256']
            current_source_metadata={'source':'test','gameBodyHeight':80}
            from asset_service.table_ledger import encode_ledger_value
            previous_source_hash=hash_ledger_bytes(encode_ledger_value(current_source_metadata)) if previous_metadata_hash else None
            for current_replay_index in range(2):
                current_ready_path.write_text(json.dumps({'metadata':current_asset_prefix+'sheet.animation.json',
                    'registrations':current_registry_entries,'previousRegistrations':previous_entries,
                    'animationText':json.dumps(current_animation_record),'before':previous_metadata_hash,'after':current_metadata_hash,'sourceMetadata':current_source_metadata,'beforeSource':previous_source_hash}))
                consume_sprite_delivery(current_test_case.open_runtime_connection,current_fixture_root)
                # 발행 검증은 같은 트랜잭션에서 읽은 시트 행을 사용해야 한다.
                with patch(
                    'asset_service.registration_integrity.read_public_table', wraps=read_public_table
                ) as reload_rows:
                    current_test_case.assertEqual(
                        current_test_case.export_pending_changes(), not current_replay_index
                    )
                    reload_rows.assert_not_called()
            previous_metadata_hash=current_metadata_hash
            previous_entries=current_registry_entries
        current_descriptors=read_ledger_manifest(current_test_case.ledger_root)
        current_test_case.assertEqual(current_descriptors['sprite_markers']['count'],2)
        current_test_case.assertEqual(current_descriptors['image_versions']['count'],2)
        current_bindings=load_ledger_table(current_test_case.ledger_root,'sprite_action_bindings',current_descriptors['sprite_action_bindings'])
        current_test_case.assertEqual(current_bindings[('bird','field','idle')][4],'v1.edit-1')

        from asset_service.registration_store import update_entries
        invalid = dict(previous_entries[1], sha256='f'*64)
        with current_test_case.assertRaises(ValueError), current_test_case.open_runtime_connection() as conn:
            update_entries(conn, previous_entries[1:], [invalid], root=current_fixture_root)
        current_test_case.assertFalse(current_test_case.export_pending_changes())

    def test_single_file_per_actor_and_private_data_guard(current_test_case):
        current_database_connection=current_test_case.current_database_connection
        current_database_connection.execute("""INSERT INTO content.sprite_profiles VALUES
            ('alice','player','앨리스','down_right',false),('raven','monster','까마귀','down_left',false),
            ('luna','companion','루나','down_left',false)""")
        current_test_case.export_pending_changes()
        current_actor_root=current_test_case.ledger_root/'actors'
        current_test_case.assertEqual(sorted(current_path.name for current_path in current_actor_root.iterdir()),
            ['companion-luna.yaml','monster-raven.yaml','player-alice.yaml'])
        previous_file_inodes={current_path:current_path.stat().st_ino for current_path in current_actor_root.iterdir()}
        current_database_connection.execute("UPDATE content.sprite_profiles SET display_name='달' WHERE profile_id='luna'")
        current_test_case.export_pending_changes()
        current_test_case.assertEqual([current_path.name for current_path,current_inode in previous_file_inodes.items()
            if current_path.stat().st_ino!=current_inode],['companion-luna.yaml'])
        previous_map_manifest = read_ledger_manifest(current_test_case.ledger_root)
        current_database_connection.execute("""INSERT INTO content.map_documents
            VALUES('terrain/example.yaml','secret-test',1,'{"nested":{"accessToken":"blocked"}}','{}',false)""")
        with current_test_case.assertRaisesRegex(ValueError,'허용되지 않는 필드'):
            current_test_case.export_pending_changes()
        current_test_case.assertEqual(read_ledger_manifest(current_test_case.ledger_root), previous_map_manifest)

    def test_import_rejects_uncommitted_and_corrupt_actor(current_test_case):
        from asset_service.ledger_import import import_committed_ledger
        current_database_connection=current_test_case.current_database_connection
        current_database_connection.execute("INSERT INTO content.sprite_profiles VALUES ('raven','monster','까마귀','down_left',false)")
        current_test_case.export_pending_changes()
        current_test_case.commit_test_ledger()
        current_actor_path=current_test_case.ledger_root/'actors/monster-raven.yaml'
        current_actor_path.write_bytes(current_actor_path.read_bytes()+b' ')
        for current_commit_flag in (False,True):
            if current_commit_flag:
                current_test_case.commit_test_ledger()
            with current_test_case.assertRaisesRegex(ValueError,'손상'):
                import_committed_ledger(current_test_case.open_runtime_connection,current_test_case.repository_root)
            current_test_case.assertIsNone(current_database_connection.execute('SELECT base_commit FROM content.ledger_sync_state').fetchone()[0])
            current_test_case.assertEqual(current_database_connection.execute('SELECT display_name FROM content.sprite_profiles').fetchone()[0],'까마귀')

    def test_owner_registration_publication(self):
        from asset_service.registration_store import update_entries
        from asset_service.registrations import read_catalog
        from hashlib import sha256
        entries = []
        for group in ('tiles', 'audio'):
            path = 'assets/' + group + '/test.bin'
            target = self.repository_root / path
            target.parent.mkdir(parents=True)
            target.write_bytes(b'test')
            entries.append(dict(managementId=group, version='v1', path=path, name=group,
                                source={}, sha256=sha256(b'test').hexdigest()))
        with TableLedgerWorker(self.open_runtime_connection, self.repository_root):
            with self.open_runtime_connection() as conn:
                update_entries(conn, [], entries, root=self.repository_root)
            self.wait_for_delivery()
            def generation():
                return {p.relative_to(self.ledger_root).as_posix():p.stat().st_ino for p in self.ledger_root.rglob('*.yaml')}
            before = generation()
            changed = dict(entries[0], name='changed')
            with self.open_runtime_connection() as conn:
                update_entries(conn, entries[:1], [changed], root=self.repository_root)
            self.wait_for_delivery()
            after = generation()
            self.assertEqual({name for name in before if before[name]!=after[name]}, {'catalog/tiles.yaml','manifest.yaml'})
            self.assertEqual(read_catalog(self.repository_root)['assets'], [entries[1],changed])
            with self.open_runtime_connection() as conn:
                update_entries(conn, entries[:1], [changed], root=self.repository_root)
                conn.execute('UPDATE content.asset_registrations SET document=document')
            self.wait_for_delivery()
            self.assertEqual(generation(), after)
            with self.assertRaisesRegex(ValueError, '다른 편집'), self.open_runtime_connection() as conn:
                update_entries(conn, entries, [changed, dict(entries[1], name='partial')], root=self.repository_root)
            self.assertEqual(read_catalog(self.repository_root)['assets'], [entries[1], changed])
            with self.assertRaises(ValueError), self.open_runtime_connection() as conn:
                update_entries(conn, entries[:1], [dict(changed, name='stale')], root=self.repository_root)

    def test_registration_digest_rejected_before_commit_and_before_publication(self):
        from asset_service.registration_store import update_entries
        from asset_service.registrations import read_catalog
        from hashlib import sha256
        root = self.repository_root
        target = root/'assets/tiles/sample.bin'
        target.parent.mkdir(parents=True)
        target.write_bytes(b'valid')
        entry = dict(managementId='sample', version='v1', path='assets/tiles/sample.bin',
                     sha256=sha256(b'valid').hexdigest(), source={})
        with self.open_runtime_connection() as conn:
            update_entries(conn, [], [entry], root=root)
        self.export_pending_changes()
        manifest = (root/'ledger/manifest.yaml').read_bytes()
        for change in [dict(entry, sha256='0'*64), dict(entry, path='assets/tiles/missing.bin')]:
            with self.assertRaises(ValueError), self.open_runtime_connection() as conn:
                update_entries(conn, [entry], [change], root=root)
        self.assertFalse(self.export_pending_changes())
        with self.open_runtime_connection() as conn:
            update_entries(conn, [entry], [dict(entry, name='changed')], root=root)
        target.write_bytes(b'changed after commit')
        with self.assertRaisesRegex(ValueError, 'SHA-256'):
            self.export_pending_changes()
        self.assertEqual((root/'ledger/manifest.yaml').read_bytes(), manifest)
        self.assertEqual(read_catalog(root)['assets'], [entry])
        target.write_bytes(b'valid')
        self.assertTrue(self.export_pending_changes())
        retired = dict(entry, name='changed', source={'lifecycle_status':'retired', 'reason':'test'})
        target.unlink()
        with self.open_runtime_connection() as conn:
            update_entries(conn, [dict(entry, name='changed')], [retired], root=root)
        self.assertTrue(self.export_pending_changes())
        self.assertEqual(read_catalog(root)['assets'], [retired])

    @unittest.skipUnless(__import__('os').environ.get('ASSET_TEST_WORKFLOW_ROOT'), '편집기 경로 필요')
    def test_editor_recovery_after_committed_registration(self):
        import os
        import sys
        import json
        import yaml
        from hashlib import sha256
        from asset_service.registration_store import update_entries
        from asset_service.registrations import read_catalog
        workflow = os.environ['ASSET_TEST_WORKFLOW_ROOT']
        sys.path.insert(0, workflow)
        self.addCleanup(sys.path.remove, workflow)
        from workflow.common import asset_registrations as editor
        root = self.repository_root
        path = 'assets/tiles/item.bin'
        target = root/path
        target.parent.mkdir(parents=True)
        lock = root/'consumer.lock.yaml'
        marker = root/'.local/content-ledger/registration-pending.json'
        target.write_bytes(b'original')
        entry = dict(managementId='item', version='v1', path=path,
                     sha256=sha256(target.read_bytes()).hexdigest(), source={})
        with self.open_runtime_connection() as conn:
            update_entries(conn, [], [entry], root=root)
        self.export_pending_changes()

        def submit(repository, request):
            with self.open_runtime_connection() as conn:
                update_entries(conn, request['before'], request['after'], root=repository)
            with patch('asset_service.ledger_publisher.publish_table_files', side_effect=OSError('발행 중단')):
                self.export_pending_changes()

        for failure in ['publish', 'stop']:
            edit = editor.RegistrationEdit(root)
            edit.read_bytes()
            target.write_bytes(failure.encode())
            digest = sha256(target.read_bytes()).hexdigest()
            lock.write_text(yaml.safe_dump({'files':[{'path':path, 'sha256':digest}]}))
            entry = dict(entry, sha256=digest)
            payload = yaml.safe_dump({'schema_version':1,'assets':[entry]})
            if failure == 'stop':
                # 커밋 직후 finally와 예외 처리도 실행하지 않고 편집 프로세스를 종료한다.
                import subprocess
                child = """
import os, sys
from pathlib import Path
from asset_service.test_table_ledger import TableLedgerTests
from asset_service.registration_store import update_entries
sys.path.insert(0, os.environ['ASSET_TEST_WORKFLOW_ROOT'])
from workflow.common import asset_registrations as editor
def stop_after_commit(root, request):
    with TableLedgerTests().open_runtime_connection() as connection:
        update_entries(connection, request['before'], request['after'], root=root)
    os._exit(73)
editor.submit_registration = stop_after_commit
edit = editor.RegistrationEdit(Path(sys.argv[1]))
edit.read_bytes()
edit.write_text(sys.stdin.read())
"""
                result = subprocess.run([sys.executable, '-c', child, str(root)], input=payload,
                                        text=True, timeout=30, cwd=Path(__file__).resolve().parents[1])
                self.assertEqual(result.returncode, 73)
            else:
                with patch.object(editor, 'submit_registration', side_effect=submit), self.assertRaises(editor.RegistrationPending):
                    edit.write_text(payload)
            self.assertEqual(json.loads(marker.read_text())['after'], [entry])
            self.assertNotEqual(read_catalog(root)['assets'], [entry])
            with TableLedgerWorker(self.open_runtime_connection, root):
                self.wait_for_delivery()
            with patch.object(editor, 'submit_registration') as duplicate:
                self.assertTrue(editor.recover_registration(root))
                self.assertFalse(editor.recover_registration(root))
                duplicate.assert_not_called()
            self.assertEqual(read_catalog(root)['assets'], [entry])
            self.assertEqual(sha256(target.read_bytes()).hexdigest(), digest)
            self.assertEqual(yaml.safe_load(lock.read_bytes())['files'][0]['sha256'], digest)
            self.assertFalse(self.export_pending_changes())

    def test_palette_worker_and_empty_database_restore(current_test_case):
        from asset_service.content_map_documents import insert_map_document_records, read_map_document_records
        from asset_service.content_map_store import save_content_map_documents
        from asset_service.ledger_import import import_committed_ledger
        from asset_service.map_palettes import encode_map_palette_document
        from asset_service.palette_store import register_map_palette_version, read_map_palette_catalog

        current_document_path = 'city_layouts/example.yaml'
        current_map_document = dict(managementId='map.example', data=dict(terrainRows=['gg'], rows=1, columns=2))
        current_palette_record = dict(id='land', version=1, kind='tile', entries={'grass': dict(layer='terrain', terrainId='grass')})
        current_edit_record = encode_map_palette_document(current_map_document, 'city', {'g': 'grass'},
            {('terrain', 'grass'): ('base', dict(id='land', version=1), 'grass')})
        with TableLedgerWorker(current_test_case.open_runtime_connection, current_test_case.repository_root):
            with current_test_case.open_runtime_connection() as current_database_connection:
                insert_map_document_records(current_database_connection, 'field_tiles/codes.yaml',
                                            dict(managementId='map.codes', data={'g': 'grass'}))
                insert_map_document_records(current_database_connection, current_document_path, current_map_document)
                current_generation_number = read_map_palette_catalog(current_database_connection)['generation']
                current_registered_version = register_map_palette_version(current_database_connection, dict(expectedGeneration=current_generation_number, palette=current_palette_record))
                save_content_map_documents(current_database_connection, dict(expectedGeneration=current_registered_version['generation'], requestId='palette-restore',
                    documents=[dict(path=current_document_path, revision=1, document=current_map_document, paletteDocument=current_edit_record)]))
            current_test_case.wait_for_delivery()
        current_test_case.commit_test_ledger()
        test_ledger_sync.LedgerStartupSyncTests.setUp(current_test_case)
        import_committed_ledger(current_test_case.open_runtime_connection, current_test_case.repository_root)
        with current_test_case.open_runtime_connection() as current_database_connection:
            current_catalog_result = read_map_palette_catalog(current_database_connection, 'land', 1)
            current_test_case.assertEqual(current_catalog_result['palettes'], [current_palette_record])
            current_test_case.assertEqual(len(current_catalog_result['usage'][current_document_path]['base.grass']), 2)
            current_test_case.assertEqual(read_map_document_records(current_database_connection, current_document_path), current_map_document)
        current_test_case.assertFalse(current_test_case.export_pending_changes())
        # 각 테이블의 형식과 해시가 정상이어도 다른 버전의 참조가 섞이면 복원을 취소한다.
        with current_test_case.open_runtime_connection() as current_database_connection:
            current_database_connection.execute(
                """UPDATE content.map_palette_documents
                   SET document=jsonb_set(document,'{bindings,base,version}','2'::jsonb)
                   WHERE document_path=%s""", (current_document_path,))
        current_test_case.export_pending_changes()
        current_test_case.commit_test_ledger()
        test_ledger_sync.LedgerStartupSyncTests.setUp(current_test_case)
        with current_test_case.assertRaisesRegex(ValueError, '등록되지 않은 팔레트 버전'):
            import_committed_ledger(current_test_case.open_runtime_connection, current_test_case.repository_root)
        with current_test_case.open_runtime_connection() as current_database_connection:
            current_test_case.assertEqual(read_map_palette_catalog(current_database_connection)['palettes'], [])
            current_test_case.assertIsNone(current_database_connection.execute(
                'SELECT 1 FROM content.map_documents WHERE document_path=%s', (current_document_path,)).fetchone())

    def test_publication_reuses_rows_only_within_one_snapshot(self):
        from asset_service.table_ledger import read_public_table

        with patch('asset_service.ledger_publisher.read_public_table', wraps=read_public_table) as read_rows:
            for name in ('tree', 'stone'):
                with self.open_runtime_connection() as connection:
                    connection.execute('INSERT INTO content.asset_types VALUES (%s, %s)', (name, name))
                self.assertTrue(self.export_pending_changes())
                tables = [call.args[1] for call in read_rows.call_args_list]
                self.assertIn('asset_types', tables)
                self.assertEqual(len(tables), len(set(tables)), tables)
                read_rows.reset_mock()

    def test_startup_checks_local_sources_against_verified_manifest(self):
        from hashlib import sha256
        from asset_service import ledger_startup

        self.current_database_connection.execute("INSERT INTO content.asset_types VALUES ('tree','나무')")
        self.export_pending_changes()
        self.commit_test_ledger()
        self.current_database_connection.execute("UPDATE content.asset_types SET display_name='수목'")
        self.export_pending_changes()
        digest = sha256((self.ledger_root / 'manifest.yaml').read_bytes()).hexdigest()
        with patch.object(ledger_startup, 'read_ledger_manifest', wraps=read_ledger_manifest) as read_manifest:
            result = ledger_startup.synchronize_table_startup(
                self.open_runtime_connection, self.repository_root, check_only_mode=True
            )
            self.assertEqual(result, {'localOutput': digest, 'pending': False})
            read_manifest.assert_called_once_with(self.ledger_root)

    def test_repeated_publication_interruptions_keep_database_baseline(self):
        from asset_service import ledger_publisher, ledger_startup

        connection = self.current_database_connection
        connection.execute("INSERT INTO content.asset_types VALUES ('tree','나무')")
        self.export_pending_changes()
        self.commit_test_ledger()
        sync = ledger_publisher.sync_ledger_directory

        def interrupt_after_exchange(directory):
            if directory == self.repository_root:
                raise OSError('교환 후 중단')
            sync(directory)

        def assert_recovery():
            result = ledger_startup.synchronize_table_startup(
                self.open_runtime_connection, self.repository_root, check_only_mode=False
            )
            self.assertEqual(result, {'recovering': True})

        connection.execute("UPDATE content.asset_types SET display_name='수목'")
        with patch.object(ledger_publisher, 'sync_ledger_directory', side_effect=interrupt_after_exchange):
            with self.assertRaisesRegex(OSError, '교환 후 중단'):
                self.export_pending_changes()
        assert_recovery()
        connection.execute("UPDATE content.asset_types SET display_name='교목'")
        with patch.object(ledger_publisher, 'exchange_ledger_directories', side_effect=OSError('교환 전 중단')):
            with self.assertRaisesRegex(OSError, '교환 전 중단'):
                self.export_pending_changes()
        assert_recovery()
        with patch.object(ledger_publisher, 'sync_ledger_directory', side_effect=interrupt_after_exchange):
            with self.assertRaisesRegex(OSError, '교환 후 중단'):
                self.export_pending_changes()
        assert_recovery()
        self.assertFalse(self.export_pending_changes())
        descriptor = read_ledger_manifest(self.ledger_root)['asset_types']
        rows = load_ledger_table(self.ledger_root, 'asset_types', descriptor)
        self.assertEqual(rows[('tree',)][1], '교목')
        self.assertFalse(self.export_pending_changes())

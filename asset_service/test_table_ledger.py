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
        from asset_service.table_ledger import hash_ledger_bytes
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
                current_test_case.assertEqual(current_test_case.export_pending_changes(),not current_replay_index)
            previous_metadata_hash=current_metadata_hash
            previous_entries=current_registry_entries
        current_descriptors=read_ledger_manifest(current_test_case.ledger_root)
        current_test_case.assertEqual(current_descriptors['sprite_markers']['count'],2)
        current_test_case.assertEqual(current_descriptors['image_versions']['count'],2)
        current_bindings=load_ledger_table(current_test_case.ledger_root,'sprite_action_bindings',current_descriptors['sprite_action_bindings'])
        current_test_case.assertEqual(current_bindings[('bird','field','idle')][4],'v1.edit-1')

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
                update_entries(conn, [], entries)
            self.wait_for_delivery()
            def generation():
                return {p.relative_to(self.ledger_root).as_posix():p.stat().st_ino for p in self.ledger_root.rglob('*.yaml')}
            before = generation()
            changed = dict(entries[0], name='changed')
            with self.open_runtime_connection() as conn:
                update_entries(conn, entries[:1], [changed])
            self.wait_for_delivery()
            after = generation()
            self.assertEqual({name for name in before if before[name]!=after[name]}, {'catalog/tiles.yaml','manifest.yaml'})
            self.assertEqual(read_catalog(self.repository_root)['assets'], [entries[1],changed])
            with self.open_runtime_connection() as conn:
                update_entries(conn, entries[:1], [changed])
                conn.execute('UPDATE content.asset_registrations SET document=document')
            self.wait_for_delivery()
            self.assertEqual(generation(), after)
            with self.assertRaises(ValueError), self.open_runtime_connection() as conn:
                update_entries(conn, entries[:1], [dict(changed, name='stale')])

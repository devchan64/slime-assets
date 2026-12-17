"""서비스 시작 시 커밋된 원장과 로컬 자동 출력물을 구분한다."""
import json

from asset_service.ledger_import import (
    collect_source_hashes, import_committed_ledger, read_git_output, LedgerMergeConflict,
)
from asset_service.ledger_publisher import ledger_file_hashes, verify_ledger_tree
from asset_service.table_ledger import hash_ledger_bytes, read_ledger_manifest, resolve_ledger_path


def synchronize_table_startup(current_connection_factory, current_repository_root, check_only_mode):
    current_ledger_root = resolve_ledger_path(current_repository_root, 'ledger')
    with current_connection_factory() as current_database_connection:
        current_sync_record = current_database_connection.execute(
            'SELECT published_hash,base_commit,EXISTS(SELECT FROM content.ledger_changes) AS pending FROM content.ledger_sync_state').fetchone()
    current_git_manifest = read_git_output(current_repository_root, 'ls-tree', 'HEAD', '--', 'ledger/manifest.yaml')
    if not current_ledger_root.exists():
        if current_sync_record['published_hash'] or current_git_manifest:
            raise LedgerMergeConflict('원장 디렉터리 삭제를 확인하세요.')
        return {'pending':True} if current_sync_record['pending'] else None
    current_file_hashes = ledger_file_hashes(read_ledger_manifest(current_ledger_root))
    verify_ledger_tree(current_ledger_root, current_file_hashes)
    current_manifest_hash = current_file_hashes['manifest.yaml']
    current_transition_path = resolve_ledger_path(current_repository_root, '.local/content-ledger/publish-transition.json')
    if current_transition_path.exists() and current_sync_record['pending'] and json.loads(current_transition_path.read_bytes()) == [
            current_sync_record['published_hash'], current_manifest_hash]:
        return {'recovering':True}
    if current_sync_record['published_hash'] == current_manifest_hash:
        if not current_git_manifest or hash_ledger_bytes(read_git_output(
                current_repository_root, 'show', 'HEAD:ledger/manifest.yaml')) != current_manifest_hash:
            if check_only_mode:
                from asset_service.ledger_import import verify_sprite_tables
                from asset_service.table_ledger import load_actor_tables,load_ledger_table
                current_descriptors = read_ledger_manifest(current_ledger_root)
                current_source_rows = load_actor_tables(current_ledger_root,current_descriptors)
                current_source_rows['effect_assets'] = load_ledger_table(current_ledger_root,'effect_assets',current_descriptors['effect_assets'])
                current_source_rows['asset_registrations'] = load_ledger_table(current_ledger_root,'asset_registrations',current_descriptors['asset_registrations'])
                collect_source_hashes(current_repository_root,current_source_rows)
                verify_sprite_tables(current_repository_root,current_source_rows)
            return {'localOutput':current_manifest_hash, 'pending':current_sync_record['pending']}
    return import_committed_ledger(current_connection_factory, current_repository_root, check_only_mode, allow_worktree=True)

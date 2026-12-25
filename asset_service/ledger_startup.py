"""서비스 시작 시 커밋된 원장과 로컬 자동 출력물을 구분한다."""

from asset_service.ledger_results import (
    LedgerStartupResult, LocalPublicationState, RecoveringPublicationState, WaitingForPublication,
)
from asset_service.registrations import TABLE, EFFECT_ASSET_TABLE

from asset_service.ledger_import import (
    collect_source_hashes,
    import_committed_ledger,
    read_git_output,
    LedgerMergeConflict,
    verify_sprite_tables,
)
from asset_service.ledger_publisher import (
    ledger_file_hashes,
    verify_ledger_tree,
    matches_publication_transition,
    LEDGER_LOCK_DIRECTORY,
    publication_transition_path,
    LEDGER_MANIFEST_PATH,
)
from asset_service.ledger_yaml import LEDGER_DIRECTORY
from asset_service.table_ledger import (
    LEDGER_MANIFEST_NAME,
    hash_ledger_bytes,
    read_ledger_manifest,
    load_actor_tables,
    load_ledger_table,
    resolve_ledger_path,
)


def verify_local_output_sources(repository_root, ledger_root, descriptors):
    """검사 중 다른 세대가 발행돼도 처음 검증한 매니페스트의 해시로 원본을 대조한다."""
    sources = load_actor_tables(ledger_root, descriptors)
    for name in (EFFECT_ASSET_TABLE, TABLE):
        sources[name] = load_ledger_table(ledger_root, name, descriptors[name])
    collect_source_hashes(repository_root, sources)
    verify_sprite_tables(repository_root, sources)


def synchronize_table_startup(current_connection_factory, current_repository_root, check_only_mode: bool) -> LedgerStartupResult | None:
    """None일 때만 기존 파일 시드로 넘어간다. 복구 대기와 미커밋 자동 출력은 DB를 덮어쓰지 않는다."""
    current_ledger_root = resolve_ledger_path(current_repository_root, LEDGER_DIRECTORY)
    with current_connection_factory() as current_database_connection:
        current_sync_record = current_database_connection.execute(
            'SELECT published_hash,base_commit,EXISTS(SELECT FROM content.ledger_changes) AS pending FROM content.ledger_sync_state'
        ).fetchone()
    current_git_manifest = read_git_output(
        current_repository_root, 'ls-tree', 'HEAD', '--', LEDGER_MANIFEST_PATH
    )
    if not current_ledger_root.exists():
        if current_sync_record['published_hash'] or current_git_manifest:
            raise LedgerMergeConflict('원장 디렉터리 삭제를 확인하세요.')
        return WaitingForPublication(pending=True) if current_sync_record['pending'] else None
    current_table_descriptors = read_ledger_manifest(current_ledger_root)
    current_file_hashes = ledger_file_hashes(current_table_descriptors)
    verify_ledger_tree(current_ledger_root, current_file_hashes)
    current_manifest_hash = current_file_hashes[LEDGER_MANIFEST_NAME]
    current_lock_directory = resolve_ledger_path(current_repository_root, LEDGER_LOCK_DIRECTORY)
    current_transition_path = publication_transition_path(current_lock_directory)
    if current_sync_record['pending'] and matches_publication_transition(
        current_transition_path, current_sync_record['published_hash'], current_manifest_hash
    ):
        return RecoveringPublicationState(recovering=True)
    if current_sync_record['published_hash'] == current_manifest_hash:
        if (
            not current_git_manifest
            or hash_ledger_bytes(
                read_git_output(current_repository_root, 'show', 'HEAD:' + LEDGER_MANIFEST_PATH)
            )
            != current_manifest_hash
        ):
            if check_only_mode:
                verify_local_output_sources(current_repository_root, current_ledger_root, current_table_descriptors)
            return LocalPublicationState(localOutput=current_manifest_hash, pending=current_sync_record['pending'])
    return import_committed_ledger(
        current_connection_factory, current_repository_root, check_only_mode, allow_worktree=True
    )

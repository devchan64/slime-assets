"""신규 플레이어의 검토한 첫 대기 시트를 등록한다. --apply가 없으면 전체 쓰기를 롤백한다."""
import argparse
from pathlib import Path

from asset_service.connection import open_asset_service_connection, validate_asset_runtime_connection
from asset_service.ledger_publisher import lock_published_manifest, lock_asset_ledger, export_committed_tables
from asset_service.sprite_inbox import (
    NEW_PLAYER_HEIGHT, SPRITE_DELIVERY_PATH, apply_delivery_and_registrations,
    lock_registration_files, read_sprite_delivery,
)


def register_player_idle(root, request, manifest, apply):
    """PNG와 발행 세대를 잠금 안에서 재검증하고 프로필·시트·등록 쌍을 함께 저장한다."""
    with lock_registration_files(root), lock_asset_ledger(root), open_asset_service_connection() as db:
        validate_asset_runtime_connection(db)
        if (root / SPRITE_DELIVERY_PATH).exists():
            raise ValueError('기존 시트 접수 처리 후 다시 시도하세요.')
        delivery = read_sprite_delivery(root, request)
        if (not delivery.source_metadata or NEW_PLAYER_HEIGHT not in delivery.source_metadata
                or delivery.record['before'] is not None or delivery.record['previousRegistrations']):
            raise ValueError('신규 플레이어의 첫 시트만 등록할 수 있습니다.')
        digest = lock_published_manifest(db, root, conflict_message='DB와 원장을 먼저 동기화하세요.')
        if digest != manifest:
            raise ValueError('검토 후 에셋 원장이 변경되었습니다.')
        apply_delivery_and_registrations(db, root, delivery)
        if not apply:
            db.rollback()
    if apply:
        export_committed_tables(open_asset_service_connection, root)
    return delivery.animation['animationId']


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('request', type=Path)
    parser.add_argument('--manifest', required=True)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    print(register_player_idle(Path(__file__).resolve().parents[1], args.request, args.manifest, args.apply))

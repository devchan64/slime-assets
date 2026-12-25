"""워크플로 저장소에서 별도 Python 프로세스로 실행하는 통합 검사."""

import json
import os
from hashlib import sha256
from pathlib import Path

import yaml
from workflow.common.asset_registrations import recover_registration
from workflow.common.map_ledger import read_map_ledger
from workflow.domains.map_assets.database_snapshot import execute_content_snapshot_cycle
from workflow.domains.map_assets.source_consistency import inspect_hermes_map_sources


def recover_map_changes() -> None:
    current_asset_root = Path(os.environ['SLIME_ASSETS_ROOT'])
    ledger_manifest_path = current_asset_root / 'ledger/manifest.yaml'
    pending_registration_path = current_asset_root / '.local/content-ledger/registration-pending.json'
    assert (
        json.loads(pending_registration_path.read_bytes())['manifest']
        != sha256(ledger_manifest_path.read_bytes()).hexdigest()
    )
    assert recover_registration(current_asset_root)
    assert not pending_registration_path.exists() and not recover_registration(current_asset_root)
    assert execute_content_snapshot_cycle(None)['ledgerSynced']
    assert (
        inspect_hermes_map_sources(current_asset_root, Path(os.environ['SLIME_MAP_CONSUMER_LOCK']))['status']
        == 'matched'
    )
    current_map_path = 'map_names/mist-lake.yaml'
    current_map_documents, current_map_revisions, _ = read_map_ledger(current_asset_root)
    assert (
        current_map_revisions[current_map_path] == 3
        and current_map_documents[current_map_path]['data']['ko'] == '재시작 복구 호수'
    )
    assert (
        yaml.safe_load((current_asset_root / 'assets/maps' / current_map_path).read_bytes())
        == current_map_documents[current_map_path]
    )
    assert (current_asset_root / 'ledger/actors/monster-retry-bird.yaml').exists()


if __name__ == '__main__':
    recover_map_changes()

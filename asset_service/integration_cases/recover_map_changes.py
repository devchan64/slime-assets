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

root = Path(os.environ['SLIME_ASSETS_ROOT'])
manifest = root / 'ledger/manifest.yaml'
pending = root / '.local/content-ledger/registration-pending.json'
assert json.loads(pending.read_bytes())['manifest'] != sha256(manifest.read_bytes()).hexdigest()
assert recover_registration(root)
assert not pending.exists() and not recover_registration(root)
assert execute_content_snapshot_cycle(None)['ledgerSynced']
assert inspect_hermes_map_sources(root, Path(os.environ['SLIME_MAP_CONSUMER_LOCK']))['status'] == 'matched'
name = 'map_names/mist-lake.yaml'
documents, revisions, _ = read_map_ledger(root)
assert revisions[name] == 3 and documents[name]['data']['ko'] == '재시작 복구 호수'
assert yaml.safe_load((root / 'assets/maps' / name).read_bytes()) == documents[name]
assert (root / 'ledger/actors/monster-retry-bird.yaml').exists()

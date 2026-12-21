"""해시 키 교체와 최초 v1 등록의 구형 경로 복원 계약."""
from hashlib import sha256
from pathlib import Path
import tempfile
import unittest

from asset_service.ledger_import import collect_source_hashes
from asset_service.registrations import TABLE, expand_entries, split_entries


class BillboardRegistrationTests(unittest.TestCase):
    def test_image_history_roundtrip(self):
        with tempfile.TemporaryDirectory() as temporary_root_name:
            asset_repository_root = Path(temporary_root_name)
            original_asset_path = 'assets/billboards/tree-v1.png'
            previous_asset_path = 'assets/billboards/tree-v2.png'
            image_management_id = 'image.scenery.tree-v1'
            # 원본 검증기가 읽는 시그니처와 가로·세로 크기만 있는 PNG 헤더를 사용한다.
            original_image_bytes = b'\x89PNG\r\n\x1a\n' + bytes(8) + (1).to_bytes(4, 'big') * 2
            replacement_image_bytes = original_image_bytes + b'new'
            original_image_hash = sha256(original_image_bytes).hexdigest()
            replacement_image_hash = sha256(replacement_image_bytes).hexdigest()
            replacement_asset_path = 'assets/billboards/versions/' + replacement_image_hash + '.png'
            replacement_image_version = 'source-sha256-' + replacement_image_hash
            (asset_repository_root / replacement_asset_path).parent.mkdir(parents=True)
            (asset_repository_root / original_asset_path).write_bytes(original_image_bytes)
            (asset_repository_root / replacement_asset_path).write_bytes(replacement_image_bytes)
            ledger_table_records = {name:{} for name in ('sprite_profiles','sprite_sheet_versions',
                                                          'map_documents','effect_assets','image_versions')}
            for image_version_label, image_source_path, image_source_hash in (
                    ('v1', original_asset_path, original_image_hash),
                    ('v2', previous_asset_path, original_image_hash),
                    (replacement_image_version, replacement_asset_path, replacement_image_hash)):
                ledger_table_records['image_versions'][image_management_id,image_version_label] = [
                    image_management_id,image_version_label,image_source_path,image_source_hash,1,1,'/'+image_source_path]
            previous_registration_entry = dict(managementId=image_management_id, version='v1',
                path=original_asset_path, sha256=original_image_hash, source=dict(previous_image_path=previous_asset_path))
            active_registration_entry = dict(managementId=image_management_id, version='v1', path=replacement_asset_path,
                width=1,height=1,sha256=replacement_image_hash,source=dict(billboardImageVersion=replacement_image_version,
                billboardTextureKey='tree-v1',previousRegistrations=[previous_registration_entry]))
            ledger_table_records[TABLE] = split_entries([active_registration_entry],ledger_table_records)
            self.assertEqual(list(ledger_table_records[TABLE]), [(image_management_id,'v1')])
            self.assertEqual(expand_entries(ledger_table_records[TABLE],ledger_table_records),[active_registration_entry])
            self.assertEqual(collect_source_hashes(asset_repository_root,ledger_table_records),
                {original_asset_path:original_image_hash,replacement_asset_path:replacement_image_hash})
            for invalid_image_version in ('v2', 'source-sha256-' + original_image_hash):
                active_registration_entry['source']['billboardImageVersion'] = invalid_image_version
                with self.assertRaisesRegex(ValueError, '빌보드 이미지 이력'):
                    split_entries([active_registration_entry],ledger_table_records)

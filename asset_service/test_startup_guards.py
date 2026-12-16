"""원장 배치 계약과 로컬 재시작 대상 확인."""
from pathlib import Path
import unittest
from unittest.mock import patch

from asset_service.content_map_documents import split_map_document_records
from scripts import stop_asset_server


class StartupGuardTests(unittest.TestCase):
    def test_battlefield_object_metadata(current_test_case):
        current_document_path = 'terrain/battlefields/example.yaml'
        current_object_record = dict(id='rock', kind='decoration', textureKey='rock',
                                     position=dict(column=0, row=0), role='obstacle', blockedCells=[[0, 0]])
        current_document_record = dict(managementId='example', data=dict(
            terrain=['bb'], obstacleLayout='explicit', objects=[current_object_record]))
        current_object_metadata = split_map_document_records(current_document_path, current_document_record)[4][0][-1]
        current_test_case.assertEqual(current_object_metadata, dict(kind='decoration', role='obstacle', blockedCells=[[0, 0]]))
        with current_test_case.assertRaisesRegex(ValueError, 'field_tiles/example'):
            split_map_document_records('field_tiles/example.yaml', current_document_record)
        for current_invalid_cells in ([], [[1, 0]], [[False, 0]], [[0, 0], [0, 0]], [[0, 0], [0, 1]], 'bad'):
            current_object_record['blockedCells'] = current_invalid_cells
            with current_test_case.assertRaises(ValueError):
                split_map_document_records(current_document_path, current_document_record)
        for current_invalid_role in ('scenery', 'unknown'):
            current_object_record.update(role=current_invalid_role, blockedCells=[[0, 0]])
            with current_test_case.assertRaises(ValueError):
                split_map_document_records(current_document_path, current_document_record)

    def test_registered_obstacle_size(current_test_case):
        current_object_record = dict(id='gate',kind='decoration',textureKey='gate',position=dict(column=0,row=0),
            role='obstacle',blockedCells=[[0,0],[2,1]])
        current_document_record = dict(managementId='gate',data=dict(terrain=['bbb','bbb'],obstacleLayout='explicit',
            objects=[current_object_record]))
        split_map_document_records('terrain/battlefields/gate.yaml',current_document_record,{'gate':(3,2)})
        with current_test_case.assertRaises(ValueError):
            split_map_document_records('terrain/battlefields/gate.yaml',current_document_record,{'gate':(2,2)})

    def test_refuse_changed_or_ambiguous_listener(current_test_case):
        for current_process_list in ([], [23, 24], [24]):
            with patch.object(stop_asset_server, 'find_asset_listener_process', return_value=current_process_list), \
                    patch.object(stop_asset_server.os, 'pidfd_open') as current_open_handle:
                with current_test_case.assertRaises(RuntimeError):
                    stop_asset_server.stop_asset_listener_process(8791, Path.cwd(), 23)
                current_open_handle.assert_not_called()

    def test_database_start_requires_explicit_consent(current_test_case):
        from asset_service.ledger_sync import confirm_pending_database_start
        with patch('sys.stdin.isatty', return_value=False), patch('builtins.input') as current_prompt_input:
            current_test_case.assertFalse(confirm_pending_database_start())
            current_prompt_input.assert_not_called()
        with patch('sys.stdin.isatty', return_value=True), patch('builtins.input', side_effect=['', 'N', 'yes', EOFError]):
            current_test_case.assertFalse(confirm_pending_database_start())
            current_test_case.assertFalse(confirm_pending_database_start())
            current_test_case.assertTrue(confirm_pending_database_start())
            current_test_case.assertFalse(confirm_pending_database_start())

#!/usr/bin/env python3
"""확인된 로컬 에셋 API 프로세스에만 정상 종료 신호를 보낸다."""

import os
from pathlib import Path
import signal
import socket
import sys
import time


def find_asset_listener_process(current_listen_port, current_repository_root):
    # PID 파일은 오래된 PID를 가리킬 수 있으므로 현재 리스닝 소켓과 프로세스를 대조한다.
    current_socket_inodes = set()
    for current_socket_line in Path('/proc/net/tcp').read_text().splitlines()[1:]:
        current_socket_fields = current_socket_line.split()
        if (current_socket_fields[1] == f'0100007F:{current_listen_port:04X}'
                and current_socket_fields[3] == '0A'):
            current_socket_inodes.add(current_socket_fields[9])
    current_matching_processes = []
    for current_process_path in Path('/proc').iterdir():
        if not current_process_path.name.isdecimal():
            continue
        try:
            if current_process_path.stat().st_uid != os.getuid():
                continue
            current_process_arguments = (current_process_path / 'cmdline').read_bytes().split(b'\0')
            if (b'uvicorn' not in current_process_arguments
                    or b'asset_service.api:ASSET_INTERNAL_API_APP' not in current_process_arguments
                    or (current_process_path / 'cwd').resolve() != current_repository_root):
                continue
            current_open_sockets = {os.readlink(current_file_path) for current_file_path in (current_process_path / 'fd').iterdir()}
            if any(f'socket:[{current_socket_inode}]' in current_open_sockets for current_socket_inode in current_socket_inodes):
                current_matching_processes.append(int(current_process_path.name))
        except (OSError, PermissionError):
            continue
    return current_matching_processes


def stop_asset_listener_process(current_listen_port, current_repository_root):
    current_matching_processes = find_asset_listener_process(current_listen_port, current_repository_root)
    if len(current_matching_processes) != 1:
        raise RuntimeError('이 저장소의 에셋 서버 프로세스를 유일하게 확인할 수 없습니다. 서버를 실행한 터미널에서 Ctrl+C로 종료하세요.')
    current_process_id = current_matching_processes[0]
    # pidfd는 검사 후 PID가 재사용되어 다른 프로세스에 신호를 보내는 일을 막는다.
    current_process_handle = os.pidfd_open(current_process_id)
    try:
        if find_asset_listener_process(current_listen_port, current_repository_root) != [current_process_id]:
            raise RuntimeError('서버 프로세스가 변경되어 종료를 취소했습니다.')
        signal.pidfd_send_signal(current_process_handle, signal.SIGTERM)
    finally:
        os.close(current_process_handle)
    for current_wait_attempt in range(50):
        with socket.socket() as current_probe_socket:
            current_probe_socket.settimeout(0.2)
            if current_probe_socket.connect_ex(('127.0.0.1', current_listen_port)) == 0:
                time.sleep(0.1)
            else:
                print('기존 에셋 서버를 종료했습니다. DB는 계속 실행됩니다.', flush=True)
                return
    raise RuntimeError('종료 신호를 보냈지만 포트가 해제되지 않았습니다. 기존 서버의 로그를 확인하세요.')


if __name__ == '__main__':
    try:
        stop_asset_listener_process(int(sys.argv[1]), Path(sys.argv[2]).resolve())
    except (OSError, RuntimeError, ValueError, IndexError, AttributeError) as current_shutdown_error:
        print(f'에셋 서버 종료 실패: {current_shutdown_error}', file=sys.stderr, flush=True)
        sys.exit(1)

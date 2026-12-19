#!/usr/bin/env python3
"""확인된 로컬 에셋 API 프로세스에만 정상 종료 신호를 보낸다."""

import os
from pathlib import Path
import signal
import select
import sys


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


def identify_asset_listener_process(current_listen_port, current_repository_root):
    current_matching_processes = find_asset_listener_process(current_listen_port, current_repository_root)
    if len(current_matching_processes) != 1:
        raise RuntimeError('이 저장소의 에셋 서버 프로세스를 유일하게 확인할 수 없습니다. 서버를 실행한 터미널에서 Ctrl+C로 종료하세요.')
    return current_matching_processes[0]


def stop_asset_listener_process(current_listen_port, current_repository_root, expected_listener_pid=None):
    current_process_id = identify_asset_listener_process(current_listen_port, current_repository_root)
    if expected_listener_pid is not None and current_process_id != expected_listener_pid:
        raise RuntimeError('응답 대기 중 서버가 변경되어 종료를 취소했습니다.')
    # pidfd는 검사 후 PID가 재사용되어 다른 프로세스에 신호를 보내는 일을 막는다.
    current_process_handle = os.pidfd_open(current_process_id)
    try:
        if find_asset_listener_process(current_listen_port, current_repository_root) != [current_process_id]:
            raise RuntimeError('서버 프로세스가 변경되어 종료를 취소했습니다.')
        signal.pidfd_send_signal(current_process_handle, signal.SIGTERM)
        # Uvicorn은 원장 동기화 전에 수신 소켓을 닫는다. 종료 신호를 보낸 PID 자체를 기다린다.
        waiter = select.poll()
        waiter.register(current_process_handle, select.POLLIN)
        print('기존 에셋 서버의 원장 동기화와 프로세스 종료를 기다립니다.', flush=True)
        events = waiter.poll(60_000)
        if not any(fd == current_process_handle and flags & select.POLLIN for fd, flags in events):
            raise RuntimeError('60초 내에 기존 서버 종료를 확인하지 못했습니다. 강제 종료하지 않고 재시작을 중단합니다. 원장 로그를 확인하세요.')
    finally:
        os.close(current_process_handle)
    print('기존 에셋 서버 프로세스가 종료됐습니다. DB는 계속 실행됩니다.', flush=True)


if __name__ == '__main__':
    try:
        current_server_port = int(sys.argv[1])
        current_repository_root = Path(sys.argv[2]).resolve()
        if sys.argv[3:] == ['--identify']:
            print(identify_asset_listener_process(current_server_port, current_repository_root))
        elif len(sys.argv) == 4:
            stop_asset_listener_process(current_server_port, current_repository_root, int(sys.argv[3]))
        else:
            raise ValueError('종료할 서버의 PID가 필요합니다.')
    except (OSError, RuntimeError, ValueError, IndexError, AttributeError) as current_shutdown_error:
        print(f'에셋 서버 종료 실패: {current_shutdown_error}', file=sys.stderr, flush=True)
        sys.exit(1)

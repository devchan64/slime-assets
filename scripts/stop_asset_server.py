#!/usr/bin/env python3
"""확인된 로컬 에셋 API 프로세스에만 정상 종료 신호를 보낸다."""

import os
from pathlib import Path
import signal
import select
import sys


LOCAL_LISTENER_ADDRESS = '0100007F'
TCP_LISTEN_STATE = '0A'
ASSET_SERVER_MODULE = b'uvicorn'
ASSET_APPLICATION_TARGET = b'asset_service.api:ASSET_INTERNAL_API_APP'
IDENTIFY_LISTENER_OPTION = '--identify'
SHUTDOWN_TIMEOUT_MILLISECONDS = 60_000


def read_listener_sockets(current_listen_port):
    listener_address = f'{LOCAL_LISTENER_ADDRESS}:{current_listen_port:04X}'
    listener_sockets = set()
    for socket_line in Path('/proc/net/tcp').read_text().splitlines()[1:]:
        socket_fields = socket_line.split()
        if socket_fields[1] == listener_address and socket_fields[3] == TCP_LISTEN_STATE:
            listener_sockets.add(f'socket:[{socket_fields[9]}]')
    return listener_sockets


def process_owns_listener(current_process_path, listener_sockets):
    for descriptor_path in (current_process_path / 'fd').iterdir():
        try:
            descriptor_target = os.readlink(descriptor_path)
        except FileNotFoundError:
            # 목록 조회 직후 닫힌 다른 파일 하나 때문에 수신 소켓까지 놓치지 않는다.
            continue
        if descriptor_target in listener_sockets:
            return True
    return False


def find_asset_listener_process(current_listen_port, current_repository_root):
    listener_sockets = read_listener_sockets(current_listen_port)
    if not listener_sockets:
        return []
    current_matching_processes = []
    for current_process_path in Path('/proc').iterdir():
        if not current_process_path.name.isdecimal():
            continue
        try:
            if current_process_path.stat().st_uid != os.getuid():
                continue
            current_process_arguments = (current_process_path / 'cmdline').read_bytes().split(b'\0')
            if (
                ASSET_SERVER_MODULE not in current_process_arguments
                or ASSET_APPLICATION_TARGET not in current_process_arguments
                or (current_process_path / 'cwd').resolve() != current_repository_root
            ):
                continue
            if process_owns_listener(current_process_path, listener_sockets):
                current_matching_processes.append(int(current_process_path.name))
        except OSError:
            continue
    return current_matching_processes


def identify_asset_listener_process(current_listen_port, current_repository_root):
    current_matching_processes = find_asset_listener_process(current_listen_port, current_repository_root)
    if len(current_matching_processes) != 1:
        raise RuntimeError(
            '이 저장소의 에셋 서버 프로세스를 유일하게 확인할 수 없습니다. 서버를 실행한 터미널에서 Ctrl+C로 종료하세요.'
        )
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
        events = waiter.poll(SHUTDOWN_TIMEOUT_MILLISECONDS)
        if not any(fd == current_process_handle and flags & select.POLLIN for fd, flags in events):
            raise RuntimeError(
                '60초 내에 기존 서버 종료를 확인하지 못했습니다. 강제 종료하지 않고 재시작을 중단합니다. 원장 로그를 확인하세요.'
            )
    finally:
        os.close(current_process_handle)
    print('기존 에셋 서버 프로세스가 종료됐습니다. DB는 계속 실행됩니다.', flush=True)


if __name__ == '__main__':
    try:
        current_server_port = int(sys.argv[1])
        current_repository_root = Path(sys.argv[2]).resolve()
        if sys.argv[3:] == [IDENTIFY_LISTENER_OPTION]:
            print(identify_asset_listener_process(current_server_port, current_repository_root))
        elif len(sys.argv) == 4:
            stop_asset_listener_process(current_server_port, current_repository_root, int(sys.argv[3]))
        else:
            raise ValueError('종료할 서버의 PID가 필요합니다.')
    except (OSError, RuntimeError, ValueError, IndexError, AttributeError) as current_shutdown_error:
        print(f'에셋 서버 종료 실패: {current_shutdown_error}', file=sys.stderr, flush=True)
        sys.exit(1)

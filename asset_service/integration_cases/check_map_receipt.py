"""워크플로 저장소에서 별도 Python 프로세스로 실행하는 통합 검사."""

import asyncio
import json
import os
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def verify_receipt_result() -> None:
    stdio_server_parameters = StdioServerParameters(
        command=sys.executable, args=['mcp/hermes_server.py'], cwd=os.getcwd(), env=dict(os.environ)
    )
    async with stdio_client(stdio_server_parameters) as (current_stdio_reader, current_stdio_writer):
        async with ClientSession(current_stdio_reader, current_stdio_writer) as current_client_session:
            await current_client_session.initialize()
            current_tool_result = await current_client_session.call_tool(
                'read_hermes_map_database_receipt',
                {
                    'database_request_identifier': os.environ['TEST_MAP_REQUEST_ID'],
                    'request_sha256_value': os.environ['TEST_MAP_REQUEST_HASH'],
                },
            )
            if current_tool_result.is_error:
                raise RuntimeError(str(current_tool_result))
            current_receipt_record = current_tool_result.structured_content or json.loads(
                current_tool_result.content[0].text
            )
            if current_receipt_record.get('state') != 'matched':
                raise RuntimeError(str(current_receipt_record))


if __name__ == '__main__':
    asyncio.run(verify_receipt_result())

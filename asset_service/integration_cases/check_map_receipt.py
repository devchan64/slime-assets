"""워크플로 저장소에서 별도 Python 프로세스로 실행하는 통합 검사."""

import asyncio
import json
import os
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def verify_receipt_result():
    current_parameters = StdioServerParameters(
        command=sys.executable, args=['mcp/hermes_server.py'], cwd=os.getcwd(), env=dict(os.environ)
    )
    async with stdio_client(current_parameters) as (current_reader, current_writer):
        async with ClientSession(current_reader, current_writer) as current_session:
            await current_session.initialize()
            current_result = await current_session.call_tool(
                'read_hermes_map_database_receipt',
                {
                    'database_request_identifier': os.environ['TEST_MAP_REQUEST_ID'],
                    'request_sha256_value': os.environ['TEST_MAP_REQUEST_HASH'],
                },
            )
            if current_result.is_error:
                raise RuntimeError(str(current_result))
            current_record = current_result.structured_content or json.loads(current_result.content[0].text)
            if current_record.get('state') != 'matched':
                raise RuntimeError(str(current_record))


asyncio.run(verify_receipt_result())

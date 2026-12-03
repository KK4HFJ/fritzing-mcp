"""Smoke test: start server.py over stdio like Claude Code would, rebuild the Q3 gate driver with the tools,
and render it. Run: python test_client.py"""
import asyncio
import base64
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

HERE = Path(__file__).resolve().parent


async def main():
    params = StdioServerParameters(command=sys.executable, args=[str(HERE / 'server.py')])
    async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
        await s.initialize()
        tools = await s.list_tools()
        print('tools:', ', '.join(t.name for t in tools.tools))

        async def call(tool, **kw):
            res = await s.call_tool(tool, kw)
            for c in res.content:
                if c.type == 'text':
                    print(f"--- {tool}: {c.text}")
                elif c.type == 'image':
                    print(f'--- {tool}: <image {getattr(c, "mime_type", "image")}, {len(base64.b64decode(c.data))} bytes>')
            if res.is_error:
                raise SystemExit(f"{tool} failed")

        await call('search_parts', query='n-channel fet', limit=5)
        await call('part_info', fzp='basic_fet_n.fzp')
        await call('create_sketch', name='test_gate_driver', overwrite=True)
        await call('add_part', sketch='test_gate_driver', ref='Q3', fzp='basic_fet_n.fzp', pin='connector0', hole='20J')
        await call('add_part', sketch='test_gate_driver', ref='R4', fzp='resistor.fzp', pin='connector1', hole='20H', value='100')
        await call('add_part', sketch='test_gate_driver', ref='R5', fzp='resistor.fzp', pin='connector0', hole='20G', value='100k')
        await call('add_wire', sketch='test_gate_driver', from_='22I', to='24I', color='black')
        await call('add_wire', sketch='test_gate_driver', from_='24J', to='25Z', color='black')
        await call('add_wire', sketch='test_gate_driver', from_='16I', to='9I', color='yellow')
        await call('add_wire', sketch='test_gate_driver', from_='21F', to='21E', color='green')
        await call('render', sketch='test_gate_driver')

        print('\n===== error paths (each should explain, not crash) =====')
        await call('add_part', sketch='test_gate_driver', ref='R6', fzp='resistor.fzp', pin='nope', hole='5A')
        await call('add_part', sketch='test_gate_driver', ref='R6', fzp='resistor.fzp', pin='connector0', hole='99Q')
        await call('add_part', sketch='test_gate_driver', ref='R6', fzp='resistor.fzp', pin='connector0', hole='24G')
        await call('remove', sketch='test_gate_driver', item='R6')
        await call('add_part', sketch='test_gate_driver', ref='R7', fzp='resistor.fzp', pin='connector0', hole='29A')
        await call('remove', sketch='test_gate_driver', item='R7')
        await call('add_wire', sketch='test_gate_driver', from_='1A', to='2A', color='pink')
        await call('list_sketches')


asyncio.run(main())

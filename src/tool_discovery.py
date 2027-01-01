import asyncio
from src.host import client

async def get_tool__discovery():
    async with client:
        tools = await client.list_tools()
        # tools -> list[mcp.types.Tool]
        tools=[]
        for tool in tools:
            tools.append(tool.name)
        return tools

print(get_tool__discovery())



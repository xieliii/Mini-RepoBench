import jinja2
import asyncio

def test_async_filter_expression():
    env = jinja2.Environment()
    env.filters['add'] = lambda x, y: x + y
    template = env.from_string('{{ (async (async (async 1 | add(2)) | add(3)) | add(4)) }}')
    async def render():
        result = await template.render_async()
        assert result == '10'
    asyncio.run(render())
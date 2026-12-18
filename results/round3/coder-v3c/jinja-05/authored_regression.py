import jinja2
import asyncio

def test_macro_globals_async():
    env = jinja2.Environment()
    env.globals['global_var'] = 'global_value'
    template = env.from_string('{% macro test_macro() %}{{ global_var }}{% endmacro %}{{ test_macro() }}')
    async def async_render():
        return template.render()
    result = asyncio.run(async_render())
    assert result == 'global_value'

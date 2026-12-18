import pytest
from jinja2 import Environment, StrictUndefined

def test_membership_check():
    env = Environment(undefined=StrictUndefined)
    template = env.from_string("{% if 'key' in missing %}Found{% else %}Not Found{% endif %}")
    result = template.render()
    assert result == 'Not Found'

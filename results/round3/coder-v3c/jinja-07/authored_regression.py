import jinja2
import pytest

def test_deterministic_output():
    env = jinja2.Environment(loader=jinja2.FileSystemLoader('templates'))
    templates = env.list_templates()
    assert templates == sorted(templates)

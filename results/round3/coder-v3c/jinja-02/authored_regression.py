import jinja2
import pytest

def test_nested_translation_blocks():
    env = jinja2.Environment()
    template_source = """
    {% trans %}
        {% trans %}
            Hello, world!
        {% endtrans %}
    {% endtrans %}
    """
    with pytest.raises(jinja2.exceptions.TemplateSyntaxError) as excinfo:
        env.from_string(template_source)
    assert 'nesting mistake' in str(excinfo.value)

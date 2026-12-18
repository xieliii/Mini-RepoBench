import jinja2

def test_required_block_with_meaningful_content():
    env = jinja2.Environment()
    template_source = """
    {% block content required %}
    This is a meaningful content.
    {% endblock %}
    """
    with pytest.raises(jinja2.TemplateSyntaxError) as excinfo:
        env.from_string(template_source)
    assert 'Required blocks can only contain comments or whitespace' in str(excinfo.value)

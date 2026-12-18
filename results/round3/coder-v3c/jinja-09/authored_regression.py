import jinja2

def test_unicode_control_characters():
    template = jinja2.Template('\\u000b\\u000c')
    result = template.render()
    assert result == '\\u000b\\u000c'
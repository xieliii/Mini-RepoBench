import jinja2

def test_loop_variable_isolation():
    template = jinja2.Template("{% for i in range(2) %}{{ x }}{% set x = i }}{% endfor %}")
    result = template.render()
    assert result == '01'

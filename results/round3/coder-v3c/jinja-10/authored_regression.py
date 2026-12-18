import jinja2

def test_template_globals_update():
    env = jinja2.Environment()
    template = env.from_string("{{ my_var }}")
    
    # First render with one set of globals
    result1 = template.render(my_var='value1')
    assert result1 == 'value1'
    
    # Second render with a different set of globals
    result2 = template.render(my_var='value2')
    assert result2 == 'value2'

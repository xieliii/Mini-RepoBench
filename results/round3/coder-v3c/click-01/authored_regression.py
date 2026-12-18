import click

def test_custom_help_option_precedence():
    @click.command()
    @click.option('--custom-help', is_flag=True, help='Custom help option')
    @click.option('--other-option', help='Other option')
    def cli(custom_help, other_option):
        if custom_help:
            click.echo('Custom help triggered')
        if other_option:
            click.echo(f'Other option value: {other_option}')

    result = cli(['--custom-help', '--other-option', 'value'])
    assert 'Custom help triggered' in result.output
    assert 'Other option value: value' not in result.output

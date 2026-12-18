import click
import pytest

def test_show_default_precedence():
    @click.command()
    @click.option('--opt', show_default=True, default='default_value')
    def cli(opt):
        pass

    runner = click.testing.CliRunner()
    result = runner.invoke(cli, ['--help'])

    assert '--opt TEXT' in result.output
    assert '(default: default_value)' in result.output

    @click.command()
    @click.option('--opt', show_default=False, default='default_value')
    def cli(opt):
        pass

    result = runner.invoke(cli, ['--help'])

    assert '--opt TEXT' in result.output
    assert '(default: default_value)' not in result.output

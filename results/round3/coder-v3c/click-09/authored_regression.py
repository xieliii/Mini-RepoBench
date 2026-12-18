import click
import pytest

def test_group_without_subcommand():
    @click.group()
    @click.option('-i', '--input', default=23)
    def cli(input):
        return 42

    @cli.result_callback()
    def process_result(result, input):
        return result + input

    runner = click.testing.CliRunner()
    result = runner.invoke(cli, ['--input', '10'])
    assert result.exit_code == 0
    assert result.output.strip() == '52'

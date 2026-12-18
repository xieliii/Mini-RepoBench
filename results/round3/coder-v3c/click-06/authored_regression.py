import click
import pytest

def test_command_help_with_empty_text():
    @click.command()
    def my_command():
        """
        This is a command with empty help text.
        """
        pass

    runner = click.testing.CliRunner()
    result = runner.invoke(my_command, ['--help'])
    assert 'This is a command with empty help text.' in result.output
    assert '\n\n' not in result.output
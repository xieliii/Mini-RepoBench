import pytest
import click

def test_abort_exception_context():
    @click.command()
    def cli():
        click.echo('Running command...')
        raise click.Abort()

    with pytest.raises(click.Abort) as exc_info:
        result = click.testing.CliRunner().invoke(cli, [], catch_exceptions=True)
    assert result.exit_code == 1
    assert isinstance(exc_info.value, click.Abort)
    assert exc_info.value.exc_info is not None
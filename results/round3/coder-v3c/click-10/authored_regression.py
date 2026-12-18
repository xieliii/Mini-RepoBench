import click
import pytest

def test_required_flag():
    @click.command()
    @click.option('--flag', required=True)
    def cli(flag):
        pass

    with pytest.raises(click.MissingParameter):
        cli()
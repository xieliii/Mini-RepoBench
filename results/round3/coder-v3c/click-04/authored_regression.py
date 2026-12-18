import click
import pytest

def test_invalid_path_single_line():
    @click.command()
    @click.argument('path', type=click.Path())
    def cli(path):
        pass

    with pytest.raises(click.BadParameter) as exc_info:
        cli(['invalid/path'])

    assert 'Invalid value for PATH: invalid/path' in str(exc_info.value)

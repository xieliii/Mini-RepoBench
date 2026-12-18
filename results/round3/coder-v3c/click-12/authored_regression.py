import click
import pytest

def test_result_callback_type_conversion():
    @click.group()
    @click.option('-i', '--input', default=23)
    def cli(input):
        return 42

    @cli.result_callback()
    def process_result(result, input):
        assert isinstance(input, int)
        return result + input

    result = cli.main(['-i', '23'], standalone_mode=False)
    assert result == 65
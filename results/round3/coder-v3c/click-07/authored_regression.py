import click
def test_empty_env_var_override():
    @click.command()
    @click.option('--foo', envvar='FOO')
    def cli(foo):
        assert foo is None

click.testing.CliRunner().invoke(cli, [], env={'FOO': ''})
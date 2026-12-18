import pytest
from jinja2 import nodes

def test_node_hashing():
    node = nodes.Node()
    with pytest.raises(TypeError):
        hash(node)
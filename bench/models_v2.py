"""Pinned, offline MLX inference backends for the second experiment."""
import argparse
from functools import cached_property, lru_cache
import hashlib
import json
from pathlib import Path


LOCK = Path(__file__).with_suffix(".json")
_resident = None


class Backend:
    def __init__(self, metadata):
        self.metadata = metadata

    def _snapshot(self, download, *, with_weights):
        from huggingface_hub import snapshot_download

        files = [name for name in self.metadata["files"]
                 if with_weights or not name.endswith(".safetensors")]
        return Path(snapshot_download(self.metadata["repo"], revision=self.metadata["revision"],
                                     local_files_only=not download, token=False,
                                     allow_patterns=files))

    def directory(self):
        return self._snapshot(download=False, with_weights=False)

    def _check_files(self, directory, *, with_weights):
        for name, record in self.metadata["files"].items():
            if not with_weights and name.endswith(".safetensors"):
                continue
            path = directory / name
            if not path.is_file() or path.stat().st_size != record["bytes"]:
                raise ValueError(f"Missing or wrong-sized model file: {name}")
            digest = hashlib.sha256()
            with path.open("rb") as f:
                for chunk in iter(lambda: f.read(8 * 1024 * 1024), b""):
                    digest.update(chunk)
            if digest.hexdigest() != record["sha256"]:
                raise ValueError(f"Model file checksum mismatch: {name}")

    def verify(self, download=False):
        directory = self._snapshot(download, with_weights=True)
        self._check_files(directory, with_weights=True)
        actual = {p.name for p in directory.glob("*.safetensors")}
        expected = {n for n in self.metadata["files"] if n.endswith(".safetensors")}
        if actual != expected:
            raise ValueError("Snapshot contains an unexpected model shard")
        return directory

    @cached_property
    def tokenizer(self):
        from mlx_lm.utils import load_tokenizer

        path = self.directory()
        self._check_files(path, with_weights=False)
        config = json.loads((path / "config.json").read_text())
        return load_tokenizer(path, {"trust_remote_code": False, "local_files_only": True},
                              eos_token_ids=config.get("eos_token_id"))

    def encode(self, messages):
        rendered = self.tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
        return self.tokenizer.encode(rendered, add_special_tokens=False)

    def count(self, messages):
        return len(self.encode(messages))

    def _weights(self):
        from mlx_lm.utils import load_model
        import mlx.core as mx

        global _resident
        if _resident is None or _resident[0] != self.metadata["revision"]:
            if _resident is not None:
                _resident = None
                mx.clear_cache()
            weights, _ = load_model(self.verify())
            _resident = (self.metadata["revision"], weights)
        return _resident[1]

    def decide(self, messages, max_tokens):
        from mlx_lm import stream_generate
        from mlx_lm.sample_utils import make_sampler

        if max_tokens <= 0:
            raise ValueError("max_tokens must be positive")
        prompt = self.encode(messages)
        parts = []
        for response in stream_generate(self._weights(), self.tokenizer, prompt,
                                        max_tokens=max_tokens, sampler=make_sampler(temp=0)):
            parts.append(response.text)
        return {"text": "".join(parts), "input_tokens": response.prompt_tokens,
                "output_tokens": response.generation_tokens}


@lru_cache(maxsize=2)
def get_backend(alias):
    return Backend(json.loads(LOCK.read_text())[alias])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("alias", choices=["general", "coder"])
    parser.add_argument("--download", action="store_true")
    args = parser.parse_args()
    backend = get_backend(args.alias)
    backend.verify(download=args.download)
    print(f"{backend.metadata['repo']}@{backend.metadata['revision']} verified")

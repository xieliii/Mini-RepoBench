"""Greedy inference with fixed local weights. Only messages enter the model."""
from functools import lru_cache
from pathlib import Path

REPO = "mlx-community/Qwen2.5-7B-Instruct-4bit"
REVISION = "c26a38f6a37d0a51b4e9a1eb3026530fa35d9fed"
WEIGHTS_SHA256 = "86110f368236b53cf4c2336f991a85703b17bcc60bb75f292b4002ec0219f071"


def weights(download=False):
    from huggingface_hub import snapshot_download

    return Path(snapshot_download(
        REPO, revision=REVISION, local_files_only=not download,
        allow_patterns=["*.json", "*.txt", "*.safetensors"],
    ))


@lru_cache(maxsize=1)
def runtime():
    from mlx_lm import load

    return load(str(weights()), tokenizer_config={"trust_remote_code": False})


def encode(messages):
    _, tokenizer = runtime()
    rendered = tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
    return tokenizer.encode(rendered, add_special_tokens=False)


def count(messages):
    return len(encode(messages))


def decide(messages, max_tokens):
    from mlx_lm import stream_generate
    from mlx_lm.sample_utils import make_sampler

    model, tokenizer = runtime()
    parts = []
    for result in stream_generate(model, tokenizer, encode(messages),
                                  max_tokens=max_tokens, sampler=make_sampler(temp=0)):
        parts.append(result.text)
    return {"text": "".join(parts), "input_tokens": result.prompt_tokens,
            "output_tokens": result.generation_tokens}


def prepare():
    import hashlib

    try:
        directory = weights()
        if not (directory / "model.safetensors").is_file():
            raise FileNotFoundError(directory)
    except FileNotFoundError:
        directory = weights(download=True)
    with (directory / "model.safetensors").open("rb") as handle:
        if hashlib.file_digest(handle, "sha256").hexdigest() != WEIGHTS_SHA256:
            raise ValueError("Model weights do not match the locked SHA-256.")
    print(f"{REPO}@{REVISION} verified")


if __name__ == "__main__":
    prepare()

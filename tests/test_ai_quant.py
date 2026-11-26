"""Hugging Face links and the GGUF / safetensors file picker (S3): python3 -m pytest tests/test_ai_quant.py"""
import pytest

import ai_fixtures  # noqa: F401  (puts src/ on the path)

from quorate.modules._ai import hf, quant

GB = 1000 ** 3


def files(*items):
    return [{"path": p, "size": int(s * GB), "sha256": "a" * 64} for p, s in items]


QWEN = files(("Qwen3.6-35B-A3B-BF16.gguf", 69.4), ("Qwen3.6-35B-A3B-Q4_K_M.gguf", 20.5),
             ("Qwen3.6-35B-A3B-Q8_0.gguf", 36.9), ("mmproj-Qwen3.6-35B-A3B-Q8_0.gguf", 0.6),
             ("mtp-Qwen3.6-35B-A3B-Q4_0.gguf", 1.1), ("dflash-Qwen3.6-35B-A3B-Q8_0.gguf", 0.4), ("README.md", 0))
GPTOSS = files(("gpt-oss-120b-MXFP4.gguf", 63.4), ("eagle3-gpt-oss-120b-Q8_0.gguf", 0.85))
SPLIT = files(("Q8_0/Big-Q8_0-00001-of-00003.gguf", 40), ("Q8_0/Big-Q8_0-00002-of-00003.gguf", 40),
              ("Q8_0/Big-Q8_0-00003-of-00003.gguf", 20), ("Q4_K_M/Big-Q4_K_M-00001-of-00002.gguf", 30),
              ("Q4_K_M/Big-Q4_K_M-00002-of-00002.gguf", 28), ("UD-Q2_K_XL/Big-UD-Q2_K_XL.gguf", 25))


@pytest.mark.parametrize("name,q", [
    ("Qwen3.6-35B-A3B-Q4_K_M.gguf", "Q4_K_M"), ("gpt-oss-120b-MXFP4.gguf", "MXFP4"),
    ("qwen2.5-7b-instruct-q4_k_m.gguf", "Q4_K_M"), ("Q8_0/Big-Q8_0-00001-of-00003.gguf", "Q8_0"),
    ("Big-UD-Q2_K_XL.gguf", "Q2_K_XL"), ("model-IQ4_XS.gguf", "IQ4_XS"), ("Qwen3-Embedding-0.6B-f16.gguf", "F16"),
    ("Qwen3-1.7B-BF16.gguf", "BF16"), ("plain.gguf", None), ("gpt-oss-20b-mxfp4_moe.gguf", "MXFP4")])
def test_quantisation_from_file_names(name, q):
    assert quant.quant_of(name) == q


def test_helper_files_are_not_models():
    groups = quant.gguf_groups(QWEN)
    assert set(groups) == {"BF16", "Q4_K_M", "Q8_0"}
    assert quant.mmproj_for(QWEN)["path"] == "mmproj-Qwen3.6-35B-A3B-Q8_0.gguf"
    assert set(quant.gguf_groups(GPTOSS)) == {"MXFP4"}


def test_q4_k_m_is_the_default_and_better_ones_only_when_small_next_to_the_budget():
    assert quant.pick_gguf(QWEN, 104.4)["quant"] == "Q4_K_M"         # Q8_0 (42 GB) is not small next to 104 GB
    assert quant.pick_gguf(QWEN, 200)["quant"] == "Q8_0"              # ... but it is next to 200 GB
    small = files(("tiny-Q4_K_M.gguf", 2.5), ("tiny-Q6_K.gguf", 3.3), ("tiny-Q8_0.gguf", 4.3))
    assert quant.pick_gguf(small, 104)["quant"] == "Q8_0"
    assert quant.pick_gguf(small, 18)["quant"] == "Q6_K"
    assert quant.pick_gguf(small, 5)["quant"] == "Q4_K_M"


def test_mxfp4_first_for_gpt_oss():
    p = quant.pick_gguf(GPTOSS, 104.4)
    assert p["ok"] and p["quant"] == "MXFP4" and p["files"][0]["path"] == "gpt-oss-120b-MXFP4.gguf"
    assert not quant.pick_gguf(GPTOSS, 51)["ok"]


def test_too_big_says_how_much_it_needs():
    p = quant.pick_gguf(QWEN, 8)
    assert not p["ok"] and "needs about" in p["why"] and p["need_gb"] > 8


def test_the_link_can_name_a_quantisation():
    assert quant.pick_gguf(QWEN, 30, want="q8_0")["quant"] == "Q8_0"        # asked for: even if it does not fit
    assert not quant.pick_gguf(QWEN, 30, want="Q5_K_M")["ok"]


def test_split_files_stay_together():
    p = quant.pick_gguf(SPLIT, 104.4)
    assert p["quant"] == "Q4_K_M" and len(p["files"]) == 2 and p["size"] == 58 * GB
    assert quant.pick_gguf(SPLIT, 40)["quant"] == "Q2_K_XL"


def test_safetensors_pick_skips_copies():
    st = files(("model-00001-of-00002.safetensors", 4.8), ("model-00002-of-00002.safetensors", 4.2),
               ("original/model.safetensors", 13.8), ("metal/model.bin", 13), ("config.json", 0),
               ("tokenizer.json", 0.01), ("chat_template.jinja", 0), ("README.md", 0))
    p = quant.pick_safetensors(st, 30)
    assert [f["path"] for f in p["files"]] == ["model-00001-of-00002.safetensors",
                                                "model-00002-of-00002.safetensors", "chat_template.jinja",
                                                "config.json", "tokenizer.json"]
    assert not quant.pick_safetensors(st, 5)["ok"]


@pytest.mark.parametrize("link,repo,rev,path,q", [
    ("https://huggingface.co/ggml-org/gpt-oss-20b-GGUF", "ggml-org/gpt-oss-20b-GGUF", "main", None, None),
    ("huggingface.co/ggml-org/gpt-oss-20b-GGUF/tree/main", "ggml-org/gpt-oss-20b-GGUF", "main", None, None),
    ("https://huggingface.co/Qwen/Qwen3-Embedding-0.6B-GGUF/blob/main/Qwen3-Embedding-0.6B-Q8_0.gguf",
     "Qwen/Qwen3-Embedding-0.6B-GGUF", "main", "Qwen3-Embedding-0.6B-Q8_0.gguf", None),
    ("https://hf.co/a/b/resolve/0123abc/sub/x-Q4_K_M.gguf?download=true", "a/b", "0123abc", "sub/x-Q4_K_M.gguf", None),
    ("hf://ggml-org/Qwen3.6-35B-A3B-GGUF/Qwen3.6-35B-A3B-Q4_K_M.gguf", "ggml-org/Qwen3.6-35B-A3B-GGUF", "main",
     "Qwen3.6-35B-A3B-Q4_K_M.gguf", None),
    ("ggml-org/Qwen3.6-35B-A3B-GGUF:Q8_0", "ggml-org/Qwen3.6-35B-A3B-GGUF", "main", None, "Q8_0"),
    ("openai/gpt-oss-120b@b5c939de", "openai/gpt-oss-120b", "b5c939de", None, None),
])
def test_links(link, repo, rev, path, q):
    assert hf.parse_link(link) == {"repo": repo, "revision": rev, "path": path, "quant": q}


@pytest.mark.parametrize("bad", ["", "https://example.com/a/b", "https://huggingface.co/datasets/a/b", "justone",
                                 "hf://a/b/../../etc/passwd", "https://huggingface.co/a/b:Q4;rm"])
def test_bad_links(bad):
    with pytest.raises(hf.HfError):
        hf.parse_link(bad)


def test_model_names():
    assert quant.model_name("ggml-org/Qwen3.6-35B-A3B-GGUF") == "qwen3.6-35b-a3b"
    assert quant.model_name("openai/gpt-oss-120b") == "gpt-oss-120b"
    assert quant.model_name("x/My Model__v2") == "my-model__v2"

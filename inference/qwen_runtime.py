"""Optional pinned Qwen runtime and snapshot verification (no generation)."""
import hashlib
import importlib.metadata as metadata
import json
from pathlib import Path
import platform
import re
import subprocess
import sys
import urllib.request
import wire_plan as plan
import runner
REVISION = "5b7fa443bfe9ce691e9e3309eaef4355f251820d"
MODEL_ID = "Qwen/Qwen3.5-27B"
def file_digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(8*1024*1024), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_files(snapshot, original):
    snapshot = Path(snapshot)
    plan.require(snapshot.name == REVISION and snapshot.is_dir(), "wrong snapshot revision")
    expected = original["model_files_sha256"]
    actual = {str(p.relative_to(snapshot)) for p in snapshot.rglob("*") if p.is_file()}
    plan.require(actual == set(expected), "snapshot file set differs")
    for name, digest in expected.items():
        plan.require(file_digest(snapshot/name) == digest, "snapshot hash differs: " + name)


ORIGINAL_DRIVER = "580.159.04"


def driver_receipt(observed, cuda_build):
    """Allow only an equal or newer driver running the original cu130 build."""
    driver = observed.split(",",1)[0].strip()
    def numeric(version):
        plan.require(re.fullmatch(r"[0-9]+\.[0-9]+(?:\.[0-9]+)?", version) is not None,
                     "unrecognized NVIDIA driver version")
        parts=tuple(int(p) for p in version.split("."))
        return parts+(0,)*(3-len(parts))
    plan.require(numeric(driver)>=numeric(ORIGINAL_DRIVER),
                 "NVIDIA driver older than frozen baseline")
    plan.require(cuda_build=="13.0","pinned PyTorch CUDA build differs")
    return {"original_driver":ORIGINAL_DRIVER,"observed_driver":driver,
            "driver_changed":numeric(driver)!=numeric(ORIGINAL_DRIVER),
            "pytorch_cuda_build":cuda_build,
            "compatibility_policy":"equal-or-newer-driver; pinned cu130; CUDA exercise and smoke required"}


def check_runtime(snapshot, original):
    import torch
    from transformers import AutoTokenizer
    plan.require(platform.python_version()=="3.12.3", "Python runtime differs")
    plan.require(metadata.version("vllm")=="0.31.0" and torch.__version__=="2.13.0+cu130",
                 "pinned vLLM/PyTorch differs")
    plan.require(torch.cuda.is_available() and torch.cuda.device_count()==1, "one CUDA GPU required")
    gpu = torch.cuda.get_device_properties(0)
    plan.require("A100-SXM4-80GB" in gpu.name and gpu.total_memory >= 79*1024**3,
                 "original A100-SXM4-80GB required")
    observed = subprocess.check_output(["nvidia-smi", "--query-gpu=driver_version,name,memory.total",
                                      "--format=csv,noheader"],text=True).strip()
    driver = driver_receipt(observed,torch.version.cuda)
    freeze = subprocess.check_output([sys.executable,"-m","pip","freeze"],text=True)
    historical = {s.split("==",1)[0].lower():s.split("==",1)[1] for s in (plan.ROOT/"inference/qwen-requirements.txt").read_text().splitlines() if "==" in s and not s.startswith("#")}
    installed = {s.split("==",1)[0].lower():s.split("==",1)[1] for s in freeze.splitlines() if "==" in s and not s.startswith("#")}
    changed = sorted(k for k,v in historical.items() if installed.get(k)!=v)
    plan.require(not changed, "pinned dependency drift: "+", ".join(changed))
    verify_files(snapshot, original)
    x = torch.ones(1,device="cuda"); torch.cuda.synchronize(); del x
    tokenizer = AutoTokenizer.from_pretrained(str(snapshot),local_files_only=True)
    return tokenizer, {"snapshot_revision":REVISION,"weight_and_tokenizer_files_verified":len(original["model_files_sha256"]),
                        "python":platform.python_version(),"vllm":metadata.version("vllm"),
                        "torch":torch.__version__,"gpu":observed,"driver":driver,
                        "pip_freeze_sha256":plan.sha(freeze.encode())}


def server_command(snapshot):
    executable = str(Path(sys.executable).with_name("vllm"))
    return [executable,"serve",str(snapshot),"--tokenizer",str(snapshot),"--served-model-name",MODEL_ID,
            "--dtype","bfloat16","--tensor-parallel-size","1","--host","127.0.0.1","--port","8080",
            "--max-model-len","8192","--max-num-seqs","1","--max-num-batched-tokens","2048",
            "--gpu-memory-utilization","0.90","--no-enable-prefix-caching","--language-model-only",
            "--default-chat-template-kwargs",'{"enable_thinking":false}']


def check_context(tokenizer, body):
    tokens = tokenizer.apply_chat_template(body["messages"],tokenize=True,add_generation_prompt=True,
                                           enable_thinking=False)
    if hasattr(tokens,"keys"): tokens=tokens["input_ids"]
    plan.require(isinstance(tokens,list) and all(isinstance(t,int) for t in tokens), "invalid token count")
    plan.require(len(tokens)+body["max_tokens"]<=8192, "request exceeds pinned context")


def get_server_model():
    with urllib.request.build_opener(runner.NoRedirect()).open("http://127.0.0.1:8080/v1/models",timeout=5) as response:
        doc=json.load(response)
    plan.require([m["id"] for m in doc["data"]]==[MODEL_ID],"Qwen served model differs")



def verify(snapshot):
    original = json.loads((plan.ROOT/"evidence/holdout-model-settings.json").read_text())["qwen"]["request_settings"]
    return check_runtime(snapshot,original)
if __name__ == "__main__":
    import argparse
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--snapshot",type=Path,required=True)
    a=p.parse_args()
    _, receipt=verify(a.snapshot)
    print(json.dumps(receipt,sort_keys=True,indent=2))

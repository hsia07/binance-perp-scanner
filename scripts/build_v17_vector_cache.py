#!/usr/bin/env python3
"""Build and verify the immutable, file-backed v17 factor transform matrix."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from v17_usdt_environment import VECTOR_CACHE_DIRECTORY, V17USDTEnv


def sha256(path: Path, block: int = 8 * 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(block):
            digest.update(chunk)
    return digest.hexdigest()


def environment(data_root: Path) -> V17USDTEnv:
    return V17USDTEnv(
        "research_specs/universal_factor_zoo_v15_prereg_v1.json",
        "research_specs/universal_factor_zoo_v15_engine_implementation_v1.json",
        data_root, "research_specs/v15_input_lock_v1/environment_audit_summary.json",
        "research_specs/v17_v15_adapter_authorized_v1.json",
        "research_specs/v17_input_manifest_v1.json")


def build(data_root: Path) -> dict:
    target = data_root / VECTOR_CACHE_DIRECTORY
    target.mkdir(parents=True, exist_ok=True)
    manifest_path, final_matrix = target / "manifest.json", target / "vectors.npy"
    if manifest_path.exists() or final_matrix.exists():
        raise FileExistsError("vector cache already exists; never overwrite locked derived data")
    env = environment(data_root)
    templates = list(env.unary) + [
        f"N|{i}" for i in range(int(env.spec["template_semantics"]
                                    ["synthetic_noise_controls"]["count"]))]
    temporary = target / "vectors.incomplete.npy"
    matrix = np.lib.format.open_memmap(temporary, mode="w+", dtype=np.float32,
                                       shape=(len(templates), env.n))
    for index, template in enumerate(templates):
        matrix[index] = env.vec(template)
        if (index + 1) % 25 == 0 or index + 1 == len(templates):
            matrix.flush()
            print(json.dumps({"built": index + 1, "total": len(templates)}), flush=True)
    del matrix
    os.replace(temporary, final_matrix)
    manifest = {"schema": 1, "rows": env.n, "dtype": "float32",
                "templates": templates, "matrix_file": final_matrix.name,
                "matrix_sha256": sha256(final_matrix),
                "input_manifest_sha256": sha256(Path("research_specs/v17_input_manifest_v1.json"))}
    temporary_manifest = target / "manifest.incomplete.json"
    temporary_manifest.write_bytes((json.dumps(manifest, indent=2) + "\n").encode())
    os.replace(temporary_manifest, manifest_path)
    return manifest


def verify(data_root: Path, expected_manifest_sha256: str | None = None) -> dict:
    target = data_root / VECTOR_CACHE_DIRECTORY
    manifest_path = target / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if expected_manifest_sha256 and sha256(manifest_path) != expected_manifest_sha256:
        raise ValueError("vector cache manifest hash mismatch")
    matrix_path = target / manifest["matrix_file"]
    if sha256(matrix_path) != manifest["matrix_sha256"]:
        raise ValueError("vector cache matrix hash mismatch")
    matrix = np.load(matrix_path, mmap_mode="r")
    if matrix.dtype != np.float32 or matrix.shape != (len(manifest["templates"]), manifest["rows"]):
        raise ValueError("vector cache matrix metadata mismatch")
    return {"status": "PASS", "manifest_sha256": sha256(manifest_path),
            "matrix_sha256": manifest["matrix_sha256"], "shape": list(matrix.shape)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--expected-manifest-sha256")
    args = parser.parse_args()
    result = verify(args.data_root, args.expected_manifest_sha256) if args.verify else build(args.data_root)
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()

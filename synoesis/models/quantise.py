"""Light copy of an exported mDeBERTa model, close to the original in accuracy.

The published int8 files round the whole vocabulary table with one scale, and lose the
difference between "neutral" and "contradiction". Here each word vector keeps its own scale,
and the weights are stored on 8 bits by blocks of 32.

The weights go to a file beside the graph: the system maps it instead of copying it.
Building needs `onnx` and `onnx-ir`, and PyTorch for the injection model; running does not.

    python -m synoesis.ops models
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import onnx
from onnx import TensorProto, helper, numpy_helper
from onnxruntime.quantization.matmul_nbits_quantizer import MatMulNBitsQuantizer


def shrink_vocabulary(model: onnx.ModelProto, smallest: int = 100_000) -> int:
    """Replace the word table by int8 rows with one scale each."""
    graph = model.graph
    tables = {t.name: t for t in graph.initializer if len(t.dims) == 2 and t.dims[0] > smallest}
    done = 0
    for index, node in enumerate(list(graph.node)):
        if node.op_type != "Gather" or node.input[0] not in tables:
            continue
        table = tables.pop(node.input[0])
        values = numpy_helper.to_array(table).astype(np.float32)
        scale = np.maximum(np.abs(values).max(axis=1, keepdims=True), 1e-9) / 127
        rows = np.round(values / scale).astype(np.int8)
        name, ids, out = table.name, node.input[1], node.output[0]
        graph.initializer.remove(table)
        graph.initializer.extend(
            [
                numpy_helper.from_array(rows, f"{name}_int8"),
                numpy_helper.from_array(scale.astype(np.float32), f"{name}_scale"),
            ]
        )
        graph.node.remove(node)
        steps = [
            helper.make_node("Gather", [f"{name}_int8", ids], [f"{out}_q"]),
            helper.make_node("Cast", [f"{out}_q"], [f"{out}_f"], to=TensorProto.FLOAT),
            helper.make_node("Gather", [f"{name}_scale", ids], [f"{out}_s"]),
            helper.make_node("Mul", [f"{out}_f", f"{out}_s"], [out]),
        ]
        for offset, step in enumerate(steps):
            step.name = f"{out}_row_int8_{offset}"
            graph.node.insert(index + offset, step)
        done += 1
    return done


def save(model: onnx.ModelProto, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    data = target.with_suffix(".data")
    for old in (target, data):
        old.unlink(missing_ok=True)
    onnx.save(
        model, str(target), save_as_external_data=True, all_tensors_to_one_file=True,
        location=data.name, size_threshold=1024,
    )  # fmt: skip


def shrink(source: Path, target: Path) -> None:
    model = onnx.load(str(source))
    shrink_vocabulary(model)
    quantizer = MatMulNBitsQuantizer(
        model, bits=8, block_size=32, is_symmetric=True, accuracy_level=4
    )
    quantizer.process()
    save(quantizer.model.model, target)


def export_guard(repo: str, target: Path) -> None:
    """The injection model is only published for PyTorch, under a licence to accept."""
    import torch
    from transformers import AutoModelForSequenceClassification

    model = AutoModelForSequenceClassification.from_pretrained(repo, attn_implementation="eager")
    model.eval().config.return_dict = False
    sample = torch.ones(2, 16, dtype=torch.long)
    axes = {0: "batch", 1: "length"}
    target.parent.mkdir(parents=True, exist_ok=True)
    torch.onnx.export(
        model, (sample, sample), str(target), input_names=["input_ids", "attention_mask"],
        output_names=["logits"], dynamic_axes={"input_ids": axes, "attention_mask": axes},
        opset_version=17, dynamo=False,
    )  # fmt: skip


def build(folder: Path, work: Path, only: list[str] | None = None) -> dict[str, int]:
    """Make the light copies that are missing. Returns their size in MB."""
    from huggingface_hub import hf_hub_download

    from synoesis.models.engine import SPECS

    sizes = {}
    for name, spec in SPECS.items():
        target = folder / spec.file
        if only is not None and name not in only:
            continue
        if not target.exists():
            source = work / name / "onnx" / "model.onnx"
            if name == "guard":
                export_guard(spec.repo, source)
            else:
                wanted = spec.fallback if name == "rerank" else "onnx/model.onnx"
                source = Path(hf_hub_download(spec.repo, wanted, local_dir=str(work / name)))
            if name == "rerank":  # already light: only its weights are set apart
                save(onnx.load(str(source)), target)
            else:
                shrink(source, target)
        data = target.with_suffix(".data")
        sizes[name] = sum(f.stat().st_size for f in (target, data) if f.exists()) // 10**6
    return sizes

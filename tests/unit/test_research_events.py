"""Error classes and fingerprints (m32 §4.15.2): at least two real samples per class."""

import pytest

from mantle.research.events import classify, fingerprint, normalise

SAMPLES = [
    (
        "oom",
        {
            "exc_type": "torch.cuda.OutOfMemoryError",
            "message": "CUDA out of memory. Tried to allocate 2.00 GiB",
        },
    ),
    (
        "oom",
        {
            "exc_type": "RuntimeError",
            "message": "CUDA out of memory. Tried to allocate 512.00 MiB (GPU 0)",
        },
    ),
    ("oom", {"exit_code": 137, "kernel_oom": True}),
    (
        "nccl",
        {
            "exc_type": "RuntimeError",
            "message": "NCCL error in: ProcessGroupNCCL.cpp:1191, unhandled system error",
        },
    ),
    (
        "nccl",
        {
            "exc_type": "torch.distributed.DistBackendError",
            "message": "NCCL communicator was aborted on rank 1",
        },
    ),
    (
        "cuda_driver",
        {
            "exc_type": "RuntimeError",
            "message": "CUDA error: an illegal memory access was encountered",
        },
    ),
    (
        "cuda_driver",
        {"exc_type": "RuntimeError", "message": "CUDA error: device-side assert triggered"},
    ),
    ("disk_full", {"exc_type": "OSError", "message": "[Errno 28] No space left on device"}),
    ("disk_full", {"exc_type": "OSError", "message": "[Errno 122] Disk quota exceeded"}),
    (
        "file_not_found",
        {
            "exc_type": "FileNotFoundError",
            "message": "[Errno 2] No such file or directory: 'data/x.pt'",
        },
    ),
    ("file_not_found", {"exc_type": "builtins.FileNotFoundError", "message": "ckpt missing"}),
    (
        "data_error",
        {"exc_type": "RuntimeError", "message": "DataLoader worker (pid 1234) is killed by signal"},
    ),
    (
        "data_error",
        {"exc_type": "ValueError", "message": "Caught ValueError in DataLoader worker process 0."},
    ),
    ("nonfinite", {"exc_type": "RuntimeError", "message": "loss is nan at step 120"}),
    (
        "nonfinite",
        {
            "exc_type": "FloatingPointError",
            "message": "Function 'LogBackward0' returned non-finite values",
        },
    ),
    ("killed", {"signal": "SIGTERM"}),
    ("killed", {"exit_code": 137}),
    ("user_code", {"exc_type": "KeyError", "message": "'edge_feat'"}),
    (
        "user_code",
        {"exc_type": "AttributeError", "message": "'NoneType' object has no attribute 'shape'"},
    ),
    ("unknown", {}),
    ("unknown", {"exit_code": 1}),
]


@pytest.mark.parametrize(("expected", "kwargs"), SAMPLES)
def test_classify(expected: str, kwargs: dict[str, object]) -> None:
    assert classify(**kwargs) == expected  # type: ignore[arg-type]


def test_fingerprint_ignores_numbers_paths_and_outer_frames() -> None:
    a = fingerprint(
        "user_code",
        "KeyError",
        "bad key 12 at /home/alice/x",
        ["a.py:main", "m.py:fwd", "l.py:edge"],
    )
    b = fingerprint(
        "user_code", "KeyError", "bad key 99 at /home/bob/x", ["b.py:run", "m.py:fwd", "l.py:edge"]
    )
    assert a == b and len(a) == 12
    assert a != fingerprint("user_code", "KeyError", "bad key 12", ["m.py:fwd", "l.py:other"])


def test_normalise_first_line_only() -> None:
    assert normalise("x 0xdeadbeef 3.5\nsecond") == "x <n> <n>"

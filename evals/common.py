import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(l) for l in path.read_text().splitlines() if l.strip()]


def fresh_runtime(tmp: Path, backend=None):
    from exhale.runtime import Runtime
    kwargs = {"audit_path": tmp / "audit.jsonl"}
    if backend is not None:
        kwargs["backend"] = backend
    return Runtime(**kwargs)

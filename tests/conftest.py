import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


@pytest.fixture
def rt(tmp_path):
    from exhale.llm import OfflineBackend
    from exhale.runtime import Runtime
    return Runtime(backend=OfflineBackend(), audit_path=tmp_path / "audit.jsonl")


@pytest.fixture
def demo_note():
    return (ROOT / "data/synthetic/voice_note_demo.txt").read_text()

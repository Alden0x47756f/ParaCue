"""Install only the MIT Py-Feat 2.1.5 multitask runtime from a pinned wheel.

No pandas, plotting, torchcodec or network-backed Detector initialization is needed.
Keep the model architecture, preprocessing and inference implementation unchanged.
"""

import ast
import hashlib
import sys
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
URL = "https://files.pythonhosted.org/packages/cc/73/a62ed9f297df42ce60c5b3795a7ad252d23c562a8b2b959afa2a4852808e/py_feat-2.1.5-py2.py3-none-any.whl"
HASH = "f05efd61bb5824b6ce16a4dce17d3e6b698901be159310f697d81693b9d1f385"


def constant(text, name):
    for node in ast.parse(text).body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            target = node.targets[0] if isinstance(node, ast.Assign) else node.target
            if getattr(target, "id", "") == name:
                return f"{name} = {ast.literal_eval(node.value)!r}\n"
    raise KeyError(name)


def vendor(path):
    assert hashlib.sha256(path.read_bytes()).hexdigest() == HASH, (
        "Py-Feat package checksum mismatch"
    )
    out = ROOT / "engine/vendor/feat"
    for sub in ["utils", "multitask"]:
        (out / sub).mkdir(parents=True, exist_ok=True)
    with ZipFile(path) as z:
        for filename in [
            "__init__.py",
            "inference.py",
            "model_v2.py",
            "heads_v3.py",
            "heads_v26.py",
        ]:
            (out / "multitask" / filename).write_bytes(
                z.read("feat/multitask/" + filename)
            )
        (out / "LICENSE").write_bytes(
            z.read("py_feat-2.1.5.dist-info/licenses/LICENSE")
        )
        (out / "__init__.py").write_text('__version__ = "2.1.5"\n', encoding="utf8")
        for filename, name in [
            ("__init__.py", "MP_BLENDSHAPE_NAMES"),
            ("blendshape_to_au.py", "DLIB68_FROM_MP478"),
        ]:
            (out / "utils" / filename).write_text(
                constant(z.read("feat/utils/" + filename), name), encoding="utf8"
            )


if __name__ == "__main__":
    vendor(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / ".dev/feat.zip")

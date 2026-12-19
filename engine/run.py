"""Portable entry point. Resolve bundled files from this script, never from the user's cwd."""
from pathlib import Path
import os
import sys

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
os.environ["EMOTIONSCOPE_ROOT"]=str(ROOT)
sys.path[:0]=[str(HERE/"src"),str(HERE/"vendor")]
if os.name=="nt":
    binaries=[ROOT/"runtime/python/Lib/site-packages/pywin32_system32",
        ROOT/"runtime/python/Lib/site-packages/onnxruntime/capi",ROOT/"runtime/python"]
    _dll=[os.add_dll_directory(str(p)) for p in binaries if p.exists()]
    if (ROOT/"runtime/python").is_dir():
        sys.path.extend(str(ROOT/"runtime/python/Lib/site-packages"/name) for name in ("win32","win32/lib","Pythonwin"))

from emotionscope.settings import runtime_env
runtime_env()
if __name__=="__main__":
    if sys.argv[1:2]!=["fetch-worker"]:
        from emotionscope.local_only import install
        install()
    if len(sys.argv)>1 and sys.argv[1]=="serve":
        from emotionscope.daemon import serve
        serve()
    elif len(sys.argv)>1 and sys.argv[1]=="fetch-worker":
        from emotionscope.sources.web import worker
        worker()
    else:
        from emotionscope.cli import main
        sys.exit(main())

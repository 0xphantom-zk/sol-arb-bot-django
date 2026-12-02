import importlib
import pkgutil
from pathlib import Path
from .base import DEX_REGISTRY

for _, mod, _ in pkgutil.iter_modules([str(Path(__file__).resolve().parent)]):
    if mod != "base":
        importlib.import_module(f"{__name__}.{mod}")

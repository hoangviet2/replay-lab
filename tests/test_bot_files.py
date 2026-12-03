import ast
import importlib.util
from pathlib import Path

import pytest
from nautilus_trader.model.identifiers import InstrumentId

ROOT = Path(__file__).resolve().parent.parent
BOT_FILES = [
    ROOT / "templates" / "bot_template.py",
    ROOT / "example_bots" / "momentum.py",
]
ALLOWED_IMPORTS = {
    "math",
    "statistics",
    "collections",
    "dataclasses",
    "datetime",
    "decimal",
    "numpy",
    "pandas",
    "nautilus_trader",
}


@pytest.mark.parametrize("path", BOT_FILES, ids=lambda p: p.name)
def test_bot_file_rules(path: Path) -> None:
    tree = ast.parse(path.read_text())
    classes = [n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)]
    bases = {c.name: [ast.unparse(b) for b in c.bases] for c in classes}
    assert [c.name for c in classes].count("BotStrategy") == 1
    assert [c.name for c in classes].count("BotConfig") == 1
    assert bases["BotStrategy"] == ["Strategy"]
    assert bases["BotConfig"] == ["StrategyConfig"]

    modules = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            # Relative imports (module None or level > 0) are not allowed.
            modules.append("." * node.level + (node.module or ""))
    disallowed = {m for m in modules if m.split(".")[0] not in ALLOWED_IMPORTS}
    assert not disallowed


@pytest.mark.parametrize("path", BOT_FILES, ids=lambda p: p.name)
def test_bot_file_constructs(path: Path) -> None:
    spec = importlib.util.spec_from_file_location(f"bot_{path.stem}", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    config = module.BotConfig(instrument_id=InstrumentId.from_str("BTCUSDT.SIM"))
    module.BotStrategy(config)

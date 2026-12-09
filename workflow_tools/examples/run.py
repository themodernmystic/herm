from pathlib import Path

from herm_workflows.cli import main

root = Path(__file__).resolve().parent
if __name__ == "__main__":
    raise SystemExit(main(root, root / "catalog.json"))

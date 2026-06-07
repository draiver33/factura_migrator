import sys
from pathlib import Path

# Agregar la raíz del proyecto al sys.path para permitir importaciones correctas
project_root = str(Path(__file__).parent.parent.parent)
if project_root not in sys.path:
    sys.path.insert(0, project_root)

from main import run_migration

if __name__ == "__main__":
    run_migration()
from src.utils.db import get_source_engine, get_target_engine
from rich.console import Console
from sqlalchemy import text

console = Console()

def test_connections():
    console.print("[bold green]=== Probando conexión Origen (MySQL) ===[/]")
    try:
        engine = get_source_engine()
        with engine.connect() as conn:
            version = conn.execute(text("SELECT VERSION()")).scalar()
            console.print(f"Origen OK -> {version}")
    except Exception as e:
        console.print(f"[bold red]Error Origen: {str(e)}[/]")

    console.print("\n[bold green]=== Probando conexión Destino ===[/]")
    try:
        engine = get_target_engine()
        with engine.connect() as conn:
            version = conn.execute(text("SELECT VERSION()")).scalar()
            console.print(f"Destino OK -> {version}")
    except Exception as e:
        console.print(f"[bold red]Error Destino: {str(e)}[/]")

if __name__ == "__main__":
    test_connections()
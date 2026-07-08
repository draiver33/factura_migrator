from config.settings import settings
from src.utils.db import get_source_engine, get_target_engine
from src.utils.validator import validar_tablas_destino
from src.extractors.ps_to_ad import migrar_facturas as ps_to_ad_migrar
from src.extractors.ad_to_ps import migrar_facturas as ad_to_ps_migrar
from src.utils.version import __version__
from rich.console import Console
from rich.prompt import Prompt
from sqlalchemy import text

console = Console()

def run_migration():
    # 1. Mostrar título dinámico según la configuración del sistema
    origen = settings.SISTEMA_ORIGEN
    destino = settings.SISTEMA_DESTINO
    
    console.print(f"\n[bold yellow]=======================================================[/]")
    console.print(f"[bold green]   Migrar datos de {origen} a {destino} v{__version__}[/]")
    console.print(f"[bold yellow]=======================================================[/]\n")
    
    # 2. Validar que la configuración esté cargada
    if not settings.SOURCE_DB.get("host") or not settings.TARGET_DB.get("host"):
        console.print("[bold red]Error: No se pudo cargar la configuración del archivo .env.[/]")
        console.print("[bold yellow]Por favor, verifique lo siguiente en la carpeta del equipo donde ejecuta el migrador:[/]")
        console.print("  1. Asegúrese de que exista un archivo llamado exactamente [bold].env[/] (debe llamarse así, sin extensión .txt ni nombres adicionales).")
        console.print("  2. Si tiene archivos como [bold].env fulltime[/] o [bold].env mlplas[/] en esa carpeta, [bold]cópielo o renómbrelo como .env[/].")
        console.print("  3. Abra el archivo [bold].env[/] y asegúrese de que variables como [bold]SOURCE_HOST[/] y [bold]TARGET_HOST[/] estén definidas con las direcciones de sus servidores MySQL (ej: localhost, 127.0.0.1 o la IP correspondiente).")
        return

    # 3. Probar conexiones
    console.print("[bold cyan]Probando conexiones a las bases de datos...[/]")

    try:
        source_engine = get_source_engine()
        with source_engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        console.print("[green]Conexión Origen OK.[/]")
    except Exception as e:
        console.print(f"[bold red]Error en conexión Origen: {e}[/]")
        return
        
    try:
        target_engine = get_target_engine()
        with target_engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        console.print("[green]Conexión Destino OK.[/]")
    except Exception as e:
        console.print(f"[bold red]Error en conexión Destino: {e}[/]")
        return

    # 3. Validar existencia de esquemas/tablas en destino sin modificarlas
    console.print("\n[bold cyan]Validando tablas requeridas en el destino...[/]")
    try:
        validar_tablas_destino(target_engine, destino)
        console.print("[green]Todas las tablas requeridas existen en la base de datos de destino.[/]\n")
    except Exception as e:
        console.print(f"[bold red]{e}[/]")
        return

    # 4. Derivar al motor de migración correspondiente
    if origen.strip().upper() == "PSKLOUD" and destino.strip().upper() == "ADAPTAPRO":
        while True:
            console.print("\n[bold yellow]=== Menú de Migración (PSKLOUD a AdaptaPro) ===[/]")
            console.print("  [bold green]1-[/] Migración automática")
            console.print("  [bold green]2-[/] Migrar Facturas")
            if settings.MigMaeDes:
                console.print("  [bold green]3-[/] Migrar desde Adaptapro Maestros")
            else:
                console.print("  [dim]3- Migrar desde Adaptapro Maestros (Deshabilitado en .env)[/]")
            console.print("  [bold red]4-[/] Salir")
            
            opcion = Prompt.ask("\nSeleccione una opción", choices=["1", "2", "3", "4"], default="1")
            
            if opcion == "1":
                ps_to_ad_migrar(auto=True)
            elif opcion == "2":
                ps_to_ad_migrar(auto=False)
            elif opcion == "3":
                if not settings.MigMaeDes:
                    console.print("[bold red]Opción deshabilitada. Defina MigMaeDes=true en el archivo .env para habilitarla.[/]")
                    continue
                
                # Migrar maestros desde destino (AdaptaPro) a origen (PSKLOUD)
                from src.extractors.ps_to_ad import migrar_maestros_desde_adaptapro
                migrar_maestros_desde_adaptapro(source_engine, target_engine)
            elif opcion == "4":
                console.print("[yellow]Saliendo del migrador...[/]")
                break
    elif origen.strip().upper() == "ADAPTAPRO" and destino.strip().upper() == "PSKLOUD":
        while True:
            console.print("\n[bold yellow]=== Menú de Migración (AdaptaPro a PSKLOUD) ===[/]")
            console.print("  [bold green]1-[/] Migración automática")
            console.print("  [bold green]2-[/] Migrar Facturas")
            console.print("  [bold red]3-[/] Salir")
            
            opcion = Prompt.ask("\nSeleccione una opción", choices=["1", "2", "3"], default="1")
            
            if opcion == "1":
                ad_to_ps_migrar(auto=True)
            elif opcion == "2":
                ad_to_ps_migrar(auto=False)
            elif opcion == "3":
                console.print("[yellow]Saliendo del migrador...[/]")
                break
    else:
        console.print(f"[bold red]Configuración de migración no soportada o inválida: {origen} -> {destino}[/]")

if __name__ == "__main__":
    run_migration()
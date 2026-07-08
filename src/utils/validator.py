from sqlalchemy import inspect

def validar_tablas_destino(engine, target_system):
    """
    Verifica si todas las tablas requeridas para el sistema de destino existen en la base de datos.
    Si falta alguna tabla, levanta un RuntimeError detallando las tablas faltantes.
    """
    inspector = inspect(engine)
    # Convertimos los nombres a minúsculas para una comparación robusta e insensible a mayúsculas/minúsculas
    existing_tables = {t.lower() for t in inspector.get_table_names()}
    
    if target_system.strip().upper() == "ADAPTAPRO":
        required_tables = [
            "dpclientes", 
            "dpvendedor", 
            "dpgru", 
            "dpinv", 
            "dpinvmed", 
            "dpprecios", 
            "dpdoccli", 
            "dpmovinv",
            "dpdocclicta"
        ]
        from config.settings import settings
        if settings.MIGRATE_RETENCIONES_IVA_VENTAS:
            required_tables.append("dpdocclirti")
        if settings.MIGRATE_RETENCIONES_ISLR_VENTAS:
            required_tables.append("dpdoccliislr")
    elif target_system.strip().upper() == "PSKLOUD":
        required_tables = [
            "cliempre", 
            "articulo", 
            "operti", 
            "opermv", 
            "listvend", 
            "grupos"
        ]
    else:
        raise ValueError(f"Sistema de destino '{target_system}' no es soportado. Use 'PSKLOUD' o 'Adaptapro'.")
        
    missing = [t for t in required_tables if t.lower() not in existing_tables]
    if missing:
        raise RuntimeError(
            f"Error de validación: Faltan las siguientes tablas ('archivos maestros') en la base de datos destino ({target_system}):\n"
            f"  -> {', '.join(missing)}\n"
            f"Por favor, asegúrese de que las tablas existan en la base de datos antes de continuar."
        )

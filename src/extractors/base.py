import os
from datetime import datetime
from pathlib import Path
import pandas as pd
from rich.console import Console

from sqlalchemy import text

console = Console()
LOG_FILE_PATH = None

def inicializar_log():
    global LOG_FILE_PATH
    if LOG_FILE_PATH is not None:
        return
    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    logs_dir = Path("logs")
    logs_dir.mkdir(exist_ok=True)
    LOG_FILE_PATH = logs_dir / f"migracion_{timestamp}.log"
    with open(LOG_FILE_PATH, "w", encoding="utf-8") as f:
        f.write(f"=== INICIO DE MIGRACIÓN: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} ===\n")

def escribir_log(mensaje, mostrar_pantalla=True):
    global LOG_FILE_PATH
    if LOG_FILE_PATH is None:
        inicializar_log()
    
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    log_entry = f"[{timestamp}] {mensaje}"
    
    try:
        with open(LOG_FILE_PATH, "a", encoding="utf-8") as f:
            f.write(log_entry + "\n")
    except Exception as e:
        console.print(f"[bold red]Error al escribir en el archivo de log: {e}[/]")
        
    if mostrar_pantalla:
        console.print(f"[dim]{log_entry}[/]")

def safe_date_conversion(series):
    """Convierte una serie a objetos date, manejando valores inválidos como '0000-00-00'."""
    series = series.apply(lambda x: x.decode('utf-8', errors='ignore') if isinstance(x, bytes) else x)
    series = series.replace('0000-00-00', None)
    converted = pd.to_datetime(series, errors='coerce')
    return converted.apply(lambda x: x.date() if pd.notna(x) else None)

def safe_datetime_conversion(series):
    """Convierte una serie a objetos datetime, manejando valores inválidos como '0000-00-00 00:00:00'."""
    series = series.apply(lambda x: x.decode('utf-8', errors='ignore') if isinstance(x, bytes) else x)
    series = series.replace('0000-00-00 00:00:00', None)
    series = series.replace('0000-00-00', None)
    converted = pd.to_datetime(series, errors='coerce')
    return converted.apply(lambda x: x if pd.notna(x) else None)

def obtener_columnas_y_tipos(engine, table_name):
    """
    Retorna (nombre_real_tabla, dict_de_columna_a_tipo_en_mayusculas)
    """
    try:
        with engine.connect() as conn:
            # Primero obtener el nombre real de la tabla (por case-sensitivity en MySQL Linux)
            res_tables = conn.execute(text("SHOW TABLES"))
            src_tables = []
            for row in res_tables:
                t_name = row[0]
                if isinstance(t_name, bytes):
                    t_name = t_name.decode('utf-8', errors='ignore')
                src_tables.append(t_name)
                
            real_name = next((t for t in src_tables if t.lower() == table_name.lower()), None)
            if not real_name:
                return None, {}
                
            res_cols = conn.execute(text(f"SHOW COLUMNS FROM `{real_name}`"))
            col_types = {}
            for row in res_cols:
                col_name = row[0]
                col_type = row[1]
                if isinstance(col_name, bytes):
                    col_name = col_name.decode('utf-8', errors='ignore')
                if isinstance(col_type, bytes):
                    col_type = col_type.decode('utf-8', errors='ignore')
                col_types[col_name.upper()] = col_type.upper()
            return real_name, col_types
    except Exception as e:
        escribir_log(f"[ERROR] Error al obtener columnas y tipos de {table_name}: {e}")
        return None, {}

def sanitizar_valores_dict(d, types_dict):
    sanitized = {}
    for col, val in d.items():
        if col not in types_dict:
            continue
        
        col_type = types_dict[col].lower()
        
        # Si es nulo o vacío
        if pd.isna(val) or val is None:
            if 'date' in col_type or 'time' in col_type:
                sanitized[col] = None
            elif 'char' in col_type or 'text' in col_type:
                sanitized[col] = ''
            elif 'int' in col_type or 'decimal' in col_type or 'float' in col_type or 'double' in col_type or 'numeric' in col_type:
                sanitized[col] = 0 if 'int' in col_type else 0.0
            else:
                sanitized[col] = ''
        else:
            # Asegurar tipo correcto
            if 'int' in col_type:
                try:
                    sanitized[col] = int(float(val))
                except:
                    sanitized[col] = 0
            elif 'decimal' in col_type or 'float' in col_type or 'double' in col_type or 'numeric' in col_type:
                try:
                    sanitized[col] = float(val)
                except:
                    sanitized[col] = 0.0
            elif 'char' in col_type or 'text' in col_type:
                if isinstance(val, bytes):
                    val = val.decode('utf-8', errors='ignore')
                sanitized[col] = str(val).strip()
            else:
                sanitized[col] = val
                
    return sanitized

def aplicar_valores_por_defecto(table_name, data_dict):
    """
    Busca variables en os.environ con el prefijo DEFAULT_<tabla>_<campo> (insensible a mayúsculas/minúsculas)
    y reemplaza o agrega el valor en data_dict, omitiendo el valor original de AdaptaPro.
    """
    prefix = f"DEFAULT_{table_name.upper()}_"
    for env_key, env_val in os.environ.items():
        env_key_upper = env_key.upper()
        if env_key_upper.startswith(prefix):
            field_name = env_key_upper[len(prefix):].lower()
            # Encontrar el campo en el data_dict (de manera insensible a mayúsculas/minúsculas)
            matched_key = None
            for key in data_dict.keys():
                if key.lower() == field_name:
                    matched_key = key
                    break
            
            if matched_key:
                orig_val = data_dict[matched_key]
                if isinstance(orig_val, float):
                    try:
                        data_dict[matched_key] = float(env_val)
                    except ValueError:
                        data_dict[matched_key] = env_val
                elif isinstance(orig_val, int) and not isinstance(orig_val, bool):
                    try:
                        data_dict[matched_key] = int(env_val)
                    except ValueError:
                        data_dict[matched_key] = env_val
                elif isinstance(orig_val, bool):
                    data_dict[matched_key] = env_val.strip().lower() in ('true', '1', 's', 'yes')
                else:
                    data_dict[matched_key] = env_val
                escribir_log(f"[DEFECTO] Campo {table_name}.{matched_key} sobreescrito desde .env con: {data_dict[matched_key]}", mostrar_pantalla=False)
            else:
                data_dict[field_name] = env_val
                escribir_log(f"[DEFECTO] Campo nuevo {table_name}.{field_name} agregado desde .env con: {env_val}", mostrar_pantalla=False)
                
    return data_dict


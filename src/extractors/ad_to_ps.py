import os
from datetime import datetime
from pathlib import Path
from sqlalchemy import text
import pandas as pd
from rich.prompt import Prompt
from src.utils.db import get_source_engine, get_target_engine
from config.settings import settings
from src.extractors.base import console, escribir_log, safe_date_conversion, safe_datetime_conversion, obtener_columnas_y_tipos, sanitizar_valores_dict, aplicar_valores_por_defecto

SISTEMA_ORIGEN = "Adaptapro"
SISTEMA_DESTINO = "PSKLOUD"

def generar_idvalidacion(emision, documento):
    """
    Genera un idvalidacion único para cada registro en operti de PSKLOUD.
    Sigue el formato: [Year-1980][1-char-hex][MIDDLE][2-char-hex][SUFFIX]
    El valor variable se obtiene de forma determinista usando el hash del documento.
    """
    if isinstance(emision, bytes):
        emision = emision.decode('utf-8', errors='ignore')
    try:
        emision_date = pd.to_datetime(emision)
        year = emision_date.year
    except Exception:
        year = datetime.now().year
        
    year_part = str(max(0, year - 1980)).zfill(2)
    
    import hashlib
    h = hashlib.md5(str(documento).encode('utf-8')).hexdigest()
    var1 = h[0]
    var2 = h[1:3]
    
    middle = settings.VALIDACION_MIDDLE
    suffix = settings.VALIDACION_SUFFIX
    
    return f"{year_part}{var1}{middle}{var2}{suffix}".upper()

def generar_pid(line_index, fechayhora):
    """
    Genera un PID único para cada renglón en opermv.
    Formato: [7 + line_index][4-digit months since 1910][7-digit centiseconds since midnight]
    """
    if isinstance(fechayhora, bytes):
        fechayhora = fechayhora.decode('utf-8', errors='ignore')
    try:
        dt = pd.to_datetime(fechayhora)
    except Exception:
        dt = datetime.now()
        
    first_digit = str((7 + line_index) % 10)
    months = (dt.year - 1910) * 12 + (dt.month - 1)
    months_part = str(months).zfill(4)
    
    seconds_since_midnight = dt.hour * 3600 + dt.minute * 60 + dt.second
    # Agregar una fracción en centisegundos de forma segura
    centiseconds = seconds_since_midnight * 100
    if hasattr(dt, 'microsecond') and dt.microsecond > 0:
        centiseconds += dt.microsecond // 10000
    else:
        import random
        centiseconds += random.randint(0, 99)
        
    centiseconds_part = str(centiseconds).zfill(7)
    return f"{first_digit}{months_part}{centiseconds_part}"

def obtener_columnas_origen(source, table_name):
    """
    Obtiene las columnas de una tabla en la base de datos origen de manera compatible con MySQL 4.x.
    Retorna (nombre_real_tabla, set_de_columnas_en_minuscula).
    Si la tabla no existe, retorna (None, set()).
    """
    try:
        with source.connect() as conn:
            res_tables = conn.execute(text("SHOW TABLES"))
            src_tables = []
            for row in res_tables:
                t_name = row[0]
                if isinstance(t_name, bytes):
                    t_name = t_name.decode('utf-8', errors='ignore')
                src_tables.append(t_name)
                
            real_name = next((t for t in src_tables if t.lower() == table_name.lower()), None)
            if not real_name:
                return None, set()
            
            res_cols = conn.execute(text(f"SHOW COLUMNS FROM `{real_name}`"))
            cols = set()
            for row in res_cols:
                col_name = row[0]
                if isinstance(col_name, bytes):
                    col_name = col_name.decode('utf-8', errors='ignore')
                cols.add(col_name.lower())
            return real_name, cols
    except Exception as e:
        escribir_log(f"[ERROR] Error al obtener columnas de la tabla {table_name} en origen: {e}")
        return None, set()

def normalizar_fecha(fecha_str):
    fecha_str = str(fecha_str).strip()
    for fmt in ('%Y-%m-%d', '%d-%m-%Y', '%Y/%m/%d', '%d/%m/%Y', '%Y%m%d'):
        try:
            return datetime.strptime(fecha_str, fmt).strftime('%Y-%m-%d')
        except ValueError:
            continue
    return fecha_str

def cargar_catalogos_destino(target):
    escribir_log(f"Cargando Archivos Maestros de {SISTEMA_DESTINO}...")
    
    with target.connect() as conn:
        # 1. Clientes (cliempre)
        res_clientes = conn.execute(text("SELECT codigo FROM cliempre"))
        clientes = {row[0].strip().upper() for row in res_clientes if row[0]}
        
        # 2. Productos (articulo)
        res_productos = conn.execute(text("SELECT codigo FROM articulo"))
        productos = {row[0].strip().upper() for row in res_productos if row[0]}
        
        # 3. Documentos (operti)
        res_docs = conn.execute(text("SELECT agencia, tipodoc, documento FROM operti"))
        documentos = {
            (row[0].strip().upper(), row[1].strip().upper(), row[2].strip().upper())
            for row in res_docs
            if row[0] and row[1] and row[2]
        }

        # 4. Grupos (grupos)
        res_grupos = conn.execute(text("SELECT codigo FROM grupos"))
        grupos = {row[0].strip().upper() for row in res_grupos if row[0]}
        
        # 5. Vendedores (listvend)
        res_vendedores = conn.execute(text("SELECT codigo FROM listvend"))
        vendedores = {row[0].strip().upper() for row in res_vendedores if row[0]}
        
    escribir_log(f"Carga finalizada: {len(clientes)} clientes, {len(productos)} productos, {len(grupos)} grupos, {len(vendedores)} vendedores, {len(documentos)} documentos ya existentes.")
    return clientes, productos, documentos, grupos, vendedores

def migrar_cliente_faltante(source, target, codcliente):
    """
    Busca un cliente en la tabla dpclientes de Adaptapro (source),
    lo mapea e inserta o actualiza en la tabla cliempre de PSKLOUD (target).
    Retorna el nombre si la migración/actualización fue exitosa, False en caso contrario.
    """
    escribir_log(f"Procesando cliente {codcliente}: Buscando en {SISTEMA_ORIGEN}...")
    
    try:
        dpclientes_real, dpclientes_cols = obtener_columnas_origen(source, 'dpclientes')
        if not dpclientes_real:
            dpclientes_real = 'dpclientes'

        cols_interest = [
            'CLI_CODIGO', 'CLI_NOMBRE', 'CLI_RIF',
            'CLI_DIR1', 'CLI_DIR2', 'CLI_DIR3', 'CLI_DIR4',
            'CLI_DIRE1', 'CLI_DIRE2', 'CLI_DIRE3',
            'CLI_AREA', 'CLI_TEL1', 'CLI_TEL2', 'CLI_TEL3', 'CLI_TEL4', 'CLI_TEL5', 'CLI_TEL6',
            'CLI_PAIS', 'CLI_ESTADO', 'CLI_MUNICI', 'CLI_PARROQ',
            'CLI_FECHA', 'CLI_LIMITE', 'CLI_DIAS', 'CLI_CODVEN',
            'CLI_CONDIC', 'CLI_NIT', 'CLI_CONTRI', 'CLI_EMAIL', 'CLI_SITUAC', 'CLI_TIPPER',
            'CLI_RESIDE', 'CLI_CODMON', 'CLI_CONESP'
        ]
        
        cols_to_select = []
        for col in cols_interest:
            if col.lower() in dpclientes_cols:
                cols_to_select.append(col)
            else:
                if col == 'CLI_CONESP':
                    cols_to_select.append("'N' as CLI_CONESP")
                elif col == 'CLI_RESIDE':
                    cols_to_select.append("'S' as CLI_RESIDE")
                elif col == 'CLI_TIPPER':
                    cols_to_select.append("'J' as CLI_TIPPER")
                elif col == 'CLI_CONTRI':
                    cols_to_select.append("'S' as CLI_CONTRI")
                elif col == 'CLI_SITUAC':
                    cols_to_select.append("'ACTIVO' as CLI_SITUAC")
                elif col == 'CLI_CONDIC':
                    cols_to_select.append("'CREDITO' as CLI_CONDIC")
                elif col == 'CLI_CODMON':
                    cols_to_select.append("'Bs' as CLI_CODMON")
                else:
                    cols_to_select.append(f"'' as {col}")
                    
        query_src_client = f"""
            SELECT {', '.join(cols_to_select)}
            FROM {dpclientes_real}
            WHERE CLI_CODIGO = :codigo
        """
        
        df_src_client = pd.read_sql_query(
            text(query_src_client),
            con=source,
            params={"codigo": codcliente}
        )
        
        if df_src_client.empty:
            escribir_log(f"[ERROR] Cliente {codcliente} no fue encontrado en la tabla dpclientes de {SISTEMA_ORIGEN}.")
            return False
            
        row = df_src_client.iloc[0]
        
        # Dirección Fiscal: Usar CLI_DIR1-4, y usar CLI_DIRE1-3 como fallback
        dir1 = str(row.get('CLI_DIR1') or row.get('CLI_DIRE1') or '').strip()
        dir2 = str(row.get('CLI_DIR2') or row.get('CLI_DIRE2') or '').strip()
        dir3 = str(row.get('CLI_DIR3') or row.get('CLI_DIRE3') or '').strip()
        dir4 = str(row.get('CLI_DIR4') or '').strip()
        direccion_completa = f"{dir1} {dir2} {dir3} {dir4}".strip()[0:200]
        
        area = str(row['CLI_AREA'] or '').strip()
        tel1 = str(row['CLI_TEL1'] or '').strip()
        
        area_digits = ''.join(c for c in area if c.isdigit())
        tel1_digits = ''.join(c for c in tel1 if c.isdigit())
        area_clean = area.lstrip('0')
        tel1_clean = tel1.lstrip('0')
        
        if area_digits and (tel1.startswith(area) or tel1_digits.startswith(area_digits) or (area_clean and tel1_clean.startswith(area_clean))):
            base_tel = tel1
        elif area and tel1:
            base_tel = f"{area}-{tel1}".strip()
        else:
            base_tel = (area or tel1)

        tels1 = []
        if base_tel:
            tels1.append(base_tel)
        for i in [2, 3]:
            val = str(row.get(f"CLI_TEL{i}") or '').strip()
            if val:
                tels1.append(val)
        telefonos_completo = ' '.join(tels1)[0:150]

        tels2 = []
        for i in [4, 5, 6]:
            val = str(row.get(f"CLI_TEL{i}") or '').strip()
            if val:
                tels2.append(val)
        telefono_movil_completo = ' '.join(tels2)[0:150]

        campo1_val = str(row.get('CLI_PAIS') or '').strip()[0:40]
        campo2_val = str(row.get('CLI_ESTADO') or '').strip()[0:40]
        campo3_val = str(row.get('CLI_MUNICI') or '').strip()[0:40]
        campo4_val = str(row.get('CLI_PARROQ') or '').strip()[0:40]
        
        cli_status = 2 if (pd.notna(row['CLI_SITUAC']) and str(row['CLI_SITUAC']).upper() == 'ACTIVO') else 1
        cli_credito = 'S' if (pd.isna(row['CLI_CONDIC']) or str(row['CLI_CONDIC']).strip() == '' or str(row['CLI_CONDIC']).upper() == 'CREDITO') else 'N'
        cli_conesp = 1 if row['CLI_CONESP'] == 'S' else 0
        cli_reside = 1 if row['CLI_RESIDE'] == 'S' else 0
        cli_tipper = 1 if row['CLI_TIPPER'] == 'J' else 0
        cli_formafis = 2 if row['CLI_CONTRI'] == 'N' else 1
        cli_dias = int(row['CLI_DIAS']) if (pd.notna(row['CLI_DIAS']) and str(row['CLI_DIAS']).strip() != '' and int(row['CLI_DIAS']) > 0) else 7
        # Dirección de Envío: Usar CLI_DIRE1-3, y usar CLI_DIR1-3 como fallback
        dire1 = str(row.get('CLI_DIRE1') or row.get('CLI_DIR1') or '').strip()
        dire2 = str(row.get('CLI_DIRE2') or row.get('CLI_DIR2') or '').strip()
        dire3 = str(row.get('CLI_DIRE3') or row.get('CLI_DIR3') or '').strip()
        direc_envio_completa = f"{dire1} {dire2} {dire3}".strip()
        
        cli_fecha = None
        if pd.notna(row['CLI_FECHA']):
            try:
                f_dt = pd.to_datetime(row['CLI_FECHA'], errors='coerce')
                if pd.notna(f_dt):
                    cli_fecha = f_dt.date()
            except Exception:
                pass
                
        new_client_data = {
            "id_empresa": settings.COMPANY_SHORT_NAME[0:6],
            "agencia": "001",
            "codigo": str(row['CLI_CODIGO']).strip()[0:20],
            "nombre": str(row['CLI_NOMBRE']).strip()[0:100],
            "nrorif": str(row['CLI_RIF']).strip()[0:25] if pd.notna(row['CLI_RIF']) else "",
            "nronit": str(row['CLI_NIT']).strip()[0:25] if pd.notna(row['CLI_NIT']) else "",
            "direccion": direccion_completa,
            "telefonos": telefonos_completo,
            "telefono_movil": telefono_movil_completo,
            "campo1": campo1_val,
            "campo2": campo2_val,
            "campo3": campo3_val,
            "campo4": campo4_val,
            "fecha": cli_fecha if cli_fecha else datetime.now().date(),
            "limite": float(row['CLI_LIMITE']) if pd.notna(row['CLI_LIMITE']) else 0.0,
            "dias": cli_dias,
            "status": cli_status,
            "credito": cli_credito,
            "email": str(row['CLI_EMAIL']).strip()[0:255] if pd.notna(row['CLI_EMAIL']) else "",
            "vendedor": str(row['CLI_CODVEN']).strip()[0:8] if pd.notna(row['CLI_CODVEN']) else "",
            "moneda": str(row['CLI_CODMON']).strip()[0:3] if pd.notna(row['CLI_CODMON']) else "Bs",
            "contribespecial": cli_conesp,
            "domiciliado": cli_reside,
            "tipopersona": cli_tipper,
            "formafis": cli_formafis,
            "excentomora": 0,
            "direcenvio": direc_envio_completa,
            "precio": 1.0,
            "sector": "01",
            "tipo": "01"
        }
        
        # Aplicar valores por defecto desde .env si están configurados
        new_client_data = aplicar_valores_por_defecto('cliempre', new_client_data)
        
        with target.connect() as conn:
            res_cols = conn.execute(text("DESCRIBE cliempre"))
            cliempre_cols = {r[0].lower() for r in res_cols}

        new_client_data_filtered = {
            k: v for k, v in new_client_data.items()
            if k.lower() in cliempre_cols
        }

        res_exists = None
        try:
            with target.connect() as conn:
                res_exists = conn.execute(
                    text("SELECT codigo FROM cliempre WHERE codigo = :codigo"),
                    {"codigo": str(codcliente).strip()}
                ).first()
        except Exception as e:
            escribir_log(f"[ADVERTENCIA] Error al verificar existencia del cliente {codcliente} en destino: {e}", mostrar_pantalla=False)

        if res_exists:
            set_clauses = []
            update_params = {}
            for k, v in new_client_data_filtered.items():
                if k.lower() != 'codigo':
                    set_clauses.append(f"`{k}` = :{k}")
                    update_params[k] = v
            update_params['codigo'] = new_client_data_filtered['codigo']
            
            update_query = f"""
                UPDATE cliempre
                SET {', '.join(set_clauses)}
                WHERE codigo = :codigo
            """
            with target.begin() as conn:
                conn.execute(text(update_query), update_params)
            escribir_log(f"[OK] Cliente {codcliente} - {new_client_data['nombre']} ya existia y fue actualizado con exito en {SISTEMA_DESTINO}.")
            return 'Actualizado'
        else:
            df_new_client = pd.DataFrame([new_client_data_filtered])
            with target.begin() as conn:
                df_new_client.to_sql('cliempre', con=conn, if_exists='append', index=False)
            escribir_log(f"[OK] Cliente {codcliente} - {new_client_data['nombre']} migrado y creado con exito en {SISTEMA_DESTINO}.")
            return new_client_data['nombre']
        
    except Exception as e:
        escribir_log(f"[ERROR] Error al migrar/actualizar el cliente {codcliente} al vuelo: {e}")
        import traceback
        escribir_log(traceback.format_exc(), mostrar_pantalla=False)
        return False

def migrar_vendedor_faltante(source, target, codvendedor):
    """
    Busca un vendedor en la tabla dpvendedor de Adaptapro (source),
    lo mapea e inserta o actualiza en la tabla listvend de PSKLOUD (target).
    Retorna el nombre si la migración/actualización fue exitosa, False en caso contrario.
    """
    escribir_log(f"Procesando vendedor {codvendedor}: Buscando en {SISTEMA_ORIGEN}...")
    
    try:
        with target.connect() as conn:
            res_exists = conn.execute(
                text("SELECT codigo FROM listvend WHERE codigo = :codigo"),
                {"codigo": str(codvendedor).strip()}
            ).first()
    except Exception as e:
        res_exists = None
        escribir_log(f"[ADVERTENCIA] Error al verificar existencia del vendedor {codvendedor} en destino: {e}", mostrar_pantalla=False)

    try:
        dpvendedor_real, dpvendedor_cols = obtener_columnas_origen(source, 'dpvendedor')
        if not dpvendedor_real:
            dpvendedor_real = 'dpvendedor'

        cols_interest = [
            'VEN_CODIGO', 'VEN_NOMBRE', 'VEN_DIREC1', 'VEN_DIREC2', 'VEN_DIREC3',
            'VEN_CEDULA', 'VEN_TELEFO', 'VEN_CELULA', 'VEN_EMAIL', 'VEN_PORVEN',
            'VEN_PORCOB', 'VEN_SITUAC', 'VEN_FCHACT'
        ]
        
        cols_to_select = []
        for col in cols_interest:
            if col.lower() in dpvendedor_cols:
                cols_to_select.append(col)
            else:
                if col in ['VEN_PORVEN', 'VEN_PORCOB']:
                    cols_to_select.append(f"0.0 as {col}")
                elif col == 'VEN_SITUAC':
                    cols_to_select.append(f"'A' as {col}")
                else:
                    cols_to_select.append(f"'' as {col}")
                    
        query_src_vend = f"""
            SELECT {', '.join(cols_to_select)}
            FROM {dpvendedor_real}
            WHERE VEN_CODIGO = :codigo
        """
        
        df_src_vend = pd.read_sql_query(
            text(query_src_vend),
            con=source,
            params={"codigo": str(codvendedor).strip()}
        )
        
        if df_src_vend.empty:
            escribir_log(f"[ERROR] Vendedor {codvendedor} no fue encontrado en la tabla dpvendedor de {SISTEMA_ORIGEN}.")
            return False
            
        row = df_src_vend.iloc[0]
        
        dir1 = str(row['VEN_DIREC1'] or '').strip()
        dir2 = str(row['VEN_DIREC2'] or '').strip()
        dir3 = str(row['VEN_DIREC3'] or '').strip()
        direccion_completa = f"{dir1} {dir2} {dir3}".strip()[0:74]
        
        ven_status = 1 if str(row['VEN_SITUAC']).upper() == 'A' else 0
        
        ven_fecha = None
        if pd.notna(row['VEN_FCHACT']):
            try:
                f_dt = pd.to_datetime(row['VEN_FCHACT'], errors='coerce')
                if pd.notna(f_dt):
                    ven_fecha = f_dt.date()
            except Exception:
                pass

        new_vendedor_data = {
            "id_empresa": settings.COMPANY_SHORT_NAME[0:6],
            "agencia": "001",
            "codigo": str(row['VEN_CODIGO']).strip()[0:8],
            "nombre": str(row['VEN_NOMBRE']).strip()[0:54],
            "direccion": direccion_completa,
            "cedula": str(row['VEN_CEDULA']).strip()[0:21] if pd.notna(row['VEN_CEDULA']) else "",
            "telefonos": str(row['VEN_TELEFO']).strip()[0:100] if pd.notna(row['VEN_TELEFO']) else "",
            "telefono_movil": str(row['VEN_CELULA']).strip()[0:100] if pd.notna(row['VEN_CELULA']) else "",
            "email": str(row['VEN_EMAIL']).strip()[0:200] if pd.notna(row['VEN_EMAIL']) else "",
            "comision": float(row['VEN_PORVEN']) if pd.notna(row['VEN_PORVEN']) else 0.0,
            "cobranza": float(row['VEN_PORCOB']) if pd.notna(row['VEN_PORCOB']) else 0.0,
            "status": ven_status,
            "fecha": ven_fecha if ven_fecha else datetime.now().date()
        }
        
        # Aplicar valores por defecto desde .env si están configurados
        new_vendedor_data = aplicar_valores_por_defecto('listvend', new_vendedor_data)
        
        with target.connect() as conn:
            res_cols = conn.execute(text("DESCRIBE listvend"))
            listvend_cols = {r[0].lower() for r in res_cols}
            
        new_vendedor_filtered = {
            k: v for k, v in new_vendedor_data.items()
            if k.lower() in listvend_cols
        }
        
        if res_exists:
            set_clauses = []
            update_params = {}
            for k, v in new_vendedor_filtered.items():
                if k.lower() != 'codigo':
                    set_clauses.append(f"`{k}` = :{k}")
                    update_params[k] = v
            update_params['codigo'] = new_vendedor_filtered['codigo']
            
            update_query = f"""
                UPDATE listvend
                SET {', '.join(set_clauses)}
                WHERE codigo = :codigo
            """
            with target.begin() as conn:
                conn.execute(text(update_query), update_params)
            escribir_log(f"[OK] Vendedor {codvendedor} - {new_vendedor_data['nombre']} ya existia y fue actualizado con exito en {SISTEMA_DESTINO}.")
            return 'Actualizado'
        else:
            df_new_vendedor = pd.DataFrame([new_vendedor_filtered])
            with target.begin() as conn:
                df_new_vendedor.to_sql('listvend', con=conn, if_exists='append', index=False)
            escribir_log(f"[OK] Vendedor {codvendedor} - {new_vendedor_data['nombre']} migrado y creado con exito en {SISTEMA_DESTINO}.")
            return new_vendedor_data['nombre']
        
    except Exception as e:
        escribir_log(f"[ERROR] Error al migrar/actualizar el vendedor {codvendedor} al vuelo: {e}")
        import traceback
        escribir_log(traceback.format_exc(), mostrar_pantalla=False)
        return False

def migrar_grupo_faltante(source, target, grupo_orig):
    """
    Busca el grupo en la tabla dpgru de Adaptapro (source),
    lo mapea e inserta el nuevo grupo en grupos de PSKLOUD (target).
    """
    grupo_padded = str(grupo_orig).strip()[-6:].zfill(6)
    
    try:
        with target.connect() as conn:
            res_exists = conn.execute(
                text("SELECT codigo FROM grupos WHERE codigo = :codigo"),
                {"codigo": grupo_padded}
            ).first()
            if res_exists:
                escribir_log(f"[INFO] El grupo {grupo_padded} ya existe en {SISTEMA_DESTINO}.", mostrar_pantalla=False)
                return True
    except Exception as e:
        escribir_log(f"[ADVERTENCIA] Error al verificar existencia del grupo {grupo_padded}: {e}", mostrar_pantalla=False)

    escribir_log(f"El grupo {grupo_padded} no existe en {SISTEMA_DESTINO}. Buscando en {SISTEMA_ORIGEN}...")
    
    query_src_group = "SELECT GRU_DESCRI FROM dpgru WHERE GRU_CODIGO = :codigo"
    grupo_desc = f"GRUPO {grupo_orig}"
    
    try:
        with source.connect() as conn:
            res = conn.execute(text(query_src_group), {"codigo": str(grupo_orig).strip()}).first()
            if res and res[0]:
                grupo_desc = str(res[0]).strip()[0:80]
                
        new_grupo_data = {
            "id_empresa": settings.COMPANY_SHORT_NAME[0:6],
            "agencia": "001",
            "codigo": grupo_padded,
            "nombre": grupo_desc,
            "tcantidad": 0.0,
            "tfacturado": 0.0,
            "usatalla": 0,
            "usacolor": 0,
            "prcutil": 0.0,
            "descuento": 0.0
        }
        
        # Aplicar valores por defecto desde .env si están configurados
        new_grupo_data = aplicar_valores_por_defecto('grupos', new_grupo_data)
        
        with target.connect() as conn:
            res_cols = conn.execute(text("DESCRIBE grupos"))
            grupos_cols = {r[0].lower() for r in res_cols}
            
        new_grupo_filtered = {
            k: v for k, v in new_grupo_data.items()
            if k.lower() in grupos_cols
        }
        
        df_new_grupo = pd.DataFrame([new_grupo_filtered])
        
        with target.begin() as conn:
            df_new_grupo.to_sql('grupos', con=conn, if_exists='append', index=False)
            
        escribir_log(f"[OK] Grupo {grupo_padded} - {grupo_desc} creado con exito en {SISTEMA_DESTINO}.")
        return True
    except Exception as e:
        escribir_log(f"[ERROR] Error al migrar el grupo {grupo_orig} (padded: {grupo_padded}) al vuelo: {e}")
        return False

def obtener_tasa_cambio(target_engine, pre_fecha):
    """
    Busca la tasa de cambio de la tabla monedas_varianza en el destino para la fecha dada.
    Si no hay tasa para esa fecha, retorna la última tasa registrada.
    Si no existe la tabla o falla, retorna 1.0.
    """
    try:
        with target_engine.connect() as conn:
            # Primero verificar si monedas_varianza existe
            res_tables = conn.execute(text("SHOW TABLES"))
            tgt_tables = {
                (r[0].decode('utf-8', errors='ignore') if isinstance(r[0], bytes) else r[0]).lower()
                for r in res_tables
            }
            if 'monedas_varianza' not in tgt_tables:
                return 1.0

            # Intentar buscar por fecha específica
            fecha_rate = pre_fecha
            if not fecha_rate:
                fecha_rate = datetime.now().date()
            
            res_rate = conn.execute(
                text("SELECT cotizacion FROM monedas_varianza WHERE codigo = '001' AND fecha = :fecha ORDER BY fecharegistro DESC LIMIT 1"),
                {"fecha": fecha_rate}
            ).first()
            if res_rate and res_rate[0] is not None:
                return float(res_rate[0])

            # Fallback a la última registrada
            res_rate_last = conn.execute(
                text("SELECT cotizacion FROM monedas_varianza WHERE codigo = '001' ORDER BY fecha DESC, fecharegistro DESC LIMIT 1")
            ).first()
            if res_rate_last and res_rate_last[0] is not None:
                return float(res_rate_last[0])
                
    except Exception as e:
        escribir_log(f"[ADVERTENCIA] Error al consultar tasa de cambio en monedas_varianza: {e}", mostrar_pantalla=False)
    return 1.0

def migrar_producto_faltante(source, target, cod_producto):
    """
    Busca un producto en la tabla dpinv y dpprecios de Adaptapro (source),
    lo mapea e inserta o actualiza en la tabla articulo de PSKLOUD (target).
    Retorna el nombre si la migración/actualización fue exitosa, False en caso contrario.
    """
    escribir_log(f"Procesando producto {cod_producto}: Buscando en {SISTEMA_ORIGEN}...")
    
    try:
        with target.connect() as conn:
            res_exists = conn.execute(
                text("SELECT codigo FROM articulo WHERE codigo = :codigo"),
                {"codigo": str(cod_producto).strip()}
            ).first()
    except Exception as e:
        res_exists = None
        escribir_log(f"[ADVERTENCIA] Error al verificar existencia del producto {cod_producto} en destino: {e}", mostrar_pantalla=False)

    try:
        dpinv_real, dpinv_cols = obtener_columnas_origen(source, 'dpinv')
        if not dpinv_real:
            dpinv_real = 'dpinv'
            
        dpprecios_real, dpprecios_cols = obtener_columnas_origen(source, 'dpprecios')
            
        expr_inv_codigo = "i.INV_CODIGO" if "inv_codigo" in dpinv_cols else "i.INV_CODIGO"
        expr_inv_descri = "i.INV_DESCRI" if "inv_descri" in dpinv_cols else "'' as INV_DESCRI"
        expr_inv_grupo = "i.INV_GRUPO" if "inv_grupo" in dpinv_cols else "'000001' as INV_GRUPO"
        expr_inv_subgru = "i.INV_SUBGRU" if "inv_subgru" in dpinv_cols else "'000001' as INV_SUBGRU"
        expr_inv_cosadq = "i.INV_COSADQ" if "inv_cosadq" in dpinv_cols else "0.0 as INV_COSADQ"
        expr_inv_iva = "i.INV_IVA" if "inv_iva" in dpinv_cols else "0.0 as INV_IVA"
        expr_inv_utiliz = "i.INV_UTILIZ" if "inv_utiliz" in dpinv_cols else "'' as INV_UTILIZ"
        
        if dpprecios_real and "pre_precio" in dpprecios_cols:
            expr_pre_precio = "p.PRE_PRECIO"
        else:
            expr_pre_precio = "0.0 as PRE_PRECIO"
            
        if dpprecios_real and "pre_undmed" in dpprecios_cols:
            expr_pre_undmed = "p.PRE_UNDMED"
        else:
            expr_pre_undmed = "'UND' as PRE_UNDMED"
            
        join_clause = f"LEFT JOIN {dpprecios_real} p ON i.INV_CODIGO = p.PRE_CODIGO AND p.PRE_LISTA = 'A'" if dpprecios_real else ""
        
        query_src_prod = f"""
            SELECT 
                {expr_inv_codigo}, {expr_inv_descri}, {expr_inv_grupo}, {expr_inv_subgru}, 
                {expr_inv_cosadq}, {expr_inv_iva}, {expr_pre_precio}, {expr_pre_undmed}, {expr_inv_utiliz}
            FROM {dpinv_real} i
            {join_clause}
            WHERE i.INV_CODIGO = :codigo
        """
        
        df_src_prod = pd.read_sql_query(
            text(query_src_prod),
            con=source,
            params={"codigo": cod_producto}
        )
        
        if df_src_prod.empty:
            escribir_log(f"[ERROR] Producto {cod_producto} no fue encontrado en {SISTEMA_ORIGEN}.")
            return False
            
        row = df_src_prod.iloc[0]
        
        # Filtrado opcional según archivo .env LEFT(INV_UTILIZ,1)='V'
        if settings.FILTER_INV_UTILIZ_V:
            utiliz_val = str(row.get('INV_UTILIZ') or '').strip()
            if not utiliz_val.upper().startswith('V'):
                escribir_log(f"[INFO] Producto {cod_producto} omitido por filtro de .env LEFT(INV_UTILIZ,1)='V' (Valor actual: '{utiliz_val}')")
                return False

        # Validar y crear el grupo al vuelo si no existe en PSKLOUD
        grupo_orig = row['INV_GRUPO']
        grupo_padded = '000001'
        if pd.notna(grupo_orig) and str(grupo_orig).strip():
            grupo_padded = str(grupo_orig).strip()[-6:].zfill(6)
            with target.connect() as conn:
                res_grp = conn.execute(
                    text("SELECT codigo FROM grupos WHERE codigo = :codigo"),
                    {"codigo": grupo_padded}
                ).first()
                if not res_grp:
                    migrar_grupo_faltante(source, target, grupo_orig)

        # Buscar en dpinvmed las 2 primeras unidades de medida ordenadas por ime_cantid
        query_invmed = """
            SELECT IME_UNDMED, IME_CANTID 
            FROM dpinvmed 
            WHERE IME_CODIGO = :codigo 
            ORDER BY IME_CANTID ASC
            LIMIT 2
        """
        unidad1 = None
        unidad2 = None
        cntgrp = 0.0
        try:
            with source.connect() as conn:
                res_invmed = conn.execute(text(query_invmed), {"codigo": str(row['INV_CODIGO']).strip()}).fetchall()
                if len(res_invmed) >= 1:
                    unidad1 = res_invmed[0][0]
                    if isinstance(unidad1, bytes):
                        unidad1 = unidad1.decode('utf-8', errors='ignore')
                    unidad1 = str(unidad1).strip()[0:15]
                if len(res_invmed) >= 2:
                    unidad2 = res_invmed[1][0]
                    if isinstance(unidad2, bytes):
                        unidad2 = unidad2.decode('utf-8', errors='ignore')
                    unidad2 = str(unidad2).strip()[0:15]
                    
                    cntgrp_val = res_invmed[1][1]
                    cntgrp = float(cntgrp_val) if cntgrp_val is not None else 0.0
        except Exception as e:
            escribir_log(f"[ADVERTENCIA] Error al buscar unidades de medida en dpinvmed para {cod_producto}: {e}", mostrar_pantalla=False)

        if not unidad1:
            unidad1 = str(row['PRE_UNDMED'] or 'UND').strip()[0:15]
        if not unidad2:
            unidad2 = ""

        # Buscar en dpprecios y guardar los precios correspondientes
        precio1_val = 0.0
        precio2_val = 0.0
        
        if dpprecios_real:
            # Buscar precio para unidad1
            query_pre1 = f"""
                SELECT PRE_PRECIO, PRE_CODMON 
                FROM {dpprecios_real} 
                WHERE PRE_CODIGO = :codigo AND PRE_UNDMED = :undmed AND PRE_LISTA = 'A'
                LIMIT 1
            """
            try:
                with source.connect() as conn:
                    res_pre1 = conn.execute(text(query_pre1), {"codigo": str(row['INV_CODIGO']).strip(), "undmed": unidad1}).first()
                    if res_pre1:
                        pre_precio1 = float(res_pre1[0]) if res_pre1[0] is not None else 0.0
                        pre_codmon1 = str(res_pre1[1]).strip().upper() if res_pre1[1] is not None else 'Bs'
                        pre_fecha1 = None
                        
                        if pre_codmon1 == 'USD':
                            tasa1 = obtener_tasa_cambio(target, pre_fecha1)
                            precio1_val = pre_precio1 * tasa1
                        else:
                            precio1_val = pre_precio1
                    else:
                        # Fallback a row['PRE_PRECIO'] si coincide la unidad de medida
                        if str(row.get('PRE_UNDMED') or '').strip().upper() == str(unidad1).upper():
                            precio1_val = float(row.get('PRE_PRECIO') or 0.0)
            except Exception as e:
                escribir_log(f"[ADVERTENCIA] Error al buscar precio1 en dpprecios para {cod_producto}: {e}", mostrar_pantalla=False)
                if str(row.get('PRE_UNDMED') or '').strip().upper() == str(unidad1).upper():
                    precio1_val = float(row.get('PRE_PRECIO') or 0.0)

            # Buscar precio para unidad2
            if unidad2:
                query_pre2 = f"""
                    SELECT PRE_PRECIO, PRE_CODMON 
                    FROM {dpprecios_real} 
                    WHERE PRE_CODIGO = :codigo AND PRE_UNDMED = :undmed AND PRE_LISTA = 'A'
                    LIMIT 1
                """
                try:
                    with source.connect() as conn:
                        res_pre2 = conn.execute(text(query_pre2), {"codigo": str(row['INV_CODIGO']).strip(), "undmed": unidad2}).first()
                        if res_pre2:
                            pre_precio2 = float(res_pre2[0]) if res_pre2[0] is not None else 0.0
                            pre_codmon2 = str(res_pre2[1]).strip().upper() if res_pre2[1] is not None else 'Bs'
                            pre_fecha2 = None
                            
                            if pre_codmon2 == 'USD':
                                tasa2 = obtener_tasa_cambio(target, pre_fecha2)
                                precio2_val = pre_precio2 * tasa2
                            else:
                                precio2_val = pre_precio2
                except Exception as e:
                    escribir_log(f"[ADVERTENCIA] Error al buscar precio2 en dpprecios para {cod_producto}: {e}", mostrar_pantalla=False)

        is_exempt = str(row['INV_IVA']).strip().upper() == 'EX'
        prod_impuesto = 0 if is_exempt else 1
        prod_impuesto1 = 0.0 if is_exempt else 16.0
        
        new_prod_data = {
            "id_empresa": settings.COMPANY_SHORT_NAME[0:6],
            "agencia": "001",
            "codigo": str(row['INV_CODIGO']).strip()[0:25],
            "nombre": str(row['INV_DESCRI']).strip()[0:150],
            "grupo": grupo_padded,
            "subgrupo": str(row['INV_SUBGRU'] or '')[-6:].zfill(6),
            "costo": float(row['INV_COSADQ']) if pd.notna(row['INV_COSADQ']) else 0.0,
            "precio1": precio1_val,
            "precio2": precio2_val,
            "unidad": unidad1,
            "unidadgrp": unidad2,
            "cntgrp": cntgrp,
            "empaque": 1.0,
            "usaexist": 1,
            "impuesto": prod_impuesto,
            "impuesto1": prod_impuesto1,
            "fechacrea": datetime.now().date(),
            "creadopor": "PREMIUM",
            "modifpor": "PREMIUM"
        }
        
        # Aplicar valores por defecto desde .env si están configurados
        new_prod_data = aplicar_valores_por_defecto('articulo', new_prod_data)
 
        with target.connect() as conn:
            res_articulo_cols = conn.execute(text("DESCRIBE articulo"))
            articulo_cols = {col[0].lower() for col in res_articulo_cols}

        new_prod_filtered = {k: v for k, v in new_prod_data.items() if k.lower() in articulo_cols}

        if res_exists:
            set_clauses = []
            update_params = {}
            for k, v in new_prod_filtered.items():
                if k.lower() != 'codigo':
                    set_clauses.append(f"`{k}` = :{k}")
                    update_params[k] = v
            update_params['codigo'] = new_prod_filtered['codigo']
            
            update_query = f"""
                UPDATE articulo
                SET {', '.join(set_clauses)}
                WHERE codigo = :codigo
            """
            with target.begin() as conn:
                conn.execute(text(update_query), update_params)
            escribir_log(f"[OK] Producto {cod_producto} - {new_prod_data['nombre']} ya existia y fue actualizado con exito en {SISTEMA_DESTINO}.")
            return 'Actualizado'
        else:
            df_prod = pd.DataFrame([new_prod_filtered])
            with target.begin() as conn:
                df_prod.to_sql('articulo', con=conn, if_exists='append', index=False)
            escribir_log(f"[OK] Producto {cod_producto} - {new_prod_data['nombre']} migrado y creado con exito en {SISTEMA_DESTINO}.")
            return new_prod_data['nombre']

    except Exception as e:
        escribir_log(f"[ERROR] Error al migrar/actualizar el producto {cod_producto} al vuelo: {e}")
        import traceback
        escribir_log(traceback.format_exc(), mostrar_pantalla=False)
        return False

def migrar_facturas(auto=False):
    console.print(f"[bold cyan]=== Migrar datos de {SISTEMA_ORIGEN} a {SISTEMA_DESTINO} ===[/]")
    console.print(f"[bold cyan]=== Empresa: {settings.COMPANY_FULL_NAME} (RIF: {settings.COMPANY_RIF}) ===[/]")
    
    clientes_creados = []
    productos_creados = []
    vendedores_creados = []
    
    clientes_actualizados = []
    productos_actualizados = []
    vendedores_actualizados = []
    
    clientes_actualizados_set = set()
    productos_actualizados_set = set()
    vendedores_actualizados_set = set()

    next_control = None
    fecha_desde_str = None
    fecha_hasta_str = None

    if not auto:
        from datetime import timedelta
        yesterday = datetime.now() - timedelta(days=1)
        yesterday_str = yesterday.strftime("%d/%m/%Y")

        fecha_desde_str = Prompt.ask("Fecha desde (DD/MM/YYYY)", default=yesterday_str)
        fecha_hasta_str = Prompt.ask("Fecha hasta (DD/MM/YYYY)", default=yesterday_str)

        fecha_desde_str = normalizar_fecha(fecha_desde_str)
        fecha_hasta_str = normalizar_fecha(fecha_hasta_str)

    doc_num_opt = None
    if not auto and settings.TEST_SINGLE_DOC:
        doc_input = Prompt.ask("Documento a migrar (opcional, sin ceros)", default="")
        if doc_input.strip():
            doc_num_opt = doc_input.strip().lstrip('0')

    if not auto:
        console.print(f"[bold green][MIGRANDO] Migrando desde {fecha_desde_str} hasta {fecha_hasta_str}[/]")
        escribir_log(f"Iniciando proceso de migracion para {settings.COMPANY_FULL_NAME} (RIF: {settings.COMPANY_RIF}) de {fecha_desde_str} a {fecha_hasta_str}")
    else:
        console.print(f"[bold green][MIGRANDO AUTOMÁTICO] Iniciando migración automática...[/]")

    try:
        source = get_source_engine()
        target = get_target_engine()

        if auto:
            console.print("[bold cyan]Buscando último número de control en PSKLOUD...[/]")
            max_control = 0
            try:
                with target.connect() as conn:
                    res = conn.execute(text("SELECT orden FROM operti WHERE tipodoc IN ('ESP', 'FAC', 'N/C', 'N/D') AND orden IS NOT NULL AND orden != ''")).fetchall()
                    ordens = []
                    for r in res:
                        val = r[0]
                        if isinstance(val, bytes):
                            val = val.decode('utf-8', errors='ignore')
                        val_str = str(val).strip()
                        digits = ''.join(c for c in val_str if c.isdigit())
                        if digits:
                            ordens.append(int(digits))
                    if ordens:
                        max_control = max(ordens)
            except Exception as e:
                escribir_log(f"[WARNING] Error al buscar el último control en PSKLOUD: {e}")
                console.print(f"[yellow]Advertencia: No se pudo obtener el último control de la base de datos de destino ({e}). Se asumirá control inicial 0.[/]")
            
            next_control = max_control + 1
            console.print(f"[bold green]Último control en PSKLOUD: {max_control}. Próximo a migrar: {next_control}[/]")
            escribir_log(f"Iniciando proceso de migracion automatica para {settings.COMPANY_FULL_NAME} (RIF: {settings.COMPANY_RIF}) desde control {next_control}")
        
        clientes_set, productos_set, documentos_set, grupos_set, vendedores_set = cargar_catalogos_destino(target)

        # Obtener columnas y tipos de destino de manera compatible y robusta
        real_opermv, opermv_col_types = obtener_columnas_y_tipos(target, 'opermv')
        opermv_col_types = {k.lower(): v for k, v in opermv_col_types.items()}
        opermv_cols = set(opermv_col_types.keys())
        
        real_operti, operti_col_types = obtener_columnas_y_tipos(target, 'operti')
        operti_col_types = {k.lower(): v for k, v in operti_col_types.items()}
        operti_cols = set(operti_col_types.keys())

        # Obtener columnas de origen de manera dinámica para evitar errores si no existen ciertos campos
        dpdoccli_real, dpdoccli_cols = obtener_columnas_origen(source, 'dpdoccli')
        dpmovinv_real, dpmovinv_cols = obtener_columnas_origen(source, 'dpmovinv')
        dpclientes_real, dpclientes_cols = obtener_columnas_origen(source, 'dpclientes')
        dpinv_real, dpinv_cols = obtener_columnas_origen(source, 'dpinv')
        
        if not dpdoccli_real: dpdoccli_real = 'dpdoccli'
        if not dpmovinv_real: dpmovinv_real = 'dpmovinv'
        if not dpclientes_real: dpclientes_real = 'dpclientes'
        if not dpinv_real: dpinv_real = 'dpinv'

        escribir_log(f"Columnas detectadas en DPDOCCLI: {sorted(list(dpdoccli_cols))}", mostrar_pantalla=False)
        escribir_log(f"Columnas detectadas en DPMOVINV: {sorted(list(dpmovinv_cols))}", mostrar_pantalla=False)

        # Definición de expresiones dinámicas para la cabecera (DPDOCCLI)
        expr_doc_codsuc = "RIGHT(DOC_CODSUC, 3)" if "doc_codsuc" in dpdoccli_cols else "'001'"
        expr_doc_numero = "CONCAT('E', RIGHT(DOC_NUMERO, 7))" if "doc_numero" in dpdoccli_cols else "'E0000000'"
        expr_doc_codigo = "DOC_CODIGO" if "doc_codigo" in dpdoccli_cols else "'000000'"
        expr_cli_nombre = "CLI_NOMBRE" if "cli_nombre" in dpclientes_cols else "''"
        expr_cli_rif = "CLI_RIF" if "cli_rif" in dpclientes_cols else "''"
        
        if all(c in dpclientes_cols for c in ["cli_dir1", "cli_dir2", "cli_dir3"]):
            expr_direccion = "CONCAT(CLI_DIR1, CLI_DIR2, CLI_DIR3)"
        elif "cli_dir1" in dpclientes_cols:
            expr_direccion = "CLI_DIR1"
        else:
            expr_direccion = "''"
            
        if all(c in dpclientes_cols for c in ["cli_area", "cli_tel1"]):
            base_tel = "IF(CLI_AREA IS NOT NULL AND CLI_AREA != '' AND (CLI_TEL1 LIKE CONCAT(TRIM(CLI_AREA), '%') OR REPLACE(CLI_TEL1, '-', '') LIKE CONCAT(REPLACE(TRIM(CLI_AREA), '-', ''), '%')), CLI_TEL1, CONCAT(CLI_AREA, ' ', CLI_TEL1))"
        elif "cli_tel1" in dpclientes_cols:
            base_tel = "CLI_TEL1"
        else:
            base_tel = "''"

        additional_tels = []
        for i in range(2, 6):
            col_name = f"cli_tel{i}"
            if col_name in dpclientes_cols:
                additional_tels.append(f"NULLIF(TRIM({col_name.upper()}), '')")
        
        if additional_tels:
            expr_telefonos = f"LEFT(CONCAT_WS(' ', NULLIF(TRIM({base_tel}), ''), {', '.join(additional_tels)}), 50)"
        else:
            expr_telefonos = f"LEFT({base_tel}, 50)"
            
        expr_doc_numfis = "DOC_NUMFIS" if "doc_numfis" in dpdoccli_cols else "''"
        expr_doc_fecha = "DOC_FECHA" if "doc_fecha" in dpdoccli_cols else "CURDATE()"
        expr_doc_fchrec = "DOC_FCHREC" if "doc_fchrec" in dpdoccli_cols else expr_doc_fecha
        expr_doc_fchven = "DOC_FCHVEN" if "doc_fchven" in dpdoccli_cols else expr_doc_fecha
        expr_doc_basnet = "DOC_BASNET" if "doc_basnet" in dpdoccli_cols else "0.00"
        expr_doc_neto = "DOC_NETO" if "doc_neto" in dpdoccli_cols else "0.00"
        expr_doc_mtoiva = "DOC_MTOIVA" if "doc_mtoiva" in dpdoccli_cols else "0.00"
        expr_doc_codven = "DOC_CODVEN" if "doc_codven" in dpdoccli_cols else "'000001'"
        expr_doc_plazo = "DOC_PLAZO" if "doc_plazo" in dpdoccli_cols else "7"
        
        if "doc_valca2" in dpdoccli_cols:
            expr_factorreferencial = "IF(DOC_TIPDOC='DEB', 1, DOC_VALCA2)"
        elif "doc_valcam" in dpdoccli_cols:
            expr_factorreferencial = "IF(DOC_TIPDOC='DEB', 1, DOC_VALCAM)"
        else:
            expr_factorreferencial = "1.0000"
            
        # Verificar si la tabla tasabcv existe en el origen
        has_tasabcv = False
        try:
            with source.connect() as conn:
                res_tables = conn.execute(text("SHOW TABLES"))
                src_tables = []
                for row in res_tables:
                    t_name = row[0]
                    if isinstance(t_name, bytes):
                        t_name = t_name.decode('utf-8', errors='ignore')
                    src_tables.append(t_name.lower())
                has_tasabcv = 'tasabcv' in src_tables
        except Exception as e:
            escribir_log(f"[WARNING] No se pudo verificar la existencia de tasabcv en origen: {e}")

        join_tasabcv = ""
        if has_tasabcv:
            join_tasabcv = "LEFT JOIN tasabcv ON BCV_FECHA = DOC_FECHA AND BCV_TIPO = 'BCV'"
            expr_factorreferencial_final = f"IF({expr_factorreferencial} = 1, IFNULL(BCV_MONTO, 1.0000), {expr_factorreferencial})"
        else:
            expr_factorreferencial_final = expr_factorreferencial
            
        expr_doc_facafe = "RIGHT(DOC_FACAFE, 8)" if "doc_facafe" in dpdoccli_cols else "''"
        expr_doc_cxc = "DOC_cxc" if "doc_cxc" in dpdoccli_cols else "0"
        expr_doc_hora = "LEFT(DOC_HORA, 5)" if "doc_hora" in dpdoccli_cols else "'00:00'"
        expr_doc_ampm = "IF(CAST(LEFT(DOC_HORA, 2) AS UNSIGNED)>11, 2, 1)" if "doc_hora" in dpdoccli_cols else "1"
        expr_fechayhora = "CONCAT(DOC_FECHA, ' ', DOC_HORA)" if all(c in dpdoccli_cols for c in ["doc_fecha", "doc_hora"]) else expr_doc_fecha
        expr_doc_dcto = "DOC_DCTO" if "doc_dcto" in dpdoccli_cols else "0.00"

        if auto:
            where_clause_header = f"WHERE DOC_TIPDOC IN ('FAV') AND DOC_TIPTRA='D' AND CAST(REPLACE({expr_doc_numfis}, '-', '') AS UNSIGNED) >= :next_control"
            where_clause_details = f"WHERE CAST(REPLACE({expr_doc_numfis}, '-', '') AS UNSIGNED) >= :next_control AND DOC_TIPDOC='FAV' AND MOV_INVACT=1"
        else:
            where_clause_header = "WHERE DOC_TIPDOC IN ('FAV') AND DOC_TIPTRA='D' AND DOC_FECHA>=:fecha_desde AND DOC_FECHA<=:fecha_hasta"
            where_clause_details = "WHERE DOC_FECHA>=:fecha_desde AND DOC_FECHA<=:fecha_hasta AND DOC_TIPDOC='FAV' AND MOV_INVACT=1"

        # Query 1 para cabeceras de facturas de espera
        query_header = f"""
            SELECT 
                '{settings.COMPANY_SHORT_NAME[0:6]}' id_empresa,
                {expr_doc_codsuc} agencia,
                'ESP' tipodoc,
                '' subtipodoc,
                '000' moneda,
                {expr_doc_numero} documento,
                {expr_doc_codigo} codcliente,
                {expr_cli_nombre} nombrecli,
                '' contacto,
                '' comprador,
                {expr_cli_rif} rif,
                '' nit,
                {expr_direccion} direccion,
                {expr_telefonos} telefonos,
                1 tipoprecio,
                {expr_doc_numfis} orden,
                {expr_doc_fecha} emision,
                {expr_doc_fchrec} recepcion,
                {expr_doc_fchven} vence,
                '0000-00-00' ult_interes,
                {expr_doc_fecha} fechacrea,
                0 totcosto,
                0 totcomi,
                {expr_doc_basnet} totbruto,
                {expr_doc_basnet} totneto,
                0 totpagos,
                {expr_doc_neto} totalfinal,
                {expr_doc_mtoiva} totimpuest,
                {expr_doc_mtoiva} impuesto1,
                {expr_doc_mtoiva} impuesto2,
                IF(DOC_TIPDOC='FAV', 0, 1) estatusdoc,
                {expr_doc_codven} vendedor,
                {expr_doc_plazo} diascred,
                1 factorcamb,
                IF(DOC_TIPDOC='DEB', 0, 1) multi_div,
                {expr_factorreferencial_final} factorreferencial,
                '0000-00-00' fechanul,
                'PREMIUM' uemisor,
                '001' estacion,
                0 sinimpuest,
                IF(DOC_TIPDOC='DEB', '', '01') almacen,
                '01' sector,
                1 formafis,
                1 al_libro,
                {expr_doc_facafe} referencia,
                0 seimporto,
                {expr_doc_cxc} dbcr,
                {expr_doc_hora} horadocum,
                {expr_doc_ampm} ampm,
                {expr_doc_dcto} doc_dcto,
                {expr_doc_basnet} baseimpo1,
                {expr_fechayhora} fechayhora
            FROM {dpdoccli_real} 
            INNER JOIN {dpclientes_real} ON {expr_doc_codigo}=CLI_CODIGO
            {join_tasabcv}
            {where_clause_header}
        """
        if doc_num_opt:
            query_header += "\n              AND TRIM(LEADING '0' FROM DOC_NUMERO) = :doc_num"
        query_header += "\n            ORDER BY DOC_FECHA, DOC_NUMERO"

        # Definición de expresiones dinámicas para detalles (DPMOVINV)
        expr_mov_codsuc = "RIGHT(MOV_CODSUC, 3)" if "mov_codsuc" in dpmovinv_cols else "'001'"
        expr_mov_docume = "CONCAT('E', RIGHT(MOV_DOCUME, 7))" if "mov_docume" in dpmovinv_cols else "'E0000000'"
        expr_inv_grupo = "RIGHT(INV_GRUPO, 6)" if "inv_grupo" in dpinv_cols else "''"
        expr_mov_codigo = "MOV_CODIGO" if "mov_codigo" in dpmovinv_cols else "''"
        expr_inv_descri = "INV_DESCRI" if "inv_descri" in dpinv_cols else "''"
        expr_mov_costo = "MOV_COSTO" if "mov_costo" in dpmovinv_cols else "0.00"
        expr_mov_precio = "MOV_PRECIO" if "mov_precio" in dpmovinv_cols else "0.00"
        expr_mov_total = "MOV_TOTAL" if "mov_total" in dpmovinv_cols else "0.00"
        expr_mov_iva = "MOV_IVA" if "mov_iva" in dpmovinv_cols else "0.00"
        expr_mov_codalm = "RIGHT(MOV_CODALM, 2)" if "mov_codalm" in dpmovinv_cols else "'01'"
        expr_mov_codcta = "MOV_CODCTA" if "mov_codcta" in dpmovinv_cols else "''"
        expr_mov_fecha = "MOV_FECHA" if "mov_fecha" in dpmovinv_cols else "CURDATE()"
        expr_mov_cantid = "MOV_CANTID" if "mov_cantid" in dpmovinv_cols else "0"
        expr_mov_cxund = "MOV_CXUND" if "mov_cxund" in dpmovinv_cols else "1"
        
        if "mov_lista" in dpmovinv_cols:
            expr_tipoprecio_det = "CASE MOV_LISTA WHEN 'B' THEN '2' WHEN 'C' THEN '3' WHEN 'D' THEN '4' ELSE 1 END"
        else:
            expr_tipoprecio_det = "1"
            
        expr_mov_undmed = "MOV_UNDMED" if "mov_undmed" in dpmovinv_cols else "''"
        expr_mov_hora = "MOV_HORA" if "mov_hora" in dpmovinv_cols else ("MOV_ITEM" if "mov_item" in dpmovinv_cols else expr_mov_codigo)

        # Query 2 para detalles
        query_details_bulk = f"""
            SELECT 
                '{settings.COMPANY_SHORT_NAME[0:6]}' id_empresa,
                {expr_mov_codsuc} agencia,
                'ESP' tipodoc,
                {expr_mov_docume} documento,
                {expr_inv_grupo} grupo,
                1 origen,
                {expr_mov_codigo} codigo,
                '' codhijo,
                '' pid,
                {expr_inv_descri} nombre,
                {expr_mov_costo} costounit,
                {expr_mov_precio} preciounit,
                0 diferencia,
                0 dsctounit,
                '' coddescuento,
                0 dsctoprc,
                0 dsctoendm,
                0 dsctomtolinea,
                0 dsctoendp,
                {expr_mov_precio} preciofin,
                0 prcrecargo,
                0 recargounit,
                {expr_mov_precio} preciooriginal,
                {expr_mov_cantid} cantidad,
                0 cntdevuelt,
                0 unidevuelt,
                0 cntentrega,
                '' tallas,
                '' colores,
                {expr_mov_total} montoneto,
                {expr_mov_total}*(1+{expr_mov_iva}/100) montototal,
                {expr_mov_codalm} almacen,
                {expr_mov_codcta} proveedor,
                {expr_mov_fecha} fechadoc,
                {expr_mov_total}*{expr_mov_iva}/100 impuesto1,
                0 impuesto2, 0 impuesto3, 0 impuesto4, 0 impuesto5, 0 impuesto6,
                {expr_mov_iva} timpueprc,
                0 impu_mto,
                0 comision,
                0 comisprc,
                {expr_doc_codven} vendedor,
                'PREMIUM' emisor,
                2 usaserial,
                {expr_tipoprecio_det} tipoprecio,
                {expr_mov_undmed} unidad,
                {expr_mov_cxund} mov_cxund,
                0 seimporto,
                '' desdeimpor,
                '' notas,
                0 oferta,
                2 compuesto,
                2 usaexist,
                0 marca,
                {expr_mov_cantid} aux1,
                '001' estacion,
                {expr_mov_total} baseimpo1,
                {expr_fechayhora} fechayhora
            FROM {dpmovinv_real} 
            INNER JOIN {dpdoccli_real} ON MOV_CODSUC=DOC_CODSUC 
                               AND MOV_TIPDOC=DOC_TIPDOC 
                               AND MOV_DOCUME=DOC_NUMERO 
                               AND DOC_TIPTRA='D' 
            INNER JOIN {dpinv_real} ON {expr_mov_codigo}=INV_CODIGO 
            {where_clause_details}
        """
        if doc_num_opt:
            query_details_bulk += "\n              AND TRIM(LEADING '0' FROM DOC_NUMERO) = :doc_num"
        query_details_bulk += f"\n            ORDER BY DOC_FECHA, DOC_NUMERO, {expr_mov_hora}"

        escribir_log("Leyendo documentos de venta desde Adaptapro (origen)...")
        if auto:
            query_params = {"next_control": next_control}
        else:
            query_params = {"fecha_desde": fecha_desde_str, "fecha_hasta": fecha_hasta_str}
        if doc_num_opt:
            query_params["doc_num"] = doc_num_opt
        escribir_log(f"SQL Cabeceras:\n{query_header}\nParámetros: {query_params}")

        df_header = pd.read_sql_query(
            text(query_header),
            con=source,
            params=query_params
        )

        if df_header.empty:
            if auto:
                escribir_log(f"No se encontraron documentos nuevos desde el control {next_control} en adelante.")
            else:
                escribir_log("No se encontraron documentos en el rango de fechas seleccionado.")
            return

        escribir_log(f"-> Se encontraron {len(df_header)} documentos en origen.")

        escribir_log("Leyendo detalles de venta desde Adaptapro en lote...")
        escribir_log(f"SQL Detalles:\n{query_details_bulk}\nParámetros: {query_params}")
        df_details_all = pd.read_sql_query(
            text(query_details_bulk),
            con=source,
            params=query_params
        )

        detalles_por_doc = {}
        if not df_details_all.empty:
            for (ag, td, doc), group in df_details_all.groupby(['agencia', 'tipodoc', 'documento']):
                key = f"{str(ag).strip()}|{str(td).strip()}|{str(doc).strip()}"
                detalles_por_doc[key] = group

        headers_a_insertar = []
        detalles_a_insertar = []

        cant_omitidos_duplicados = 0
        cant_omitidos_cliente = 0
        cant_omitidos_producto = 0
        cant_omitidos_sin_detalle = 0
        cant_aceptados = 0

        escribir_log("Iniciando validaciones de consistencia...")
        
        # Inicializar correlativo secuencial para idvalidacion según destino
        middle = settings.VALIDACION_MIDDLE
        suffix = settings.VALIDACION_SUFFIX
        current_seq = 0
        try:
            with target.connect() as conn:
                res_id = conn.execute(text(
                    "SELECT idvalidacion FROM operti WHERE idvalidacion IS NOT NULL AND idvalidacion != ''"
                )).fetchall()
                for r in res_id:
                    idval = str(r[0]).strip().upper()
                    if len(idval) == 12 and idval.endswith(suffix) and middle in idval:
                        try:
                            c1_c2 = int(idval[0:2])
                            c3 = int(idval[2:3])
                            c8_c9 = int(idval[7:9])
                            val = c1_c2 * 1000 + c3 * 100 + c8_c9
                            if val > current_seq:
                                current_seq = val
                        except ValueError:
                            continue
        except Exception as e:
            escribir_log(f"[WARNING] Error al obtener ultimo idvalidacion de destino: {e}")

        config_base = getattr(settings, 'VALIDACION_SEQ_BASE', 0)
        if config_base > 0 and config_base > current_seq:
            escribir_log(f"Usando base configurada en .env para idvalidacion: {config_base}")
            current_seq = config_base

        if current_seq == 0:
            current_year = datetime.now().year
            year_part = max(0, current_year - 1981)
            current_seq = year_part * 1000 + 1
            escribir_log(f"No se encontro idvalidacion en destino. Iniciando secuencia en {current_seq}")
        else:
            escribir_log(f"Secuencia inicial de idvalidacion establecida en: {current_seq}")

        for idx, row in df_header.iterrows():
            agencia = str(row['agencia']).strip()
            tipodoc = str(row['tipodoc']).strip()
            documento = str(row['documento']).strip()
            codcliente = str(row['codcliente']).strip()

            doc_key = (agencia.upper(), tipodoc.upper(), documento.upper())

            # Validación 1: Verificar duplicados
            if doc_key in documentos_set:
                cant_omitidos_duplicados += 1
                escribir_log(f"OMITIDO (Ya existe en destino) - Doc: {agencia}-{documento}", mostrar_pantalla=False)
                continue

            # Validación 2: Cliente
            if codcliente.upper() not in clientes_actualizados_set:
                nombre_creado = migrar_cliente_faltante(source, target, codcliente)
                if nombre_creado:
                    clientes_actualizados_set.add(codcliente.upper())
                    clientes_set.add(codcliente.upper())
                    if nombre_creado == 'Actualizado':
                        clientes_actualizados.append(codcliente)
                    elif nombre_creado != 'Existente':
                        clientes_creados.append((codcliente, nombre_creado))
                else:
                    cant_omitidos_cliente += 1
                    escribir_log(f"[ADVERTENCIA] OMITIDO (Cliente no existe en destino y no pudo crearse) - Cliente: {codcliente} | Doc: {agencia}-{documento}")
                    continue

            # Validación 2.5: Vendedor
            codvendedor = str(row['vendedor']).strip()
            if codvendedor.upper() not in vendedores_actualizados_set:
                nombre_vend = migrar_vendedor_faltante(source, target, codvendedor)
                if nombre_vend:
                    vendedores_actualizados_set.add(codvendedor.upper())
                    vendedores_set.add(codvendedor.upper())
                    if nombre_vend == 'Actualizado':
                        vendedores_actualizados.append(codvendedor)
                    elif nombre_vend != 'Existente':
                        vendedores_creados.append((codvendedor, nombre_vend))
                else:
                    escribir_log(f"[ADVERTENCIA] Vendedor {codvendedor} no existe en {SISTEMA_ORIGEN} y no pudo crearse en {SISTEMA_DESTINO}. Asignando vendedor por defecto '000001'.")
                    row['vendedor'] = "000001"

            detail_key = f"{agencia}|{tipodoc}|{documento}"
            df_doc_details = detalles_por_doc.get(detail_key)

            if df_doc_details is None or len(df_doc_details) == 0:
                cant_omitidos_sin_detalle += 1
                escribir_log(f"[ADVERTENCIA] OMITIDO (Sin detalles en origen) - Doc: {agencia}-{documento}")
                continue

            factura_valida = True
            lineas_temp = []

            for item_idx, det_row in df_doc_details.reset_index(drop=True).iterrows():
                cod_producto = str(det_row['codigo']).strip()
                
                # Validación 3: Productos
                if cod_producto.upper() not in productos_actualizados_set:
                    desc_creada = migrar_producto_faltante(source, target, cod_producto)
                    if desc_creada:
                        productos_actualizados_set.add(cod_producto.upper())
                        productos_set.add(cod_producto.upper())
                        if desc_creada == 'Actualizado':
                            productos_actualizados.append(cod_producto)
                        elif desc_creada != 'Existente':
                            productos_creados.append((cod_producto, desc_creada))
                    else:
                        cant_omitidos_producto += 1
                        escribir_log(f"[ERROR] OMITIDO (Factura invalidada - Producto {cod_producto} no existe en destino y no pudo crearse) - Doc: {agencia}-{documento}")
                        factura_valida = False
                        break

                grupo_orig = det_row.get('grupo')
                if pd.notna(grupo_orig) and str(grupo_orig).strip():
                    grupo_padded = str(grupo_orig).strip()[-6:].zfill(6)
                    if grupo_padded.upper() not in grupos_set:
                        if migrar_grupo_faltante(source, target, grupo_orig):
                            grupos_set.add(grupo_padded.upper())

                det_dict = det_row.to_dict()
                
                # Convertir llaves a minúsculas
                det_dict_lower = {k.lower(): v for k, v in det_dict.items()}

                # LÓGICA DE AJUSTE DE PRECIO Y DESCUENTO UNITARIO PROPORCIONAL
                # Obtener descuento general de la cabecera (en porcentaje)
                dsctoprc_general = float(row.get('doc_dcto') or 0.0)
                
                # Cantidad
                cantidad = float(det_dict_lower.get('cantidad') or 0.0)
                # El bruto original de la línea en Adaptapro (ya viene como montoneto de la consulta query_details_bulk)
                bruto_linea = float(det_dict_lower.get('montoneto') or 0.0)
                
                if cantidad > 0:
                    # Recalcular el preciounit bruto real
                    preciounit = bruto_linea / cantidad
                    det_dict_lower['preciounit'] = preciounit
                    det_dict_lower['preciooriginal'] = preciounit
                    
                    if dsctoprc_general > 0:
                        # Rellenar campos de descuento en opermv
                        dsctounit = preciounit * (dsctoprc_general / 100.0)
                        preciofin = preciounit - dsctounit
                        
                        det_dict_lower['dsctoprc'] = dsctoprc_general
                        det_dict_lower['dsctounit'] = dsctounit
                        det_dict_lower['preciofin'] = preciofin
                        
                        # Recalcular montoneto con descuento unitario
                        montoneto_con_dcto = preciofin * cantidad
                        det_dict_lower['montoneto'] = montoneto_con_dcto
                        det_dict_lower['baseimpo1'] = montoneto_con_dcto
                        
                        # Recalcular impuesto1 e impuesto unitario sobre el neto
                        timpueprc = float(det_dict_lower.get('timpueprc') or 0.0)
                        impuesto1 = montoneto_con_dcto * (timpueprc / 100.0)
                        det_dict_lower['impuesto1'] = impuesto1
                        det_dict_lower['montototal'] = montoneto_con_dcto + impuesto1
                    else:
                        # Si no hay descuento general
                        det_dict_lower['dsctoprc'] = 0.0
                        det_dict_lower['dsctounit'] = 0.0
                        det_dict_lower['preciofin'] = preciounit
                        det_dict_lower['montoneto'] = bruto_linea
                        det_dict_lower['baseimpo1'] = bruto_linea
                        
                        timpueprc = float(det_dict_lower.get('timpueprc') or 0.0)
                        impuesto1 = bruto_linea * (timpueprc / 100.0)
                        det_dict_lower['impuesto1'] = impuesto1
                        det_dict_lower['montototal'] = bruto_linea + impuesto1
                
                # Asignar campos adicionales de opermv requeridos por PSKLOUD
                det_dict_lower['clasifica'] = 0
                det_dict_lower['fechayhora'] = datetime.now() if pd.isna(det_dict_lower.get('fechayhora')) else det_dict_lower['fechayhora']
                det_dict_lower['pid'] = generar_pid(item_idx, det_dict_lower['fechayhora'])
                
                # Verificar agrupado y cntagrupada segun mov_cxund
                mov_cxund = float(det_dict_lower.get('mov_cxund') or 1.0)
                if mov_cxund > 1.0:
                    det_dict_lower['cntagrupada'] = mov_cxund
                    det_dict_lower['agrupado'] = 1
                else:
                    det_dict_lower['cntagrupada'] = 0.0
                    det_dict_lower['agrupado'] = 2
                
                lineas_temp.append(det_dict_lower)

            if factura_valida:
                current_seq += 1
                c1_c2 = f"{current_seq // 1000:02d}"
                c3 = str((current_seq % 1000) // 100)
                c8_c9 = f"{current_seq % 100:02d}"
                idval_secuencial = f"{c1_c2}{c3}{middle}{c8_c9}{suffix}".upper()

                head_dict = row.to_dict()
                head_dict_lower = {k.lower(): v for k, v in head_dict.items()}

                # Consolidar totales calculados de las líneas de detalle
                suma_brutos = sum(float(l['preciounit']) * float(l['cantidad']) for l in lineas_temp)
                suma_netos = sum(float(l['montoneto']) for l in lineas_temp)
                suma_descuentos = suma_brutos - suma_netos
                suma_impuestos = sum(float(l['impuesto1']) for l in lineas_temp)
                total_final = suma_netos + suma_impuestos

                # Forzar estos totales calculados de manera precisa en la cabecera
                head_dict_lower['totbruto'] = suma_brutos
                head_dict_lower['totneto'] = suma_netos
                head_dict_lower['totdescuen'] = suma_descuentos
                head_dict_lower['dsctolinea'] = suma_descuentos
                head_dict_lower['totalfinal'] = total_final
                head_dict_lower['totimpuest'] = suma_impuestos
                head_dict_lower['impuesto1'] = suma_impuestos
                head_dict_lower['impuesto2'] = suma_impuestos
                head_dict_lower['baseimpo1'] = suma_netos
                head_dict_lower['sinimpuest'] = suma_brutos
                
                # Configurar defaults específicos para operti según el registro de referencia
                default_operti_values = {
                    'subtipodoc': '',
                    'contacto': '',
                    'comprador': '',
                    'nit': '',
                    'telefonos': '',
                    'orden': '',
                    'ult_interes': '0000-00-00',
                    'totcosto': 0.0,
                    'totcomi': 0.0,
                    'totpagos': 0.0,
                    'totdescuen': 0.0,
                    'impuesto3': 0.0,
                    'impuesto4': 0.0,
                    'impuesto5': 0.0,
                    'impuesto6': 0.0,
                    'recargos': 0.0,
                    'dsctoend1': 0.0,
                    'dsctoend2': 0.0,
                    'dsctolinea': 0.0,
                    'notas': '',
                    'estatusdoc': '0',
                    'ultimopag': '0000-00-00',
                    'diascred': 7,
                    'factorcamb': 1.0,
                    'multi_div': 1,
                    'fechanul': '0000-00-00',
                    'uanulador': '',
                    'uemisor': 'PREMIUM',
                    'estacion': '001',
                    'sinimpuest': float(head_dict_lower.get('totbruto') or 0.0),
                    'almacen': '01',
                    'sector': '01',
                    'formafis': 1,
                    'al_libro': 1,
                    'codigoret': '',
                    'retencion': 0.0,
                    'aux1': 0.0,
                    'aux2': 0.0,
                    'aplicadoa': '',
                    'referencia': '',
                    'refmanual': '',
                    'doc_class_id': '',
                    'operac': '',
                    'motanul': '',
                    'seimporto': 0,
                    'dbcr': 1,
                    'tranferido': 0,
                    'procedecre': 0,
                    'entregado': 0,
                    'vuelto': 0.0,
                    'integrado': 0,
                    'escredito': 1,
                    'seq_nodo': '',
                    'tipo_nc': '',
                    'porbackord': 0,
                    'chequedev': 0,
                    'ordentrab': '',
                    'compcont': '',
                    'planillacob': '',
                    'nodoremoto': '',
                    'turno': '',
                    'codvend_a': '',
                    'codvend_b': '',
                    'codvend_c': '',
                    'codvend_d': '',
                    'baseimpo1': float(head_dict_lower.get('baseimpo1') or 0.0),
                    'baseimpo2': 0.0,
                    'baseimpo3': 0.0,
                    'iddocumento': '',
                    'imp_nacional': 0.0,
                    'imp_producc': 0.0,
                    'retencioniva': 0.0,
                    'tipopersona': 0,
                    'idvalidacion': idval_secuencial,
                    'nosujeto': 0,
                    'serialprintf': '',
                    'documentofiscal': '0 Recibida',
                    'numeroz': '',
                    'ubica': '',
                    'usa_despacho': 0,
                    'despachador': '',
                    'despacho_nro': '',
                    'checkin': '',
                    'nureserva': '',
                    'grandocnum': '',
                    'agenciant': '',
                    'tipodocant': '',
                    'documant': '',
                    'uemisorant': '',
                    'estacioant': '',
                    'emisionant': '0000-00-00',
                    'fchyhrant': '0000-00-00 00:00:00',
                    'frog': 0.0,
                    'apa_nc': 0,
                    'documentolocal': '',
                    'comanda_movil': 0,
                    'comanda_kmonitor': 0,
                    'para_llevar': 0,
                    'notimbrar': 0,
                    'antipo': 1,
                    'antdoc': 'ESP',
                    'xrequest': str(head_dict_lower.get('documento') or ''),
                    'xresponse': '',
                    'parcialidad': '',
                    'cedcompra': 0,
                    'subcodigo': '',
                    'cprefijoserie': '',
                    'contingencia': '1',
                    'precta_movil': 0,
                    'tipodocfiscal': 0,
                    'cprefijodeserie': 0,
                    'cserie': '',
                    'serieincluyeimpuesto': '',
                    'serieauto': 0,
                    'opemail': 0,
                    'refmanual2': '',
                    'baseimpo4': 0.0,
                    'baseimpo5': 0.0,
                    'baseimpo6': 0.0,
                    'no_aplica_cxc_div': 0.0,
                    'prc_igtf_6687': 0,
                    'base_igtf_6687': 0.0,
                    'monto_igtf_6687': 0.0,
                    'base2_igtf_6687': 0.0,
                    'monto2_igtf_6687': 0.0,
                    'todo_igtf_6687': 0.0,
                    'todo2_igtf_6687': 0,
                    'audit_field': '',
                }

                for k, default_val in default_operti_values.items():
                    if k not in head_dict_lower or pd.isna(head_dict_lower[k]) or head_dict_lower[k] is None or head_dict_lower[k] == '':
                        head_dict_lower[k] = default_val
                
                headers_a_insertar.append(head_dict_lower)

                for line in lineas_temp:
                    detalles_a_insertar.append(line)

                cant_aceptados += 1
                escribir_log(f"ACEPTADO - Doc: {agencia}-{documento} | Cliente: {codcliente} | Líneas: {len(lineas_temp)}", mostrar_pantalla=False)

        if headers_a_insertar:
            headers_filtrados = []
            for head_item in headers_a_insertar:
                head_item_sanitized = sanitizar_valores_dict(head_item, operti_col_types)
                headers_filtrados.append(head_item_sanitized)
                
            df_headers_insert = pd.DataFrame(headers_filtrados)
            
            detalles_filtrados = []
            for det_item in detalles_a_insertar:
                det_item_sanitized = sanitizar_valores_dict(det_item, opermv_col_types)
                detalles_filtrados.append(det_item_sanitized)
                
            df_detalles_insert = pd.DataFrame(detalles_filtrados)

            # Convertir fechas de manera segura con fallbacks robustos
            df_headers_insert['emision'] = safe_date_conversion(df_headers_insert['emision']).fillna(datetime.now().date())
            df_headers_insert['vence'] = safe_date_conversion(df_headers_insert['vence']).fillna(df_headers_insert['emision'])
            df_headers_insert['recepcion'] = safe_date_conversion(df_headers_insert['recepcion']).fillna(df_headers_insert['emision'])
            df_headers_insert['fechacrea'] = safe_date_conversion(df_headers_insert['fechacrea']).fillna(df_headers_insert['emision'])
            df_headers_insert['fechayhora'] = safe_datetime_conversion(df_headers_insert['fechayhora']).fillna(datetime.now())

            if not df_detalles_insert.empty:
                df_detalles_insert['fechadoc'] = safe_date_conversion(df_detalles_insert['fechadoc']).fillna(datetime.now().date())
                df_detalles_insert['fechayhora'] = safe_datetime_conversion(df_detalles_insert['fechayhora']).fillna(datetime.now())

            escribir_log(f"Insertando {len(df_headers_insert)} encabezados y {len(df_detalles_insert)} lineas de detalle en el destino ({SISTEMA_DESTINO})...")
            
            with target.begin() as conn:
                df_headers_insert.to_sql('operti', con=conn, if_exists='append', index=False, method='multi', chunksize=500)
                df_detalles_insert.to_sql('opermv', con=conn, if_exists='append', index=False, method='multi', chunksize=1000)

            escribir_log("[OK] Migracion completada con exito en la base de datos.")
        else:
            escribir_log("No hay documentos válidos nuevos para migrar en este rango de fechas.")

        console.print("\n[bold green]=== RESUMEN MIGRACION ===[/]")
        console.print(f"Facturas procesadas del origen: [bold]{len(df_header)}[/]")
        console.print(f"Facturas ya existentes (omitidas): {cant_omitidos_duplicados}")
        console.print(f"Facturas omitidas por Cliente no existente: {cant_omitidos_cliente}")
        console.print(f"Facturas omitidas por Producto no existente: {cant_omitidos_producto}")
        console.print(f"Facturas omitidas por no tener detalles: {cant_omitidos_sin_detalle}")
        console.print(f"Facturas insertadas exitosamente: [bold green]{cant_aceptados}[/]")
        console.print(f"Lineas de detalle insertadas: [bold green]{len(detalles_a_insertar)}[/]")
        
        console.print(f"Clientes creados en {SISTEMA_DESTINO}: [bold]{len(clientes_creados)}[/]")
        if clientes_creados:
            for cod, nom in clientes_creados:
                console.print(f"  - [cyan]{cod}[/]: {nom}")
                
        console.print(f"Clientes actualizados en {SISTEMA_DESTINO}: [bold]{len(clientes_actualizados)}[/]")
        if clientes_actualizados:
            for cod in clientes_actualizados:
                console.print(f"  - [cyan]{cod}[/]")
                
        console.print(f"Productos creados en {SISTEMA_DESTINO}: [bold]{len(productos_creados)}[/]")
        if productos_creados:
            for cod, desc in productos_creados:
                console.print(f"  - [cyan]{cod}[/]: {desc}")
                
        console.print(f"Productos actualizados en {SISTEMA_DESTINO}: [bold]{len(productos_actualizados)}[/]")
        if productos_actualizados:
            for cod in productos_actualizados:
                console.print(f"  - [cyan]{cod}[/]")

        console.print(f"Vendedores creados en {SISTEMA_DESTINO}: [bold]{len(vendedores_creados)}[/]")
        if vendedores_creados:
            for cod, nom in vendedores_creados:
                console.print(f"  - [cyan]{cod}[/]: {nom}")

        console.print(f"Vendedores actualizados en {SISTEMA_DESTINO}: [bold]{len(vendedores_actualizados)}[/]")
        if vendedores_actualizados:
            for cod in vendedores_actualizados:
                console.print(f"  - [cyan]{cod}[/]")

    except Exception as e:
        escribir_log(f"ERROR GENERAL EN MIGRACION: {e}")
        import traceback
        escribir_log(traceback.format_exc(), mostrar_pantalla=False)
        console.print(f"[bold red][ERROR] Ocurrió un error general: {e}[/]")

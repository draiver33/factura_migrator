import os
from datetime import datetime
from pathlib import Path
from sqlalchemy import text
import pandas as pd
from rich.prompt import Prompt
from src.utils.db import get_source_engine, get_target_engine
from config.settings import settings
from src.extractors.base import console, escribir_log, safe_date_conversion, safe_datetime_conversion, obtener_columnas_y_tipos, sanitizar_valores_dict

SISTEMA_ORIGEN = "PSKLOUD"
SISTEMA_DESTINO = "Adaptapro"

def normalizar_fecha(fecha_str):
    fecha_str = str(fecha_str).strip()
    for fmt in ('%Y-%m-%d', '%d-%m-%Y', '%Y/%m/%d', '%d/%m/%Y', '%Y%m%d'):
        try:
            return datetime.strptime(fecha_str, fmt).strftime('%Y-%m-%d')
        except ValueError:
            continue
    return fecha_str

def obtener_factura_asociada_nc(row):
    for field in ['referencia', 'refmanual']:
        val = str(row.get(field, '') or '').strip()
        if val:
            if val.upper().startswith('FAC'):
                val = val[3:]
            val_clean = val.strip().lstrip('0')
            if val_clean.isdigit():
                return val_clean.zfill(8)
    if str(row.get('tipo_nc', '')).strip().upper() != 'DEV':
        val = str(row.get('aplicadoa', '') or '').strip().lstrip('0')
        if val.isdigit():
            return val.zfill(8)
    return None

def cargar_catalogos_destino(target):
    escribir_log(f"Cargando Archivos Maestros de {SISTEMA_DESTINO}...")
    
    with target.connect() as conn:
        # 1. Clientes
        res_clientes = conn.execute(text("SELECT CLI_CODIGO FROM dpclientes"))
        clientes = {row[0].strip().upper() for row in res_clientes if row[0]}
        
        # 2. Productos
        res_productos = conn.execute(text("SELECT INV_CODIGO FROM dpinv"))
        productos = {row[0].strip().upper() for row in res_productos if row[0]}
        
        # 3. Documentos (Solo cabeceras ya existentes)
        res_docs = conn.execute(text("SELECT DOC_CODSUC, DOC_TIPDOC, DOC_NUMERO FROM dpdoccli WHERE DOC_TIPTRA = 'D'"))
        documentos = {
            (row[0].strip().upper(), row[1].strip().upper(), row[2].strip().upper())
            for row in res_docs
            if row[0] and row[1] and row[2]
        }

        # 4. Grupos de productos
        res_grupos = conn.execute(text("SELECT GRU_CODIGO FROM dpgru"))
        grupos = {row[0].strip().upper() for row in res_grupos if row[0]}
        
        # 5. Vendedores
        res_vendedores = conn.execute(text("SELECT VEN_CODIGO FROM dpvendedor"))
        vendedores = {row[0].strip().upper() for row in res_vendedores if row[0]}
        
    escribir_log(f"Carga finalizada: {len(clientes)} clientes, {len(productos)} productos, {len(grupos)} grupos, {len(vendedores)} vendedores, {len(documentos)} documentos ya existentes.")
    return clientes, productos, documentos, grupos, vendedores

def migrar_cliente_faltante(source, target, codcliente):
    """
    Busca un cliente en la tabla cliempre de PSKLOUD (source),
    lo mapea e inserta o actualiza en la tabla dpclientes de AdaptaPro (target).
    Retorna el nombre si la migración/actualización fue exitosa, False en caso contrario.
    """
    escribir_log(f"Procesando cliente {codcliente}: Buscando en {SISTEMA_ORIGEN}...")
    
    query_src_client = """
        SELECT 
            codigo, nombre, nrorif, direccion, telefonos, fecha, limite, dias, precio, status,
            credito, sector, formafis, email, vendedor, flotante, tolerancia, tipo, sexo,
            contribespecial, domiciliado, moneda, tipopersona, codpais, tipoid, nronit
        FROM cliempre
        WHERE codigo = :codigo
    """
    
    try:
        df_src_client = pd.read_sql_query(
            text(query_src_client),
            con=source,
            params={"codigo": codcliente}
        )
        
        if df_src_client.empty:
            escribir_log(f"[ERROR] Cliente {codcliente} no fue encontrado en la tabla cliempre de {SISTEMA_ORIGEN}.")
            return False
            
        row = df_src_client.iloc[0]
        
        dir_str = str(row['direccion']) if pd.notna(row['direccion']) else ""
        cli_dir1 = dir_str[0:50].strip()
        cli_dir2 = dir_str[50:100].strip()
        cli_dir3 = dir_str[100:150].strip()
        cli_dir4 = dir_str[150:200].strip()
        
        # Parsear area y telefono
        tel_str = str(row['telefonos']).strip() if pd.notna(row['telefonos']) else ""
        if '-' in tel_str:
            parts = tel_str.split('-', 1)
            cli_area = parts[0].strip()[0:4]
            cli_tel1 = parts[1].strip()[0:12]
        else:
            cli_area = ""
            cli_tel1 = tel_str[0:12]
        
        cli_contri = 'N' if row['formafis'] == 2 else 'S'
        cli_conesp = 'S' if row['contribespecial'] == 1 else 'N'
        cli_tipper = 'J' if row['tipopersona'] == 1 else 'N'
        
        cli_fecha = None
        if pd.notna(row['fecha']):
            try:
                f_dt = pd.to_datetime(row['fecha'], errors='coerce')
                if pd.notna(f_dt):
                    cli_fecha = f_dt.date()
            except Exception:
                pass
                
        new_client_data = {
            "CLI_CODIGO": str(row['codigo']).strip()[0:10],
            "CLI_NOMBRE": str(row['nombre']).strip()[0:60],
            "CLI_RIF": str(row['nrorif']).strip()[0:15] if pd.notna(row['nrorif']) else "",
            "CLI_CUENTA": "Indefinida",
            "CLI_CODCLA": "000001",
            "CLI_ACTIVI": "000001",
            "CLI_LISTA": "A",
            "CLI_DIR1": cli_dir1,
            "CLI_DIR2": cli_dir2,
            "CLI_DIR3": cli_dir3,
            "CLI_DIR4": cli_dir4,
            "CLI_AREA": cli_area,
            "CLI_TEL1": cli_tel1,
            "CLI_TEL2": "", "CLI_TEL3": "", "CLI_TEL4": "", "CLI_TEL5": "", "CLI_TEL6": "",
            "CLI_DESCUE": 0.0,
            "CLI_LIMITE": float(row['limite']) if pd.notna(row['limite']) else 0.0,
            "CLI_DIAVEN": 0,
            "CLI_MTOVEN": 0.0,
            "CLI_DIAS": int(row['dias']) if pd.notna(row['dias']) else 0,
            "CLI_OBS1": "", "CLI_OBS2": "",
            "CLI_CATEGO": "1",
            "CLI_CODVEN": str(row['vendedor']).strip().zfill(6) if pd.notna(row['vendedor']) and str(row['vendedor']).strip() else "000001",
            "CLI_CONDIC": "CREDITO" if str(row['credito']).strip().upper() == 'S' else "CONTADO",
            "CLI_FECHA": cli_fecha,
            "CLI_NIT": str(row['nronit']).strip()[0:15] if pd.notna(row['nronit']) else "",
            "CLI_CONTRI": cli_contri,
            "CLI_EMAIL": str(row['email']).strip()[0:70] if pd.notna(row['email']) else "",
            "CLI_ENOTRA": "N",
            "CLI_NUMMEM": 0,
            "CLI_SITUAC": "ACTIVO" if row['status'] == 2 else "INACTIVO",
            "CLI_CODCOB": "",
            "CLI_TIPPER": cli_tipper,
            "CLI_RESIDE": "S" if row['domiciliado'] == 1 else "N",
            "CLI_ZONANL": "",
            "CLI_PRECIO": "1",
            "CLI_CONESP": cli_conesp,
            "CLI_FILBMP": "",
            "CLI_PAIS": "VENEZUELA", "CLI_ESTADO": "", "CLI_MUNICI": "", "CLI_PARROQ": "", "CLI_WEB": "",
            "CLI_CELUL1": "", "CLI_CELUL2": "", "CLI_CLAVE": "",
            "CLI_VACINI": None, "CLI_VACFIN": None,
            "CLI_CAPSUS": 0.0,
            "CLI_PAGLUN": 0, "CLI_PAGMAR": 0, "CLI_PAGMIE": 0, "CLI_PAGJUE": 0, "CLI_PAGVIE": 0, "CLI_PAGSAB": 0, "CLI_PAGDOM": 0,
            "CLI_DIAINI": 0, "CLI_DIAFIN": 0,
            "CLI_CAPPAG": 0.0,
            "CLI_GACETA": "", "CLI_GACFCH": None, "CLI_REGMER": "", "CLI_FCHCIE": None, "CLI_HORACJ": "", "CLI_LOGIN": "",
            "CLI_CODMON": "Bs",            
            "CLI_CODPER": "", "CLI_DIACAJ": "", "CLI_LOPTI": "",
            "CLI_USUARI": "001",
            "CLI_RETIVA": 75.0 if cli_conesp == 'S' else 0.0
        }
        
        with target.connect() as conn:
            res_cols = conn.execute(text("DESCRIBE dpclientes"))
            dpclientes_cols = {
                (r[0].decode('utf-8', errors='ignore') if isinstance(r[0], bytes) else r[0]).upper()
                for r in res_cols
            }

        new_client_data_filtered = {
            k: v for k, v in new_client_data.items()
            if k.upper() in dpclientes_cols
        }

        res_exists = None
        try:
            with target.connect() as conn:
                res_exists = conn.execute(
                    text("SELECT CLI_CODIGO FROM dpclientes WHERE CLI_CODIGO = :codigo"),
                    {"codigo": str(codcliente).strip()}
                ).first()
        except Exception as e:
            escribir_log(f"[ADVERTENCIA] Error al verificar existencia del cliente {codcliente} en destino: {e}", mostrar_pantalla=False)

        if res_exists:
            set_clauses = []
            update_params = {}
            for k, v in new_client_data_filtered.items():
                if k.upper() != 'CLI_CODIGO':
                    set_clauses.append(f"`{k}` = :{k}")
                    update_params[k] = v
            update_params['CLI_CODIGO'] = new_client_data_filtered['CLI_CODIGO']
            
            update_query = f"""
                UPDATE dpclientes
                SET {', '.join(set_clauses)}
                WHERE CLI_CODIGO = :CLI_CODIGO
            """
            with target.begin() as conn:
                conn.execute(text(update_query), update_params)
            escribir_log(f"[OK] Cliente {codcliente} - {new_client_data['CLI_NOMBRE']} ya existia y fue actualizado con exito en {SISTEMA_DESTINO}.")
            return 'Actualizado'
        else:
            df_new_client = pd.DataFrame([new_client_data_filtered])
            with target.begin() as conn:
                df_new_client.to_sql('dpclientes', con=conn, if_exists='append', index=False)
            escribir_log(f"[OK] Cliente {codcliente} - {new_client_data['CLI_NOMBRE']} migrado y creado con exito en {SISTEMA_DESTINO}.")
            return new_client_data['CLI_NOMBRE']
        
    except Exception as e:
        escribir_log(f"[ERROR] Error al migrar/actualizar el cliente {codcliente} al vuelo: {e}")
        import traceback
        escribir_log(traceback.format_exc(), mostrar_pantalla=False)
        return False

def migrar_vendedor_faltante(source, target, codvendedor):
    """
    Busca un vendedor en la tabla listvend de PSKLOUD (source),
    lo mapea e inserta o actualiza en la tabla dpvendedor de AdaptaPro (target).
    Retorna el nombre si la migración/actualización fue exitosa, False en caso contrario.
    """
    cod_padded = str(codvendedor).strip().zfill(6)
    escribir_log(f"Procesando vendedor {cod_padded}: Buscando en {SISTEMA_ORIGEN}...")
    
    query_src_vend = """
        SELECT codigo, nombre, direccion, comision, cedula, telefonos, telefono_movil, cobranza, email, fecha
        FROM listvend
        WHERE codigo = :codigo
    """
    
    try:
        df_src_vend = pd.read_sql_query(
            text(query_src_vend),
            con=source,
            params={"codigo": str(codvendedor).strip()}
        )
        
        if df_src_vend.empty:
            escribir_log(f"[ERROR] Vendedor {codvendedor} no fue encontrado en la tabla listvend de {SISTEMA_ORIGEN}.")
            return False
            
        row = df_src_vend.iloc[0]
        
        dir_str = str(row['direccion']) if pd.notna(row['direccion']) else ""
        ven_dir1 = dir_str[0:40].strip()
        ven_dir2 = dir_str[40:80].strip()
        
        new_vendedor_data = {
            "VEN_CODIGO": cod_padded,
            "VEN_NOMBRE": str(row['nombre']).strip()[0:40] if pd.notna(row['nombre']) else "",
            "VEN_DIREC1": ven_dir1,
            "VEN_DIREC2": ven_dir2,
            "VEN_DIREC3": "",
            "VEN_CEDULA": str(row['cedula']).strip()[0:12] if pd.notna(row['cedula']) else "",
            "VEN_TELEFO": str(row['telefonos']).strip()[0:30] if pd.notna(row['telefonos']) else "",
            "VEN_CELULA": str(row['telefono_movil']).strip()[0:15] if pd.notna(row['telefono_movil']) else "",
            "VEN_EMAIL": str(row['email']).strip()[0:70] if pd.notna(row['email']) else "",
            "VEN_PORVEN": float(row['comision']) if pd.notna(row['comision']) else 0.00,
            "VEN_PORCOB": float(row['cobranza']) if pd.notna(row['cobranza']) else 0.00,
            "VEN_SITUAC": "A",
            "VEN_CONTAC": "", "VEN_COMPAG": 0.00, "VEN_CONTEL": "", "VEN_CLAVE": "", "VEN_LOGIN": "",
            "VEN_CODUSU": "", "VEN_CUOTA": 0.00, "VEN_MTOCOB": 0.00, "VEN_RIF": "", "VEN_EMANAG": 0,
            "VEN_FCHACT": datetime.now().date()
        }
        
        with target.connect() as conn:
            res_cols = conn.execute(text("DESCRIBE dpvendedor"))
            dpvendedor_cols = {
                (r[0].decode('utf-8', errors='ignore') if isinstance(r[0], bytes) else r[0]).upper()
                for r in res_cols
            }
            
        new_vendedor_filtered = {
            k: v for k, v in new_vendedor_data.items()
            if k.upper() in dpvendedor_cols
        }
        
        res_exists = None
        try:
            with target.connect() as conn:
                res_exists = conn.execute(
                    text("SELECT VEN_CODIGO FROM dpvendedor WHERE VEN_CODIGO = :codigo"),
                    {"codigo": cod_padded}
                ).first()
        except Exception as e:
            escribir_log(f"[ADVERTENCIA] Error al verificar existencia del vendedor {cod_padded} en destino: {e}", mostrar_pantalla=False)

        if res_exists:
            set_clauses = []
            update_params = {}
            for k, v in new_vendedor_filtered.items():
                if k.upper() != 'VEN_CODIGO':
                    set_clauses.append(f"`{k}` = :{k}")
                    update_params[k] = v
            update_params['VEN_CODIGO'] = new_vendedor_filtered['VEN_CODIGO']
            
            update_query = f"""
                UPDATE dpvendedor
                SET {', '.join(set_clauses)}
                WHERE VEN_CODIGO = :VEN_CODIGO
            """
            with target.begin() as conn:
                conn.execute(text(update_query), update_params)
            escribir_log(f"[OK] Vendedor {codvendedor} - {new_vendedor_data['VEN_NOMBRE']} ya existia y fue actualizado con exito en {SISTEMA_DESTINO}.")
            return 'Actualizado'
        else:
            df_new_vendedor = pd.DataFrame([new_vendedor_filtered])
            with target.begin() as conn:
                df_new_vendedor.to_sql('dpvendedor', con=conn, if_exists='append', index=False)
            escribir_log(f"[OK] Vendedor {codvendedor} - {new_vendedor_data['VEN_NOMBRE']} migrado y creado con exito en {SISTEMA_DESTINO}.")
            return new_vendedor_data['VEN_NOMBRE']
        
    except Exception as e:
        escribir_log(f"[ERROR] Error al migrar/actualizar el vendedor {codvendedor} al vuelo: {e}")
        import traceback
        escribir_log(traceback.format_exc(), mostrar_pantalla=False)
        return False

def migrar_grupo_faltante(source, target, grupo_orig, gru_codigo_len):
    """
    Busca el grupo en la tabla grupos de PSKLOUD (source),
    lo mapea al código formateado con ceros a la izquierda,
    e inserta el nuevo grupo en dpgru de AdaptaPro (target).
    """
    grupo_padded = str(grupo_orig).strip().zfill(gru_codigo_len)
    
    try:
        with target.connect() as conn:
            res_exists = conn.execute(
                text("SELECT GRU_CODIGO FROM dpgru WHERE GRU_CODIGO = :codigo"),
                {"codigo": grupo_padded}
            ).first()
            if res_exists:
                escribir_log(f"[INFO] El grupo {grupo_padded} ya existe en {SISTEMA_DESTINO}.", mostrar_pantalla=False)
                return True
    except Exception as e:
        escribir_log(f"[ADVERTENCIA] Error al verificar existencia del grupo {grupo_padded}: {e}", mostrar_pantalla=False)

    escribir_log(f"El grupo {grupo_padded} no existe en {SISTEMA_DESTINO}. Buscando en {SISTEMA_ORIGEN}...")
    
    query_src_group = "SELECT nombre FROM grupos WHERE codigo = :codigo"
    grupo_desc = f"GRUPO {grupo_orig}"
    
    try:
        with source.connect() as conn:
            res = conn.execute(text(query_src_group), {"codigo": str(grupo_orig).strip()}).first()
            if res and res[0]:
                grupo_desc = str(res[0]).strip()[0:40]
                
        with target.begin() as conn:
            conn.execute(
                text("INSERT INTO dpgru (GRU_CODIGO, GRU_DESCRI) VALUES (:codigo, :descri)"),
                {"codigo": grupo_padded, "descri": grupo_desc}
            )
            
        escribir_log(f"[OK] Grupo {grupo_padded} - {grupo_desc} creado con exito en {SISTEMA_DESTINO}.")
        return True
    except Exception as e:
        escribir_log(f"[ERROR] Error al migrar el grupo {grupo_orig} (padded: {grupo_padded}) al vuelo: {e}")
        return False

def migrar_producto_faltante(source, target, cod_producto):
    """
    Busca un producto en la tabla articulo de PSKLOUD (source),
    lo mapea e inserta o actualiza en dpinv, dpinvmed y dpprecios de AdaptaPro (target).
    Retorna el nombre si la migración/actualización fue exitosa, False en caso contrario.
    """
    escribir_log(f"Procesando producto {cod_producto}: Buscando en {SISTEMA_ORIGEN}...")
    
    query_src_prod = """
        SELECT codigo, nombre, grupo, subgrupo, unidad, precio1, impuesto1, fechacrea, costo
        FROM articulo
        WHERE codigo = :codigo
    """
    
    try:
        df_src_prod = pd.read_sql_query(
            text(query_src_prod),
            con=source,
            params={"codigo": cod_producto}
        )
        
        if df_src_prod.empty:
            escribir_log(f"[ERROR] Producto {cod_producto} no fue encontrado en la tabla articulo de {SISTEMA_ORIGEN}.")
            return False
            
        row = df_src_prod.iloc[0]
        
        gru_codigo_len = 10
        with target.connect() as conn:
            res_dpgru_desc = conn.execute(text("DESCRIBE dpgru"))
            for col_row in res_dpgru_desc:
                if col_row[0].upper() == 'GRU_CODIGO':
                    type_str = col_row[1]
                    import re
                    m = re.search(r'\d+', type_str)
                    gru_codigo_len = int(m.group()) if m else 10
                    break
        
        grupo_orig = row['grupo']
        grupo_padded = '0000000001'
        if pd.notna(grupo_orig) and str(grupo_orig).strip():
            grupo_padded = str(grupo_orig).strip().zfill(gru_codigo_len)
            with target.connect() as conn:
                res_grp = conn.execute(
                    text("SELECT GRU_CODIGO FROM dpgru WHERE GRU_CODIGO = :codigo"),
                    {"codigo": grupo_padded}
                ).first()
                if not res_grp:
                    migrar_grupo_faltante(source, target, grupo_orig, gru_codigo_len)

        fecha_crea = None
        if pd.notna(row['fechacrea']):
            try:
                f_dt = pd.to_datetime(row['fechacrea'], errors='coerce')
                if pd.notna(f_dt):
                    fecha_crea = f_dt.date()
            except Exception:
                pass
        if not fecha_crea:
            fecha_crea = datetime.now().date()

        inv_iva = 'EX' if float(row['impuesto1'] or 0) == 0 else 'GN'
        
        new_inv_data = {
            "INV_CODIGO": str(row['codigo']).strip()[0:20],
            "INV_DESCRI": str(row['nombre']).strip()[0:80],
            "INV_GRUPO": grupo_padded,
            "INV_SUBGRU": str(row['subgrupo']).strip()[0:10] if pd.notna(row['subgrupo']) else "",
            "INV_IVA": inv_iva,
            "INV_FCHCRE": fecha_crea,
            "INV_FCHACT": datetime.now().date(),
            "INV_REQPES": "", "INV_CODMAR": "0000000001",
            "INV_COSADQ": float(row['costo']) if pd.notna(row['costo']) else 0.01,
            "INV_COSFOB": 0.00, "INV_METCOS": "P", "INV_RECALC": 0, "INV_IMPPAT": "Ind", "INV_NUMMEM": 0,
            "INV_UTILIZ": "Materia Prima", "INV_IMPPVP": 0.00, "INV_COMVTA": 0.00, "INV_PROCED": "N",
            "INV_ARANCE": "", "INV_COSMER": 0.00, "INV_PORFAC": 0.00,
            "INV_OBS3": "", "INV_OBS2": "", "INV_OBS1": "", "INV_CONCRI": 0, "INV_EXIMAX": 0.00, "INV_EXIMIN": 0.00,
            "INV_UBICAC": "", "INV_FILBMP": "", "INV_PVPORG": 0.00, "INV_PORARA": 0.00, "INV_EDITAR": "N",
            "INV_ESTADO": "A", "INV_TALLAS": "", "INV_GRADOS": 0, "INV_CAPACI": 0.00, "INV_WEB": "", "INV_WEBMEM": 0,
            "INV_REQMED": "N", "INV_MESGAR": 0, "INV_PROMO": "", "INV_LPT": "", "INV_APLICA": "C", "INV_PAIS": "",
            "INV_FILMAI": 0, "INV_PREREG": "N", "INV_ITEMCO": "", "INV_ESCOMN": "N", "INV_MEDMUL": "S", "INV_TIPCOM": "N",
            "INV_AGRCOS": "", "INV_FAMILI": "", "INV_CODDEP": "Indefinido"
        }

        und_med = str(row['unidad']).strip().upper() if pd.notna(row['unidad']) and str(row['unidad']).strip() else "UND"
        if und_med not in ['KGS', 'UND']:
            und_med = 'UND'
        new_invmed_data = {
            "IME_CODIGO": str(row['codigo']).strip()[0:20],
            "IME_UNDMED": und_med,
            "IME_CANTID": 1.000,
            "IME_PRESEN": "Unidad",
            "IME_PESO": 0.000,
            "IME_COMPRA": "S",
            "IME_VENTA": "S",
            "IME_VOLUME": 0.000,
            "IME_SIGNO": "",
            "IME_MEDPRE": 1
        }

        new_precios_data = {
            "PRE_CODIGO": str(row['codigo']).strip()[0:20],
            "PRE_LISTA": "A",
            "PRE_PRECIO": float(row['precio1']) if pd.notna(row['precio1']) else 0.00,
            "PRE_UNDMED": und_med,
            "PRE_DESCUE": 0.00,
            "PRE_UTILID": 0.00,
            "PRE_FECHAV": None,
            "PRE_REQUIE": 0.00,
            "PRE_DESMAX": 0.00,
            "PRE_CODMON": "Bs",
            "PRE_FECHA": datetime.now().date(),
            "PRE_HORA": datetime.now().strftime("%H:%M:%S"),
            "PRE_USUARI": "001",
            "PRE_ORIGEN": "F",
            "PRE_NOTIFI": 0,
            "PRE_IP": "127.0.0.1"
        }

        with target.connect() as conn:
            res_dpinv_cols = conn.execute(text("DESCRIBE dpinv"))
            dpinv_cols = {
                (col[0].decode('utf-8', errors='ignore') if isinstance(col[0], bytes) else col[0]).upper()
                for col in res_dpinv_cols
            }

            res_dpinvmed_cols = conn.execute(text("DESCRIBE dpinvmed"))
            dpinvmed_cols = {
                (col[0].decode('utf-8', errors='ignore') if isinstance(col[0], bytes) else col[0]).upper()
                for col in res_dpinvmed_cols
            }

            res_dpprecios_cols = conn.execute(text("DESCRIBE dpprecios"))
            dpprecios_cols = {
                (col[0].decode('utf-8', errors='ignore') if isinstance(col[0], bytes) else col[0]).upper()
                for col in res_dpprecios_cols
            }

        new_inv_data_filtered = {k: v for k, v in new_inv_data.items() if k.upper() in dpinv_cols}
        new_invmed_data_filtered = {k: v for k, v in new_invmed_data.items() if k.upper() in dpinvmed_cols}
        new_precios_data_filtered = {k: v for k, v in new_precios_data.items() if k.upper() in dpprecios_cols}

        df_inv = pd.DataFrame([new_inv_data_filtered])
        df_invmed = pd.DataFrame([new_invmed_data_filtered])
        df_precios = pd.DataFrame([new_precios_data_filtered])

        res_exists = None
        try:
            with target.connect() as conn:
                res_exists = conn.execute(
                    text("SELECT INV_CODIGO FROM dpinv WHERE INV_CODIGO = :codigo"),
                    {"codigo": str(cod_producto).strip()}
                ).first()
        except Exception as e:
            escribir_log(f"[ADVERTENCIA] Error al verificar existencia del producto {cod_producto} en destino: {e}", mostrar_pantalla=False)

        if res_exists:
            # 1. Update dpinv
            set_clauses = []
            update_params = {}
            for k, v in new_inv_data_filtered.items():
                if k.upper() != 'INV_CODIGO':
                    set_clauses.append(f"`{k}` = :{k}")
                    update_params[k] = v
            update_params['INV_CODIGO'] = new_inv_data_filtered['INV_CODIGO']
            
            update_query_inv = f"""
                UPDATE dpinv
                SET {', '.join(set_clauses)}
                WHERE INV_CODIGO = :INV_CODIGO
            """
            
            # 2. Update/Insert dpinvmed
            res_exists_med = None
            try:
                with target.connect() as conn:
                    res_exists_med = conn.execute(
                        text("SELECT IME_CODIGO FROM dpinvmed WHERE IME_CODIGO = :codigo AND IME_UNDMED = :undmed"),
                        {"codigo": new_invmed_data_filtered['IME_CODIGO'], "undmed": new_invmed_data_filtered['IME_UNDMED']}
                    ).first()
            except Exception as e:
                escribir_log(f"[ADVERTENCIA] Error al verificar existencia de unidad de medida para {cod_producto}: {e}", mostrar_pantalla=False)
                
            set_clauses_med = []
            update_params_med = {}
            for k, v in new_invmed_data_filtered.items():
                if k.upper() not in ['IME_CODIGO', 'IME_UNDMED']:
                    set_clauses_med.append(f"`{k}` = :{k}")
                    update_params_med[k] = v
            update_params_med['IME_CODIGO'] = new_invmed_data_filtered['IME_CODIGO']
            update_params_med['IME_UNDMED'] = new_invmed_data_filtered['IME_UNDMED']
            
            # 3. Update/Insert dpprecios
            res_exists_pre = None
            try:
                with target.connect() as conn:
                    res_exists_pre = conn.execute(
                        text("SELECT PRE_CODIGO FROM dpprecios WHERE PRE_CODIGO = :codigo AND PRE_LISTA = 'A'"),
                        {"codigo": new_precios_data_filtered['PRE_CODIGO']}
                    ).first()
            except Exception as e:
                escribir_log(f"[ADVERTENCIA] Error al verificar existencia de precio para {cod_producto}: {e}", mostrar_pantalla=False)
                
            set_clauses_pre = []
            update_params_pre = {}
            for k, v in new_precios_data_filtered.items():
                if k.upper() not in ['PRE_CODIGO', 'PRE_LISTA']:
                    set_clauses_pre.append(f"`{k}` = :{k}")
                    update_params_pre[k] = v
            update_params_pre['PRE_CODIGO'] = new_precios_data_filtered['PRE_CODIGO']
            update_params_pre['PRE_LISTA'] = 'A'
            
            with target.begin() as conn:
                conn.execute(text(update_query_inv), update_params)
                
                if res_exists_med:
                    if set_clauses_med:
                        update_query_med = f"""
                            UPDATE dpinvmed
                            SET {', '.join(set_clauses_med)}
                            WHERE IME_CODIGO = :IME_CODIGO AND IME_UNDMED = :IME_UNDMED
                        """
                        conn.execute(text(update_query_med), update_params_med)
                else:
                    df_invmed.to_sql('dpinvmed', con=conn, if_exists='append', index=False)
                    
                if res_exists_pre:
                    if set_clauses_pre:
                        update_query_pre = f"""
                            UPDATE dpprecios
                            SET {', '.join(set_clauses_pre)}
                            WHERE PRE_CODIGO = :PRE_CODIGO AND PRE_LISTA = :PRE_LISTA
                        """
                        conn.execute(text(update_query_pre), update_params_pre)
                else:
                    df_precios.to_sql('dpprecios', con=conn, if_exists='append', index=False)
                    
            escribir_log(f"[OK] Producto {cod_producto} - {new_inv_data['INV_DESCRI']} ya existia y fue actualizado con exito en {SISTEMA_DESTINO}.")
            return 'Actualizado'
        else:
            with target.begin() as conn:
                df_inv.to_sql('dpinv', con=conn, if_exists='append', index=False)
                df_invmed.to_sql('dpinvmed', con=conn, if_exists='append', index=False)
                df_precios.to_sql('dpprecios', con=conn, if_exists='append', index=False)
            escribir_log(f"[OK] Producto {cod_producto} - {new_inv_data['INV_DESCRI']} migrado y creado con exito en {SISTEMA_DESTINO}.")
            return new_inv_data['INV_DESCRI']
        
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
    cuentas_a_insertar = []
    retenciones_a_insertar = []
    retenciones_islr_a_insertar = []
    igtf_records_a_insertar = []
    
    clientes_actualizados = []
    productos_actualizados = []
    vendedores_actualizados = []
    
    clientes_actualizados_set = set()
    productos_actualizados_set = set()
    vendedores_actualizados_set = set()

    next_control = None
    control_date_str = None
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
            console.print("[bold cyan]Buscando último número de control en AdaptaPro (destino)...[/]")
            max_control = 0
            try:
                with target.connect() as conn:
                    res = conn.execute(text("SELECT DOC_NUMFIS FROM dpdoccli WHERE DOC_TIPDOC IN ('FAV', 'DEB', 'CRE') AND DOC_NUMFIS IS NOT NULL AND DOC_NUMFIS != ''")).fetchall()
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
                    
                    # Buscar la fecha de ese control en AdaptaPro (destino)
                    if max_control > 0:
                        res_date = conn.execute(text(
                            "SELECT DOC_FECHA FROM dpdoccli WHERE DOC_TIPDOC IN ('FAV', 'DEB', 'CRE') AND (DOC_NUMFIS = :max_ctrl OR CAST(DOC_NUMFIS AS UNSIGNED) = :max_ctrl_int) ORDER BY DOC_FECHA DESC LIMIT 1"
                        ), {"max_ctrl": str(max_control), "max_ctrl_int": max_control}).scalar()
                        if res_date:
                            if hasattr(res_date, 'strftime'):
                                control_date_str = res_date.strftime('%Y-%m-%d')
                            else:
                                control_date_str = str(res_date)
                            console.print(f"[bold green]Fecha del último control {max_control} en AdaptaPro: {control_date_str}[/]")
                            escribir_log(f"Fecha del último control {max_control} en AdaptaPro: {control_date_str}")
            except Exception as e:
                escribir_log(f"[WARNING] Error al buscar el último control/fecha en AdaptaPro: {e}")
                console.print(f"[yellow]Advertencia: No se pudo obtener el último control de la base de datos de destino ({e}). Se asumirá control inicial 0.[/]")
            
            # Buscar la fecha del último control en PSKLOUD (origen) si no se encontró en destino
            if max_control > 0 and not control_date_str:
                try:
                    with source.connect() as conn_src:
                        res_date_src = conn_src.execute(text(
                            "SELECT emision FROM operti WHERE (orden = :max_ctrl OR CAST(orden AS UNSIGNED) = :max_ctrl_int) AND estatusdoc != '9' AND tipodoc IN ('FAC', 'N/D', 'N/C') ORDER BY emision DESC LIMIT 1"
                        ), {"max_ctrl": str(max_control), "max_ctrl_int": max_control}).scalar()
                        if res_date_src:
                            if hasattr(res_date_src, 'strftime'):
                                control_date_str = res_date_src.strftime('%Y-%m-%d')
                            else:
                                control_date_str = str(res_date_src)
                            console.print(f"[bold green]Fecha del último control {max_control} en PSKLOUD (origen): {control_date_str}[/]")
                            escribir_log(f"Fecha del último control {max_control} en PSKLOUD (origen): {control_date_str}")
                except Exception as e:
                    escribir_log(f"[WARNING] Error al buscar la fecha del último control en PSKLOUD: {e}")

            next_control = max_control + 1
            console.print(f"[bold green]Último control en AdaptaPro: {max_control}. Próximo a migrar: {next_control}[/]")
            escribir_log(f"Iniciando proceso de migracion automatica para {settings.COMPANY_FULL_NAME} (RIF: {settings.COMPANY_RIF}) desde control {next_control}")
        
        clientes_set, productos_set, documentos_set, grupos_set, vendedores_set = cargar_catalogos_destino(target)

        # Cargar retenciones ya existentes para evitar duplicados, y buscar el próximo correlativo RTI
        retenciones_existentes_doc = set()
        retenciones_existentes_numcli = set()
        next_rti_num = 1
        next_rvi_num = 1
        if settings.MIGRATE_RETENCIONES_IVA_VENTAS:
            try:
                with target.connect() as conn:
                    # Cargar existentes (todas las retenciones) por tipo + número y por comprobante (numcli)
                    res_rtis = conn.execute(text("SELECT RTI_TIPDOC, RTI_NUMERO, RTI_NUMCLI, RTI_DOCTIP FROM dpdocclirti")).fetchall()
                    for r in res_rtis:
                        tip = (r[0].decode('utf-8', errors='ignore') if isinstance(r[0], bytes) else r[0]) if r[0] else ""
                        num = (r[1].decode('utf-8', errors='ignore') if isinstance(r[1], bytes) else r[1]) if r[1] else ""
                        numcli = (r[2].decode('utf-8', errors='ignore') if isinstance(r[2], bytes) else r[2]) if r[2] else ""
                        doctip = (r[3].decode('utf-8', errors='ignore') if isinstance(r[3], bytes) else r[3]) if r[3] else ""
                        
                        tip_str = tip.strip().upper()
                        num_str = num.strip().upper()
                        doctip_str = doctip.strip().upper()
                        numcli_str = numcli.strip().upper()
                        
                        if num_str:
                            if tip_str:
                                retenciones_existentes_doc.add((tip_str, num_str))
                            if doctip_str:
                                retenciones_existentes_doc.add((doctip_str, num_str))
                        if numcli_str:
                            retenciones_existentes_numcli.add(numcli_str)
                    
                    # Buscar el número de RTI máximo
                    res_max = conn.execute(text("SELECT DOC_NUMERO FROM dpdoccli WHERE DOC_TIPDOC = 'RTI' AND DOC_NUMERO IS NOT NULL AND DOC_NUMERO != ''")).fetchall()
                    nums = []
                    for r in res_max:
                        val = r[0]
                        if isinstance(val, bytes):
                            val = val.decode('utf-8', errors='ignore')
                        val_str = str(val).strip()
                        digits = ''.join(c for c in val_str if c.isdigit())
                        if digits:
                            nums.append(int(digits))
                    if nums:
                        next_rti_num = max(nums) + 1
                    
                    # Buscar el número de RVI máximo
                    res_max_rvi = conn.execute(text("SELECT DOC_NUMERO FROM dpdoccli WHERE DOC_TIPDOC = 'RVI' AND DOC_NUMERO IS NOT NULL AND DOC_NUMERO != ''")).fetchall()
                    nums_rvi = []
                    for r in res_max_rvi:
                        val = r[0]
                        if isinstance(val, bytes):
                            val = val.decode('utf-8', errors='ignore')
                        val_str = str(val).strip()
                        digits = ''.join(c for c in val_str if c.isdigit())
                        if digits:
                            nums_rvi.append(int(digits))
                    if nums_rvi:
                        next_rvi_num = max(nums_rvi) + 1
                        
                console.print(f"[bold green]Último número de RTI en AdaptaPro: {next_rti_num - 1 if nums else 0}. Próximo a migrar: {next_rti_num}[/]")
                console.print(f"[bold green]Último número de RVI en AdaptaPro: {next_rvi_num - 1 if nums_rvi else 0}. Próximo a migrar: {next_rvi_num}[/]")
                escribir_log(f"Último número de RTI en AdaptaPro: {next_rti_num - 1 if nums else 0}. Próximo: {next_rti_num}")
                escribir_log(f"Último número de RVI en AdaptaPro: {next_rvi_num - 1 if nums_rvi else 0}. Próximo: {next_rvi_num}")
            except Exception as e:
                escribir_log(f"[WARNING] Error al inicializar datos de retenciones desde destino: {e}")

        # Cargar tabla retenc para descripciones de retención de ISLR
        retenc_map = {}
        if settings.MIGRATE_RETENCIONES_ISLR_VENTAS:
            try:
                with source.connect() as conn:
                    res_ret = conn.execute(text("SELECT codigo, descrip FROM retenc")).fetchall()
                    for r in res_ret:
                        cod_str = str(r[0]).strip()
                        desc_str = str(r[1]).strip()
                        retenc_map[cod_str] = desc_str
                escribir_log(f"[INFO] Se cargaron {len(retenc_map)} descripciones desde la tabla retenc.")
            except Exception as e:
                escribir_log(f"[WARNING] No se pudo cargar la tabla retenc de origen: {e}")

        # Cargar retenciones de ISLR existentes y buscar correlativo de RET
        retenciones_islr_existentes = set()
        next_ret_num = 1
        
        # Buscar el número de ITF máximo en el destino
        next_itf_num = 1
        try:
            with target.connect() as conn:
                res_max_itf = conn.execute(text("SELECT DOC_NUMERO FROM dpdoccli WHERE DOC_TIPDOC = 'ITF' AND DOC_NUMERO IS NOT NULL AND DOC_NUMERO != ''")).fetchall()
                nums_itf = []
                for r in res_max_itf:
                    val = r[0]
                    if isinstance(val, bytes):
                        val = val.decode('utf-8', errors='ignore')
                    val_str = str(val).strip()
                    digits = ''.join(c for c in val_str if c.isdigit())
                    if digits:
                        nums_itf.append(int(digits))
                if nums_itf:
                    next_itf_num = max(nums_itf) + 1
            console.print(f"[bold green]Último número de ITF en AdaptaPro: {next_itf_num - 1 if nums_itf else 0}. Próximo a migrar: {next_itf_num}[/]")
            escribir_log(f"Último número de ITF en AdaptaPro: {next_itf_num - 1 if nums_itf else 0}. Próximo: {next_itf_num}")
        except Exception as e:
            escribir_log(f"[WARNING] Error al inicializar datos de ITF desde destino: {e}")
        if settings.MIGRATE_RETENCIONES_ISLR_VENTAS:
            try:
                with target.connect() as conn:
                    # Cargar existentes (ISLR) por tipo + número
                    res_islrs = conn.execute(text("SELECT RXC_TIPDOC, RXC_NUMDOC FROM dpdoccliislr")).fetchall()
                    for r in res_islrs:
                        tip = (r[0].decode('utf-8', errors='ignore') if isinstance(r[0], bytes) else r[0]) if r[0] else ""
                        num = (r[1].decode('utf-8', errors='ignore') if isinstance(r[1], bytes) else r[1]) if r[1] else ""
                        
                        tip_str = tip.strip().upper()
                        num_str = num.strip().upper()
                        
                        if num_str and tip_str:
                            retenciones_islr_existentes.add((tip_str, num_str))
                    
                    # Buscar el número de RET máximo
                    res_max_ret = conn.execute(text("SELECT DOC_NUMERO FROM dpdoccli WHERE DOC_TIPDOC = 'RET' AND DOC_NUMERO IS NOT NULL AND DOC_NUMERO != ''")).fetchall()
                    nums_ret = []
                    for r in res_max_ret:
                        val = r[0]
                        if isinstance(val, bytes):
                            val = val.decode('utf-8', errors='ignore')
                        val_str = str(val).strip()
                        digits = ''.join(c for c in val_str if c.isdigit())
                        if digits:
                            nums_ret.append(int(digits))
                    if nums_ret:
                        next_ret_num = max(nums_ret) + 1
                        
                console.print(f"[bold green]Último número de RET (ISLR) en AdaptaPro: {next_ret_num - 1 if nums_ret else 0}. Próximo a migrar: {next_ret_num}[/]")
                escribir_log(f"Último número de RET (ISLR) en AdaptaPro: {next_ret_num - 1 if nums_ret else 0}. Próximo: {next_ret_num}")
            except Exception as e:
                escribir_log(f"[WARNING] Error al inicializar datos de retenciones ISLR desde destino: {e}")

        # Cargar tasas de tasabcv de Adaptapro (destino) si existe
        tasabcv_rates = {}
        try:
            with target.connect() as conn:
                res_tables = conn.execute(text("SHOW TABLES"))
                tgt_tables = []
                for row in res_tables:
                    t_name = row[0]
                    if isinstance(t_name, bytes):
                        t_name = t_name.decode('utf-8', errors='ignore')
                    tgt_tables.append(t_name.lower())
                
                if 'tasabcv' in tgt_tables:
                    res_rates = conn.execute(text("SELECT BCV_FECHA, BCV_MONTO FROM tasabcv WHERE BCV_TIPO = 'BCV'")).fetchall()
                    for r_date, r_monto in res_rates:
                        if r_date and r_monto:
                            date_key = r_date.strftime('%Y-%m-%d') if hasattr(r_date, 'strftime') else str(r_date)
                            tasabcv_rates[date_key] = float(r_monto)
        except Exception as e:
            escribir_log(f"[WARNING] No se pudo cargar la tabla tasabcv desde el destino: {e}")

        gru_codigo_len = 10
        with target.connect() as conn:
            res_dpgru_desc = conn.execute(text("DESCRIBE dpgru"))
            for col_row in res_dpgru_desc:
                col_name = col_row[0].decode('utf-8', errors='ignore') if isinstance(col_row[0], bytes) else col_row[0]
                if col_name.upper() == 'GRU_CODIGO':
                    type_str = col_row[1].decode('utf-8', errors='ignore') if isinstance(col_row[1], bytes) else col_row[1]
                    import re
                    m = re.search(r'\d+', type_str)
                    gru_codigo_len = int(m.group()) if m else 10
                    break

        # Obtener columnas y tipos de destino de manera compatible y robusta
        real_dpmovinv, dpmovinv_col_types = obtener_columnas_y_tipos(target, 'dpmovinv')
        dpmovinv_col_types = {k.upper(): v for k, v in dpmovinv_col_types.items()}
        dpmovinv_cols = set(dpmovinv_col_types.keys())
        
        real_dpdoccli, dpdoccli_col_types = obtener_columnas_y_tipos(target, 'dpdoccli')
        dpdoccli_col_types = {k.upper(): v for k, v in dpdoccli_col_types.items()}
        dpdoccli_cols = set(dpdoccli_col_types.keys())

        def asignar_factor_referencial(head_dict, row):
            val_factor = float(row.get('factorreferencial') or 1.0)
            if val_factor == 1.0 or val_factor == 0.0:
                doc_date_str = pd.to_datetime(row.get('DOC_FECHA')).strftime('%Y-%m-%d') if pd.notna(row.get('DOC_FECHA')) else None
                if doc_date_str and doc_date_str in tasabcv_rates:
                    val_factor = tasabcv_rates[doc_date_str]
                else:
                    val_factor = 1.0000

            if 'DOC_VALCA2' in dpdoccli_cols:
                head_dict['DOC_VALCA2'] = val_factor
                if 'DOC_VALCAM' in dpdoccli_cols:
                    head_dict['DOC_VALCAM'] = 1.0
            else:
                if 'DOC_VALCAM' in dpdoccli_cols:
                    head_dict['DOC_VALCAM'] = val_factor
            return val_factor

        real_dpdocclicta, dpdocclicta_col_types = obtener_columnas_y_tipos(target, 'dpdocclicta')
        dpdocclicta_col_types = {k.upper(): v for k, v in dpdocclicta_col_types.items()}
        dpdocclicta_cols = set(dpdocclicta_col_types.keys())

        real_dpdocfpitf, dpdocfpitf_col_types = obtener_columnas_y_tipos(target, 'dpdocfpitf')
        if real_dpdocfpitf:
            dpdocfpitf_col_types = {k.upper(): v for k, v in dpdocfpitf_col_types.items()}
            dpdocfpitf_cols = set(dpdocfpitf_col_types.keys())
        else:
            dpdocfpitf_col_types = {}
            dpdocfpitf_cols = set()

        # Obtener la fecha mínima para la migración de retenciones en modo automático
        min_auto_date = control_date_str
        if auto and settings.MIGRATE_RETENCIONES_IVA_VENTAS and not min_auto_date:
            try:
                with source.connect() as conn:
                    query_min_date = """
                        SELECT MIN(emision) 
                        FROM operti 
                        WHERE CAST(REPLACE(orden, '-', '') AS UNSIGNED) >= :next_control 
                          AND estatusdoc != '9' 
                          AND tipodoc IN ('FAC', 'N/D', 'N/C')
                    """
                    res_min = conn.execute(text(query_min_date), {"next_control": next_control}).scalar()
                    if res_min:
                        if hasattr(res_min, 'strftime'):
                            min_auto_date = res_min.strftime('%Y-%m-%d')
                        else:
                            min_auto_date = str(res_min)
                        escribir_log(f"Fecha mínima de facturación detectada para retenciones (fallback): {min_auto_date}")
            except Exception as e:
                escribir_log(f"[WARNING] Error al obtener fecha mínima para retenciones en auto-migración: {e}")

        # Verificar si existe el campo factorreferencial en la tabla operti de origen
        has_factorreferencial = False
        has_igtf_fields = False
        try:
            _, operti_cols_dict = obtener_columnas_y_tipos(source, 'operti')
            if 'FACTORREFERENCIAL' in operti_cols_dict:
                has_factorreferencial = True
                escribir_log("[INFO] El campo 'factorreferencial' existe en la tabla 'operti' de origen.")
            else:
                escribir_log("[INFO] El campo 'factorreferencial' NO existe en la tabla 'operti' de origen. Se usará valor por defecto 1.0.")
                
            if 'PRC_IGTF_6687' in operti_cols_dict and 'BASE_IGTF_6687' in operti_cols_dict and 'MONTO_IGTF_6687' in operti_cols_dict:
                has_igtf_fields = True
                escribir_log("[INFO] Los campos de IGTF (prc_igtf_6687, base_igtf_6687, monto_igtf_6687) existen en la tabla 'operti' de origen.")
            else:
                escribir_log("[INFO] Los campos de IGTF NO existen en la tabla 'operti' de origen.")
        except Exception as e:
            escribir_log(f"[WARNING] Error al verificar columnas de operti en origen: {e}")

        if auto:
            where_clause_header = """
                WHERE estatusdoc != '9'
                  AND (
                      (tipodoc IN ('FAC', 'N/D', 'N/C') AND CAST(REPLACE(orden, '-', '') AS UNSIGNED) >= :next_control)
                      OR
                      (:migrate_ret = 1 AND tipodoc = 'RET' AND emision >= :min_auto_date)
                  )
            """
            where_clause_details = "WHERE CAST(REPLACE(operti.orden, '-', '') AS UNSIGNED) >= :next_control AND operti.estatusdoc != '9' AND operti.tipodoc = 'FAC'"
        else:
            where_clause_header = """
                WHERE emision BETWEEN :fecha_desde AND :fecha_hasta
                  AND estatusdoc != '9'
                  AND (
                      tipodoc IN ('FAC', 'N/D', 'N/C')
                      OR
                      (:migrate_ret = 1 AND tipodoc = 'RET')
                  )
            """
            where_clause_details = "WHERE operti.emision BETWEEN :fecha_desde AND :fecha_hasta AND operti.estatusdoc != '9' AND operti.tipodoc = 'FAC'"

        select_factorref = "factorreferencial" if has_factorreferencial else "1.0 as factorreferencial"
        select_igtf = "prc_igtf_6687, base_igtf_6687, monto_igtf_6687" if has_igtf_fields else "0.0 as prc_igtf_6687, 0.0 as base_igtf_6687, 0.0 as monto_igtf_6687"

        query_header = f"""
            SELECT 
                agencia, tipodoc, documento, codcliente,
                CONCAT('000', agencia) as DOC_CODSUC,
                IF(tipodoc='FAC','FAV',IF(tipodoc='N/D','DEB',IF(tipodoc='N/C','CRE',IF(tipodoc='RET','RTI',tipodoc)))) as DOC_TIPDOC,
                IF(tipodoc='N/C' OR tipodoc='RET',-1,1) as DOC_CXC,
                CONCAT('00', documento) as DOC_NUMERO,
                orden as DOC_NUMFIS, emision as DOC_FECHA, vendedor as DOC_CODVEN, codcliente as DOC_CODIGO,
                'Bs' as DOC_CODMON, totalfinal as DOC_NETO, 0 as DOC_DCTO, '00000001' AS DOC_CENCOS,
                totimpuest as DOC_MTOIVA, IF(tipodoc='N/D' OR (tipodoc='N/C' AND totbruto=0), totneto, totbruto) as DOC_BASNET, vence as DOC_FCHVEN, 'AC' as DOC_ESTADO,
                1 AS DOC_ACT, IF(diascred>0,'CREDITO','CONTADO') AS DOC_CONDIC, diascred as DOC_PLAZO,
                {select_factorref}, {select_igtf}, 'N' as DOC_ZONANL, 'D' as DOC_TIPTRA, '000' as DOC_USUARI,
                RIGHT(fechayhora,8) DOC_HORA, 'N' AS DOC_DESTIN, 0 AS DOC_ANUFIS,
                IF(tipodoc='FAC' OR (tipodoc='N/C' AND tipo_nc='DEV'), 'V', 'D') as DOC_DOCORG, 1 AS DOC_IMPRES, '000000000000' AS DOC_CODTER,            
                'A' AS DOC_SERFIS, 'Libre' AS DOC_MODFIS, recepcion AS DOC_FCHREC,
                IF(tipodoc='FAC' OR COALESCE(referencia, '') = '', '', LPAD(TRIM(referencia), 10, '0')) as DOC_FACAFE,
                notas as DOC_NOTAS,
                referencia, tipo_nc, aplicadoa, refmanual, totbruto, totneto, totalfinal, codigoret
            FROM operti 
            {where_clause_header}
        """
        if doc_num_opt:
            query_header += "\n              AND TRIM(LEADING '0' FROM documento) = :doc_num"
        query_header += "\n            ORDER BY fechayhora, documento"

        query_details_bulk = f"""
            SELECT 
                opermv.codigo as MOV_CODIGO, CONCAT('000', opermv.agencia) as MOV_CODSUC, 'FAV' as MOV_TIPDOC,
                CONCAT('00', opermv.documento) as MOV_DOCUME, operti.codcliente as MOV_CODCTA, opermv.fechadoc as MOV_FECHA,
                RIGHT(opermv.fechayhora, 8) as MOV_HORA, opermv.cantidad as MOV_CANTID, opermv.preciounit as MOV_PRECIO,
                opermv.montoneto as MOV_TOTAL, IF(opermv.montoneto > 0, opermv.impuesto1 * 100 / opermv.montoneto, 0) as MOV_IVA,
                opermv.unidad as MOV_UNDMED, CONCAT('0', opermv.almacen) as MOV_CODALM, opermv.costounit as MOV_COSTO,
                0 as MOV_DESCUE, 'S000' AS MOV_CODTRA, 0 AS MOV_EXPORT, 'A' AS MOV_LISTA, 'I' AS MOV_TIPO,
                1 AS MOV_INVACT, 1 AS MOV_CXUND, IF(opermv.impuesto1 > 0, 'GN', 'EX') AS MOV_TIPIVA,
                -1 AS MOV_FISICO, -1 AS MOV_LOGICO, -1 AS MOV_CONTAB, 'V' AS MOV_APLORG, '00000001' AS MOV_CENCOS,
                opermv.agencia, opermv.tipodoc, opermv.documento, opermv.grupo as opermv_grupo
            FROM opermv
            INNER JOIN operti ON opermv.agencia = operti.agencia 
                             AND opermv.tipodoc = operti.tipodoc 
                             AND opermv.documento = operti.documento
            {where_clause_details}
        """
        if doc_num_opt:
            query_details_bulk += "\n              AND TRIM(LEADING '0' FROM operti.documento) = :doc_num"
        query_details_bulk += "\n            ORDER BY opermv.agencia, opermv.documento, opermv.codigo"

        escribir_log("Leyendo documentos de venta desde el origen...")
        migrate_ret_any = 1 if (settings.MIGRATE_RETENCIONES_IVA_VENTAS or settings.MIGRATE_RETENCIONES_ISLR_VENTAS) else 0
        if auto:
            query_params = {
                "next_control": next_control,
                "min_auto_date": min_auto_date or '9999-12-31',
                "migrate_ret": migrate_ret_any
            }
        else:
            query_params = {
                "fecha_desde": fecha_desde_str,
                "fecha_hasta": fecha_hasta_str,
                "migrate_ret": migrate_ret_any
            }
        if doc_num_opt:
            query_params["doc_num"] = doc_num_opt

        escribir_log("Leyendo documentos de venta desde PSKLOUD (origen)...")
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

        # Cargar mapeo de operti_diferencial para retenciones de IVA
        operti_dif_map = {}
        try:
            # Obtener los valores únicos de aplicadoa para las retenciones
            ret_docs = df_header[df_header['tipodoc'] == 'RET']
            if not ret_docs.empty:
                aplicadoa_list = ret_docs['aplicadoa'].dropna().astype(str).str.strip().unique().tolist()
                aplicadoa_list = [val for val in aplicadoa_list if val]
                if aplicadoa_list:
                    in_placeholders = ", ".join([f":ap_{i}" for i in range(len(aplicadoa_list))])
                    query_dif = f"SELECT documento, tipodoc FROM operti_diferencial WHERE documento IN ({in_placeholders})"
                    params_dif = {f"ap_{i}": val for i, val in enumerate(aplicadoa_list)}
                    
                    with source.connect() as conn_src:
                        res_dif = conn_src.execute(text(query_dif), params_dif).fetchall()
                        for doc_val, tip_val in res_dif:
                            if doc_val and tip_val:
                                doc_str = (doc_val.decode('utf-8', errors='ignore') if isinstance(doc_val, bytes) else str(doc_val)).strip()
                                tip_str = (tip_val.decode('utf-8', errors='ignore') if isinstance(tip_val, bytes) else str(tip_val)).strip()
                                operti_dif_map[doc_str.upper()] = tip_str.upper()
                                operti_dif_map[doc_str.lstrip('0').upper()] = tip_str.upper()
                    escribir_log(f"[INFO] Se cargaron {len(operti_dif_map)} referencias desde operti_diferencial.")
        except Exception as e:
            escribir_log(f"[WARNING] No se pudo cargar operti_diferencial: {e}")

        escribir_log("Leyendo detalles de venta desde el origen en lote...")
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

        devolmv_por_doc = {}
        nc_dev_docs = df_header[(df_header['tipodoc'] == 'N/C') & (df_header['tipo_nc'] == 'DEV')]
        if not nc_dev_docs.empty:
            aplicado_vals = nc_dev_docs['aplicadoa'].str.strip().unique().tolist()
            aplicado_vals = [v for v in aplicado_vals if v]
            if aplicado_vals:
                escribir_log(f"Leyendo detalles de devoluciones (devolmv) para {len(aplicado_vals)} documentos...")
                in_placeholder = ", ".join([f":ap_{i}" for i in range(len(aplicado_vals))])
                query_devolmv = f"""
                    SELECT 
                        codigo as MOV_CODIGO, CONCAT('000', agencia) as MOV_CODSUC, 'CRE' as MOV_TIPDOC,
                        documento as devol_doc, cantidad as MOV_CANTID, preciounit as MOV_PRECIO,
                        montoneto as MOV_TOTAL, timpueprc as MOV_IVA,
                        unidad as MOV_UNDMED, CONCAT('0', almacen) as MOV_CODALM, costounit as MOV_COSTO,
                        0 as MOV_DESCUE, 'S000' AS MOV_CODTRA, 0 AS MOV_EXPORT, 'A' AS MOV_LISTA, 'I' AS MOV_TIPO,
                        1 AS MOV_INVACT, 1 AS MOV_CXUND, IF(timpueprc > 0, 'GN', 'EX') AS MOV_TIPIVA,
                        -1 AS MOV_FISICO, -1 AS MOV_LOGICO, -1 AS MOV_CONTAB, 'V' AS MOV_APLORG, '00000001' AS MOV_CENCOS,
                        fechadoc as MOV_FECHA, '00:00:00' as MOV_HORA,
                        agencia, tipodoc, documento, grupo as opermv_grupo
                    FROM devolmv
                    WHERE documento IN ({in_placeholder})
                """
                params_devolmv = {f"ap_{i}": val for i, val in enumerate(aplicado_vals)}
                df_devolmv_all = pd.read_sql_query(
                    text(query_devolmv),
                    con=source,
                    params=params_devolmv
                )
                if not df_devolmv_all.empty:
                    for doc_val, group in df_devolmv_all.groupby('devol_doc'):
                        devolmv_por_doc[str(doc_val).strip()] = group

        headers_a_insertar = []
        detalles_a_insertar = []
        pending_updates = []
        invoice_lines_cache = {}

        cant_omitidos_duplicados = 0
        cant_omitidos_cliente = 0
        cant_omitidos_producto = 0
        cant_omitidos_sin_detalle = 0
        cant_aceptados = 0

        def get_invoice_lines(conn_target, inv_doc):
            if inv_doc in invoice_lines_cache:
                return invoice_lines_cache[inv_doc]
            query_inv = """
                SELECT MOV_ITEM, MOV_CODIGO, MOV_CANTID, MOV_EXPORT, MOV_PRECIO 
                FROM dpmovinv 
                WHERE MOV_TIPDOC = 'FAV' AND MOV_DOCUME = :inv_doc
            """
            res = conn_target.execute(text(query_inv), {"inv_doc": inv_doc}).fetchall()
            lines = [
                {
                    "MOV_ITEM": ((r[0].decode('utf-8', errors='ignore') if isinstance(r[0], bytes) else r[0]) if r[0] else ""),
                    "MOV_CODIGO": ((r[1].decode('utf-8', errors='ignore') if isinstance(r[1], bytes) else r[1]) if r[1] else ""),
                    "MOV_CANTID": float(r[2] or 0.0),
                    "MOV_EXPORT": float(r[3] or 0.0),
                    "MOV_PRECIO": float(r[4] or 0.0)
                }
                for r in res
            ]
            invoice_lines_cache[inv_doc] = lines
            return lines

        escribir_log("Iniciando validaciones de consistencia...")
        conn_target = target.connect()
        for idx, row in df_header.iterrows():
            agencia = row['agencia']
            tipodoc = row['tipodoc']
            documento = row['documento']

            doc_codsuc = row['DOC_CODSUC'].strip()
            doc_tipdoc = row['DOC_TIPDOC'].strip()
            doc_numero = row['DOC_NUMERO'].strip()
            codcliente = str(row['DOC_CODIGO']).strip()

            # --- NUEVA SECCIÓN: MIGRAR RETENCIONES ---
            if tipodoc.strip().upper() == 'RET':
                is_iva_ret = str(documento).strip().startswith('*')
                
                if is_iva_ret:
                    if not settings.MIGRATE_RETENCIONES_IVA_VENTAS:
                        continue
                        
                    referencia_clean = str(row.get('referencia', '') or '').strip().upper()
                    aplicadoa_clean = str(row.get('aplicadoa', '') or '').strip().zfill(10).upper()
                    
                    # Determinar rti_tipdoc priorizando el campo tipo_nc del propio documento RET
                    ret_tipo_nc = str(row.get('tipo_nc', '') or '').strip().upper()
                    if ret_tipo_nc in ['N/C', 'CRE']:
                        rti_tipdoc = 'CRE'
                    else:
                        tipodoc_orig = None
                        aplicadoa_upper = aplicadoa_clean.upper()
                        if operti_dif_map:
                            tipodoc_orig = operti_dif_map.get(aplicadoa_upper) or operti_dif_map.get(aplicadoa_upper.lstrip('0'))
                        
                        rti_tipdoc = 'CRE'
                        if tipodoc_orig:
                            if tipodoc_orig == 'FAC':
                                rti_tipdoc = 'FAV'
                            elif tipodoc_orig == 'N/C':
                                rti_tipdoc = 'CRE'
                            elif tipodoc_orig == 'N/D':
                                rti_tipdoc = 'DEB'
                            elif tipodoc_orig in ['FAV', 'CRE', 'DEB']:
                                rti_tipdoc = tipodoc_orig
    
                    # Evitar duplicados usando la combinación de (tipo_doc_aplicado, numero_aplicado) o el número de comprobante
                    is_duplicate = False
                    if (rti_tipdoc, aplicadoa_clean) in retenciones_existentes_doc:
                        is_duplicate = True
                    elif referencia_clean and referencia_clean in retenciones_existentes_numcli:
                        is_duplicate = True
    
                    if is_duplicate:
                        cant_omitidos_duplicados += 1
                        escribir_log(f"OMITIDO (Ya existe en destino) - Retención Comprobante: {referencia_clean} para Doc ({rti_tipdoc}): {aplicadoa_clean}", mostrar_pantalla=False)
                        continue
    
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
                            escribir_log(f"[ADVERTENCIA] OMITIDO (Cliente no existe en destino y no pudo crearse) - Cliente: {codcliente} | Retención Comprobante: {referencia_clean}")
                            continue
    
                    # Determinar si es RTI o RVI
                    if rti_tipdoc == 'CRE':
                        doc_tipo_ret = 'RVI'
                        doc_numero = str(next_rvi_num).zfill(10)
                        next_rvi_num += 1
                    else:
                        doc_tipo_ret = 'RTI'
                        doc_numero = str(next_rti_num).zfill(10)
                        next_rti_num += 1
    
                    # Buscar el vendedor y sucursal del documento asociado (FAV, CRE, DEB)
                    vendedor_asociado = "000001"
                    sucursal_asociada = "000001"
                    try:
                        found_in_batch = False
                        for h in headers_a_insertar:
                            if h.get('DOC_TIPDOC') == rti_tipdoc and h.get('DOC_NUMERO') == aplicadoa_clean:
                                vendedor_asociado = h.get('DOC_CODVEN', '000001')
                                sucursal_asociada = h.get('DOC_CODSUC', '000001')
                                found_in_batch = True
                                break
                        
                        if not found_in_batch:
                            res_fac = conn_target.execute(
                                text("SELECT DOC_CODVEN, DOC_CODSUC FROM dpdoccli WHERE DOC_TIPDOC = :tipdoc AND DOC_NUMERO = :fac_num"),
                                {"tipdoc": rti_tipdoc, "fac_num": aplicadoa_clean}
                            ).first()
                            if res_fac:
                                vendedor_asociado = res_fac[0] or "000001"
                                sucursal_asociada = res_fac[1] or "000001"
                    except Exception as e:
                        escribir_log(f"[WARNING] Error buscando documento asociado {aplicadoa_clean} ({rti_tipdoc}) para la retención: {e}")
    
                    # Armar el encabezado de dpdoccli para el documento RTI
                    head_dict = row.to_dict()
                    for col in ['agencia', 'tipodoc', 'documento', 'codcliente']:
                        head_dict.pop(col, None)
    
                    head_dict['DOC_NUMERO'] = doc_numero
                    head_dict['DOC_TIPDOC'] = doc_tipo_ret
                    head_dict['DOC_CODVEN'] = vendedor_asociado
                    head_dict['DOC_CODSUC'] = sucursal_asociada
                    
                    # Monto de la retención
                    monto_ret = abs(float(row.get('totpagos') or row.get('totalfinal') or 0.0))
                    head_dict['DOC_NETO'] = monto_ret
                    head_dict['DOC_DCTO'] = 0.00
                    head_dict['DOC_RECARG'] = 0.00
                    head_dict['DOC_OTROS'] = 0.00
                    head_dict['DOC_CENCOS'] = '00000001'
                    head_dict['DOC_CODMON'] = 'Bs'
                    head_dict['DOC_CONDIC'] = 'CONTADO'
                    head_dict['DOC_PLAZO'] = 0
                    head_dict['DOC_FCHVEN'] = row.get('DOC_FCHVEN') or row.get('DOC_FECHA')
                    head_dict['DOC_HORA'] = row.get('DOC_HORA') or datetime.now().strftime("%H:%M:%S")
                    head_dict['DOC_IMPOTR'] = 0.00
                    
                    factor_ref = asignar_factor_referencial(head_dict, row)
                        
                    head_dict['DOC_NUMMEM'] = 0
                    head_dict['DOC_FAVORI'] = 0
                    head_dict['DOC_ESTADO'] = 'AC'
                    head_dict['DOC_TIPTRA'] = 'D'
                    head_dict['DOC_RECNUM'] = ''
                    head_dict['DOC_CXC'] = -1
                    head_dict['DOC_NUMFIS'] = str(row.get('DOC_NUMFIS') or '').strip()
                    head_dict['DOC_DESTIN'] = 'N'
                    head_dict['DOC_CODTRA'] = '000001'
                    head_dict['DOC_USUARI'] = '001'
                    head_dict['DOC_DESCCO'] = ''
                    head_dict['DOC_ACT'] = 1
                    head_dict['DOC_SERFIS'] = 'A'
                    head_dict['DOC_NUMPAG'] = 1
                    head_dict['DOC_MODFIS'] = 'Libre'
                    head_dict['DOC_FACAFE'] = aplicadoa_clean
                    head_dict['DOC_FCHREC'] = '0000-00-00'
                    head_dict['DOC_MTOCOM'] = 0.00
                    head_dict['DOC_CBTNUM'] = '00000001'
                    head_dict['DOC_ANUFIS'] = 0
                    head_dict['DOC_NUMPER'] = ''
                    head_dict['DOC_ZONANL'] = 'N'
                    head_dict['DOC_DOCORG'] = 'R'
                    head_dict['DOC_GIRNUM'] = ''
                    head_dict['DOC_TIPAFE'] = ''
                    head_dict['DOC_IMPRES'] = 0
                    head_dict['DOC_INVMON'] = 0
                    head_dict['DOC_CREREC'] = 0
                    head_dict['DOC_NUMGTR'] = ''
                    head_dict['DOC_BASNET'] = 0.00
                    head_dict['DOC_PLAEXP'] = ''
                    head_dict['DOC_EXPEXP'] = ''
                    head_dict['DOC_MTOIVA'] = monto_ret
                    head_dict['DOC_SUCCLI'] = ''
                    head_dict['DOC_NUMIMP'] = 0
                    head_dict['DOC_ASODOC'] = ''
                    head_dict['DOC_CODTER'] = '000000000000'
                    head_dict['DOC_FILMAI'] = 0
                    head_dict['DOC_MTOEXE'] = 0.00
                    head_dict['DOC_TIPORG'] = ''
                    head_dict['DOC_CODPER'] = ''
                    head_dict['DOC_IVAREB'] = 0.00
                    
                    iva_bas = float(row.get('totneto') or 0.0)
                    head_dict['DOC_IVABAS'] = iva_bas
                    head_dict['DOC_BASITF'] = 0.00
                    head_dict['DOC_DI'] = 0.00
                    head_dict['DOC_MTOITF'] = 0.00
                    head_dict['DOC_PORITF'] = 0.00
    
                    headers_a_insertar.append(head_dict)
    
                    # Armar el detalle para dpdocclirti
                    porc_ret = 75.00
                    if iva_bas > 0:
                        porc_ret = round((monto_ret / iva_bas) * 100, 2)
    
                    ret_dict = {
                        'RTI_NUMTRA': '',
                        'RTI_TIPDOC': rti_tipdoc,
                        'RTI_NUMERO': aplicadoa_clean,
                        'RTI_PORCEN': porc_ret,
                        'RTI_CODSUC': sucursal_asociada,
                        'RTI_DOCTIP': doc_tipo_ret,
                        'RTI_DOCNUM': doc_numero,
                        'RTI_FECHA': row.get('DOC_FECHA'),
                        'RTI_CONTAB': '',
                        'RTI_TIPTRA': 'D',
                        'RTI_NUMCLI': referencia_clean,
                        'RTI_FCHDEC': row.get('DOC_FECHA')
                    }
                    retenciones_a_insertar.append(ret_dict)
                    retenciones_existentes_doc.add((rti_tipdoc, aplicadoa_clean))
                    if referencia_clean:
                        retenciones_existentes_numcli.add(referencia_clean)
    
                    cant_aceptados += 1
                    escribir_log(f"ACEPTADO ({doc_tipo_ret}) - Comprobante: {referencia_clean} | Factura: {aplicadoa_clean} | Monto: {monto_ret} | Porcentaje: {porc_ret}%", mostrar_pantalla=False)
                    continue

                else:
                    # ISLR retention logic
                    if not settings.MIGRATE_RETENCIONES_ISLR_VENTAS:
                        continue
                        
                    referencia_clean = str(row.get('referencia', '') or '').strip().upper()
                    aplicadoa_clean = str(row.get('aplicadoa', '') or '').strip().zfill(10).upper()
                    
                    # En el caso de ISLR, RXC_TIPDOC siempre es 'FAV'
                    rxc_tipdoc = 'FAV'

                    # Evitar duplicados
                    if (rxc_tipdoc, aplicadoa_clean) in retenciones_islr_existentes:
                        cant_omitidos_duplicados += 1
                        escribir_log(f"OMITIDO (Ya existe en destino) - Retención ISLR para Doc ({rxc_tipdoc}): {aplicadoa_clean}", mostrar_pantalla=False)
                        continue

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
                            escribir_log(f"[ADVERTENCIA] OMITIDO (Cliente no existe en destino y no pudo crearse) - Cliente: {codcliente} | Retención ISLR Comprobante: {referencia_clean}")
                            continue

                    # El tipo de documento de retencion para ISLR es 'RET'
                    doc_tipo_ret = 'RET'
                    doc_numero = str(next_ret_num).zfill(10)
                    next_ret_num += 1

                    # Buscar el vendedor y sucursal del documento asociado (FAV, CRE, DEB)
                    vendedor_asociado = "000001"
                    sucursal_asociada = "000001"
                    try:
                        found_in_batch = False
                        for h in headers_a_insertar:
                            if h.get('DOC_TIPDOC') == rxc_tipdoc and h.get('DOC_NUMERO') == aplicadoa_clean:
                                vendedor_asociado = h.get('DOC_CODVEN', '000001')
                                sucursal_asociada = h.get('DOC_CODSUC', '000001')
                                found_in_batch = True
                                break
                        
                        if not found_in_batch:
                            res_fac = conn_target.execute(
                                text("SELECT DOC_CODVEN, DOC_CODSUC FROM dpdoccli WHERE DOC_TIPDOC = :tipdoc AND DOC_NUMERO = :fac_num"),
                                {"tipdoc": rxc_tipdoc, "fac_num": aplicadoa_clean}
                            ).first()
                            if res_fac:
                                vendedor_asociado = res_fac[0] or "000001"
                                sucursal_asociada = res_fac[1] or "000001"
                    except Exception as e:
                        escribir_log(f"[WARNING] Error buscando documento asociado {aplicadoa_clean} ({rxc_tipdoc}) para la retención ISLR: {e}")

                    # Armar el encabezado de dpdoccli para el documento RET
                    head_dict = row.to_dict()
                    for col in ['agencia', 'tipodoc', 'documento', 'codcliente']:
                        head_dict.pop(col, None)

                    head_dict['DOC_NUMERO'] = doc_numero
                    head_dict['DOC_TIPDOC'] = doc_tipo_ret
                    head_dict['DOC_CODVEN'] = vendedor_asociado
                    head_dict['DOC_CODSUC'] = sucursal_asociada
                    
                    # Monto de la retención
                    monto_ret = abs(float(row.get('totpagos') or row.get('totalfinal') or 0.0))
                    head_dict['DOC_NETO'] = monto_ret
                    head_dict['DOC_DCTO'] = 0.00
                    head_dict['DOC_RECARG'] = 0.00
                    head_dict['DOC_OTROS'] = 0.00
                    head_dict['DOC_CENCOS'] = '00000001'
                    head_dict['DOC_CODMON'] = 'Bs'
                    head_dict['DOC_CONDIC'] = 'CREDITO'
                    head_dict['DOC_PLAZO'] = 7
                    head_dict['DOC_FCHVEN'] = row.get('DOC_FCHVEN') or row.get('DOC_FECHA')
                    head_dict['DOC_HORA'] = row.get('DOC_HORA') or datetime.now().strftime("%H:%M:%S")
                    head_dict['DOC_IMPOTR'] = 0.00
                    
                    factor_ref = asignar_factor_referencial(head_dict, row)
                        
                    head_dict['DOC_NUMMEM'] = 0
                    head_dict['DOC_FAVORI'] = 0
                    head_dict['DOC_ESTADO'] = 'PA'
                    head_dict['DOC_TIPTRA'] = 'D'
                    head_dict['DOC_RECNUM'] = ''
                    head_dict['DOC_CXC'] = -1
                    head_dict['DOC_NUMFIS'] = str(row.get('DOC_NUMFIS') or '').strip()
                    head_dict['DOC_DESTIN'] = 'N'
                    head_dict['DOC_CODTRA'] = '000001'
                    head_dict['DOC_USUARI'] = '002'
                    head_dict['DOC_DESCCO'] = ''
                    head_dict['DOC_ACT'] = 1
                    head_dict['DOC_SERFIS'] = 'A'
                    head_dict['DOC_NUMPAG'] = 1
                    head_dict['DOC_MODFIS'] = 'Libre'
                    head_dict['DOC_FACAFE'] = aplicadoa_clean
                    head_dict['DOC_FCHREC'] = '0000-00-00'
                    head_dict['DOC_MTOCOM'] = 0.00
                    head_dict['DOC_CBTNUM'] = '09000001'
                    head_dict['DOC_ANUFIS'] = 0
                    head_dict['DOC_NUMPER'] = ''
                    head_dict['DOC_ZONANL'] = 'N'
                    head_dict['DOC_DOCORG'] = 'R'
                    head_dict['DOC_GIRNUM'] = ''
                    head_dict['DOC_TIPAFE'] = ''
                    head_dict['DOC_IMPRES'] = 0
                    head_dict['DOC_INVMON'] = 0
                    head_dict['DOC_CREREC'] = 0
                    head_dict['DOC_NUMGTR'] = ''
                    head_dict['DOC_BASNET'] = 0.00
                    head_dict['DOC_PLAEXP'] = ''
                    head_dict['DOC_EXPEXP'] = ''
                    head_dict['DOC_MTOIVA'] = 0.00
                    head_dict['DOC_SUCCLI'] = ''
                    head_dict['DOC_NUMIMP'] = 0
                    head_dict['DOC_ASODOC'] = ''
                    head_dict['DOC_CODTER'] = '000000000000'
                    head_dict['DOC_FILMAI'] = 0
                    head_dict['DOC_MTOEXE'] = 0.00
                    head_dict['DOC_TIPORG'] = ''
                    head_dict['DOC_CODPER'] = ''
                    head_dict['DOC_IVAREB'] = 0.00
                    
                    base_mto = float(row.get('totneto') or 0.0)
                    head_dict['DOC_IVABAS'] = 0.00
                    head_dict['DOC_BASITF'] = 0.00
                    head_dict['DOC_DI'] = 0.00
                    head_dict['DOC_MTOITF'] = 0.00
                    head_dict['DOC_PORITF'] = 0.00
                    
                    if 'DOC_VALCA2' in dpdoccli_cols:
                        head_dict['DOC_VALCA2'] = factor_ref
                        if 'DOC_VALCAM' in dpdoccli_cols:
                            head_dict['DOC_VALCAM'] = 1.0
                    else:
                        if 'DOC_VALCAM' in dpdoccli_cols:
                            head_dict['DOC_VALCAM'] = factor_ref

                    headers_a_insertar.append(head_dict)

                    # Armar el detalle para dpdoccliislr
                    porc_ret = 0.00
                    if base_mto > 0:
                        porc_ret = round((monto_ret / base_mto) * 100, 2)

                    codigoret_str = str(row.get('codigoret', '') or '').strip()
                    codcon_str = codigoret_str.zfill(3)
                    descri_str = retenc_map.get(codigoret_str, f"RETENCION ISLR {codigoret_str}")[:80]

                    islr_dict = {
                        'RXC_TIPDOC': rxc_tipdoc,
                        'RXC_NUMDOC': aplicadoa_clean,
                        'RXC_MTOBAS': base_mto,
                        'RXC_PORCEN': porc_ret,
                        'RXC_MTOSUJ': base_mto,
                        'RXC_MTODED': 0.00,
                        'RXC_MTORET': monto_ret,
                        'RXC_FECHA': row.get('DOC_FECHA'),
                        'RXC_INTEGR': '',
                        'RXC_CODCON': codcon_str,
                        'RXC_CODSUC': sucursal_asociada,
                        'RXC_DESCRI': descri_str,
                        'RXC_DOCTIP': doc_tipo_ret,
                        'RXC_DOCNUM': doc_numero,
                        'RXC_TIPTRA': 'D',
                        'RXC_CODEQI': codcon_str
                    }
                    retenciones_islr_a_insertar.append(islr_dict)
                    retenciones_islr_existentes.add((rxc_tipdoc, aplicadoa_clean))

                    cant_aceptados += 1
                    escribir_log(f"ACEPTADO ({doc_tipo_ret} ISLR) - Comprobante: {referencia_clean} | Factura: {aplicadoa_clean} | Monto: {monto_ret} | Porcentaje: {porc_ret}%", mostrar_pantalla=False)
                    continue
            # --- FIN SECCIÓN RETENCIONES ---

            doc_key = (doc_codsuc.upper(), doc_tipdoc.upper(), doc_numero.upper())

            if doc_key in documentos_set:
                cant_omitidos_duplicados += 1
                escribir_log(f"OMITIDO (Ya existe en destino) - Doc: {doc_codsuc}-{doc_numero}", mostrar_pantalla=False)
                continue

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
                    escribir_log(f"[ADVERTENCIA] OMITIDO (Cliente no existe en destino y no pudo crearse) - Cliente: {codcliente} | Doc: {doc_codsuc}-{doc_numero}")
                    continue

            codvendedor = str(row['DOC_CODVEN']).strip()
            codvendedor_padded = codvendedor.zfill(6)
            if codvendedor_padded.upper() not in vendedores_actualizados_set:
                nombre_vend = migrar_vendedor_faltante(source, target, codvendedor)
                if nombre_vend:
                    vendedores_actualizados_set.add(codvendedor_padded.upper())
                    vendedores_set.add(codvendedor_padded.upper())
                    if nombre_vend == 'Actualizado':
                        vendedores_actualizados.append(codvendedor)
                    elif nombre_vend != 'Existente':
                        vendedores_creados.append((codvendedor, nombre_vend))
                else:
                    escribir_log(f"[ADVERTENCIA] Vendedor {codvendedor} no existe en {SISTEMA_ORIGEN} y no pudo crearse en {SISTEMA_DESTINO}. Asignando vendedor por defecto '000001'.")
                    codvendedor_padded = "000001"

            # Si es Nota de Débito (N/D), procesamos directamente su distribución contable en dpdocclicta
            if tipodoc.strip().upper() == 'N/D':
                mto_iva = float(row['DOC_MTOIVA'] or 0.0)
                por_iva = 16.00 if mto_iva > 0 else 0.00
                tip_iva = 'GN' if mto_iva > 0 else 'EX'
                
                notas_str = str(row.get('DOC_NOTAS', '') or '').strip().upper()
                if not notas_str:
                    notas_str = "NOTA DE DEBITO"
                ref_str = str(row.get('DOC_FACAFE', '') or '').strip().lstrip('0')
                if ref_str:
                    descri_cta = f"{notas_str} FACT. N° {ref_str}"
                else:
                    descri_cta = notas_str
                    
                det_cta = {
                    'CCD_TIPDOC': doc_tipdoc,
                    'CCD_NUMERO': doc_numero,
                    'CCD_DESCRI': descri_cta[:60],
                    'CCD_MONTO': float(row['DOC_BASNET'] or 0.0),
                    'CCD_CODSUC': doc_codsuc,
                    'CCD_TIPTRA': 'D',
                    'CCD_TIPIVA': tip_iva,
                    'CCD_PORIVA': por_iva,
                    'CCD_CODCTA': settings.DEB_CODCTA,
                    'CCD_ITEM': '0001',
                    'CCD_CENCOS': row.get('DOC_CENCOS', '00000001'),
                    'CCD_ACT': 1,
                    'CCD_CTAEGR': settings.DEB_CODCTA,
                    'CCD_DOCREF': '',
                    'CCD_TIPCTA': 'C',
                    'CCD_TOTAL': 0.00,
                    'CCD_CTAMOD': '000000'
                }
                
                cuentas_a_insertar.append(det_cta)
                
                # Armar el encabezado de dpdoccli para la Nota de Débito
                head_dict = row.to_dict()
                for col in ['agencia', 'tipodoc', 'documento', 'codcliente', 'DOC_NOTAS']:
                    head_dict.pop(col, None)
                    
                head_dict['DOC_CODVEN'] = codvendedor_padded
                head_dict['DOC_RECARG'] = 0.00
                head_dict['DOC_OTROS'] = 0.00
                head_dict['DOC_IMPOTR'] = 0.00
                
                factor_ref = asignar_factor_referencial(head_dict, row)
                    
                head_dict['DOC_NUMMEM'] = 0
                head_dict['DOC_FAVORI'] = 0
                head_dict['DOC_RECNUM'] = ''
                head_dict['DOC_CODTRA'] = '000001'
                head_dict['DOC_DESCCO'] = ''
                head_dict['DOC_NUMPAG'] = 1
                head_dict['DOC_MTOCOM'] = 0.00
                head_dict['DOC_CBTNUM'] = ''
                head_dict['DOC_NUMPER'] = ''
                head_dict['DOC_GIRNUM'] = ''
                head_dict['DOC_TIPAFE'] = ''
                head_dict['DOC_INVMON'] = 0
                head_dict['DOC_CREREC'] = 0
                head_dict['DOC_NUMGTR'] = ''
                head_dict['DOC_PLAEXP'] = ''
                head_dict['DOC_EXPEXP'] = ''
                head_dict['DOC_SUCCLI'] = ''
                head_dict['DOC_NUMIMP'] = 0
                head_dict['DOC_ASODOC'] = ''
                head_dict['DOC_FILMAI'] = 0
                head_dict['DOC_MTOEXE'] = 0.00
                head_dict['DOC_TIPORG'] = ''
                head_dict['DOC_CODPER'] = ''
                head_dict['DOC_IVAREB'] = 0.00
                mto_iva = float(head_dict.get('DOC_MTOIVA') or 0.0)
                head_dict['DOC_IVABS'] = mto_iva
                head_dict['DOC_IVABAS'] = mto_iva
                prc_igtf = float(row.get('prc_igtf_6687') or 0.0)
                base_igtf = float(row.get('base_igtf_6687') or 0.0)
                monto_igtf = float(row.get('monto_igtf_6687') or 0.0)
                
                divisor = factor_ref if factor_ref > 0 else 1.0
                head_dict['DOC_PORITF'] = prc_igtf
                head_dict['DOC_BASITF'] = base_igtf / divisor
                head_dict['DOC_MTOITF'] = monto_igtf / divisor
                
                total_final = float(head_dict.get('DOC_NETO') or 0.0)
                if factor_ref > 0:
                    head_dict['DOC_DI'] = total_final / factor_ref
                else:
                    head_dict['DOC_DI'] = 0.00
                
                headers_a_insertar.append(head_dict)
                if monto_igtf > 0:
                    igtf_record = {
                        'DFI_CAJBCO': 0,
                        'DFI_CODIGO': head_dict['DOC_CODIGO'],
                        'DFI_CODMON': '$',
                        'DFI_CODSUC': head_dict['DOC_CODSUC'],
                        'DFI_DI': base_igtf / divisor,
                        'DFI_ITEM': '001',
                        'DFI_MONTO': base_igtf,
                        'DFI_NUMERO': head_dict['DOC_NUMERO'],
                        'DFI_TIPDOC': head_dict['DOC_TIPDOC'],
                        'DFI_TIPO': 'EFED',
                        'DFI_TIPTRA': 'D',
                        'DFI_DOCORG': head_dict.get('DOC_DOCORG', 'V')
                    }
                    igtf_records_a_insertar.append(igtf_record)
                    
                    # Generar cabecera ITF adicional en dpdoccli
                    itf_doc_numero = str(next_itf_num).zfill(10)
                    next_itf_num += 1
                    itf_header = {
                        'DOC_TIPDOC': 'ITF',
                        'DOC_CODIGO': head_dict['DOC_CODIGO'],
                        'DOC_NUMERO': itf_doc_numero,
                        'DOC_FECHA': head_dict['DOC_FECHA'],
                        'DOC_CODVEN': head_dict['DOC_CODVEN'],
                        'DOC_CODSUC': head_dict['DOC_CODSUC'],
                        'DOC_NETO': monto_igtf,
                        'DOC_DCTO': 0.00,
                        'DOC_RECARG': 0.00,
                        'DOC_OTROS': 0.00,
                        'DOC_CENCOS': '00000001',
                        'DOC_CODMON': 'Bs',
                        'DOC_CONDIC': 'CONTADO',
                        'DOC_PLAZO': 0,
                        'DOC_FCHVEN': head_dict['DOC_FCHVEN'],
                        'DOC_HORA': head_dict['DOC_HORA'],
                        'DOC_IMPOTR': 0.00,
                        'DOC_VALCAM': 1.0000,
                        'DOC_NUMMEM': 0,
                        'DOC_FAVORI': 0,
                        'DOC_ESTADO': 'AC',
                        'DOC_TIPTRA': 'D',
                        'DOC_RECNUM': '',
                        'DOC_CXC': 1,
                        'DOC_NUMFIS': head_dict['DOC_NUMFIS'],
                        'DOC_DESTIN': 'N',
                        'DOC_CODTRA': '000001',
                        'DOC_USUARI': '000',
                        'DOC_DESCCO': '',
                        'DOC_ACT': 1,
                        'DOC_SERFIS': 'A',
                        'DOC_NUMPAG': 1,
                        'DOC_MODFIS': 'Libre',
                        'DOC_FACAFE': head_dict['DOC_NUMERO'],
                        'DOC_FCHREC': head_dict['DOC_FCHREC'],
                        'DOC_MTOCOM': 0.00,
                        'DOC_CBTNUM': '',
                        'DOC_ANUFIS': 0,
                        'DOC_NUMPER': '',
                        'DOC_ZONANL': 'N',
                        'DOC_DOCORG': 'D',
                        'DOC_GIRNUM': '',
                        'DOC_TIPAFE': head_dict['DOC_TIPDOC'],
                        'DOC_IMPRES': 1,
                        'DOC_INVMON': 0,
                        'DOC_CREREC': 0,
                        'DOC_NUMGTR': '',
                        'DOC_BASNET': head_dict['DOC_BASNET'],
                        'DOC_PLAEXP': '',
                        'DOC_EXPEXP': '',
                        'DOC_MTOIVA': head_dict['DOC_MTOIVA'],
                        'DOC_SUCCLI': '',
                        'DOC_NUMIMP': 0,
                        'DOC_ASODOC': '',
                        'DOC_CODTER': '000000000000',
                        'DOC_FILMAI': 0,
                        'DOC_MTOEXE': 0.00,
                        'DOC_TIPORG': '',
                        'DOC_CODPER': '',
                        'DOC_IVAREB': 0.00,
                        'DOC_IVABAS': head_dict['DOC_MTOIVA'],
                        'DOC_BASITF': base_igtf / divisor,
                        'DOC_DI': monto_igtf / divisor,
                        'DOC_MTOITF': monto_igtf / divisor,
                        'DOC_PORITF': prc_igtf,
                        'DOC_VALCA2': factor_ref
                    }
                    headers_a_insertar.append(itf_header)
                cant_aceptados += 1
                escribir_log(f"ACEPTADO (N/D) - Doc: {doc_codsuc}-{doc_numero} | Cliente: {codcliente}", mostrar_pantalla=False)
                continue

            # Si es Nota de Crédito (N/C), procesamos
            if tipodoc.strip().upper() == 'N/C':
                tipo_nc = str(row.get('tipo_nc', '')).strip().upper()
                inv_num = obtener_factura_asociada_nc(row)
                inv_num_padded = inv_num.zfill(10) if inv_num else None
                
                # Determinar si es devolución de productos o descuento
                if tipo_nc == 'DEV':
                    # Es devolución
                    aplicado_doc = str(row.get('aplicadoa', '')).strip()
                    df_doc_details = devolmv_por_doc.get(aplicado_doc)
                    
                    if df_doc_details is None or len(df_doc_details) == 0:
                        cant_omitidos_sin_detalle += 1
                        escribir_log(f"[ADVERTENCIA] OMITIDO (N/C DEV sin renglones en devolmv) - Doc: {doc_codsuc}-{doc_numero}")
                        continue
                        
                    nc_valida = True
                    lineas_temp = []
                    
                    # Cargar líneas de factura original en target para poder relacionar
                    inv_lines = []
                    if inv_num_padded:
                        try:
                            inv_lines = get_invoice_lines(conn_target, inv_num_padded)
                        except Exception as e:
                            escribir_log(f"[ADVERTENCIA] Error cargando líneas de factura {inv_num_padded}: {e}")
                            
                    for item_idx, det_row in df_doc_details.reset_index(drop=True).iterrows():
                        cod_producto = str(det_row['MOV_CODIGO']).strip()
                        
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
                                escribir_log(f"[ERROR] OMITIDO (N/C invalidada - Producto {cod_producto} no existe en destino y no pudo crearse) - Doc: {doc_codsuc}-{doc_numero}")
                                nc_valida = False
                                break

                        grupo_orig = det_row.get('opermv_grupo')
                        if pd.notna(grupo_orig) and str(grupo_orig).strip():
                            grupo_padded = str(grupo_orig).strip().zfill(gru_codigo_len)
                            if grupo_padded.upper() not in grupos_set:
                                if migrar_grupo_faltante(source, target, grupo_orig, gru_codigo_len):
                                    grupos_set.add(grupo_padded.upper())

                        det_dict = det_row.to_dict()
                        det_dict['MOV_ITEM'] = str(item_idx + 1).zfill(5)
                        det_dict['MOV_DOCUME'] = doc_numero
                        det_dict['MOV_CODCTA'] = codcliente
                        
                        und_med = str(det_dict.get('MOV_UNDMED')).strip().upper() if pd.notna(det_dict.get('MOV_UNDMED')) else "UND"
                        if und_med not in ['KGS', 'UND']:
                            und_med = 'UND'
                        det_dict['MOV_UNDMED'] = und_med
                        
                        fecha_dt = pd.to_datetime(det_dict['MOV_FECHA'])
                        fecha_str = fecha_dt.strftime('%Y-%m-%d') if pd.notna(fecha_dt) else ""
                        hora_str = str(det_dict['MOV_HORA']).strip() if pd.notna(det_dict['MOV_HORA']) else "00:00:00"
                        
                        det_dict['MOV_USUARI'] = '000'
                        det_dict['MOV_FCHHOR'] = f"{fecha_str} {hora_str}"
                        
                        det_dict['MOV_CODCOM'] = ''
                        
                        # Buscar línea de factura para asociar e incrementar cantidad devuelta (MOV_EXPORT)
                        cant_retornada = float(det_dict.get('MOV_CANTID') or 0.0)
                        matched_line = None
                        if inv_lines:
                            for l in inv_lines:
                                if l["MOV_CODIGO"].strip().upper() == cod_producto.upper():
                                    if l["MOV_CANTID"] - l["MOV_EXPORT"] >= cant_retornada:
                                        matched_line = l
                                        break
                            if not matched_line:
                                for l in inv_lines:
                                    if l["MOV_CODIGO"].strip().upper() == cod_producto.upper():
                                        matched_line = l
                                        break
                                        
                        if matched_line:
                            det_dict['MOV_ITEM_A'] = matched_line['MOV_ITEM']
                            det_dict['MOV_ASOTIP'] = 'FAV'
                            det_dict['MOV_ASODOC'] = doc_numero
                            
                            pending_updates.append({
                                "inv_doc": inv_num_padded,
                                "inv_item": matched_line["MOV_ITEM"],
                                "qty_to_add": cant_retornada,
                                "prod_code": cod_producto
                            })
                            matched_line["MOV_EXPORT"] += cant_retornada
                        else:
                            det_dict['MOV_ITEM_A'] = ''
                            det_dict['MOV_ASOTIP'] = ''
                            det_dict['MOV_ASODOC'] = ''
                            if inv_num_padded:
                                escribir_log(f"[ADVERTENCIA] No se encontró renglón coincidente para producto {cod_producto} en factura {inv_num_padded} para la Nota de Crédito {doc_numero}.", mostrar_pantalla=False)

                        det_dict['MOV_IMPOTR'] = 0.00
                        det_dict['MOV_NUMMEM'] = 0
                        det_dict['MOV_CODVEN'] = ''
                        det_dict['MOV_DESCUE'] = float(det_dict.get('MOV_DESCUE')) if pd.notna(det_dict.get('MOV_DESCUE')) else 0.00
                        det_dict['MOV_EXPORT'] = 0.000
                        det_dict['MOV_COSTO'] = float(det_dict.get('MOV_COSTO')) if pd.notna(det_dict.get('MOV_COSTO')) else 0.00
                        det_dict['MOV_MTOCOM'] = 0.00
                        det_dict['MOV_IMPORT'] = 0.000
                        det_dict['MOV_CDESC'] = ''
                        det_dict['MOV_IMPPRO'] = 0.00
                        det_dict['MOV_EXPEND'] = 0.00
                        det_dict['MOV_BANDA'] = 0.00
                        det_dict['MOV_LOTE'] = ''
                        
                        for i in range(1, 11):
                            det_dict[f'MOV_TALL{str(i).zfill(2)}'] = 0
                            
                        det_dict['MOV_FCHVEN'] = None
                        det_dict['MOV_ITEM_C'] = ''
                        det_dict['MOV_CODPER'] = ''
                        det_dict['MOV_EXPRES'] = ''
                        det_dict['MOV_CAPAC'] = 0
                        det_dict['MOV_CAPAP'] = 0
                        det_dict['MOV_FILMAI'] = 0
                        det_dict['MOV_CXUNDE'] = 0.000
                        det_dict['MOV_NUMCLA'] = 0
                        det_dict['MOV_MTOCLA'] = 0.00
                        det_dict['MOV_METCOS'] = ''
                        det_dict['MOV_REGAUD'] = 0
                        det_dict['MOV_NUMPAR'] = ''
                        
                        lineas_temp.append(det_dict)

                    if not nc_valida:
                        continue
                        
                    # Armar el encabezado de dpdoccli para la Nota de Crédito por Devolución
                    head_dict = row.to_dict()
                    for col in ['agencia', 'tipodoc', 'documento', 'codcliente', 'tipo_nc', 'aplicadoa', 'refmanual', 'totbruto', 'totneto', 'totalfinal']:
                        head_dict.pop(col, None)
                        
                    head_dict['DOC_CODVEN'] = codvendedor_padded
                    head_dict['DOC_RECARG'] = 0.00
                    head_dict['DOC_OTROS'] = 0.00
                    head_dict['DOC_IMPOTR'] = 0.00
                    
                    factor_ref = asignar_factor_referencial(head_dict, row)
                        
                    head_dict['DOC_NUMMEM'] = 0
                    head_dict['DOC_FAVORI'] = 0
                    head_dict['DOC_RECNUM'] = ''
                    head_dict['DOC_CODTRA'] = '000001'
                    head_dict['DOC_DESCCO'] = ''
                    head_dict['DOC_NUMPAG'] = 1
                    head_dict['DOC_FACAFE'] = inv_num_padded if inv_num_padded else ''
                    head_dict['DOC_MTOCOM'] = 0.00
                    head_dict['DOC_CBTNUM'] = ''
                    head_dict['DOC_NUMPER'] = ''
                    head_dict['DOC_GIRNUM'] = ''
                    head_dict['DOC_TIPAFE'] = ''
                    head_dict['DOC_INVMON'] = 0
                    head_dict['DOC_CREREC'] = 0
                    head_dict['DOC_NUMGTR'] = ''
                    head_dict['DOC_PLAEXP'] = ''
                    head_dict['DOC_EXPEXP'] = ''
                    head_dict['DOC_SUCCLI'] = ''
                    head_dict['DOC_NUMIMP'] = 0
                    head_dict['DOC_ASODOC'] = ''
                    head_dict['DOC_FILMAI'] = 0
                    head_dict['DOC_MTOEXE'] = 0.00
                    head_dict['DOC_TIPORG'] = ''
                    head_dict['DOC_CODPER'] = ''
                    head_dict['DOC_IVAREB'] = 0.00
                    mto_iva = float(head_dict.get('DOC_MTOIVA') or 0.0)
                    head_dict['DOC_IVABS'] = mto_iva
                    head_dict['DOC_IVABAS'] = mto_iva
                    prc_igtf = float(row.get('prc_igtf_6687') or 0.0)
                    base_igtf = float(row.get('base_igtf_6687') or 0.0)
                    monto_igtf = float(row.get('monto_igtf_6687') or 0.0)
                    
                    divisor = factor_ref if factor_ref > 0 else 1.0
                    head_dict['DOC_PORITF'] = prc_igtf
                    head_dict['DOC_BASITF'] = base_igtf / divisor
                    head_dict['DOC_MTOITF'] = monto_igtf / divisor
                    
                    # Calcular DOC_ESTADO: PA si total de la NC es igual al total de la FAC asociada, si no AC
                    total_nc = float(row.get('totalfinal') or 0.0)
                    doc_estado = 'AC'
                    if inv_num_padded:
                        try:
                            query_fac_tot = "SELECT DOC_NETO FROM dpdoccli WHERE DOC_TIPDOC = 'FAV' AND DOC_NUMERO = :inv_num"
                            res_fac_tot = conn_target.execute(text(query_fac_tot), {"inv_num": inv_num_padded}).first()
                            if res_fac_tot:
                                total_fac = float(res_fac_tot[0] or 0.0)
                                if abs(total_nc - total_fac) < 0.01:
                                    doc_estado = 'PA'
                        except Exception as e:
                            escribir_log(f"[ADVERTENCIA] Error obteniendo total de factura {inv_num_padded}: {e}")
                    head_dict['DOC_ESTADO'] = doc_estado
                    
                    total_final = float(head_dict.get('DOC_NETO') or 0.0)
                    if factor_ref > 0:
                        head_dict['DOC_DI'] = total_final / factor_ref
                    else:
                        head_dict['DOC_DI'] = 0.00
                    
                    headers_a_insertar.append(head_dict)
                    if monto_igtf > 0:
                        igtf_record = {
                            'DFI_CAJBCO': 0,
                            'DFI_CODIGO': head_dict['DOC_CODIGO'],
                            'DFI_CODMON': '$',
                            'DFI_CODSUC': head_dict['DOC_CODSUC'],
                            'DFI_DI': base_igtf / divisor,
                            'DFI_ITEM': '001',
                            'DFI_MONTO': base_igtf,
                            'DFI_NUMERO': head_dict['DOC_NUMERO'],
                            'DFI_TIPDOC': head_dict['DOC_TIPDOC'],
                            'DFI_TIPO': 'EFED',
                            'DFI_TIPTRA': 'D',
                            'DFI_DOCORG': head_dict.get('DOC_DOCORG', 'V')
                        }
                        igtf_records_a_insertar.append(igtf_record)
                        
                        # Generar cabecera ITF adicional en dpdoccli
                        itf_doc_numero = str(next_itf_num).zfill(10)
                        next_itf_num += 1
                        itf_header = {
                            'DOC_TIPDOC': 'ITF',
                            'DOC_CODIGO': head_dict['DOC_CODIGO'],
                            'DOC_NUMERO': itf_doc_numero,
                            'DOC_FECHA': head_dict['DOC_FECHA'],
                            'DOC_CODVEN': head_dict['DOC_CODVEN'],
                            'DOC_CODSUC': head_dict['DOC_CODSUC'],
                            'DOC_NETO': monto_igtf,
                            'DOC_DCTO': 0.00,
                            'DOC_RECARG': 0.00,
                            'DOC_OTROS': 0.00,
                            'DOC_CENCOS': '00000001',
                            'DOC_CODMON': 'Bs',
                            'DOC_CONDIC': 'CONTADO',
                            'DOC_PLAZO': 0,
                            'DOC_FCHVEN': head_dict['DOC_FCHVEN'],
                            'DOC_HORA': head_dict['DOC_HORA'],
                            'DOC_IMPOTR': 0.00,
                            'DOC_VALCAM': 1.0000,
                            'DOC_NUMMEM': 0,
                            'DOC_FAVORI': 0,
                            'DOC_ESTADO': 'AC',
                            'DOC_TIPTRA': 'D',
                            'DOC_RECNUM': '',
                            'DOC_CXC': 1,
                            'DOC_NUMFIS': head_dict['DOC_NUMFIS'],
                            'DOC_DESTIN': 'N',
                            'DOC_CODTRA': '000001',
                            'DOC_USUARI': '000',
                            'DOC_DESCCO': '',
                            'DOC_ACT': 1,
                            'DOC_SERFIS': 'A',
                            'DOC_NUMPAG': 1,
                            'DOC_MODFIS': 'Libre',
                            'DOC_FACAFE': head_dict['DOC_NUMERO'],
                            'DOC_FCHREC': head_dict['DOC_FCHREC'],
                            'DOC_MTOCOM': 0.00,
                            'DOC_CBTNUM': '',
                            'DOC_ANUFIS': 0,
                            'DOC_NUMPER': '',
                            'DOC_ZONANL': 'N',
                            'DOC_DOCORG': 'D',
                            'DOC_GIRNUM': '',
                            'DOC_TIPAFE': head_dict['DOC_TIPDOC'],
                            'DOC_IMPRES': 1,
                            'DOC_INVMON': 0,
                            'DOC_CREREC': 0,
                            'DOC_NUMGTR': '',
                            'DOC_BASNET': head_dict['DOC_BASNET'],
                            'DOC_PLAEXP': '',
                            'DOC_EXPEXP': '',
                            'DOC_MTOIVA': head_dict['DOC_MTOIVA'],
                            'DOC_SUCCLI': '',
                            'DOC_NUMIMP': 0,
                            'DOC_ASODOC': '',
                            'DOC_CODTER': '000000000000',
                            'DOC_FILMAI': 0,
                            'DOC_MTOEXE': 0.00,
                            'DOC_TIPORG': '',
                            'DOC_CODPER': '',
                            'DOC_IVAREB': 0.00,
                            'DOC_IVABAS': head_dict['DOC_MTOIVA'],
                            'DOC_BASITF': base_igtf / divisor,
                            'DOC_DI': monto_igtf / divisor,
                            'DOC_MTOITF': monto_igtf / divisor,
                            'DOC_PORITF': prc_igtf,
                            'DOC_VALCA2': factor_ref
                        }
                        headers_a_insertar.append(itf_header)
                    
                    for line in lineas_temp:
                        for col in ['agencia', 'tipodoc', 'documento', 'devol_doc']:
                            line.pop(col, None)
                        detalles_a_insertar.append(line)
                        
                    cant_aceptados += 1
                    escribir_log(f"ACEPTADO (N/C DEV) - Doc: {doc_codsuc}-{doc_numero} | Cliente: {codcliente} | Líneas: {len(lineas_temp)} | Estado: {doc_estado}", mostrar_pantalla=False)
                    continue

                else:
                    # Es nota de crédito financiera / descuento
                    mto_iva = float(row['DOC_MTOIVA'] or 0.0)
                    por_iva = 16.00 if mto_iva > 0 else 0.00
                    tip_iva = 'GN' if mto_iva > 0 else 'EX'
                    
                    notas_str = str(row.get('DOC_NOTAS', '') or '').strip().upper()
                    if not notas_str:
                        notas_str = "NOTA DE CREDITO"
                    
                    if inv_num:
                        descri_cta = f"{notas_str} FACT. N° {inv_num.lstrip('0')}"
                    else:
                        descri_cta = notas_str
                        
                    det_cta = {
                        'CCD_TIPDOC': doc_tipdoc,
                        'CCD_NUMERO': doc_numero,
                        'CCD_DESCRI': descri_cta[:60],
                        'CCD_MONTO': float(row['DOC_BASNET'] or 0.0),
                        'CCD_CODSUC': doc_codsuc,
                        'CCD_TIPTRA': 'D',
                        'CCD_TIPIVA': tip_iva,
                        'CCD_PORIVA': por_iva,
                        'CCD_CODCTA': settings.CRE_CODCTA,
                        'CCD_ITEM': '0001',
                        'CCD_CENCOS': row.get('DOC_CENCOS', '00000001'),
                        'CCD_ACT': 1,
                        'CCD_CTAEGR': settings.CRE_CODCTA,
                        'CCD_DOCREF': '',
                        'CCD_TIPCTA': 'C',
                        'CCD_TOTAL': 0.00,
                        'CCD_CTAMOD': '000000'
                    }
                    
                    cuentas_a_insertar.append(det_cta)
                    
                    # Armar el encabezado de dpdoccli para la Nota de Crédito por Descuento
                    head_dict = row.to_dict()
                    for col in ['agencia', 'tipodoc', 'documento', 'codcliente', 'tipo_nc', 'aplicadoa', 'refmanual', 'totbruto', 'totneto', 'totalfinal', 'DOC_NOTAS']:
                        head_dict.pop(col, None)
                        
                    head_dict['DOC_CODVEN'] = codvendedor_padded
                    head_dict['DOC_RECARG'] = 0.00
                    head_dict['DOC_OTROS'] = 0.00
                    head_dict['DOC_IMPOTR'] = 0.00
                    
                    factor_ref = asignar_factor_referencial(head_dict, row)
                        
                    head_dict['DOC_NUMMEM'] = 0
                    head_dict['DOC_FAVORI'] = 0
                    head_dict['DOC_RECNUM'] = ''
                    head_dict['DOC_CODTRA'] = '000001'
                    head_dict['DOC_DESCCO'] = ''
                    head_dict['DOC_NUMPAG'] = 1
                    head_dict['DOC_FACAFE'] = inv_num_padded if inv_num_padded else ''
                    head_dict['DOC_MTOCOM'] = 0.00
                    head_dict['DOC_CBTNUM'] = ''
                    head_dict['DOC_NUMPER'] = ''
                    head_dict['DOC_GIRNUM'] = ''
                    head_dict['DOC_TIPAFE'] = ''
                    head_dict['DOC_INVMON'] = 0
                    head_dict['DOC_CREREC'] = 0
                    head_dict['DOC_NUMGTR'] = ''
                    head_dict['DOC_PLAEXP'] = ''
                    head_dict['DOC_EXPEXP'] = ''
                    head_dict['DOC_SUCCLI'] = ''
                    head_dict['DOC_NUMIMP'] = 0
                    head_dict['DOC_ASODOC'] = ''
                    head_dict['DOC_FILMAI'] = 0
                    head_dict['DOC_MTOEXE'] = 0.00
                    head_dict['DOC_TIPORG'] = ''
                    head_dict['DOC_CODPER'] = ''
                    head_dict['DOC_IVAREB'] = 0.00
                    mto_iva = float(head_dict.get('DOC_MTOIVA') or 0.0)
                    head_dict['DOC_IVABS'] = mto_iva
                    head_dict['DOC_IVABAS'] = mto_iva
                    prc_igtf = float(row.get('prc_igtf_6687') or 0.0)
                    base_igtf = float(row.get('base_igtf_6687') or 0.0)
                    monto_igtf = float(row.get('monto_igtf_6687') or 0.0)
                    
                    divisor = factor_ref if factor_ref > 0 else 1.0
                    head_dict['DOC_PORITF'] = prc_igtf
                    head_dict['DOC_BASITF'] = base_igtf / divisor
                    head_dict['DOC_MTOITF'] = monto_igtf / divisor
                    
                    # Calcular DOC_ESTADO: PA si total de la NC es igual al total de la FAC asociada, si no AC
                    total_nc = float(row.get('totalfinal') or 0.0)
                    doc_estado = 'AC'
                    if inv_num_padded:
                        try:
                            query_fac_tot = "SELECT DOC_NETO FROM dpdoccli WHERE DOC_TIPDOC = 'FAV' AND DOC_NUMERO = :inv_num"
                            res_fac_tot = conn_target.execute(text(query_fac_tot), {"inv_num": inv_num_padded}).first()
                            if res_fac_tot:
                                total_fac = float(res_fac_tot[0] or 0.0)
                                if abs(total_nc - total_fac) < 0.01:
                                    doc_estado = 'PA'
                        except Exception as e:
                            escribir_log(f"[ADVERTENCIA] Error obteniendo total de factura {inv_num_padded}: {e}")
                    head_dict['DOC_ESTADO'] = doc_estado
                    
                    total_final = float(head_dict.get('DOC_NETO') or 0.0)
                    if factor_ref > 0:
                        head_dict['DOC_DI'] = total_final / factor_ref
                    else:
                        head_dict['DOC_DI'] = 0.00
                    
                    headers_a_insertar.append(head_dict)
                    if monto_igtf > 0:
                        igtf_record = {
                            'DFI_CAJBCO': 0,
                            'DFI_CODIGO': head_dict['DOC_CODIGO'],
                            'DFI_CODMON': '$',
                            'DFI_CODSUC': head_dict['DOC_CODSUC'],
                            'DFI_DI': base_igtf / divisor,
                            'DFI_ITEM': '001',
                            'DFI_MONTO': base_igtf,
                            'DFI_NUMERO': head_dict['DOC_NUMERO'],
                            'DFI_TIPDOC': head_dict['DOC_TIPDOC'],
                            'DFI_TIPO': 'EFED',
                            'DFI_TIPTRA': 'D',
                            'DFI_DOCORG': head_dict.get('DOC_DOCORG', 'V')
                        }
                        igtf_records_a_insertar.append(igtf_record)
                        
                        # Generar cabecera ITF adicional en dpdoccli
                        itf_doc_numero = str(next_itf_num).zfill(10)
                        next_itf_num += 1
                        itf_header = {
                            'DOC_TIPDOC': 'ITF',
                            'DOC_CODIGO': head_dict['DOC_CODIGO'],
                            'DOC_NUMERO': itf_doc_numero,
                            'DOC_FECHA': head_dict['DOC_FECHA'],
                            'DOC_CODVEN': head_dict['DOC_CODVEN'],
                            'DOC_CODSUC': head_dict['DOC_CODSUC'],
                            'DOC_NETO': monto_igtf,
                            'DOC_DCTO': 0.00,
                            'DOC_RECARG': 0.00,
                            'DOC_OTROS': 0.00,
                            'DOC_CENCOS': '00000001',
                            'DOC_CODMON': 'Bs',
                            'DOC_CONDIC': 'CONTADO',
                            'DOC_PLAZO': 0,
                            'DOC_FCHVEN': head_dict['DOC_FCHVEN'],
                            'DOC_HORA': head_dict['DOC_HORA'],
                            'DOC_IMPOTR': 0.00,
                            'DOC_VALCAM': 1.0000,
                            'DOC_NUMMEM': 0,
                            'DOC_FAVORI': 0,
                            'DOC_ESTADO': 'AC',
                            'DOC_TIPTRA': 'D',
                            'DOC_RECNUM': '',
                            'DOC_CXC': 1,
                            'DOC_NUMFIS': head_dict['DOC_NUMFIS'],
                            'DOC_DESTIN': 'N',
                            'DOC_CODTRA': '000001',
                            'DOC_USUARI': '000',
                            'DOC_DESCCO': '',
                            'DOC_ACT': 1,
                            'DOC_SERFIS': 'A',
                            'DOC_NUMPAG': 1,
                            'DOC_MODFIS': 'Libre',
                            'DOC_FACAFE': head_dict['DOC_NUMERO'],
                            'DOC_FCHREC': head_dict['DOC_FCHREC'],
                            'DOC_MTOCOM': 0.00,
                            'DOC_CBTNUM': '',
                            'DOC_ANUFIS': 0,
                            'DOC_NUMPER': '',
                            'DOC_ZONANL': 'N',
                            'DOC_DOCORG': 'D',
                            'DOC_GIRNUM': '',
                            'DOC_TIPAFE': head_dict['DOC_TIPDOC'],
                            'DOC_IMPRES': 1,
                            'DOC_INVMON': 0,
                            'DOC_CREREC': 0,
                            'DOC_NUMGTR': '',
                            'DOC_BASNET': head_dict['DOC_BASNET'],
                            'DOC_PLAEXP': '',
                            'DOC_EXPEXP': '',
                            'DOC_MTOIVA': head_dict['DOC_MTOIVA'],
                            'DOC_SUCCLI': '',
                            'DOC_NUMIMP': 0,
                            'DOC_ASODOC': '',
                            'DOC_CODTER': '000000000000',
                            'DOC_FILMAI': 0,
                            'DOC_MTOEXE': 0.00,
                            'DOC_TIPORG': '',
                            'DOC_CODPER': '',
                            'DOC_IVAREB': 0.00,
                            'DOC_IVABAS': head_dict['DOC_MTOIVA'],
                            'DOC_BASITF': base_igtf / divisor,
                            'DOC_DI': monto_igtf / divisor,
                            'DOC_MTOITF': monto_igtf / divisor,
                            'DOC_PORITF': prc_igtf,
                            'DOC_VALCA2': factor_ref
                        }
                        headers_a_insertar.append(itf_header)
                    cant_aceptados += 1
                    escribir_log(f"ACEPTADO (N/C PPG) - Doc: {doc_codsuc}-{doc_numero} | Cliente: {codcliente} | Estado: {doc_estado}", mostrar_pantalla=False)
                    continue

            detail_key = f"{str(agencia).strip()}|{str(tipodoc).strip()}|{str(documento).strip()}"
            df_doc_details = detalles_por_doc.get(detail_key)

            if df_doc_details is None or len(df_doc_details) == 0:
                cant_omitidos_sin_detalle += 1
                escribir_log(f"[ADVERTENCIA] OMITIDO (Sin detalles en origen) - Doc: {doc_codsuc}-{doc_numero}")
                continue

            factura_valida = True
            lineas_temp = []

            for item_idx, det_row in df_doc_details.reset_index(drop=True).iterrows():
                cod_producto = str(det_row['MOV_CODIGO']).strip()
                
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
                        escribir_log(f"[ERROR] OMITIDO (Factura invalidada - Producto {cod_producto} no existe en destino y no pudo crearse) - Doc: {doc_codsuc}-{doc_numero}")
                        factura_valida = False
                        break

                grupo_orig = det_row.get('opermv_grupo')
                if pd.notna(grupo_orig) and str(grupo_orig).strip():
                    grupo_padded = str(grupo_orig).strip().zfill(gru_codigo_len)
                    if grupo_padded.upper() not in grupos_set:
                        if migrar_grupo_faltante(source, target, grupo_orig, gru_codigo_len):
                            grupos_set.add(grupo_padded.upper())

                det_dict = det_row.to_dict()
                det_dict['MOV_ITEM'] = str(item_idx + 1).zfill(5)
                
                und_med = str(det_dict.get('MOV_UNDMED')).strip().upper() if pd.notna(det_dict.get('MOV_UNDMED')) else "UND"
                if und_med not in ['KGS', 'UND']:
                    und_med = 'UND'
                det_dict['MOV_UNDMED'] = und_med
                
                fecha_dt = pd.to_datetime(det_dict['MOV_FECHA'])
                fecha_str = fecha_dt.strftime('%Y-%m-%d') if pd.notna(fecha_dt) else ""
                hora_str = str(det_dict['MOV_HORA']).strip() if pd.notna(det_dict['MOV_HORA']) else "00:00:00"
                
                det_dict['MOV_USUARI'] = '000'
                det_dict['MOV_FCHHOR'] = f"{fecha_str} {hora_str}"
                
                det_dict['MOV_CODCOM'] = ''
                det_dict['MOV_ITEM_A'] = ''
                det_dict['MOV_IMPOTR'] = 0.00
                det_dict['MOV_NUMMEM'] = 0
                det_dict['MOV_ASOTIP'] = ''
                det_dict['MOV_ASODOC'] = ''
                det_dict['MOV_CODVEN'] = ''
                det_dict['MOV_DESCUE'] = float(det_dict.get('MOV_DESCUE')) if pd.notna(det_dict.get('MOV_DESCUE')) else 0.00
                det_dict['MOV_EXPORT'] = 0.000
                det_dict['MOV_COSTO'] = float(det_dict.get('MOV_COSTO')) if pd.notna(det_dict.get('MOV_COSTO')) else 0.00
                det_dict['MOV_MTOCOM'] = 0.00
                det_dict['MOV_IMPORT'] = 0.000
                det_dict['MOV_CDESC'] = ''
                det_dict['MOV_IMPPRO'] = 0.00
                det_dict['MOV_EXPEND'] = 0.00
                det_dict['MOV_BANDA'] = 0.00
                det_dict['MOV_LOTE'] = ''
                
                for i in range(1, 11):
                    det_dict[f'MOV_TALL{str(i).zfill(2)}'] = 0
                    
                det_dict['MOV_FCHVEN'] = None
                det_dict['MOV_ITEM_C'] = ''
                det_dict['MOV_CODPER'] = ''
                det_dict['MOV_EXPRES'] = ''
                det_dict['MOV_CAPAC'] = 0
                det_dict['MOV_CAPAP'] = 0
                det_dict['MOV_FILMAI'] = 0
                det_dict['MOV_CXUNDE'] = 0.000
                det_dict['MOV_NUMCLA'] = 0
                det_dict['MOV_MTOCLA'] = 0.00
                det_dict['MOV_METCOS'] = ''
                det_dict['MOV_REGAUD'] = 0
                det_dict['MOV_NUMPAR'] = ''
                
                lineas_temp.append(det_dict)

            if factura_valida:
                head_dict = row.to_dict()
                for col in ['agencia', 'tipodoc', 'documento', 'codcliente']:
                    head_dict.pop(col, None)
                    
                head_dict['DOC_CODVEN'] = codvendedor_padded
                head_dict['DOC_RECARG'] = 0.00
                head_dict['DOC_OTROS'] = 0.00
                head_dict['DOC_IMPOTR'] = 0.00
                
                factor_ref = asignar_factor_referencial(head_dict, row)
                    
                head_dict['DOC_NUMMEM'] = 0
                head_dict['DOC_FAVORI'] = 0
                head_dict['DOC_RECNUM'] = ''
                head_dict['DOC_CODTRA'] = '000001'
                head_dict['DOC_DESCCO'] = ''
                head_dict['DOC_NUMPAG'] = 1
                head_dict['DOC_FACAFE'] = ''
                head_dict['DOC_MTOCOM'] = 0.00
                head_dict['DOC_CBTNUM'] = ''
                head_dict['DOC_NUMPER'] = ''
                head_dict['DOC_GIRNUM'] = ''
                head_dict['DOC_TIPAFE'] = ''
                head_dict['DOC_INVMON'] = 0
                head_dict['DOC_CREREC'] = 0
                head_dict['DOC_NUMGTR'] = ''
                head_dict['DOC_PLAEXP'] = ''
                head_dict['DOC_EXPEXP'] = ''
                head_dict['DOC_SUCCLI'] = ''
                head_dict['DOC_NUMIMP'] = 0
                head_dict['DOC_ASODOC'] = ''
                head_dict['DOC_FILMAI'] = 0
                head_dict['DOC_MTOEXE'] = 0.00
                head_dict['DOC_TIPORG'] = ''
                head_dict['DOC_CODPER'] = ''
                head_dict['DOC_IVAREB'] = 0.00
                mto_iva = float(head_dict.get('DOC_MTOIVA') or 0.0)
                head_dict['DOC_IVABS'] = mto_iva
                head_dict['DOC_IVABAS'] = mto_iva
                prc_igtf = float(row.get('prc_igtf_6687') or 0.0)
                base_igtf = float(row.get('base_igtf_6687') or 0.0)
                monto_igtf = float(row.get('monto_igtf_6687') or 0.0)
                
                divisor = factor_ref if factor_ref > 0 else 1.0
                head_dict['DOC_PORITF'] = prc_igtf
                head_dict['DOC_BASITF'] = base_igtf / divisor
                head_dict['DOC_MTOITF'] = monto_igtf / divisor
                
                # Calcular DOC_DI = totalfinal / factorreferencial
                total_final = float(head_dict.get('DOC_NETO') or 0.0)
                factor_ref_orig = float(row.get('factorreferencial') or 0.0)
                if factor_ref_orig > 0:
                    head_dict['DOC_DI'] = total_final / factor_ref_orig
                elif factor_ref > 0:
                    head_dict['DOC_DI'] = total_final / factor_ref
                else:
                    head_dict['DOC_DI'] = 0.00
                
                headers_a_insertar.append(head_dict)
                if monto_igtf > 0:
                    igtf_record = {
                        'DFI_CAJBCO': 0,
                        'DFI_CODIGO': head_dict['DOC_CODIGO'],
                        'DFI_CODMON': '$',
                        'DFI_CODSUC': head_dict['DOC_CODSUC'],
                        'DFI_DI': base_igtf / divisor,
                        'DFI_ITEM': '001',
                        'DFI_MONTO': base_igtf,
                        'DFI_NUMERO': head_dict['DOC_NUMERO'],
                        'DFI_TIPDOC': head_dict['DOC_TIPDOC'],
                        'DFI_TIPO': 'EFED',
                        'DFI_TIPTRA': 'D',
                        'DFI_DOCORG': head_dict.get('DOC_DOCORG', 'V')
                    }
                    igtf_records_a_insertar.append(igtf_record)
                    
                    # Generar cabecera ITF adicional en dpdoccli
                    itf_doc_numero = str(next_itf_num).zfill(10)
                    next_itf_num += 1
                    itf_header = {
                        'DOC_TIPDOC': 'ITF',
                        'DOC_CODIGO': head_dict['DOC_CODIGO'],
                        'DOC_NUMERO': itf_doc_numero,
                        'DOC_FECHA': head_dict['DOC_FECHA'],
                        'DOC_CODVEN': head_dict['DOC_CODVEN'],
                        'DOC_CODSUC': head_dict['DOC_CODSUC'],
                        'DOC_NETO': monto_igtf,
                        'DOC_DCTO': 0.00,
                        'DOC_RECARG': 0.00,
                        'DOC_OTROS': 0.00,
                        'DOC_CENCOS': '00000001',
                        'DOC_CODMON': 'Bs',
                        'DOC_CONDIC': 'CONTADO',
                        'DOC_PLAZO': 0,
                        'DOC_FCHVEN': head_dict['DOC_FCHVEN'],
                        'DOC_HORA': head_dict['DOC_HORA'],
                        'DOC_IMPOTR': 0.00,
                        'DOC_VALCAM': 1.0000,
                        'DOC_NUMMEM': 0,
                        'DOC_FAVORI': 0,
                        'DOC_ESTADO': 'AC',
                        'DOC_TIPTRA': 'D',
                        'DOC_RECNUM': '',
                        'DOC_CXC': 1,
                        'DOC_NUMFIS': head_dict['DOC_NUMFIS'],
                        'DOC_DESTIN': 'N',
                        'DOC_CODTRA': '000001',
                        'DOC_USUARI': '000',
                        'DOC_DESCCO': '',
                        'DOC_ACT': 1,
                        'DOC_SERFIS': 'A',
                        'DOC_NUMPAG': 1,
                        'DOC_MODFIS': 'Libre',
                        'DOC_FACAFE': head_dict['DOC_NUMERO'],
                        'DOC_FCHREC': head_dict['DOC_FCHREC'],
                        'DOC_MTOCOM': 0.00,
                        'DOC_CBTNUM': '',
                        'DOC_ANUFIS': 0,
                        'DOC_NUMPER': '',
                        'DOC_ZONANL': 'N',
                        'DOC_DOCORG': 'D',
                        'DOC_GIRNUM': '',
                        'DOC_TIPAFE': head_dict['DOC_TIPDOC'],
                        'DOC_IMPRES': 1,
                        'DOC_INVMON': 0,
                        'DOC_CREREC': 0,
                        'DOC_NUMGTR': '',
                        'DOC_BASNET': head_dict['DOC_BASNET'],
                        'DOC_PLAEXP': '',
                        'DOC_EXPEXP': '',
                        'DOC_MTOIVA': head_dict['DOC_MTOIVA'],
                        'DOC_SUCCLI': '',
                        'DOC_NUMIMP': 0,
                        'DOC_ASODOC': '',
                        'DOC_CODTER': '000000000000',
                        'DOC_FILMAI': 0,
                        'DOC_MTOEXE': 0.00,
                        'DOC_TIPORG': '',
                        'DOC_CODPER': '',
                        'DOC_IVAREB': 0.00,
                        'DOC_IVABAS': head_dict['DOC_MTOIVA'],
                        'DOC_BASITF': base_igtf / divisor,
                        'DOC_DI': monto_igtf / divisor,
                        'DOC_MTOITF': monto_igtf / divisor,
                        'DOC_PORITF': prc_igtf,
                        'DOC_VALCA2': factor_ref
                    }
                    headers_a_insertar.append(itf_header)

                for line in lineas_temp:
                    for col in ['agencia', 'tipodoc', 'documento']:
                        line.pop(col, None)
                    detalles_a_insertar.append(line)

                cant_aceptados += 1
                escribir_log(f"ACEPTADO - Doc: {doc_codsuc}-{doc_numero} | Cliente: {codcliente} | Líneas: {len(lineas_temp)}", mostrar_pantalla=False)
        
        conn_target.close()

        if headers_a_insertar:
            headers_filtrados = []
            for head_item in headers_a_insertar:
                head_item_sanitized = sanitizar_valores_dict({k.upper(): v for k, v in head_item.items()}, dpdoccli_col_types)
                headers_filtrados.append(head_item_sanitized)
                
            df_headers_insert = pd.DataFrame(headers_filtrados)
            
            detalles_filtrados = []
            for det_item in detalles_a_insertar:
                det_item_sanitized = sanitizar_valores_dict({k.upper(): v for k, v in det_item.items()}, dpmovinv_col_types)
                detalles_filtrados.append(det_item_sanitized)
                
            df_detalles_insert = pd.DataFrame(detalles_filtrados)

            # Convertir fechas de manera segura con fallbacks
            df_headers_insert['DOC_FECHA'] = safe_date_conversion(df_headers_insert['DOC_FECHA']).fillna(datetime.now().date())
            df_headers_insert['DOC_FCHVEN'] = safe_date_conversion(df_headers_insert['DOC_FCHVEN']).fillna(df_headers_insert['DOC_FECHA'])
            if 'DOC_FCHREC' in df_headers_insert.columns:
                df_headers_insert['DOC_FCHREC'] = safe_date_conversion(df_headers_insert['DOC_FCHREC']).fillna(df_headers_insert['DOC_FECHA'])

            if not df_detalles_insert.empty:
                df_detalles_insert['MOV_FECHA'] = safe_date_conversion(df_detalles_insert['MOV_FECHA']).fillna(datetime.now().date())

            escribir_log(f"Insertando {len(df_headers_insert)} encabezados y {len(df_detalles_insert)} lineas de detalle en el destino...")
            
            with target.begin() as conn:
                df_headers_insert.to_sql('dpdoccli', con=conn, if_exists='append', index=False, method='multi', chunksize=500)
                if not df_detalles_insert.empty:
                    df_detalles_insert.to_sql('dpmovinv', con=conn, if_exists='append', index=False, method='multi', chunksize=1000)
                
                # Ejecutar actualizaciones de cantidad devuelta (MOV_EXPORT) en las facturas afectadas
                if pending_updates:
                    escribir_log(f"Actualizando cantidad devuelta (MOV_EXPORT) en {len(pending_updates)} renglones de facturas afectadas...")
                    for upd in pending_updates:
                        conn.execute(
                            text("UPDATE dpmovinv SET MOV_EXPORT = MOV_EXPORT + :qty WHERE MOV_TIPDOC = 'FAV' AND MOV_DOCUME = :inv_doc AND MOV_ITEM = :inv_item"),
                            {"qty": upd["qty_to_add"], "inv_doc": upd["inv_doc"], "inv_item": upd["inv_item"]}
                        )

            if cuentas_a_insertar:
                if real_dpdocclicta:
                    cuentas_filtradas = []
                    for cta_item in cuentas_a_insertar:
                        cta_item_sanitized = sanitizar_valores_dict({k.upper(): v for k, v in cta_item.items()}, dpdocclicta_col_types)
                        cuentas_filtradas.append(cta_item_sanitized)
                        
                    df_cuentas_insert = pd.DataFrame(cuentas_filtradas)
                    escribir_log(f"Insertando {len(df_cuentas_insert)} registros de cuentas en dpdocclicta...")
                    with target.begin() as conn:
                        df_cuentas_insert.to_sql('dpdocclicta', con=conn, if_exists='append', index=False, method='multi', chunksize=500)
                else:
                    escribir_log("[INFO] La tabla dpdocclicta no existe en el destino, omitiendo inserción de cuentas contables.")

            if retenciones_a_insertar:
                real_dpdocclirti, dpdocclirti_col_types = obtener_columnas_y_tipos(target, 'dpdocclirti')
                if real_dpdocclirti:
                    dpdocclirti_col_types = {k.upper(): v for k, v in dpdocclirti_col_types.items()}
                    
                    retenciones_filtradas = []
                    for ret_item in retenciones_a_insertar:
                        ret_item_sanitized = sanitizar_valores_dict({k.upper(): v for k, v in ret_item.items()}, dpdocclirti_col_types)
                        retenciones_filtradas.append(ret_item_sanitized)
                        
                    df_retenciones_insert = pd.DataFrame(retenciones_filtradas)
                    
                    # Convertir fechas de manera segura
                    df_retenciones_insert['RTI_FECHA'] = safe_date_conversion(df_retenciones_insert['RTI_FECHA']).fillna(datetime.now().date())
                    if 'RTI_FCHDEC' in df_retenciones_insert.columns:
                        df_retenciones_insert['RTI_FCHDEC'] = safe_date_conversion(df_retenciones_insert['RTI_FCHDEC']).fillna(df_retenciones_insert['RTI_FECHA'])
                    
                    escribir_log(f"Insertando {len(df_retenciones_insert)} registros de retenciones en dpdocclirti...")
                    with target.begin() as conn:
                        df_retenciones_insert.to_sql('dpdocclirti', con=conn, if_exists='append', index=False, method='multi', chunksize=500)
                else:
                    escribir_log("[INFO] La tabla dpdocclirti no existe en el destino, omitiendo inserción de retenciones.")

            if retenciones_islr_a_insertar:
                real_dpdoccliislr, dpdoccliislr_col_types = obtener_columnas_y_tipos(target, 'dpdoccliislr')
                if real_dpdoccliislr:
                    dpdoccliislr_col_types = {k.upper(): v for k, v in dpdoccliislr_col_types.items()}
                    
                    retenciones_islr_filtradas = []
                    for ret_item in retenciones_islr_a_insertar:
                        ret_item_sanitized = sanitizar_valores_dict({k.upper(): v for k, v in ret_item.items()}, dpdoccliislr_col_types)
                        retenciones_islr_filtradas.append(ret_item_sanitized)
                        
                    df_retenciones_islr_insert = pd.DataFrame(retenciones_islr_filtradas)
                    
                    # Convertir fechas de manera segura
                    df_retenciones_islr_insert['RXC_FECHA'] = safe_date_conversion(df_retenciones_islr_insert['RXC_FECHA']).fillna(datetime.now().date())
                    
                    escribir_log(f"Insertando {len(df_retenciones_islr_insert)} registros de retenciones ISLR en dpdoccliislr...")
                    with target.begin() as conn:
                        df_retenciones_islr_insert.to_sql('dpdoccliislr', con=conn, if_exists='append', index=False, method='multi', chunksize=500)
                else:
                    escribir_log("[INFO] La tabla dpdoccliislr no existe en el destino, omitiendo inserción de retenciones ISLR.")

            if igtf_records_a_insertar:
                if real_dpdocfpitf:
                    igtf_filtrados = []
                    for igtf_item in igtf_records_a_insertar:
                        igtf_item_sanitized = sanitizar_valores_dict({k.upper(): v for k, v in igtf_item.items()}, dpdocfpitf_col_types)
                        igtf_filtrados.append(igtf_item_sanitized)
                        
                    df_igtf_insert = pd.DataFrame(igtf_filtrados)
                    escribir_log(f"Insertando {len(df_igtf_insert)} registros de IGTF en dpdocfpitf...")
                    with target.begin() as conn:
                        df_igtf_insert.to_sql('dpdocfpitf', con=conn, if_exists='append', index=False, method='multi', chunksize=500)
                else:
                    escribir_log("[INFO] La tabla dpdocfpitf no existe en el destino, omitiendo inserción de registros de IGTF.")

            escribir_log("[OK] Migracion completada con exito en la base de datos.")
        else:
            escribir_log("No hay documentos válidos nuevos para migrar en este rango de fechas.")
 
        console.print("\n[bold green]=== RESUMEN MIGRACION ===[/]")
        console.print(f"Documentos procesados del origen: [bold]{len(df_header)}[/]")
        console.print(f"Documentos ya existentes (omitidos): {cant_omitidos_duplicados}")
        console.print(f"Documentos omitidos por Cliente no existente: {cant_omitidos_cliente}")
        console.print(f"Documentos omitidos por Producto no existente: {cant_omitidos_producto}")
        console.print(f"Documentos omitidos por no tener detalles (FAC): {cant_omitidos_sin_detalle}")
        console.print(f"Documentos insertados exitosamente: [bold green]{cant_aceptados}[/]")
        console.print(f"Lineas de detalle insertadas (dpmovinv): [bold green]{len(detalles_a_insertar)}[/]")
        console.print(f"Lineas de cuenta (N/D o N/C Desc) insertadas (dpdocclicta): [bold green]{len(cuentas_a_insertar)}[/]")
        console.print(f"Retenciones de IVA insertadas (dpdocclirti): [bold green]{len(retenciones_a_insertar)}[/]")
        console.print(f"Retenciones de ISLR insertadas (dpdoccliislr): [bold green]{len(retenciones_islr_a_insertar)}[/]")
        console.print(f"Registros de IGTF insertados (dpdocfpitf): [bold green]{len(igtf_records_a_insertar)}[/]")
        
        console.print(f"Clientes creados: [bold]{len(clientes_creados)}[/]")
        if clientes_creados:
            for cod, nom in clientes_creados:
                console.print(f"  - [cyan]{cod}[/]: {nom}")
                
        console.print(f"Clientes actualizados: [bold]{len(clientes_actualizados)}[/]")
        if clientes_actualizados:
            for cod in clientes_actualizados:
                console.print(f"  - [cyan]{cod}[/]")
                
        console.print(f"Productos creados : [bold]{len(productos_creados)}[/]")
        if productos_creados:
            for cod, desc in productos_creados:
                console.print(f"  - [cyan]{cod}[/]: {desc}")

        console.print(f"Productos actualizados: [bold]{len(productos_actualizados)}[/]")
        if productos_actualizados:
            for cod in productos_actualizados:
                console.print(f"  - [cyan]{cod}[/]")

        console.print(f"Vendedores creados: [bold]{len(vendedores_creados)}[/]")
        if vendedores_creados:
            for cod, nom in vendedores_creados:
                console.print(f"  - [cyan]{cod}[/]: {nom}")

        console.print(f"Vendedores actualizados: [bold]{len(vendedores_actualizados)}[/]")
        if vendedores_actualizados:
            for cod in vendedores_actualizados:
                console.print(f"  - [cyan]{cod}[/]")

    except Exception as e:
        escribir_log(f"ERROR GENERAL EN MIGRACION: {e}")
        import traceback
        escribir_log(traceback.format_exc(), mostrar_pantalla=False)
        console.print(f"[bold red][ERROR] Ocurrió un error general: {e}[/]")

def migrar_maestros_desde_adaptapro(engine_pskloud, engine_adaptapro):
    """
    Migra todos los clientes, vendedores, productos y grupos desde AdaptaPro (destino)
    hacia PSKLOUD (origen).
    """
    console.print("\n[bold cyan]Iniciando migración de Maestros desde AdaptaPro a PSKLOUD...[/]")
    escribir_log("Iniciando migración masiva de Maestros desde AdaptaPro a PSKLOUD...")

    from src.extractors.ad_to_ps import (
        migrar_cliente_faltante,
        migrar_vendedor_faltante,
        migrar_producto_faltante
    )

    # 1. Clientes
    try:
        console.print("[cyan]Procesando clientes...[/]")
        with engine_adaptapro.connect() as conn_ad:
            res_ad = conn_ad.execute(text("SELECT CLI_CODIGO FROM dpclientes")).fetchall()
            clientes_ad = [r[0].strip() for r in res_ad if r[0]]
            
        with engine_pskloud.connect() as conn_ps:
            res_ps = conn_ps.execute(text("SELECT codigo FROM cliempre")).fetchall()
            clientes_ps = {r[0].strip().upper() for r in res_ps if r[0]}
            
        cant_cli = 0
        for cod in clientes_ad:
            if cod.upper() not in clientes_ps:
                if migrar_cliente_faltante(engine_adaptapro, engine_pskloud, cod):
                    cant_cli += 1
        console.print(f"[green]Clientes migrados con éxito: {cant_cli}[/]")
    except Exception as e:
        console.print(f"[bold red]Error migrando clientes: {e}[/]")
        escribir_log(f"[ERROR] Error al migrar clientes masivamente: {e}")

    # 2. Vendedores
    try:
        console.print("[cyan]Procesando vendedores...[/]")
        with engine_adaptapro.connect() as conn_ad:
            res_ad = conn_ad.execute(text("SELECT VEN_CODIGO FROM dpvendedor")).fetchall()
            vendedores_ad = [r[0].strip() for r in res_ad if r[0]]
            
        with engine_pskloud.connect() as conn_ps:
            res_ps = conn_ps.execute(text("SELECT codigo FROM listvend")).fetchall()
            vendedores_ps = {r[0].strip().upper() for r in res_ps if r[0]}
            
        cant_ven = 0
        for cod in vendedores_ad:
            if cod.upper() not in vendedores_ps:
                if migrar_vendedor_faltante(engine_adaptapro, engine_pskloud, cod):
                    cant_ven += 1
        console.print(f"[green]Vendedores migrados con éxito: {cant_ven}[/]")
    except Exception as e:
        console.print(f"[bold red]Error migrando vendedores: {e}[/]")
        escribir_log(f"[ERROR] Error al migrar vendedores masivamente: {e}")

    # 3. Productos (esto también migrará los grupos al vuelo)
    try:
        console.print("[cyan]Procesando productos...[/]")
        with engine_adaptapro.connect() as conn_ad:
            res_ad = conn_ad.execute(text("SELECT INV_CODIGO FROM dpinv")).fetchall()
            productos_ad = [r[0].strip() for r in res_ad if r[0]]
            
        with engine_pskloud.connect() as conn_ps:
            res_ps = conn_ps.execute(text("SELECT codigo FROM articulo")).fetchall()
            productos_ps = {r[0].strip().upper() for r in res_ps if r[0]}
            
        cant_prod = 0
        for cod in productos_ad:
            if cod.upper() not in productos_ps:
                if migrar_producto_faltante(engine_adaptapro, engine_pskloud, cod):
                    cant_prod += 1
        console.print(f"[green]Productos migrados con éxito: {cant_prod}[/]")
    except Exception as e:
        console.print(f"[bold red]Error migrando productos: {e}[/]")
        escribir_log(f"[ERROR] Error al migrar productos masivamente: {e}")

    escribir_log("Migración masiva de Maestros finalizada.")
    console.print("[bold green]Proceso de migración de Maestros completado.[/]\n")

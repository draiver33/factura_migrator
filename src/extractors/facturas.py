import os
from datetime import datetime
from pathlib import Path
from sqlalchemy import text
import pandas as pd
from rich.console import Console
from rich.prompt import Prompt
from src.utils.db import get_source_engine, get_target_engine
from config.settings import settings

console = Console()
LOG_FILE_PATH = None

# Configuración del sistema origen y destino (se puede modificar aquí o en el archivo .env)
SISTEMA_ORIGEN = os.getenv("SISTEMA_ORIGEN", "PSKLOUD")
SISTEMA_DESTINO = os.getenv("SISTEMA_DESTINO", "Adaptapro")

def inicializar_log():
    global LOG_FILE_PATH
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


def safe_date_conversion(series):
    """Convierte una serie a objetos date, manejando valores inválidos como '0000-00-00'."""
    series = series.replace('0000-00-00', None)
    converted = pd.to_datetime(series, errors='coerce')
    return converted.apply(lambda x: x.date() if pd.notna(x) else None)


def migrar_cliente_faltante(source, target, codcliente):
    """
    Busca un cliente en la tabla cliempre de PSKLOUD (source),
    lo mapea e inserta en la tabla dpclientes de AdaptaPro (target).
    Retorna el nombre si la migración fue exitosa, False en caso contrario.
    """
    # Validar si el cliente ya existe en el destino
    try:
        with target.connect() as conn:
            res_exists = conn.execute(
                text("SELECT CLI_CODIGO FROM dpclientes WHERE CLI_CODIGO = :codigo"),
                {"codigo": str(codcliente).strip()}
            ).first()
            if res_exists:
                escribir_log(f"[INFO] El cliente {codcliente} ya existe en {SISTEMA_DESTINO}.", mostrar_pantalla=False)
                return 'Existente'
    except Exception as e:
        escribir_log(f"[ADVERTENCIA] Error al verificar existencia del cliente {codcliente}: {e}", mostrar_pantalla=False)

    escribir_log(f"El cliente {codcliente} no existe en {SISTEMA_DESTINO}. Buscandolo en {SISTEMA_ORIGEN}...")
    
    query_src_client = """
        SELECT 
            codigo,
            nombre,
            nrorif,
            direccion,
            telefonos,
            fecha,
            limite,
            dias,
            precio,
            status,
            credito,
            sector,
            formafis,
            email,
            vendedor,
            flotante,
            tolerancia,
            tipo,
            sexo,
            contribespecial,
            domiciliado,
            moneda,
            tipopersona,
            codpais,
            tipoid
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
            "CLI_TEL2": "",
            "CLI_TEL3": "",
            "CLI_TEL4": "",
            "CLI_TEL5": "",
            "CLI_TEL6": "",
            "CLI_DESCUE": 0.0,
            "CLI_LIMITE": float(row['limite']) if pd.notna(row['limite']) else 0.0,
            "CLI_DIAVEN": 0,
            "CLI_MTOVEN": 0.0,
            "CLI_DIAS": int(row['dias']) if pd.notna(row['dias']) else 0,
            "CLI_OBS1": "",
            "CLI_OBS2": "",
            "CLI_CATEGO": "1",
            "CLI_CODVEN": str(row['vendedor']).strip()[0:6] if pd.notna(row['vendedor']) else "",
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
            "CLI_PAIS": "VENEZUELA",
            "CLI_ESTADO": "",
            "CLI_MUNICI": "",
            "CLI_PARROQ": "",
            "CLI_WEB": "",
            "CLI_CELUL1": "",
            "CLI_CELUL2": "",
            "CLI_CLAVE": "",
            "CLI_VACINI": None,
            "CLI_VACFIN": None,
            "CLI_CAPSUS": 0.0,
            "CLI_PAGLUN": 0,
            "CLI_PAGMAR": 0,
            "CLI_PAGMIE": 0,
            "CLI_PAGJUE": 0,
            "CLI_PAGVIE": 0,
            "CLI_PAGSAB": 0,
            "CLI_PAGDOM": 0,
            "CLI_DIAINI": 0,
            "CLI_DIAFIN": 0,
            "CLI_CAPPAG": 0.0,
            "CLI_GACETA": "",
            "CLI_GACFCH": None,
            "CLI_REGMER": "",
            "CLI_FCHCIE": None,
            "CLI_HORACJ": "",
            "CLI_LOGIN": "",
            "CLI_CODMON": "Bs",            
            "CLI_CODPER": "",
            "CLI_DIACAJ": "",
            "CLI_LOPTI": "",
            "CLI_USUARI": "001",
            "CLI_RETIVA": 75.0 if cli_conesp == 'S' else 0.0
        }
        
        # Obtener columnas existentes en destino para filtrar las que no existan
        with target.connect() as conn:
            res_cols = conn.execute(text("DESCRIBE dpclientes"))
            dpclientes_cols = {row[0].upper() for row in res_cols}

        # Filtrar las columnas para quedarnos solo con las que existen en la base de datos de destino
        new_client_data_filtered = {
            k: v for k, v in new_client_data.items()
            if k.upper() in dpclientes_cols
        }

        df_new_client = pd.DataFrame([new_client_data_filtered])
        
        with target.begin() as conn:
            df_new_client.to_sql('dpclientes', con=conn, if_exists='append', index=False)
            
        escribir_log(f"[OK] Cliente {codcliente} - {new_client_data['CLI_NOMBRE']} migrado y creado con exito en {SISTEMA_DESTINO}.")
        return new_client_data['CLI_NOMBRE']
        
    except Exception as e:
        escribir_log(f"[ERROR] Error al migrar el cliente {codcliente} al vuelo: {e}")
        import traceback
        escribir_log(traceback.format_exc(), mostrar_pantalla=False)
        return False


def migrar_vendedor_faltante(source, target, codvendedor):
    """
    Busca un vendedor en la tabla listvend de PSKLOUD (source),
    lo mapea e inserta en la tabla dpvendedor de AdaptaPro (target).
    Retorna el nombre si la migración fue exitosa, False en caso contrario.
    """
    cod_padded = str(codvendedor).strip().zfill(6)
    escribir_log(f"El vendedor {cod_padded} no existe en {SISTEMA_DESTINO}. Buscandolo en {SISTEMA_ORIGEN}...")
    
    # Validar si el vendedor ya existe en el destino
    try:
        with target.connect() as conn:
            res_exists = conn.execute(
                text("SELECT VEN_CODIGO FROM dpvendedor WHERE VEN_CODIGO = :codigo"),
                {"codigo": cod_padded}
            ).first()
            if res_exists:
                escribir_log(f"[INFO] El vendedor {cod_padded} ya existe en {SISTEMA_DESTINO}.", mostrar_pantalla=False)
                return 'Existente'
    except Exception as e:
        escribir_log(f"[ADVERTENCIA] Error al verificar existencia del vendedor {cod_padded}: {e}", mostrar_pantalla=False)

    query_src_vend = """
        SELECT 
            codigo,
            nombre,
            direccion,
            comision,
            cedula,
            telefonos,
            telefono_movil,
            cobranza,
            email,
            fecha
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
            "VEN_CONTAC": "",
            "VEN_COMPAG": 0.00,
            "VEN_CONTEL": "",
            "VEN_CLAVE": "",
            "VEN_LOGIN": "",
            "VEN_CODUSU": "",
            "VEN_CUOTA": 0.00,
            "VEN_MTOCOB": 0.00,
            "VEN_RIF": "",
            "VEN_EMANAG": 0,
            "VEN_FCHACT": datetime.now().date()
        }
        
        # Obtener columnas existentes en destino para filtrar
        with target.connect() as conn:
            res_cols = conn.execute(text("DESCRIBE dpvendedor"))
            dpvendedor_cols = {r[0].upper() for r in res_cols}
            
        new_vendedor_filtered = {
            k: v for k, v in new_vendedor_data.items()
            if k.upper() in dpvendedor_cols
        }
        
        df_new_vendedor = pd.DataFrame([new_vendedor_filtered])
        
        with target.begin() as conn:
            df_new_vendedor.to_sql('dpvendedor', con=conn, if_exists='append', index=False)
            
        escribir_log(f"[OK] Vendedor {codvendedor} - {new_vendedor_data['VEN_NOMBRE']} migrado y creado con exito en {SISTEMA_DESTINO}.")
        return new_vendedor_data['VEN_NOMBRE']
        
    except Exception as e:
        escribir_log(f"[ERROR] Error al migrar el vendedor {codvendedor} al vuelo: {e}")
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
    
    # Validar si el grupo ya existe en el destino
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

    escribir_log(f"El grupo {grupo_padded} no existe en {SISTEMA_DESTINO}. Buscandolo en {SISTEMA_ORIGEN}...")
    
    query_src_group = "SELECT nombre FROM grupos WHERE codigo = :codigo"
    
    grupo_desc = f"GRUPO {grupo_orig}"
    
    try:
        # 1. Leer de PSKLOUD
        with source.connect() as conn:
            res = conn.execute(text(query_src_group), {"codigo": str(grupo_orig).strip()}).first()
            if res and res[0]:
                grupo_desc = str(res[0]).strip()[0:40]
                
        # 2. Insertar en AdaptaPro
        with target.begin() as conn:
            conn.execute(
                text("INSERT INTO dpgru (GRU_CODIGO, GRU_DESCRI) VALUES (:codigo, :descri)"),
                {"codigo": grupo_padded, "descri": grupo_desc}
            )
            
        escribir_log(f"[OK] Grupo {grupo_padded} - {grupo_desc} creado con exito  en {SISTEMA_DESTINO}.")
        return True
    except Exception as e:
        escribir_log(f"[ERROR] Error al migrar el grupo {grupo_orig} (padded: {grupo_padded}) al vuelo: {e}")
        return False


def migrar_producto_faltante(source, target, cod_producto):
    """
    Busca un producto en la tabla articulo de PSKLOUD (source),
    lo mapea e inserta en dpinv, dpinvmed y dpprecios de AdaptaPro (target).
    Retorna el nombre si la migración fue exitosa, False en caso contrario.
    """
    # Validar si el producto ya existe en el destino
    try:
        with target.connect() as conn:
            res_exists = conn.execute(
                text("SELECT INV_CODIGO FROM dpinv WHERE INV_CODIGO = :codigo"),
                {"codigo": str(cod_producto).strip()}
            ).first()
            if res_exists:
                escribir_log(f"[INFO] El producto {cod_producto} ya existe en {SISTEMA_DESTINO}.", mostrar_pantalla=False)
                return 'Existente'
    except Exception as e:
        escribir_log(f"[ADVERTENCIA] Error al verificar existencia del producto {cod_producto}: {e}", mostrar_pantalla=False)

    escribir_log(f"El producto {cod_producto} no existe en {SISTEMA_DESTINO}. Buscandolo en {SISTEMA_ORIGEN}...")
    
    query_src_prod = """
        SELECT 
            codigo,
            nombre,
            grupo,
            subgrupo,
            unidad,
            precio1,
            impuesto1,
            fechacrea,
            costo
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
        
        # Obtener longitud del código de grupo en dpgru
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
        
        # Validar y crear el grupo al vuelo si no existe en AdaptaPro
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

        # Mapear dpinv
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
            "INV_REQPES": "",
            "INV_CODMAR": "0000000001",
            "INV_COSADQ": float(row['costo']) if pd.notna(row['costo']) else 0.01,
            "INV_COSFOB": 0.00,
            "INV_METCOS": "P",
            "INV_RECALC": 0,
            "INV_IMPPAT": "Ind",
            "INV_NUMMEM": 0,
            "INV_UTILIZ": "Materia Prima",
            "INV_IMPPVP": 0.00,
            "INV_COMVTA": 0.00,
            "INV_PROCED": "N",
            "INV_ARANCE": "",
            "INV_COSMER": 0.00,
            "INV_PORFAC": 0.00,
            "INV_OBS3": "",
            "INV_OBS2": "",
            "INV_OBS1": "",
            "INV_CONCRI": 0,
            "INV_EXIMAX": 0.00,
            "INV_EXIMIN": 0.00,
            "INV_UBICAC": "",
            "INV_FILBMP": "",
            "INV_PVPORG": 0.00,
            "INV_PORARA": 0.00,
            "INV_EDITAR": "N",
            "INV_ESTADO": "A",
            "INV_TALLAS": "",
            "INV_GRADOS": 0,
            "INV_CAPACI": 0.00,
            "INV_WEB": "",
            "INV_WEBMEM": 0,
            "INV_REQMED": "N",
            "INV_MESGAR": 0,
            "INV_PROMO": "",
            "INV_LPT": "",
            "INV_APLICA": "C",
            "INV_PAIS": "",
            "INV_FILMAI": 0,
            "INV_PREREG": "N",
            "INV_ITEMCO": "",
            "INV_ESCOMN": "N",
            "INV_MEDMUL": "S",
            "INV_TIPCOM": "N",
            "INV_AGRCOS": "",
            "INV_FAMILI": "",
            "INV_CODDEP": "Indefinido"
        }

        # Mapear dpinvmed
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

        # Mapear dpprecios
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

        # Obtener columnas existentes en destino para dpinv, dpinvmed y dpprecios
        with target.connect() as conn:
            res_dpinv_cols = conn.execute(text("DESCRIBE dpinv"))
            dpinv_cols = {col[0].upper() for col in res_dpinv_cols}

            res_dpinvmed_cols = conn.execute(text("DESCRIBE dpinvmed"))
            dpinvmed_cols = {col[0].upper() for col in res_dpinvmed_cols}

            res_dpprecios_cols = conn.execute(text("DESCRIBE dpprecios"))
            dpprecios_cols = {col[0].upper() for col in res_dpprecios_cols}

        # Filtrar columnas
        new_inv_data_filtered = {k: v for k, v in new_inv_data.items() if k.upper() in dpinv_cols}
        new_invmed_data_filtered = {k: v for k, v in new_invmed_data.items() if k.upper() in dpinvmed_cols}
        new_precios_data_filtered = {k: v for k, v in new_precios_data.items() if k.upper() in dpprecios_cols}

        df_inv = pd.DataFrame([new_inv_data_filtered])
        df_invmed = pd.DataFrame([new_invmed_data_filtered])
        df_precios = pd.DataFrame([new_precios_data_filtered])

        # Insertar registros
        with target.begin() as conn:
            df_inv.to_sql('dpinv', con=conn, if_exists='append', index=False)
            df_invmed.to_sql('dpinvmed', con=conn, if_exists='append', index=False)
            df_precios.to_sql('dpprecios', con=conn, if_exists='append', index=False)

        escribir_log(f"[OK] Producto {cod_producto} - {new_inv_data['INV_DESCRI']} migrado y creado con exito en {SISTEMA_DESTINO}.")
        return new_inv_data['INV_DESCRI']

    except Exception as e:
        escribir_log(f"[ERROR] Error al migrar el producto {cod_producto} al vuelo: {e}")
        import traceback
        escribir_log(traceback.format_exc(), mostrar_pantalla=False)
        return False


def migrar_facturas():
    console.print(f"[bold cyan]=== Migrador de Facturas - {settings.COMPANY_FULL_NAME} (RIF: {settings.COMPANY_RIF}) ===[/]")
    
    clientes_creados = []
    productos_creados = []
    vendedores_creados = []

    fecha_desde_str = Prompt.ask("Fecha desde (YYYY-MM-DD)", default="2026-05-01")
    fecha_hasta_str = Prompt.ask("Fecha hasta (YYYY-MM-DD)", default=datetime.now().strftime("%Y-%m-%d"))

    console.print(f"[bold green][MIGRANDO] Migrando desde {fecha_desde_str} hasta {fecha_hasta_str}[/]")

    inicializar_log()
    escribir_log(f"Iniciando proceso de migracion para {settings.COMPANY_FULL_NAME} (RIF: {settings.COMPANY_RIF}) de {fecha_desde_str} a {fecha_hasta_str}")

    try:
        source = get_source_engine()
        target = get_target_engine()
        
        # 1. Cargar catálogos en memoria
        clientes_set, productos_set, documentos_set, grupos_set, vendedores_set = cargar_catalogos_destino(target)

        # Obtener longitud del código de grupo en dpgru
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

        # Obtener columnas de dpmovinv y dpdoccli en destino para filtrado dinámico
        with target.connect() as conn:
            res_mov_cols = conn.execute(text("DESCRIBE dpmovinv"))
            dpmovinv_cols = {row[0].upper() for row in res_mov_cols}
            
            res_doc_cols = conn.execute(text("DESCRIBE dpdoccli"))
            dpdoccli_cols = {row[0].upper() for row in res_doc_cols}

        # 2. Definir consultas parametrizadas
        query_header = """
            SELECT 
                agencia,
                tipodoc,
                documento,
                codcliente,
                CONCAT('000', agencia) as DOC_CODSUC,
                IF(tipodoc='FAC','FAV',tipodoc) as DOC_TIPDOC,
                IF(tipodoc='N/C',-1,1) as DOC_CXC,
                CONCAT('00', documento) as DOC_NUMERO,
                orden as DOC_NUMFIS,
                emision as DOC_FECHA,
                vendedor as DOC_CODVEN,
                codcliente as DOC_CODIGO,
                'Bs' as DOC_CODMON,
                totalfinal as DOC_NETO,
                0 as DOC_DCTO,
                '00000001' AS DOC_CENCOS,
                totimpuest as DOC_MTOIVA,
                totbruto as DOC_BASNET,
                vence as DOC_FCHVEN,
                'AC' as DOC_ESTADO,
                1 AS DOC_ACT,
                IF(diascred>0,'CREDITO','CONTADO') AS DOC_CONDIC,
                diascred as DOC_PLAZO,
                factorreferencial as DOC_VALCA2,
                'N' as DOC_ZONANL,
                'D' as DOC_TIPTRA,
                '000' as DOC_USUARI,
                RIGHT(fechayhora,8) DOC_HORA,
                'N' AS DOC_DESTIN,
                0 AS DOC_ANUFIS,
                IF(tipodoc='FAC','V','D') as DOC_DOCORG,
                1 AS DOC_IMPRES,
                '000000000000' AS DOC_CODTER,            
                'A' AS DOC_SERFIS,
                'Libre' AS DOC_MODFIS,
                recepcion AS DOC_FCHREC
            FROM operti 
            WHERE emision BETWEEN :fecha_desde AND :fecha_hasta
              AND estatusdoc != '9'
              AND tipodoc = 'FAC'
            ORDER BY emision, documento
        """

        query_details_bulk = """
            SELECT 
                opermv.codigo as MOV_CODIGO,
                CONCAT('000', opermv.agencia) as MOV_CODSUC,
                'FAV' as MOV_TIPDOC,
                CONCAT('00', opermv.documento) as MOV_DOCUME,
                operti.codcliente as MOV_CODCTA,
                opermv.fechadoc as MOV_FECHA,
                RIGHT(opermv.fechayhora, 8) as MOV_HORA,
                opermv.cantidad as MOV_CANTID,
                opermv.preciounit as MOV_PRECIO,
                opermv.montoneto as MOV_TOTAL,
                IF(opermv.montoneto > 0, opermv.impuesto1 * 100 / opermv.montoneto, 0) as MOV_IVA,
                opermv.unidad as MOV_UNDMED,
                CONCAT('0', opermv.almacen) as MOV_CODALM,
                opermv.costounit as MOV_COSTO,
                0 as MOV_DESCUE,
                'S000' AS MOV_CODTRA,
                0 AS MOV_EXPORT,
                'A' AS MOV_LISTA,
                'I' AS MOV_TIPO,
                1 AS MOV_INVACT,
                1 AS MOV_CXUND,
                IF(opermv.impuesto1 > 0, 'GN', 'EX') AS MOV_TIPIVA,
                -1 AS MOV_FISICO,
                -1 AS MOV_LOGICO,
                -1 AS MOV_CONTAB,
                'V' AS MOV_APLORG,
                '00000001' AS MOV_CENCOS,
                opermv.agencia,
                opermv.tipodoc,
                opermv.documento,
                opermv.grupo as opermv_grupo
            FROM opermv
            INNER JOIN operti ON opermv.agencia = operti.agencia 
                             AND opermv.tipodoc = operti.tipodoc 
                             AND opermv.documento = operti.documento
            WHERE operti.emision BETWEEN :fecha_desde AND :fecha_hasta
              AND operti.estatusdoc != '9'
              AND operti.tipodoc = 'FAC'
            ORDER BY opermv.agencia, opermv.documento, opermv.codigo
        """

        # 3. Leer cabeceras y todos los detalles en bloque
        escribir_log("Leyendo documentos de venta desde el origen...")
        df_header = pd.read_sql_query(
            text(query_header),
            con=source,
            params={"fecha_desde": fecha_desde_str, "fecha_hasta": fecha_hasta_str}
        )

        if df_header.empty:
            escribir_log("No se encontraron documentos en el rango de fechas seleccionado.")
            return

        escribir_log(f"-> Se encontraron {len(df_header)} documentos en origen.")

        escribir_log("Leyendo detalles de venta desde el origen en lote...")
        df_details_all = pd.read_sql_query(
            text(query_details_bulk),
            con=source,
            params={"fecha_desde": fecha_desde_str, "fecha_hasta": fecha_hasta_str}
        )

        # 4. Organizar detalles por documento en memoria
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

        # 5. Bucle de validación atómica en memoria
        escribir_log("Iniciando validaciones de consistencia...")
        for idx, row in df_header.iterrows():
            agencia = row['agencia']
            tipodoc = row['tipodoc']
            documento = row['documento']

            doc_codsuc = row['DOC_CODSUC'].strip()
            doc_tipdoc = row['DOC_TIPDOC'].strip()
            doc_numero = row['DOC_NUMERO'].strip()
            codcliente = str(row['DOC_CODIGO']).strip()

            doc_key = (doc_codsuc.upper(), doc_tipdoc.upper(), doc_numero.upper())

            # Validación 1: Verificar duplicados en destino
            if doc_key in documentos_set:
                cant_omitidos_duplicados += 1
                escribir_log(f"OMITIDO (Ya existe en destino) - Doc: {doc_codsuc}-{doc_numero}", mostrar_pantalla=False)
                continue

            # Validación 2: Verificar existencia del cliente (con creación al vuelo)
            if codcliente.upper() not in clientes_set:
                nombre_creado = migrar_cliente_faltante(source, target, codcliente)
                if nombre_creado:
                    clientes_set.add(codcliente.upper())
                    if nombre_creado != 'Existente':
                        clientes_creados.append((codcliente, nombre_creado))
                else:
                    cant_omitidos_cliente += 1
                    escribir_log(f"[ADVERTENCIA] OMITIDO (Cliente no existe en destino y no pudo crearse) - Cliente: {codcliente} | Doc: {doc_codsuc}-{doc_numero}")
                    continue

            # Validación 2.5: Verificar existencia del vendedor (con creación al vuelo)
            codvendedor = str(row['DOC_CODVEN']).strip()
            codvendedor_padded = codvendedor.zfill(6)
            if codvendedor_padded.upper() not in vendedores_set:
                nombre_vend = migrar_vendedor_faltante(source, target, codvendedor)
                if nombre_vend:
                    vendedores_set.add(codvendedor_padded.upper())
                    if nombre_vend != 'Existente':
                        vendedores_creados.append((codvendedor, nombre_vend))
                else:
                    escribir_log(f"[ADVERTENCIA] Vendedor {codvendedor} no existe en {SISTEMA_ORIGEN} y no pudo crearse en {SISTEMA_DESTINO}. Asignando vendedor por defecto '000001'.")
                    codvendedor_padded = "000001"

            # Obtener detalles del documento
            detail_key = f"{str(agencia).strip()}|{str(tipodoc).strip()}|{str(documento).strip()}"
            df_doc_details = detalles_por_doc.get(detail_key)

            if df_doc_details is None or len(df_doc_details) == 0:
                cant_omitidos_sin_detalle += 1
                escribir_log(f"[ADVERTENCIA] OMITIDO (Sin detalles en origen) - Doc: {doc_codsuc}-{doc_numero}")
                continue

            # Validación 3: Validar que todos los productos de los detalles existan en destino
            factura_valida = True
            lineas_temp = []

            for item_idx, det_row in df_doc_details.reset_index(drop=True).iterrows():
                cod_producto = str(det_row['MOV_CODIGO']).strip()
                
                if cod_producto.upper() not in productos_set:
                    desc_creada = migrar_producto_faltante(source, target, cod_producto)
                    if desc_creada:
                        productos_set.add(cod_producto.upper())
                        if desc_creada != 'Existente':
                            productos_creados.append((cod_producto, desc_creada))
                    else:
                        cant_omitidos_producto += 1
                        escribir_log(f"[ERROR] OMITIDO (Factura invalidada - Producto {cod_producto} no existe en destino y no pudo crearse) - Doc: {doc_codsuc}-{doc_numero}")
                        factura_valida = False
                        break

                # Validar y crear el grupo al vuelo si no existe en AdaptaPro
                grupo_orig = det_row.get('opermv_grupo')
                if pd.notna(grupo_orig) and str(grupo_orig).strip():
                    grupo_padded = str(grupo_orig).strip().zfill(gru_codigo_len)
                    if grupo_padded.upper() not in grupos_set:
                        if migrar_grupo_faltante(source, target, grupo_orig, gru_codigo_len):
                            grupos_set.add(grupo_padded.upper())

                det_dict = det_row.to_dict()
                det_dict['MOV_ITEM'] = str(item_idx + 1).zfill(5)
                
                # Sanitizar unidad de medida para evitar fallos de clave foránea
                und_med = str(det_dict.get('MOV_UNDMED')).strip().upper() if pd.notna(det_dict.get('MOV_UNDMED')) else "UND"
                if und_med not in ['KGS', 'UND']:
                    und_med = 'UND'
                det_dict['MOV_UNDMED'] = und_med
                
                # Formatear la fecha y extraer string
                fecha_dt = pd.to_datetime(det_dict['MOV_FECHA'])
                fecha_str = fecha_dt.strftime('%Y-%m-%d') if pd.notna(fecha_dt) else ""
                hora_str = str(det_dict['MOV_HORA']).strip() if pd.notna(det_dict['MOV_HORA']) else "00:00:00"
                
                # Asignar valores por defecto al igual que AdaptaPro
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

            # Si todas las validaciones fueron exitosas, se añade el documento a la lista
            if factura_valida:
                head_dict = row.to_dict()
                
                # Remover columnas temporales del origen
                for col in ['agencia', 'tipodoc', 'documento', 'codcliente']:
                    head_dict.pop(col, None)
                    
                # Forzar el vendedor validado/corregido
                head_dict['DOC_CODVEN'] = codvendedor_padded
                    
                # Establecer valores por defecto para campos NULL en dpdoccli al igual que AdaptaPro
                head_dict['DOC_RECARG'] = 0.00
                head_dict['DOC_OTROS'] = 0.00
                head_dict['DOC_IMPOTR'] = 0.00
                
                # Si DOC_VALCA2 no existe en las columnas del destino, escribir en DOC_VALCAM
                if 'DOC_VALCA2' not in dpdoccli_cols:
                    head_dict['DOC_VALCAM'] = float(head_dict.get('DOC_VALCA2')) if pd.notna(head_dict.get('DOC_VALCA2')) else 1.0000
                else:
                    head_dict['DOC_VALCAM'] = 1.0000
                    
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
                head_dict['DOC_IVABAS'] = 0.00
                head_dict['DOC_BASITF'] = 0.00
                head_dict['DOC_DI'] = 0.00
                head_dict['DOC_MTOITF'] = 0.00
                head_dict['DOC_PORITF'] = 0.00
                
                headers_a_insertar.append(head_dict)

                # Limpiar y agregar detalles correspondientes
                for line in lineas_temp:
                    for col in ['agencia', 'tipodoc', 'documento']:
                        line.pop(col, None)
                    detalles_a_insertar.append(line)

                cant_aceptados += 1
                escribir_log(f"ACEPTADO - Doc: {doc_codsuc}-{doc_numero} | Cliente: {codcliente} | Líneas: {len(lineas_temp)}", mostrar_pantalla=False)

        # 6. Inserción masiva en base de datos dentro de una transacción única
        if headers_a_insertar:
            # Filtrar dinámicamente columnas de cabecera que no existan en dpdoccli
            headers_filtrados = []
            for head_item in headers_a_insertar:
                head_item_filtered = {
                    k: v for k, v in head_item.items()
                    if k.upper() in dpdoccli_cols
                }
                headers_filtrados.append(head_item_filtered)
                
            df_headers_insert = pd.DataFrame(headers_filtrados)
            
            # Filtrar dinámicamente columnas de detalles que no existan en dpmovinv
            detalles_filtrados = []
            for det_item in detalles_a_insertar:
                det_item_filtered = {
                    k: v for k, v in det_item.items()
                    if k.upper() in dpmovinv_cols
                }
                detalles_filtrados.append(det_item_filtered)
                
            df_detalles_insert = pd.DataFrame(detalles_filtrados)

            # Sanitizar formatos de fechas
            df_headers_insert['DOC_FECHA'] = safe_date_conversion(df_headers_insert['DOC_FECHA'])
            df_headers_insert['DOC_FCHVEN'] = safe_date_conversion(df_headers_insert['DOC_FCHVEN'])
            if 'DOC_FCHREC' in df_headers_insert.columns:
                df_headers_insert['DOC_FCHREC'] = safe_date_conversion(df_headers_insert['DOC_FCHREC'])

            if not df_detalles_insert.empty:
                df_detalles_insert['MOV_FECHA'] = safe_date_conversion(df_detalles_insert['MOV_FECHA'])

            escribir_log(f"Insertando {len(df_headers_insert)} encabezados y {len(df_detalles_insert)} lineas de detalle en el destino...")
            
            # Ejecutar con rollback en caso de error
            with target.begin() as conn:
                df_headers_insert.to_sql('dpdoccli', con=conn, if_exists='append', index=False, method='multi', chunksize=500)
                df_detalles_insert.to_sql('dpmovinv', con=conn, if_exists='append', index=False, method='multi', chunksize=1000)

            escribir_log("[OK] Migracion completada con exito en la base de datos.")
        else:
            escribir_log("No hay documentos válidos nuevos para migrar en este rango de fechas.")

        # 7. Imprimir resumen final
        console.print("\n[bold green]=== RESUMEN MIGRACION ===[/]")
        console.print(f"Facturas procesadas del origen: [bold]{len(df_header)}[/]")
        console.print(f"Facturas ya existentes (omitidas): {cant_omitidos_duplicados}")
        console.print(f"Facturas omitidas por Cliente no existente: {cant_omitidos_cliente}")
        console.print(f"Facturas omitidas por Producto no existente: {cant_omitidos_producto}")
        console.print(f"Facturas omitidas por no tener detalles: {cant_omitidos_sin_detalle}")
        console.print(f"Facturas insertadas exitosamente: [bold green]{cant_aceptados}[/]")
        console.print(f"Lineas de detalle insertadas: [bold green]{len(detalles_a_insertar)}[/]")
        
        # Mostrar clientes creados en log y resumen
        escribir_log(f"Clientes creados : {len(clientes_creados)}")
        console.print(f"Clientes creados: [bold]{len(clientes_creados)}[/]")
        if clientes_creados:
            for cod, nom in clientes_creados:
                escribir_log(f"  - Cliente creado: {cod} - {nom}")
                console.print(f"  - [cyan]{cod}[/]: {nom}")
                
        # Mostrar productos creados en log y resumen
        escribir_log(f"Productos creados : {len(productos_creados)}")
        console.print(f"Productos creados : [bold]{len(productos_creados)}[/]")
        if productos_creados:
            for cod, desc in productos_creados:
                escribir_log(f"  - Producto creado: {cod} - {desc}")
                console.print(f"  - [cyan]{cod}[/]: {desc}")

        # Mostrar vendedores creados en log y resumen
        escribir_log(f"Vendedores creados : {len(vendedores_creados)}")
        console.print(f"Vendedores creados: [bold]{len(vendedores_creados)}[/]")
        if vendedores_creados:
            for cod, nom in vendedores_creados:
                escribir_log(f"  - Vendedor creado: {cod} - {nom}")
                console.print(f"  - [cyan]{cod}[/]: {nom}")
                
        console.print(f"Log guardado en: [bold]{LOG_FILE_PATH}[/]")

    except Exception as e:
        escribir_log(f"ERROR GENERAL EN MIGRACION: {e}")
        import traceback
        escribir_log(traceback.format_exc(), mostrar_pantalla=False)
        console.print(f"[bold red][ERROR] Ocurrió un error general: {e}[/]")

if __name__ == "__main__":
    migrar_facturas()
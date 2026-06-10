# Manual Técnico - Migrador de Facturas (PSKLOUD ⇄ AdaptaPro)

Este documento detalla la arquitectura, estructura de código, flujo de datos, mapeo de base de datos y detalles de implementación técnica del **Migrador de Facturas**, una aplicación de consola en Python diseñada para realizar un proceso ETL (Extracción, Transformación y Carga) bidireccional de facturas y maestros entre los sistemas administrativos **PSKLOUD** y **AdaptaPro**.

---

## 1. Arquitectura General y Estructura de Archivos

La aplicación sigue una arquitectura modular separando la configuración, las utilidades de base de datos, la validación y los extractores/cargadores de datos.

```
factura_migrator/
├── config/
│   └── settings.py          # Clase de configuración que lee el archivo .env
├── src/
│   ├── extractors/
│   │   ├── base.py          # Funciones compartidas (logs, conversiones de fecha, tipos)
│   │   ├── facturas.py      # Script wrapper para arrancar la migración
│   │   ├── ps_to_ad.py      # Motor ETL de PSKLOUD a AdaptaPro
│   │   └── ad_to_ps.py      # Motor ETL de AdaptaPro a PSKLOUD
│   └── utils/
│       ├── db.py            # Motores de base de datos SQLAlchemy y Monkeypatch para MySQL 4
│       └── validator.py     # Validadores de integridad del esquema de base de datos
├── .env                     # Variables de entorno (credenciales, dirección y BDs)
├── main.py                  # Punto de entrada principal y orquestador del flujo
├── MigradorFacturas.spec    # Especificaciones de compilación con PyInstaller
├── activar.bat              # Script Batch para activar venv en Windows
└── requirements.txt         # Dependencias del proyecto
```

---

## 2. Componentes Clave de Software

### 2.1 [settings.py](file:///c:/Users/draiv/factura_migrator/config/settings.py)
Carga las variables de entorno definidas en el archivo [.env](file:///c:/Users/draiv/factura_migrator/.env). Expone diccionarios tipados para las conexiones de origen (`SOURCE_DB`) y destino (`TARGET_DB`), metadatos de la empresa (`COMPANY_SHORT_NAME`, `COMPANY_FULL_NAME`, `COMPANY_RIF`), la configuración del flujo (`SISTEMA_ORIGEN`, `SISTEMA_DESTINO`) y el flag para habilitar la migración de maestros desde AdaptaPro hacia PSKLOUD (`MigMaeDes`).

### 2.2 [db.py](file:///c:/Users/draiv/factura_migrator/src/utils/db.py) (Conectividad y Compatibilidad)
Configura motores SQLAlchemy usando la librería de base `pymysql` (para MySQL) o `psycopg` (para PostgreSQL).
- **Parche de Compatibilidad de Versiones (Monkeypatch)**:
  SQLAlchemy 2.x requiere MySQL $\ge 5.0.2$. Sin embargo, **PSKLOUD** suele ejecutarse sobre bases de datos MySQL antiguas (como MySQL 4.1.22). Para evitar excepciones `NotImplementedError` en SQLAlchemy al conectarse a estas versiones, el módulo intercepta y sobrescribe el método `_parse_server_version` de la clase `MySQLDialect`:
  ```python
  original_parse_server_version = MySQLDialect._parse_server_version

  def patched_parse_server_version(self, val):
      try:
          return original_parse_server_version(self, val)
      except NotImplementedError:
          # Fuerza una versión simulada que sea compatible (> 5.0.2)
          fake_version = (5, 0, 3)
          self.server_version_info = fake_version
          self._mariadb_normalized_version_info = fake_version
          self._set_mariadb(False, fake_version)
          return fake_version

  MySQLDialect._parse_server_version = patched_parse_server_version
  ```
  Esto permite que la aplicación interactúe sin problemas con motores MySQL antiguos heredados.

### 2.3 [validator.py](file:///c:/Users/draiv/factura_migrator/src/utils/validator.py) (Validación de Esquema)
Valida la existencia de las tablas mínimas requeridas antes de iniciar cualquier proceso de escritura. Esto asegura que no ocurran errores a mitad de una migración debido a tablas ausentes en el destino.
- **Para AdaptaPro**: Requiere la existencia de `dpclientes`, `dpvendedor`, `dpgru`, `dpinv`, `dpinvmed`, `dpprecios`, `dpdoccli` y `dpmovinv`.
- **Para PSKLOUD**: Requiere la existencia de `cliempre`, `articulo`, `operti`, `opermv`, `listvend` y `grupos`.

### 2.4 [base.py](file:///c:/Users/draiv/factura_migrator/src/extractors/base.py) (Procesamiento y Sanitización)
- **Registro (Logging)**: Implementa `inicializar_log` y `escribir_log` para persistir todas las transacciones, omisiones y errores en un archivo dentro del directorio `logs/` nombrado dinámicamente con la marca de tiempo de ejecución.
- **Manejo de Fechas Nulas**: `safe_date_conversion` y `safe_datetime_conversion` resuelven problemas clásicos de fechas inválidas en MySQL antiguo (como `'0000-00-00'` o `'0000-00-00 00:00:00'`) convirtiéndolas a `None` de forma segura.
- **Sanitización de Datos Dinámica**: `sanitizar_valores_dict` inspecciona los tipos de datos de las columnas destino usando metadatos dinámicos. Realiza conversiones forzadas (por ejemplo, strings vacíos para campos de texto nulos, 0 o 0.0 para números nulos, coerción de tipos float e int) para evitar errores de inserción de tipos incompatibles en bases de datos estrictas.

---

## 3. Lógica y Flujo del Motor de Migración (ETL)

El migrador soporta dos direcciones de flujo principales:

### 3.1 Flujo 1: PSKLOUD a AdaptaPro ([ps_to_ad.py](file:///c:/Users/draiv/factura_migrator/src/extractors/ps_to_ad.py))
1. **Inicialización**: Carga en memoria caché de conjuntos (`set`) todos los códigos de clientes, productos, vendedores y grupos existentes en el destino para minimizar consultas SQL repetitivas.
2. **Obtención de Tasas de Cambio**: Intenta leer la tabla `tasabcv` de AdaptaPro para obtener las tasas oficiales del Banco Central de Venezuela por fecha y usarlas en la conversión de montos de divisas.
3. **Lectura de Lotes**:
   - Extrae de la tabla `operti` (origen) las facturas dentro del rango de fechas que no tengan estatus de anuladas (`estatusdoc != '9'`).
   - Extrae en un único lote todos los renglones correspondientes de la tabla `opermv` (detalles).
4. **Validación y Migración Al Vuelo de Maestros**:
   Durante el bucle de facturas, si un cliente, vendedor, grupo o producto referenciado en la factura de origen **no existe** en la caché del destino, el sistema suspende momentáneamente la carga del documento y ejecuta una rutina específica:
   - `migrar_cliente_faltante`: Extrae datos del cliente de `cliempre`, mapea los campos al esquema de `dpclientes` y lo inserta en destino.
   - `migrar_vendedor_faltante`: Mapea vendedores de `listvend` a `dpvendedor`.
   - `migrar_grupo_faltante`: Mapea de `grupos` a `dpgru`.
   - `migrar_producto_faltante`: Mapea de `articulo` a las tablas `dpinv`, `dpinvmed` (unidades de medida) y `dpprecios` (lista de precios).
5. **Transformación e Inserción**:
   Las cabeceras se mapean a `dpdoccli` y los detalles a `dpmovinv`. Se realiza una sanitización automática según las columnas devueltas por `DESCRIBE <tabla>` en el motor destino, ignorando columnas que no existan para asegurar la compatibilidad entre distintas versiones de esquemas de AdaptaPro.

### 3.2 Flujo 2: AdaptaPro a PSKLOUD ([ad_to_ps.py](file:///c:/Users/draiv/factura_migrator/src/extractors/ad_to_ps.py))
Realiza el flujo inverso. Tiene dos retos adicionales particulares del sistema PSKLOUD:
1. **Generación Determinista de `id_validacion` en `operti`**:
   PSKLOUD requiere una clave única de validación por factura. El migrador la calcula de manera reproducible combinando la fecha de emisión del documento y un hash MD5 de su número de factura:
   ```python
   def generar_idvalidacion(emision, documento):
       # Retorna un string formateado ej: "46A279E45242"
       # donde "46" es (Año - 1980) y el resto proviene del hash MD5
   ```
2. **Generación Determinista de `pid` (Primary ID) en `opermv`**:
   Calcula una clave única de renglón basada en el índice de línea del ítem en la factura, el número de meses transcurridos desde el año 1910 y los centisegundos transcurridos desde la medianoche:
   ```python
   def generar_pid(line_index, fechayhora):
       # [Dígito de línea][Meses desde 1910 (4 dígitos)][Centisegundos desde medianoche (7 dígitos)]
   ```
3. **Mapeo de Maestros y Escritura**:
   De igual forma que en el flujo de PS a AD, si durante la migración de facturas se detectan clientes, productos o vendedores faltantes en el destino, se migran dinámicamente "al vuelo" a las tablas `cliempre`, `articulo`, `listvend` y `grupos`.

---

## 4. Mapeo de Tablas e Interrelación de Datos

| Entidad / Concepto | Tabla en PSKLOUD (Origen/Destino) | Tabla en AdaptaPro (Origen/Destino) | Notas de Transformación |
| :--- | :--- | :--- | :--- |
| **Cabecera de Factura** | `operti` | `dpdoccli` | AdaptaPro usa tipo de transacción `DOC_TIPTRA = 'D'` y `DOC_TIPDOC = 'FAV'`. PSKLOUD usa `tipodoc = 'FAC'`. |
| **Detalle de Factura** | `opermv` | `dpmovinv` | AdaptaPro requiere mapeo de almacenes (`MOV_CODALM`), centro de costo (`MOV_CENCOS`) e inicialización de matrices de tallas (`MOV_TALL01` a `MOV_TALL10`). |
| **Clientes** | `cliempre` | `dpclientes` | Mapeo de direcciones (se divide la dirección de PSKLOUD en 4 campos `CLI_DIR1..4` de 50 caracteres para AdaptaPro, o viceversa se concatenan). |
| **Productos / Artículos** | `articulo` | `dpinv` / `dpinvmed` / `dpprecios` | AdaptaPro normaliza los datos del producto en tres tablas (maestro general, equivalencias de unidades de medida y precios). PSKLOUD centraliza en `articulo`. |
| **Vendedores** | `listvend` | `dpvendedor` | Ajuste de longitud de códigos y normalización de porcentajes de comisión/cobranza. |
| **Grupos de Producto** | `grupos` | `dpgru` | Ajuste del tamaño del código de grupo y rellenado con ceros a la izquierda. |
| **Tasas Cambiarias** | No aplica / Opcional | `tasabcv` | Se utiliza para extraer la tasa diaria de divisas si la factura en origen posee una tasa nula o igual a 1.0. |

---

## 5. Compilación del Ejecutable (.exe)

La distribución sin dependencias se gestiona a través de **PyInstaller** mediante el archivo de especificaciones [MigradorFacturas.spec](file:///c:/Users/draiv/factura_migrator/MigradorFacturas.spec).

### Directivas Clave en el `.spec`:
- **Punto de Entrada**: `['main.py']`
- **Archivos de Datos Incluidos (`datas`)**: Se adjunta el archivo `.env` en la raíz del empaquetado para que pueda ser leído en tiempo de ejecución.
- **Importaciones Ocultas (`hiddenimports`)**: Fuerza la inclusión de dependencias reflexivas o dinámicas de SQLAlchemy y Pandas: `['rich', 'sqlalchemy', 'pandas', 'mysql.connector', 'pymysql']`.
- **Modo Consola**: `console=True` (requerido para la interacción del usuario a través del símbolo del sistema).

Para compilar de nuevo en un entorno Windows:
```powershell
pyinstaller MigradorFacturas.spec --clean
```
Esto regenerará el ejecutable autónomo en la ruta `dist/MigradorFacturas.exe`.

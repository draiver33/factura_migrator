# Manual de Usuario - Migrador de Facturas (PSKLOUD ⇄ AdaptaPro)

Este manual te guiará paso a paso sobre cómo configurar, ejecutar y monitorear el **Migrador de Facturas** en tu computadora o servidor.

---

## 1. Requisitos Previos

Antes de ejecutar la herramienta, asegúrate de cumplir con los siguientes requisitos:

1. **Acceso a Red / Bases de Datos**:
   - Debes conocer la dirección IP, puerto, usuario y contraseña de ambas bases de datos (Origen y Destino).
   - Comprueba que las bases de datos estén activas y que no haya firewalls bloqueando la comunicación en los puertos correspondientes (por lo general, `3306` o `3308` para MySQL, y `5432` para PostgreSQL).
2. **Esquema Inicializado**:
   - El sistema de destino (donde se guardarán los datos migrados) ya debe tener sus tablas maestras y estructuras creadas. El migrador valida esto al iniciar y no continuará si faltan tablas base.
3. **El Archivo de Configuración**:
   - Debe existir un archivo llamado `.env` en la misma carpeta que el ejecutable o el script principal.

---

## 2. Configuración del Archivo `.env`

El comportamiento del migrador se controla exclusivamente modificando los valores del archivo `.env` con un editor de texto (como el Bloc de Notas). 

Abre el archivo `.env` y edita las siguientes secciones según corresponda:

### Sección de Base de Datos Origen (Donde están los datos actualmente)
```ini
SOURCE_USER=root            # Usuario de la base de datos origen
SOURCE_PASSWORD=            # Contraseña del usuario (dejar vacío si no tiene)
SOURCE_HOST=localhost       # Dirección IP o nombre de host del servidor origen
SOURCE_PORT=3308            # Puerto de conexión (comúnmente 3306 o 3308)
SOURCE_DB=adminmlplas       # Nombre de la base de datos origen
SOURCE_CHARSET=utf8         # Codificación de caracteres (usar utf8 para sistemas antiguos)
```

### Sección de Base de Datos Destino (A donde enviaremos los datos)
```ini
TARGET_USER=root            # Usuario de la base de datos destino
TARGET_PASSWORD=            # Contraseña del usuario destino
TARGET_HOST=localhost       # Dirección IP o nombre de host del servidor destino
TARGET_PORT=3308            # Puerto de conexión (3306 / 3308 o 5432 si es PostgreSQL)
TARGET_DB=dpsgev51          # Nombre de la base de datos destino
TARGET_CHARSET=utf8         # Codificación de caracteres del destino
```

### Datos de la Empresa
Estos datos se registrarán en las bitácoras y pantallas de migración para evitar confusiones de bases de datos.
```ini
COMPANY_SHORT_NAME=AQUI_NOMBRE_BD
COMPANY_FULL_NAME=AQUI NOMBRE DE EMPRESA
COMPANY_RIF=AQUI_RIF
```

### Configuración del Flujo de Migración
Aquí defines qué sistema es el origen y cuál es el destino.
```ini
# Opciones soportadas para ambos campos: PSKLOUD o Adaptapro
SISTEMA_ORIGEN=PSKLOUD
SISTEMA_DESTINO=Adaptapro

# Habilitar la importación inicial de Maestros (Clientes, Vendedores, etc.) desde AdaptaPro
# Opciones: true (activado) o false (desactivado)
MigMaeDes=true
```

---

## 3. Modos de Ejecución

Puedes arrancar el migrador de dos maneras diferentes, dependiendo de cómo esté instalado en el equipo:

### Método A: Ejecutando el Archivo Compilado (Recomendado para usuarios finales)
1. Busca la carpeta donde guardaste el migrador.
2. Localiza el archivo ejecutable llamado **`MigradorFacturas.exe`** (usualmente dentro de la carpeta `dist/` si se copió de la instalación de desarrollo).
3. Asegúrate de tener el archivo `.env` configurado en la **misma carpeta** que el ejecutable.
4. Haz doble clic sobre `MigradorFacturas.exe` o ejecútalo desde una ventana de comandos (`cmd`).

### Método B: Desde el Código Fuente de Python (Para administradores/desarrolladores)
1. Abre una consola de comandos en la carpeta raíz del proyecto.
2. Si usas un entorno virtual, actívalo ejecutando el archivo batch:
   ```cmd
   activar.bat
   ```
3. Ejecuta el programa principal con el comando:
   ```cmd
   python main.py
   ```

---

## 4. Instrucciones de Uso (Paso a Paso)

Una vez iniciado el programa, la consola te mostrará el título dinámico con los sistemas configurados e intentará conectarse a las bases de datos.

### Paso 1: Pruebas Automáticas de Conexión y Validación
El sistema imprimirá en pantalla el progreso:
```text
Probando conexiones a las bases de datos...
Conexión Origen OK.
Conexión Destino OK.

Validando tablas requeridas en el destino...
Todas las tablas requeridas existen en la base de datos de destino.
```
*Si alguna conexión falla o falta una tabla destino, el migrador te mostrará el error en letras rojas y se cerrará automáticamente para proteger los datos.*

### Paso 2: El Menú de Opciones
Si configuraste la migración de **PSKLOUD a AdaptaPro**, verás el siguiente menú interactivo:

```text
=== Menú de Migración (PSKLOUD a AdaptaPro) ===
  1- Migrar desde Adaptapro Maestros
  2- Migrar Facturas
  3- Salir

Seleccione una opción [2]:
```

- **Opción 1**: Importa y sincroniza los maestros de clientes, productos, grupos y vendedores desde la base de datos de AdaptaPro hacia PSKLOUD antes de procesar ventas. *(Nota: Esta opción sólo estará activa si en el archivo `.env` configuraste `MigMaeDes=true`).*
- **Opción 2 (Predeterminada)**: Inicia la migración de facturas.
- **Opción 3**: Sale de la aplicación.

Si configuraste de **AdaptaPro a PSKLOUD**, la migración de facturas iniciará directamente sin menú.

### Paso 3: Selección del Rango de Fechas
Cuando elijas migrar facturas, el sistema te solicitará el rango de fechas de los documentos que deseas procesar:

```text
Fecha desde (DD/MM/YYYY) [07/06/2026]: 01/06/2026
Fecha hasta (DD/MM/YYYY) [07/06/2026]: 07/06/2026
```
- Escribe la fecha en formato día/mes/año (ejemplo: `01/06/2026`).
- Si presionas **Enter** directamente sin escribir nada, el sistema asumirá la fecha por defecto que aparece entre corchetes (que corresponde al día de ayer).

### Paso 4: Monitoreo del Proceso
El migrador comenzará a procesar las facturas lote por lote. Verás los mensajes en tiempo real:

- **Mensajes Verdes (`[OK]`)**: Clientes, productos, grupos o vendedores que no existían en el destino y que fueron creados de forma segura sobre la marcha para poder registrar la factura.
- **Mensajes Grises / Atenuados**: Facturas que se omitieron porque ya habían sido migradas en una ejecución anterior (protección contra duplicados).
- **Mensajes de Advertencia/Error (`[ADVERTENCIA]` / `[ERROR]`)**: Detalles de datos inconsistentes en origen o problemas al insertar.

---

## 5. Revisión de Bitácoras (Logs)

Toda la actividad realizada por el programa se guarda en archivos de registro para su posterior auditoría.

1. Abre la carpeta del migrador.
2. Entra al directorio llamado **`logs/`** (se creará automáticamente si no existe).
3. Verás archivos de texto con nombres como: `migracion_2026-06-08_13-50-00.log`.
4. Ábrelos con cualquier editor de texto para revisar a detalle qué facturas se procesaron, cuáles se omitieron y por qué motivos exactos.

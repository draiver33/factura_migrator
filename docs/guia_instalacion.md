# Guía de Instalación y Migración a Otro Equipo

Para llevar este migrador a otra computadora o servidor de manera rápida y sin dependencias, se utiliza la versión compilada y empaquetada como un archivo ejecutable autónomo.

No se requiere instalar Python ni descargar librerías adicionales en el nuevo equipo, ya que todo el entorno necesario viene empaquetado en el ejecutable.

---

## Preparación e Instalación

### 1. ¿Qué archivos debes llevarte?
Debes copiar únicamente estos dos archivos de tu carpeta de trabajo actual:
1. **`dist/MigradorFacturas.exe`** (el archivo ejecutable, que puedes mover o renombrar si lo deseas).
2. **`.env`** (el archivo de configuración).

> [!IMPORTANT]
> El archivo `.env` **debe** estar ubicado en el mismo directorio donde coloques el archivo `MigradorFacturas.exe` para que la aplicación pueda leer la configuración.

### 2. Pasos para instalar en el nuevo equipo:
1. Crea una carpeta en el disco local del equipo de destino (por ejemplo, `C:\MigradorFacturas\`).
2. Pega dentro de esa carpeta los archivos `MigradorFacturas.exe` y `.env`.
3. Abre el archivo `.env` con el **Bloc de notas** (o cualquier editor de texto) y ajusta los datos de conexión correspondientes al nuevo entorno:
   - Cambia los hosts (`SOURCE_HOST` y `TARGET_HOST`) para apuntar a los servidores del nuevo equipo.
   - Ajusta los usuarios, contraseñas, bases de datos y puertos de origen y destino.
4. Guarda y cierra el archivo `.env`.
5. Ejecuta el migrador haciendo doble clic sobre `MigradorFacturas.exe` (o ejecutándolo desde la consola de comandos de Windows).

---

## Consideraciones Importantes y Solución de Problemas

- **Permisos de Red y Cortafuegos**: Si el migrador no logra conectarse a las bases de datos de origen o destino, comprueba que el Firewall de Windows en esos servidores permita conexiones entrantes por los puertos configurados (usualmente `3306`/`3308` para MySQL y `5432` para PostgreSQL).
- **Controladores de Base de Datos**: El ejecutable ya incluye de forma interna los controladores pure-Python necesarios (`pymysql` y `psycopg`), por lo que no es necesario instalar clientes pesados de base de datos en el equipo destino.
- **Acceso a Logs**: Tras ejecutar la aplicación, esta creará de forma automática una carpeta llamada `logs` en el mismo directorio. Si hay fallos en la migración, consulta los archivos de texto que se guarden allí para ver el detalle de los errores.

from dotenv import load_dotenv
import os
import sys
from pathlib import Path

# Cargar .env
# Priorizar la ruta al lado del ejecutable si es una versión empaquetada
if getattr(sys, 'frozen', False):
    base_dir = Path(sys.executable).parent
else:
    base_dir = Path(__file__).parent.parent

env_path = base_dir / ".env"

# Si no existe al lado del ejecutable, buscar en el directorio de trabajo actual
if not env_path.exists():
    env_path = Path(os.getcwd()) / ".env"

# Como último recurso si está compilado, usar el .env empaquetado en _MEIPASS
if not env_path.exists() and getattr(sys, 'frozen', False) and hasattr(sys, '_MEIPASS'):
    env_path = Path(sys._MEIPASS) / ".env"

try:
    load_dotenv(dotenv_path=env_path, encoding="utf-8", override=True)
except UnicodeDecodeError:
    load_dotenv(dotenv_path=env_path, encoding="latin-1", override=True)


class Settings:
    SOURCE_DB = {
        "user": os.getenv("SOURCE_USER"),
        "password": os.getenv("SOURCE_PASSWORD"),
        "host": os.getenv("SOURCE_HOST"),
        "port": int(os.getenv("SOURCE_PORT", 3306)),
        "database": os.getenv("SOURCE_DB"),
        "charset": os.getenv("SOURCE_CHARSET", "utf8"),
    }

    TARGET_DB = {
        "user": os.getenv("TARGET_USER"),
        "password": os.getenv("TARGET_PASSWORD"),
        "host": os.getenv("TARGET_HOST"),
        "port": int(os.getenv("TARGET_PORT", 3306)),
        "database": os.getenv("TARGET_DB"),
        "charset": os.getenv("TARGET_CHARSET", "utf8"),
    }

    COMPANY_SHORT_NAME = os.getenv("COMPANY_SHORT_NAME", "Empresa")
    COMPANY_FULL_NAME = os.getenv("COMPANY_FULL_NAME", "Empresa S.A.")
    COMPANY_RIF = os.getenv("COMPANY_RIF", "J-00000000-0")

    SISTEMA_ORIGEN = os.getenv("SISTEMA_ORIGEN", "PSKLOUD")
    SISTEMA_DESTINO = os.getenv("SISTEMA_DESTINO", "Adaptapro")
    MigMaeDes = os.getenv("MigMaeDes", "false").strip().lower() == "true"
    TEST_SINGLE_DOC = os.getenv("TEST_SINGLE_DOC", "false").strip().lower() == "true"
    MIGRATE_RETENCIONES_IVA_VENTAS = os.getenv("MIGRATE_RETENCIONES_IVA_VENTAS", "false").strip().lower() == "true"
    MIGRATE_RETENCIONES_ISLR_VENTAS = os.getenv("MIGRATE_RETENCIONES_ISLR_VENTAS", "false").strip().lower() == "true"
    FILTER_INV_UTILIZ_V = os.getenv("FILTER_INV_UTILIZ_V", "false").strip().lower() == "true"
    DEB_CODCTA = os.getenv("DEB_CODCTA", "49140")
    CRE_CODCTA = os.getenv("CRE_CODCTA", "69195")
    
    # Constantes para la generación del idvalidacion en PSKLOUD
    VALIDACION_MIDDLE = os.getenv("VALIDACION_MIDDLE", "249F")
    VALIDACION_SUFFIX = os.getenv("VALIDACION_SUFFIX", "133")
    try:
        VALIDACION_SEQ_BASE = int(os.getenv("VALIDACION_SEQ_BASE", "0").strip())
    except ValueError:
        VALIDACION_SEQ_BASE = 0
    
    # Versiones de MySQL para selección dinámica de driver
    SOURCE_MYSQL_VERSION = os.getenv("SOURCE_MYSQL_VERSION", "4.1.22")
    TARGET_MYSQL_VERSION = os.getenv("TARGET_MYSQL_VERSION", "5.5.62")

settings = Settings()
from dotenv import load_dotenv
import os
from pathlib import Path

# Cargar .env
env_path = Path(__file__).parent.parent / ".env"
try:
    load_dotenv(dotenv_path=env_path, encoding="utf-8")
except UnicodeDecodeError:
    load_dotenv(dotenv_path=env_path, encoding="latin-1")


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

settings = Settings()
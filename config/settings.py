from dotenv import load_dotenv
import os
from pathlib import Path

# Cargar .env
env_path = Path(__file__).parent.parent / ".env"
load_dotenv(dotenv_path=env_path)

class Settings:
    SOURCE_DB = {
        "user": os.getenv("SOURCE_USER"),
        "password": os.getenv("SOURCE_PASSWORD"),
        "host": os.getenv("SOURCE_HOST"),
        "port": int(os.getenv("SOURCE_PORT", 3306)),
        "database": os.getenv("SOURCE_DB"),
    }

    TARGET_DB = {
        "user": os.getenv("TARGET_USER"),
        "password": os.getenv("TARGET_PASSWORD"),
        "host": os.getenv("TARGET_HOST"),
        "port": int(os.getenv("TARGET_PORT", 3306)),
        "database": os.getenv("TARGET_DB"),
    }

    COMPANY_SHORT_NAME = os.getenv("COMPANY_SHORT_NAME", "Empresa")
    COMPANY_FULL_NAME = os.getenv("COMPANY_FULL_NAME", "Empresa S.A.")
    COMPANY_RIF = os.getenv("COMPANY_RIF", "J-00000000-0")

settings = Settings()
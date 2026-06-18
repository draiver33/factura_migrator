from sqlalchemy import create_engine, text
from config.settings import settings
from sqlalchemy.dialects.mysql.base import MySQLDialect

# Monkeypatch para soportar versiones antiguas de MySQL (< 5.0.2, ej: MySQL 4.1.22)
# que por defecto lanzan NotImplementedError en SQLAlchemy 2.x
original_parse_server_version = MySQLDialect._parse_server_version

def patched_parse_server_version(self, val):
    try:
        return original_parse_server_version(self, val)
    except NotImplementedError:
        # Fingimos que la base de datos es 5.0.3 para saltar la restricción
        fake_version = (5, 0, 3)
        self.server_version_info = fake_version
        self._mariadb_normalized_version_info = fake_version
        self._set_mariadb(False, fake_version)
        return fake_version

MySQLDialect._parse_server_version = patched_parse_server_version


def parse_version(v_str):
    try:
        clean_str = ''.join(c if c.isdigit() or c == '.' else '' for c in str(v_str))
        parts = [int(x) for x in clean_str.split('.') if x]
        return tuple(parts)
    except Exception:
        return (0, 0, 0)


def get_source_engine():
    charset = settings.SOURCE_DB.get("charset", "utf8")
    # Usamos mysql+pymysql por defecto para evitar problemas en ejecutables compilados con PyInstaller
    driver = "mysql+pymysql"
        
    return create_engine(
        f"{driver}://{settings.SOURCE_DB['user']}:{settings.SOURCE_DB['password']}@"
        f"{settings.SOURCE_DB['host']}:{settings.SOURCE_DB['port']}/{settings.SOURCE_DB['database']}?charset={charset}",
        pool_pre_ping=True,
        echo=False
    )


def get_target_engine():
    port = settings.TARGET_DB.get("port", 3306)
    if port == 5432:
        # PostgreSQL
        return create_engine(
            f"postgresql+psycopg://{settings.TARGET_DB['user']}:{settings.TARGET_DB['password']}@"
            f"{settings.TARGET_DB['host']}:{port}/{settings.TARGET_DB['database']}",
            pool_pre_ping=True
        )
    else:
        # MySQL
        charset = settings.TARGET_DB.get("charset", "utf8")
        # Usamos mysql+pymysql por defecto para evitar problemas en ejecutables compilados con PyInstaller
        driver = "mysql+pymysql"
            
        engine = create_engine(
            f"{driver}://{settings.TARGET_DB['user']}:{settings.TARGET_DB['password']}@"
            f"{settings.TARGET_DB['host']}:{port}/{settings.TARGET_DB['database']}?charset={charset}",
            pool_pre_ping=True
        )

        from sqlalchemy import event
        @event.listens_for(engine, 'connect')
        def disable_fk_checks(dbapi_connection, connection_record):
            try:
                cursor = dbapi_connection.cursor()
                cursor.execute("SET FOREIGN_KEY_CHECKS = 0;")
                cursor.close()
            except Exception:
                pass

        return engine
from sqlalchemy import create_engine, text
from config.settings import settings

def get_source_engine():
    return create_engine(
        f"mysql+mysqlconnector://{settings.SOURCE_DB['user']}:{settings.SOURCE_DB['password']}@"
        f"{settings.SOURCE_DB['host']}:{settings.SOURCE_DB['port']}/{settings.SOURCE_DB['database']}",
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
        return create_engine(
            f"mysql+mysqlconnector://{settings.TARGET_DB['user']}:{settings.TARGET_DB['password']}@"
            f"{settings.TARGET_DB['host']}:{port}/{settings.TARGET_DB['database']}",
            pool_pre_ping=True
        )
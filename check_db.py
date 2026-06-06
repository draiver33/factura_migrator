from src.utils.db import get_source_engine
from sqlalchemy import text

def check():
    source = get_source_engine()
    with source.connect() as conn:
        res = conn.execute(text("SELECT DISTINCT impuesto1, impuesto FROM articulo"))
        for row in res:
            print(f"impuesto1: {row[0]}, impuesto: {row[1]}")

if __name__ == "__main__":
    check()

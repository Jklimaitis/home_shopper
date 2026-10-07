from fastapi import FastAPI
from database import get_connection

app = FastAPI()

@app.get("/")
def home():
    return {"message": "API do home_shopper funcionando!"}

@app.get("/products")
def list_products():
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("SELECT id, name, brand, base_unit FROM products ORDER BY name")
    products = cur.fetchall()
    cur.close()
    conn.close()
    return products

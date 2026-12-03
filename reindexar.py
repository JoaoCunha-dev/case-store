"""Indexa (ou reindexa) todos os produtos do MongoDB no banco vetorial.
Uso: python reindexar.py"""
import os

from dotenv import load_dotenv
from pymongo import MongoClient

load_dotenv()
import rag  # noqa: E402

produtos = MongoClient(os.environ["MONGODB_URI"])[os.getenv("MONGODB_DB", "loja")]["produtos"]
lista = [dict(d, _id=str(d["_id"])) for d in produtos.find()]
print(f"{rag.indexar_lista(lista, sincronizar=True)} produtos indexados no banco vetorial.")

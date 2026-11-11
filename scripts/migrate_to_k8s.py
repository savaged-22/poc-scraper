import argparse
import sys
from pymongo import MongoClient

def migrate(source_uri: str, target_uri: str, db_name: str = "scraper_db"):
    print(f"[*] Conectando a origen: {source_uri}")
    src_client = MongoClient(source_uri, serverSelectionTimeoutMS=5000)
    src_db = src_client[db_name]

    print(f"[*] Conectando a destino: {target_uri}")
    dst_client = MongoClient(target_uri, serverSelectionTimeoutMS=5000)
    dst_db = dst_client[db_name]

    collections = src_db.list_collection_names()
    print(f"[+] Colecciones encontradas en origen ({len(collections)}): {collections}")

    for col_name in collections:
        if col_name.startswith("system."):
            continue
        col_src = src_db[col_name]
        col_dst = dst_db[col_name]

        count = col_src.count_documents({})
        print(f"\n[>] Migrando colección '{col_name}' ({count} documentos)...")

        docs = list(col_src.find({}))
        if docs:
            # Limpiar colección destino previa para idempotencia
            col_dst.delete_many({})
            col_dst.insert_many(docs)
            print(f"[✓] Colección '{col_name}' migrada exitosamente ({len(docs)} documentos copiados).")
        else:
            print(f"[-] Colección '{col_name}' vacía, omitiendo.")

    print("\n[🎉] ¡Migración de datos completada con éxito!")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Migración de datos de MongoDB Docker a MongoDB K8s")
    parser.add_argument("--source", default="mongodb://localhost:27019/scraper_db", help="URI de origen")
    parser.add_argument("--target", default="mongodb://scraper_admin:scraper_secure_pass_2026@localhost:27020/scraper_db?authSource=admin", help="URI de destino (usualmente con port-forward)")
    parser.add_argument("--db", default="scraper_db", help="Nombre de la base de datos")

    args = parser.parse_args()
    migrate(args.source, args.target, args.db)


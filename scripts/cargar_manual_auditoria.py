"""Carga el Manual de Procedimientos en Supabase para la auditoría de chats.

Lo normal es subirlo desde el Panel de auditorías; este script queda para archivos de más de 4 MB.
La versión queda como borrador: se activa desde el panel.

Uso local (no se ejecuta en Vercel):
    pip install -r requirements-dev.txt
    python scripts/cargar_manual_auditoria.py "Manual.md" --version 3.0 [--dry-run]   # también .txt o .pdf

Necesita SUPABASE_URL y SUPABASE_SERVICE_ROLE_KEY del proyecto en el entorno o en .env.
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from utils.auditoria_chats_manual import secciones_desde_archivo, version_manual  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("archivo", help="Manual en .pdf, .txt o .md")
    parser.add_argument("--version", default=version_manual())
    parser.add_argument("--dry-run", action="store_true", help="Solo muestra las secciones, no guarda nada.")
    args = parser.parse_args()

    with open(args.archivo, "rb") as origen:
        secciones = secciones_desde_archivo(args.archivo, origen.read())
    for seccion in secciones:
        print(f"{seccion['codigo']:<8} {len(seccion['texto']):>6}  {seccion['titulo']}")
    print(f"{len(secciones)} secciones, {sum(len(s['texto']) for s in secciones)} caracteres (versión {args.version}).")
    if args.dry_run:
        return

    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ImportError:
        pass
    from utils.auditoria_chats_store import SupabaseAuditoriaStore

    store = SupabaseAuditoriaStore.from_env()
    store.guardar_manual(args.version, secciones)
    if not any(v["version"] == args.version for v in store.listar_versiones_manual()):
        store.registrar_version_manual(
            args.version, os.path.basename(args.archivo), len(secciones), sum(len(s["texto"]) for s in secciones)
        )
    print("Manual guardado en Supabase como borrador. Actívalo en el Panel de auditorías.")


if __name__ == "__main__":
    main()

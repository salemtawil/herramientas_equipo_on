"""Exporta los chats de Chatwoot a archivos Markdown para auditarlos con una IA externa.

Escribe un archivo por día (chats_AAAA-MM-DD.md) con cada chat completo: agente asignado, fecha, bandeja,
estado, etiquetas y la conversación con notas internas y eventos. El texto va anonimizado (correos,
teléfonos y números largos tapados; sin nombre ni datos del cliente). Si se corta, vuelve a correrlo con
el mismo rango: los días ya exportados se saltan.

Uso local (no se ejecuta en Vercel):
    python scripts/exportar_chats.py --desde 2026-11-01 --hasta 2026-11-30
    python scripts/exportar_chats.py --desde 2025-01-01 --salida "D:/chats" --agentes 20,31 --bandejas 7

Necesita CHATWOOT_BASE_URL, CHATWOOT_ACCOUNT_ID y CHATWOOT_API_ACCESS_TOKEN en el entorno o en .env.
Solo lee Chatwoot: no guarda nada en Supabase ni en la herramienta.
"""

import argparse
import os
import sys
from datetime import date

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RAIZ)

from utils.chatwoot_reportes import ChatwootClient, _timezone  # noqa: E402
from utils.exportar_chats import HILOS, exportar  # noqa: E402


def _ids(texto):
    return [int(parte) for parte in (texto or "").split(",") if parte.strip().isdigit()]


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")  # la consola de Windows no tiene todos los caracteres
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--desde", required=True, type=date.fromisoformat, help="Primer día (AAAA-MM-DD).")
    parser.add_argument("--hasta", type=date.fromisoformat, default=date.today(), help="Último día (por defecto hoy).")
    parser.add_argument("--salida", default=os.path.join(RAIZ, "exportacion_chats"), help="Carpeta de los archivos.")
    parser.add_argument("--agentes", default="", help="IDs de agentes de Chatwoot separados por comas (opcional).")
    parser.add_argument("--bandejas", default="", help="IDs de bandejas separados por comas (opcional).")
    parser.add_argument("--hilos", type=int, default=HILOS, help=f"Chats que se leen a la vez (por defecto {HILOS}).")
    args = parser.parse_args()
    if args.desde > args.hasta:
        parser.error("--desde debe ser anterior o igual a --hasta.")

    try:
        from dotenv import load_dotenv

        load_dotenv(os.path.join(RAIZ, ".env"))
    except ImportError:
        pass

    resultado = exportar(
        ChatwootClient(timeout=30),
        args.desde,
        args.hasta,
        args.salida,
        _timezone(),
        agentes=_ids(args.agentes) or None,
        bandejas=_ids(args.bandejas) or None,
        hilos=args.hilos,
    )
    print(
        f"Listo: {resultado['chats']} chats en {resultado['dias']} días en {os.path.abspath(args.salida)}"
        f" ({resultado['omitidos']} días ya estaban exportados)."
    )
    if resultado["fallidos"]:
        print("Fallaron estos días; vuelve a correr el mismo comando para completarlos: " + ", ".join(resultado["fallidos"]))
        sys.exit(1)


if __name__ == "__main__":
    main()

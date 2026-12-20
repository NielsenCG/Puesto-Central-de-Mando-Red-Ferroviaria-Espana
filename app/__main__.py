"""Arranca la aplicación: python -m app [--demo] [--port 8000] [--open]"""

import argparse
import json
import os
import socket
import sys
import threading
import time
import urllib.request
import webbrowser

import uvicorn


def modo_en_marcha(url):
    """Comprueba si la aplicación ya está arrancada y devuelve su modo. Si no hay nada o es otra aplicación devuelve None."""
    try:
        with urllib.request.urlopen(f'{url}/api/health', timeout=3) as r:
            datos = json.load(r)
        return datos['mode'] if 'cycles' in datos and 'engine' in datos else None
    except (OSError, ValueError, TypeError, KeyError):
        return None


def puerto_libre(host, puerto):
    with socket.socket(socket.AF_INET6 if ':' in host else socket.AF_INET) as s:
        # En Windows hay que pedir el puerto en exclusiva, si no deja usar uno que ya está ocupado
        if sys.platform == 'win32':
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((host, puerto))
            return True
        except OSError:
            return False


def abrir_navegador(url):
    """Espera a que el servidor responda y abre el navegador. La primera vez puede tardar unos minutos por el antivirus."""
    for _ in range(300):
        if modo_en_marcha(url):
            webbrowser.open(url)
            return
        time.sleep(1)


def principal():
    parser = argparse.ArgumentParser(description='Centro de Control Ferroviario IA')
    parser.add_argument('--demo', action='store_true', help='usar el simulador en lugar de las APIs públicas')
    parser.add_argument('--host', default=os.getenv('HOST', '127.0.0.1'))
    parser.add_argument('--port', type=int, default=int(os.getenv('PORT', '8000')))
    parser.add_argument('--open', action='store_true', help='abrir la interfaz en el navegador al arrancar')
    args = parser.parse_args()
    if args.demo:
        os.environ['DATA_MODE'] = 'demo'
    local = '127.0.0.1' if args.host in ('0.0.0.0', '::') else args.host

    puerto = args.port
    if not puerto_libre(args.host, puerto):
        url = f'http://{local}:{puerto}'
        modo = modo_en_marcha(url)
        if modo and (modo == 'demo') == args.demo:
            print(f'La aplicación ya está en marcha en {url}')
            if args.open:
                webbrowser.open(url)
            return
        puerto = next((p for p in range(puerto + 1, puerto + 50) if puerto_libre(args.host, p)), None)
        if not puerto:
            sys.exit(f'ERROR: los puertos {args.port}-{args.port + 49} están ocupados. Elige otro con PORT.')
        print(f'El puerto {args.port} está ocupado; se usa el {puerto}. (Prometheus solo lee el 8000.)')

    url = f'http://{local}:{puerto}'
    print(f'\n    Interfaz:  {url}\n    API docs:  {url}/docs\n', flush=True)
    if args.open:
        threading.Thread(target=abrir_navegador, args=(url,), daemon=True).start()
    uvicorn.run('app.main:app', host=args.host, port=puerto, access_log=False, timeout_graceful_shutdown=3)


if __name__ == '__main__':
    principal()

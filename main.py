"""IDEA run entry. Local HTTP only; external TLS terminates at the tunnel."""

import argparse
import socket
import threading
import webbrowser

import uvicorn

from rail.web import create_app


def main():
    parser = argparse.ArgumentParser(description='归程 · 铁路出行助手')
    parser.add_argument('--demo', action='store_true', help='离线演示，独立数据，不发送推送')
    parser.add_argument('--open', action='store_true', help='打开本机管理页')
    args = parser.parse_args()
    port = 8766 if args.demo else 8765
    address = '127.0.0.1'
    url = f'http://{address}:{port}/'
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        try:
            listener.bind((address, port))
        except OSError:
            parser.error(f'端口 {port} 不可用。请勿重复启动同一模式。')
        service = create_app(demo=args.demo)
        config = uvicorn.Config(
            service,
            host=address,
            port=port,
            proxy_headers=False,
            access_log=False,
            workers=1,
            log_level='warning',
        )
        print(('离线演示' if args.demo else '正式模式') + f'：{url}  |  Ctrl+C 停止', flush=True)
        if args.open:
            threading.Timer(1, webbrowser.open, args=(url,)).start()
        uvicorn.Server(config).run(sockets=[listener])


if __name__ == '__main__':
    main()

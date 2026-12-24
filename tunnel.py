"""Manually start a temporary tunnel only after localhost setup is complete."""

import json
import shutil
import subprocess
import sys
from urllib.request import ProxyHandler, build_opener

URL = 'http://127.0.0.1:8765'


def main():
    program = shutil.which('cloudflared')
    if not program:
        sys.exit('未安装 cloudflared 或不在 PATH 中。请参考 README.md。')
    try:
        with build_opener(ProxyHandler({})).open(URL + '/api/session', timeout=3) as response:
            status = json.load(response)
            ready = status['local'] and not status['demo'] and not status['setup']
    except (OSError, KeyError, ValueError, TypeError):
        ready = False
    if not ready:
        sys.exit('请先启动正式服务并在本机设置密码。')
    print('此操作会建立临时公网 HTTPS 入口，结束使用请按 Ctrl+C 停止。')
    if input('输入 YES 确认启动：').strip() == 'YES':
        subprocess.run([program, 'tunnel', '--url', URL], check=True)


if __name__ == '__main__':
    main()

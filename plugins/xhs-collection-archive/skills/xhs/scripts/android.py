"""检查安卓设备、读取界面控件、把主动复制的小红书链接传回电脑。"""
import argparse
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import re
import secrets
import shutil
import subprocess
import sys
import time
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET

from common import lock, lock_path, share_url

APP = 'com.xingin.xhs'
BROWSER = 'com.android.chrome'
WEB_PAGE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>小红书分享链接传回电脑</title>
<style>body{font:1.15rem system-ui;margin:8vw}textarea{width:100%;height:42vh;font:inherit}</style>
<label for="paste">粘贴小红书分享链接</label><textarea id="paste" autofocus></textarea>
<p id="status" role="status"></p>
<script>
document.querySelector('textarea').addEventListener('paste', async event => {
  event.preventDefault();
  const response = await fetch('paste', {method:'POST', body:event.clipboardData.getData('text/plain')});
  document.getElementById('status').textContent = response.ok ? '已发送到本机' : '没有识别出小红书分享链接';
});
</script></html>""".encode("utf-8")


def adb(*args):
    binary = shutil.which('adb')
    if not binary:
        raise ValueError('找不到 adb，请将 Android Platform Tools 加到 PATH')
    response = subprocess.run([binary, *args], capture_output=True, timeout=20)
    if response.returncode:
        raise ValueError((response.stderr or response.stdout).decode('utf-8', 'replace').strip())
    return response.stdout


def devices():
    rows = adb('devices', '-l').decode().splitlines()[1:]
    return [{'serial': parts[0], 'state': parts[1], 'details': ' '.join(parts[2:])}
            for row in rows if len(parts := row.split()) >= 2]


def snapshot(serial, package):
    remote = f'/data/local/tmp/xhs-{secrets.token_hex(8)}.xml'
    try:
        result = adb('-s', serial, 'shell', 'uiautomator', 'dump', remote)
        if b'dumped to:' not in result:
            raise ValueError('无法读取当前界面，确认手机已解锁且页面稳定后重试')
        tree = ET.fromstring(adb('-s', serial, 'exec-out', 'cat', remote))
    finally:
        adb('-s', serial, 'shell', 'rm', '-f', remote)
    nodes = []
    for node in tree.iter('node'):
        if node.get('package') != package:
            continue
        if not (node.get('text') or node.get('content-desc') or node.get('clickable') == 'true'
                or node.get('scrollable') == 'true' or (node.get('resource-id') or '').endswith('/url_bar')):
            continue
        nodes.append({key: node.get(key, '') for key in
                      ('text', 'content-desc', 'class', 'resource-id', 'bounds', 'clickable', 'scrollable', 'selected')})
    return {'package': package, 'nodes': nodes}


def find_share(raw):
    links = re.findall(r'https://[^\s<>"“”]+', raw.replace('https\\://', 'https://'))
    for link in links:
        link = link.rstrip('，。！？、；）》）')
        try:
            return share_url(link)
        except ValueError:
            continue
    return ''


def bridge(serial):
    if not any(row['serial'] == serial and row['state'] == 'device' for row in devices()):
        raise ValueError('指定安卓设备未连接或未授权')

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def reply(self, status, body=b'', mime='text/plain; charset=utf-8'):
            self.send_response(status)
            self.send_header('Content-Type', mime)
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            if body:
                self.wfile.write(body)

        def do_GET(self):
            if self.path == prefix:
                self.reply(200, WEB_PAGE, 'text/html; charset=utf-8')
            elif self.path == prefix + 'link':
                self.reply(200, server.link.encode())
            else:
                self.reply(404)

        def do_POST(self):
            if self.path == prefix + 'paste':
                length = int(self.headers.get('Content-Length', '0'))
                if length < 1 or length > 32768:
                    return self.reply(400)
                server.link = find_share(self.rfile.read(length).decode('utf-8', 'replace'))
                self.reply(204 if server.link else 422)
            elif self.path == prefix + 'clear':
                server.link = ''
                self.reply(204)
            elif self.path == prefix + 'stop':
                server.running = False
                self.reply(204)
            else:
                self.reply(404)

    prefix = '/' + secrets.token_urlsafe(24) + '/'
    with lock(lock_path('device', serial)), HTTPServer(('127.0.0.1', 0), Handler) as server:
        port = f'tcp:{server.server_port}'
        adb('-s', serial, 'reverse', '--no-rebind', port, port)
        try:
            server.timeout = 1
            server.link = ''
            server.running = True
            print(json.dumps({'serial': serial, 'url': f'http://127.0.0.1:{server.server_port}{prefix}'}),
                  flush=True)
            # 整个手机操作期间持续持有设备锁，避免任务暂时停顿时误释放。
            while server.running:
                server.handle_request()
        finally:
            adb('-s', serial, 'reverse', '--remove', port)


def bridge_control(command, base, timeout):
    url = urlsplit(base)
    if (url.scheme != 'http' or url.hostname != '127.0.0.1' or not url.port
            or not re.fullmatch(r'/[\w-]{25,}/', url.path) or url.username or url.password
            or url.query or url.fragment):
        raise ValueError('需要 bridge 命令输出的本机接收页 URL')
    if command in ('clear', 'stop'):
        with urlopen(Request(base + command, data=b'', method='POST'), timeout=5):
            return
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        with urlopen(base + 'link', timeout=5) as response:
            link = response.read().decode()
        if link:
            print(share_url(link))
            return
        time.sleep(.25)
    raise ValueError('没有收到新的分享链接，请检查是否粘贴到接收页')


def main():
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
        sys.stderr.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('devices')
    ui = commands.add_parser('snapshot')
    ui.add_argument('--serial', required=True)
    ui.add_argument('--package', choices=(APP, BROWSER), default=APP)
    commands.add_parser('bridge').add_argument('--serial', required=True)
    for command in ('link', 'clear', 'stop'):
        control = commands.add_parser(command)
        control.add_argument('url')
        control.add_argument('--timeout', type=float, default=6)
    args = parser.parse_args()
    try:
        if args.command == 'devices':
            print(json.dumps(devices(), ensure_ascii=False))
        elif args.command == 'snapshot':
            print(json.dumps(snapshot(args.serial, args.package), ensure_ascii=False))
        elif args.command == 'bridge':
            bridge(args.serial)
        else:
            bridge_control(args.command, args.url, args.timeout)
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, ET.ParseError, subprocess.SubprocessError) as exc:
        print(f'xhs: {exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())

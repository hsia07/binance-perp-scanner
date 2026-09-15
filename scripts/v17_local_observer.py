"""Loopback-only DEMO ecology observer. No certification data accepted.

Run: python -m scripts.v17_local_observer --demo --port 8765
This prototype intentionally cannot serve formal research results.
"""
import argparse
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


class DemoStream:
    def __init__(self):
        self.events = []
        self.condition = threading.Condition()

    def publish(self, event):
        if event.get('mode') != 'DEMO':
            raise ValueError('Only DEMO events accepted; certification adapter not implemented')
        # Serialization detaches caller-owned data before it reaches subscribers.
        payload = json.dumps(event, ensure_ascii=False, allow_nan=False)
        with self.condition:
            if len(self.events) >= 10000:
                raise ValueError('Demo stream capacity reached')
            self.events.append(payload)
            self.condition.notify_all()

    def batch(self, cursor, timeout=2):
        with self.condition:
            if cursor < 0 or cursor > len(self.events):
                raise ValueError('Invalid cursor')
            if cursor == len(self.events):
                self.condition.wait(timeout)
            return list(enumerate(self.events[cursor:cursor+100], start=cursor+1))


def handler_for(stream):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def do_GET(self):
            host = self.headers.get('Host', '').split(':')[0]
            if host not in ('127.0.0.1', 'localhost'):
                self.send_error(403)
                return
            if self.path == '/':
                html = (Path(__file__).parent.parent / 'observer/v17_local.html').read_bytes()
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Content-Length', str(len(html)))
                self.send_header('Cache-Control', 'no-store')
                self.end_headers()
                self.wfile.write(html)
                return
            if self.path != '/events':
                self.send_error(404)
                return
            try:
                cursor = int(self.headers.get('Last-Event-ID', '0'))
                if cursor < 0 or cursor > len(stream.events):
                    raise ValueError()
            except ValueError:
                self.send_error(409, 'Invalid replay cursor; reload page')
                return
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Accel-Buffering', 'no')
            self.end_headers()
            try:
                self.wfile.write(b'retry: 1000\n\n')
                self.wfile.flush()
                while True:
                    batch = stream.batch(cursor)
                    if not batch:
                        self.wfile.write(b': heartbeat\n\n')
                    for identifier, payload in batch:
                        self.wfile.write(f'id: {identifier}\ndata: {payload}\n\n'.encode())
                        cursor = identifier
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, *args):
            pass
    return Handler


def demo(stream):
    # Explicit scripted fixtures, not market data or actual evolution.
    operations = ['birth', 'mutation', 'crossover', 'migration', 'death']
    for step in range(300):
        stream.publish(dict(mode='DEMO', step=step, island=step % 4,
                            worker=step % 2, organism=step % 20,
                            operation=operations[step % 5],
                            rule='示範規則：ret_6h > Train q70；SHORT；SL 2 ATR；TP 2 ATR',
                            note='腳本示範事件，不是引擎搜尋或真實模擬交易'))
        time.sleep(0.4)
    stream.publish(dict(mode='DEMO', step=300, operation='demo_end'))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--demo', action='store_true', required=True)
    parser.add_argument('--port', type=int, default=8765)
    args = parser.parse_args()
    stream = DemoStream()
    server = ThreadingHTTPServer(('127.0.0.1', args.port), handler_for(stream))
    threading.Thread(target=demo, args=(stream,), daemon=True).start()
    print(f'DEMO ONLY http://127.0.0.1:{args.port}', flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == '__main__':
    main()

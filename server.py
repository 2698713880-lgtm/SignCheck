#!/usr/bin/env python3
"""Local review workstation. No file upload, document storage or interaction logs."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import argparse
import http.client
import os
import shutil
import signal
import subprocess
import sys
import time
from urllib.parse import unquote, urlsplit

ROOT = (Path(__file__).resolve().parent / "dist").resolve()
HOST, PORT = "127.0.0.1", 8769
AUTHORITY = f"{HOST}:{PORT}"
HOME = "http://" + AUTHORITY + "/"
TYPES = {".html":"text/html; charset=utf-8", ".js":"application/javascript; charset=utf-8",
         ".mjs":"application/javascript; charset=utf-8", ".css":"text/css; charset=utf-8",
         ".svg":"image/svg+xml", ".json":"application/json", ".wasm":"application/wasm",
         ".txt":"text/plain; charset=utf-8"}

from api import dispatch, Rejection
import json

class Files(BaseHTTPRequestHandler):
    def do_POST(self):
        # Only this local page may initiate an action. No CORS, multipart or URL credentials.
        if (self.headers.get("Host") != AUTHORITY or self.headers.get("Origin") != HOME[:-1]
                or self.headers.get('Sec-Fetch-Site','same-origin') != "same-origin"
                or self.headers.get_content_type() != "application/json"
                or self.headers.get("Transfer-Encoding")):
            return self.reply(403, {"error":"仅限本机工作台操作。"})
        try:
            n = int(self.headers.get("Content-Length","0"))
            if not 0 < n <= 1024 * 1024:
                return self.reply(413, {"error":"请求过长或为空。"})
            self.connection.settimeout(15)
            payload = json.loads(self.rfile.read(n).decode("utf-8"))
            token = self.headers.get("X-Review-Session","")
        except (ValueError, OSError, RecursionError):
            return self.reply(400, {"error":"无法读取请求。"})
        try:
            result = dispatch(self.path, payload, token)
        except Rejection as exc:
            return self.reply(exc.status, {"error":str(exc)})
        except Exception:
            return self.reply(500, {"error":"本机审查服务处理失败，请检查配置或重试。"})
        self.reply(200, result)

    def reply(self, status, value):
        data = json.dumps(value,ensure_ascii=True,allow_nan=False).encode()
        self.send_response(status)
        self.send_header("Content-Type","application/json")
        self.send_header("Content-Length",str(len(data)))
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.end_headers()
        try:
            self.wfile.write(data)
        except OSError:
            pass

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.serve(True)

    def do_HEAD(self):
        self.serve(False)

    def serve(self, body):
        if self.headers.get("Host") != AUTHORITY or self.headers.get("Sec-Fetch-Site") == "cross-site" and self.headers.get("Sec-Fetch-Mode") != "navigate":
            self.send_error(403)
            return
        try:
            rel = unquote(urlsplit(self.path).path).lstrip("/") or "index.html"
            asset = (ROOT / rel).resolve()
            if not asset.is_file() or ROOT not in asset.parents or any(p.startswith(".") for p in Path(rel).parts):
                raise ValueError()
            stream = asset.open("rb")
        except (ValueError, OSError, RuntimeError):
            self.send_error(404)
            return
        # OpenCV's generated worker needs an additional permission, never the document.
        extra = " 'unsafe-eval'" if rel.startswith("reader/ocr/worker-entry-") else ""
        policy = ("default-src 'none'; script-src 'self' 'wasm-unsafe-eval'" + extra +
                  "; worker-src 'self' blob:; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
                  "font-src 'self' data: blob:; connect-src 'self'; frame-ancestors 'self'; frame-src 'self'; "
                  "object-src 'none'; form-action 'none'; base-uri 'none'")
        with stream:
            self.send_response(200)
            self.send_header("Content-Type", TYPES.get(asset.suffix, "application/octet-stream"))
            self.send_header("Content-Length", str(os.fstat(stream.fileno()).st_size))
            self.send_header("Cache-Control", "private, max-age=3600" if asset.suffix in (".onnx",".wasm",".tar") else "no-store")
            self.send_header("Content-Security-Policy",policy)
            self.send_header("Cross-Origin-Resource-Policy","same-origin")
            self.send_header("X-Content-Type-Options","nosniff")
            self.send_header("Permissions-Policy","camera=(), microphone=(), geolocation=(), payment=()")
            self.send_header("Referrer-Policy","no-referrer")
            self.send_header("X-Signcheck","review-local-v1")
            self.end_headers()
            if body:
                try:
                    shutil.copyfileobj(stream, self.wfile)
                except (BrokenPipeError, ConnectionResetError):
                    pass

def running():
    conn = http.client.HTTPConnection(HOST, PORT, timeout=1)
    try:
        conn.request("HEAD","/")
        r = conn.getresponse()
        return r.status == 200 and r.getheader("X-Signcheck") == "review-local-v1"
    except (OSError, http.client.HTTPException):
        return False
    finally:
        conn.close()

def open_page():
    chrome = ["-a","Google Chrome"] if Path("/Applications/Google Chrome.app").is_dir() else []
    subprocess.run(["/usr/bin/open", *chrome, HOME],check=True)

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--open", action="store_true")
    parser.add_argument("--background", action="store_true")
    parser.add_argument("--stop", action="store_true")
    opt = parser.parse_args()
    if opt.stop:
        if not running():
            print("服务未运行。")
            return
        # Check both the listening socket and the full executable path before signaling.
        pids = subprocess.check_output(["/usr/sbin/lsof","-nP","-t","-a","-u", str(os.getuid()),"-iTCP@"+AUTHORITY,"-sTCP:LISTEN"], text=True).split()
        if len(pids) == 1:
            command = subprocess.check_output(["/bin/ps","-p",pids[0],"-o","command="], text=True).strip()
            if command.endswith(" " + str(Path(__file__).resolve())):
                os.kill(int(pids[0]),signal.SIGTERM)
                print("已停止签前审查服务。")
                return
        sys.exit("无法确认服务进程，未停止。")
    if opt.background or opt.open:
        if not running():
            p = subprocess.Popen([sys.executable,str(Path(__file__).resolve())],cwd=ROOT.parent,
                                 stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
            for _ in range(80):
                time.sleep(.075)
                if running():
                    break
                if p.poll() is not None:
                    break
            if not running():
                sys.exit("无法启动，请检查本机 8769 端口是否被占用。")
        print("签前 · 合同审查已在本机运行  " + HOME)
        if opt.open:
            open_page()
        return
    httpd = ThreadingHTTPServer((HOST, PORT),Files)
    print(HOME,flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()

if __name__ == "__main__":
    main()

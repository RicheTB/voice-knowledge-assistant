# Isolated static-build review only: empty topic directory, no business backend.
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

root = Path(__file__).resolve().parent / "frontend-build"
running = True

class Review(BaseHTTPRequestHandler):
    def do_GET(self):
        global running
        if self.path == "/__frontend_shutdown":
            running = False
            data, kind, status = b"stopped", "text/plain", 200
        elif self.path == "/v1/topics":
            data, kind, status = json.dumps({"topics": [], "next_after": None}).encode(), "application/json", 200
        elif self.path == "/app/":
            data, kind, status = (root / "index.html").read_bytes(), "text/html; charset=utf-8", 200
        elif self.path.startswith("/app/assets/") and "/" not in self.path[len("/app/assets/"):]:
            path = root / "assets" / self.path.rsplit("/", 1)[1]
            if path.is_file():
                data, kind, status = path.read_bytes(), "text/css" if path.suffix == ".css" else "application/javascript", 200
            else:
                data, kind, status = b"not found", "text/plain", 404
        else:
            data, kind, status = b"not found", "text/plain", 404
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
    def log_message(self, *args):
        pass

server = HTTPServer(("127.0.0.1", 5178), Review)
server.timeout = 1
print("frontend static review on http://127.0.0.1:5178/app/", flush=True)
while running:
    server.handle_request()
server.server_close()

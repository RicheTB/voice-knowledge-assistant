from pathlib import Path
p=Path('/Users/zyb/Desktop/mcp/voice-knowledge-assistant/scripts/local_mvp.py');s=p.read_text().replace('import os\n','import os\nimport re\n',1)
s=s.replace('        timeout=timeout,\n    )','        timeout=timeout,\n        start_new_session=True,\n    )',1)
a=s.index('@contextmanager\ndef database')
s=s[:a]+'''@contextmanager
def defer_signals():
    """Finish owned PG lifecycle operations before delivering cancellation to Python."""
    pending, previous = [], {}
    def remember(signum, frame):
        if signum not in pending:
            pending.append(signum)
    for signum in (signal.SIGINT, signal.SIGTERM):
        previous[signum] = signal.signal(signum, remember)
    try:
        yield
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)
        for signum in pending:
            handler = previous[signum]
            if callable(handler):
                handler(signum, None)
            elif handler != signal.SIG_IGN:
                raise KeyboardInterrupt


'''+s[a:]
s=s.replace('    started = False\n    preserve = False','    started = False\n    attempted = False\n    preserve = False',1)
s=s.replace('        pg(c, "-l", str(root / "postgres.log"), "-w", "start")\n        started = True','''        attempted = True
        with defer_signals():
            pg(c, "-l", str(root / "postgres.log"), "-w", "start")
            started = True''',1)
s=s.replace('        if started and not preserve:\n            pg(c, "-m", "fast", "-w", "stop")','''        if not preserve and (started or (attempted and (root / "pgdata/postmaster.pid").exists())):
            with defer_signals():
                pg(c, "-m", "fast", "-w", "stop")''',1)
a=s.index('def serve(args):')
s=s[:a]+'''class ReviewOnly:
    """No business mutation on a restored root; permit only read-query POST routes."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            path = scope.get("path", "")
            raw = scope.get("raw_path", b"")
            query_post = (scope["method"] == "POST" and
                          raw == path.encode("ascii", errors="replace") and
                          re.fullmatch(r"/v1/topics/[A-Za-z0-9][A-Za-z0-9._-]{0,127}/(?:search|evidence/resolve)", path))
            if scope["method"] not in {"GET", "HEAD"} and not query_post:
                from starlette.responses import JSONResponse
                await JSONResponse({"error": {"code": "restore_review_only"}}, status_code=409,
                                   headers={"Cache-Control": "no-store"})(scope, receive, send)
                return
        await self.app(scope, receive, send)


def review_api():
    """Private launcher entry; environment comes only from settings_env(review=True)."""
    import uvicorn
    from vka_api.main import create_app
    from vka_core.config import load_settings
    settings = load_settings(env_file=None)
    if settings.text_api_key is not None or settings.api_sources_enabled:
        fail("unsafe_review_configuration")
    uvicorn.run(ReviewOnly(create_app(settings)), host="127.0.0.1", port=settings.api_port,
                log_level="info", proxy_headers=False, access_log=False)


'''+s[a:]
old='                    api = start([sys.executable, "-I", "-B", "-m", "vka_api.main"], env, "api")'
assert old in s
s=s.replace(old,'''                    api_command = [sys.executable, "-I", "-B", "-m", "vka_api.main"]
                    if args.review_only:
                        api_command = [sys.executable, "-I", "-B", "-c",
                                       "import runpy,sys;runpy.run_path(sys.argv[1], run_name='vka_local_api')['review_api']()",
                                       str(Path(__file__).resolve())]
                    api = start(api_command, env, "api")''')
p.write_text(s)

"""Independent DEV014 A/B probes. Synthetic data and fixture-only loopback TLS.

No source edits, author helpers, real DNS, outside traffic or provider calls.
Production address validation is unchanged. Only the test socket redirects the
already-validated numeric endpoint to this fixture's own ephemeral listener.
"""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import socket
import ssl
import subprocess
import sys
import threading
import time
import traceback
import unicodedata
from unittest.mock import patch

from pypdf import PdfWriter, PdfReader
from pypdf.generic import (
    ArrayObject, DictionaryObject, DecodedStreamObject, NameObject,
    NumberObject, TextStringObject,
)
from vka_core import source_extract as se, source_fetch as sf

ROOT = Path('/private/tmp/vka-dev014-review-process/ab-recheck')
HOST = 'source.fixture.test'
NEXT = 'next.fixture.test'
PUBLIC = '93.184.216.34'
REAL_SOCKET = socket.socket
RESULTS = []
SELECT = set(sys.argv[1:])

def audit(event, args):
    if event == 'socket.connect':
        address = args[1]
        if not isinstance(address, tuple) or address[0] != '127.0.0.1':
            raise RuntimeError('Non-fixture networking forbidden')
    if event == 'socket.getaddrinfo':
        raise RuntimeError('Real DNS forbidden')
    if event == 'open':
        path, mode, flags = args
        if isinstance(path, (str, bytes)) and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
            real = Path(os.fsdecode(path)).resolve()
            if ROOT not in real.parents:
                raise RuntimeError('Out-of-scope write forbidden')

sys.addaudithook(audit)

def record(name, function):
    if SELECT and name not in SELECT:
        return
    start = time.monotonic()
    try:
        detail = function()
        item = dict(name=name, passed=True, detail=detail)
    except Exception as exc:
        item = dict(name=name, passed=False, error=str(exc), traceback=traceback.format_exc())
    item['elapsed_s'] = round(time.monotonic() - start, 4)
    RESULTS.append(item)
    print(json.dumps(item, ensure_ascii=True), flush=True)

def answer(ip):
    family = socket.AF_INET6 if ':' in ip else socket.AF_INET
    return family, socket.SOCK_STREAM, socket.IPPROTO_TCP, '', (ip, 443)

def wire(body=b'hello', headers=b'', status=b'200 OK'):
    return b'HTTP/1.1 ' + status + b'\r\nContent-Type: text/plain\r\nConnection: close\r\n' + headers + b'\r\n' + body

class Fixture:
    def __init__(self, plans, answers=None, trusted=True):
        self.plans = plans
        self.answers = answers
        self.trusted = trusted
        self.events = []
        self.requests = []
        self.errors = []
        self.stop_server = threading.Event()
        self.cancel = threading.Event()
        self.stack = contextlib.ExitStack()

    def __enter__(self):
        self.listener = REAL_SOCKET(socket.AF_INET, socket.SOCK_STREAM)
        self.listener.bind(('127.0.0.1', 0))
        self.listener.listen(8)
        self.listener.settimeout(.1)
        self.endpoint = self.listener.getsockname()
        self.server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.server_context.load_cert_chain(ROOT / 'fixture.crt', ROOT / 'fixture.key')
        self.server_context.set_servername_callback(lambda sock, name, ctx: self.events.append(['sni', name]))
        fixture = self

        class RoutedSocket(REAL_SOCKET):
            def connect(self, address):
                fixture.events.append(['pin', list(address)])
                assert address in ((PUBLIC, 443), ('2606:4700:4700::1111', 443, 0, 0)), address
                # Production socket factory chooses AF_INET for these tests.
                return super().connect(fixture.endpoint)

        def resolve(host, *args):
            self.events.append(['dns', host])
            index = sum(e[0] == 'dns' for e in self.events) - 1
            ips = self.answers(index, host) if self.answers else [PUBLIC]
            return [answer(ip) for ip in ips]

        def context():
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            if self.trusted:
                ctx.load_verify_locations(cafile=str(ROOT / 'fixture.crt'))
            assert ctx.check_hostname and ctx.verify_mode == ssl.CERT_REQUIRED
            return ctx

        def forbid_dns(*a, **kw):
            raise AssertionError('Unvalidated second DNS')

        self.stack.enter_context(patch.object(sf, '_resolver', resolve))
        self.stack.enter_context(patch.object(sf, '_tls_context', context))
        self.stack.enter_context(patch.object(socket, 'socket', RoutedSocket))
        self.stack.enter_context(patch.object(socket, 'getaddrinfo', forbid_dns))
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()
        return self

    def serve(self):
        for plan in self.plans:
            conn = None
            try:
                while not self.stop_server.is_set():
                    try:
                        conn, _ = self.listener.accept()
                        break
                    except socket.timeout:
                        pass
                if conn is None:
                    break
                conn.settimeout(2)
                conn = self.server_context.wrap_socket(conn, server_side=True)
                request = bytearray()
                while b'\r\n\r\n' not in request:
                    data = conn.recv(4096)
                    if not data:
                        break
                    request.extend(data)
                    if len(request) > 16384:
                        raise AssertionError('Oversized test request')
                if request:
                    self.requests.append(bytes(request))
                    self.events.append(['request', bytes(request).split(b'\r\n', 1)[0].decode('ascii')])
                if callable(plan):
                    plan(conn, self)
                elif isinstance(plan, bytes):
                    conn.sendall(plan)
                else:
                    for delay, data in plan:
                        if self.stop_server.wait(delay):
                            break
                        conn.sendall(data)
            except (ssl.SSLError, OSError) as exc:
                self.errors.append(type(exc).__name__)
            finally:
                if conn is not None:
                    conn.close()

    def admit(self, url):
        self.events.append(['admit', url])

    def fetch(self, **options):
        url = options.pop('url', f'https://{HOST}/article?synthetic=yes')
        args = dict(allowed_hosts={HOST}, deadline=time.monotonic() + 3,
                    on_attempt=self.admit, stop=self.cancel.is_set)
        args.update(options)
        start = time.monotonic()
        try:
            result = sf.fetch_source(url, **args)
            self.outcome = dict(code='success', length=len(result['raw']),
                                sha256=hashlib.sha256(result['raw']).hexdigest(),
                                raw_prefix=repr(result['raw'][:100]),
                                attempts=result['attempts'], redirects=result['redirects'])
            self.result = result
        except sf.FetchError as exc:
            assert exc.__cause__ is None and exc.__context__ is None
            assert str(exc) == exc.code
            self.outcome = dict(code=exc.code)
            self.result = None
        self.outcome['fetch_elapsed_s'] = round(time.monotonic() - start, 4)
        return self.outcome

    def evidence(self):
        return dict(outcome=self.outcome, events=self.events, requests=len(self.requests))

    def __exit__(self, *args):
        self.stop_server.set()
        self.thread.join(3)
        self.listener.close()
        self.stack.close()
        assert not self.thread.is_alive(), 'Fixture thread leaked'

def http_case(raw, expected='success', expected_body=b'hello', **opts):
    with Fixture([raw]) as f:
        outcome = f.fetch(**opts)
        evidence = f.evidence()
        assert outcome['code'] == expected, evidence
        if expected == 'success':
            assert f.result['raw'] == expected_body, evidence
        return evidence

def tls_success():
    with Fixture([wire(headers=b'Content-Length: 5\r\n')]) as f:
        assert f.fetch()['code'] == 'success'
        kinds = [e[0] for e in f.events]
        assert kinds == ['dns', 'admit', 'pin', 'sni', 'request'], f.events
        assert f.events[2] == ['pin', [PUBLIC, 443]]
        assert f.events[3] == ['sni', HOST]
        request = f.requests[0]
        assert b'Host: source.fixture.test\r\n' in request
        assert b'Accept-Encoding: identity\r\n' in request
        assert b'Authorization:' not in request and b'Cookie:' not in request
        return f.evidence()

def redirect_case(kind):
    destination = NEXT if kind != 'same_host_private' else HOST
    plans = [wire(b'', b'Location: https://' + destination.encode() + b'/target\r\n', b'302 Found'), wire()]
    answers = (lambda n, h: [PUBLIC] if n == 0 else [PUBLIC, '127.0.0.1']) if kind == 'same_host_private' else None
    with Fixture(plans, answers=answers) as f:
        def admission(url):
            f.admit(url)
            if len([e for e in f.events if e[0] == 'admit']) == 2:
                raise sf.FetchError('host_denied')
        options = dict(allowed_hosts={HOST, NEXT})
        expected = 'success'
        if kind == 'denied_host':
            options['allowed_hosts'] = {HOST}
            expected = 'host_denied'
        elif kind == 'denied_second_admission':
            options['on_attempt'] = admission
            expected = 'host_denied'
        elif kind == 'same_host_private':
            expected = 'address_denied'
        assert f.fetch(**options)['code'] == expected, f.evidence()
        assert len(f.requests) == (2 if kind == 'allowed' else 1), f.evidence()
        if kind == 'allowed':
            assert f.result['attempts'] == 2 and f.result['redirects'] == 1
            assert [e[1] for e in f.events if e[0] == 'sni'] == [HOST, NEXT]
        if kind == 'denied_host':
            assert len([e for e in f.events if e[0] == 'dns']) == 1
        return f.evidence()

def mixed_dns(ip):
    with Fixture([], answers=lambda n,h: [PUBLIC, ip]) as f:
        assert f.fetch()['code'] == 'address_denied', f.evidence()
        assert [e[0] for e in f.events] == ['dns']
        return f.evidence()

def cert_case(kind):
    with Fixture([wire()], trusted=kind != 'untrusted') as f:
        opts = {} if kind == 'untrusted' else dict(url='https://wrong.fixture.test/', allowed_hosts={'wrong.fixture.test'})
        assert f.fetch(**opts)['code'] == 'fetch_failed', f.evidence()
        assert not f.requests
        return f.evidence()

def slow_case(kind):
    if kind == 'headers':
        plan = [(.04, bytes([c])) for c in wire()]
    elif kind == 'chunks':
        plan = [(0, wire(b'', b'Transfer-Encoding: chunked\r\n'))] + [(.04, bytes([c])) for c in b'1;extension=long\r\nx\r\n0\r\n\r\n']
    else:
        plan = [(0, wire(b'a', b'Content-Length: 2\r\n')), (.8, b'b')]
    with Fixture([plan]) as f:
        outcome = f.fetch(deadline=time.monotonic()+.22)
        assert outcome['code'] == 'timeout', f.evidence()
        assert outcome['fetch_elapsed_s'] < .6, f.evidence()
        return f.evidence()

def cancellation():
    def plan(conn, fixture):
        conn.sendall(wire(b'he', b'Content-Length: 5\r\n'))
        fixture.cancel.set()
        fixture.stop_server.wait(.04)
        conn.sendall(b'llo')
    with Fixture([plan]) as f:
        assert f.fetch()['code'] == 'cancelled', f.evidence()
        return f.evidence()

def pdf_fixture(feature=None, text='fixture body', count=1):
    writer = PdfWriter()
    font = DictionaryObject({NameObject('/Type'):NameObject('/Font'), NameObject('/Subtype'):NameObject('/Type1'), NameObject('/BaseFont'):NameObject('/Helvetica')})
    fontref = writer._add_object(font)
    for _ in range(count):
        page = writer.add_blank_page(width=300, height=300)
        page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'):DictionaryObject({NameObject('/F1'):fontref})})
        stream = DecodedStreamObject()
        stream.set_data(b'BT /F1 12 Tf 10 250 Td (' + text.encode('ascii') + b') Tj ET')
        page[NameObject('/Contents')] = writer._add_object(stream)
    action = DictionaryObject({NameObject('/S'):NameObject('/JavaScript'), NameObject('/JS'):TextStringObject('SYNTHETIC_SECRET_JS')})
    if feature == 'open_action':
        writer._root_object[NameObject('/OpenAction')] = action
    elif feature == 'field_aa':
        widget = DictionaryObject({NameObject('/Type'):NameObject('/Annot'), NameObject('/Subtype'):NameObject('/Widget'), NameObject('/Rect'):ArrayObject([NumberObject(0)]*4)})
        field = DictionaryObject({NameObject('/FT'):NameObject('/Tx'), NameObject('/T'):TextStringObject('synthetic-field'), NameObject('/AA'):DictionaryObject({NameObject('/K'):action})})
        fieldref = writer._add_object(field)
        widget[NameObject('/Parent')] = fieldref
        widgetref = writer._add_object(widget)
        field[NameObject('/Kids')] = ArrayObject([widgetref])
        writer.pages[0][NameObject('/Annots')] = ArrayObject([widgetref])
        writer._root_object[NameObject('/AcroForm')] = DictionaryObject({NameObject('/Fields'):ArrayObject([fieldref])})
    elif feature == 'outline_js':
        outline = DictionaryObject({NameObject('/Type'):NameObject('/Outlines')})
        rootref = writer._add_object(outline)
        entry = DictionaryObject({NameObject('/Title'):TextStringObject('synthetic'), NameObject('/Parent'):rootref, NameObject('/A'):action})
        entryref = writer._add_object(entry)
        outline[NameObject('/First')] = entryref
        outline[NameObject('/Last')] = entryref
        outline[NameObject('/Count')] = NumberObject(1)
        writer._root_object[NameObject('/Outlines')] = rootref
    elif feature == 'encrypted':
        writer.encrypt('')
    elif feature == 'attachment':
        writer.add_attachment('fixture.txt', b'SYNTHETIC_SECRET_ATTACHMENT')
    elif feature == 'compressed':
        for page in writer.pages:
            page.compress_content_streams()
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()

def extract_case(raw, media, expected='success', text=None):
    try:
        result = se.extract_source(raw, media)
        actual = 'success'
        detail = dict(code=actual, text_prefix=result['text'][:100], text_bytes=len(result['text'].encode()), page_count=result['page_count'])
        assert unicodedata.is_normalized('NFC', result['text'])
        assert '\r' not in result['text']
        assert set(result) == {'text','title','page_count','media_type','parser_version'}
    except se.SourceExtractionError as exc:
        actual = exc.code
        detail = dict(code=actual)
        assert str(exc) == actual
    assert actual == expected, detail
    if text is not None:
        assert result['text'] == text, detail
    return detail

def cli_case(raw, media, expected, extra=None):
    args = [sys.executable, '-B', '-I', '-m', 'vka_core.source_parser', '--media-type', media]
    if extra:
        args += extra
    p = subprocess.run(args, input=raw, capture_output=True, cwd=ROOT, env={
        'SYNTHETIC_SECRET': 'DO_NOT_LEAK_SYNTHETIC_ENV',
        'PYTHONPATH': str(ROOT),
        'SSLKEYLOGFILE': str(ROOT / 'must-not-exist.keylog'),
    }, timeout=8)
    result = json.loads(p.stdout)
    code = result.get('error', {}).get('code', 'success')
    assert code == expected, dict(code=code, stdout=repr(p.stdout[:300]), stderr=repr(p.stderr))
    assert p.returncode == (0 if expected == 'success' else 2)
    assert p.stderr == (b'' if expected == 'success' else (expected+'\n').encode())
    assert b'SYNTHETIC_SECRET' not in p.stdout + p.stderr
    assert b'DO_NOT_LEAK' not in p.stdout + p.stderr
    assert not (ROOT / 'must-not-exist.keylog').exists()
    return dict(code=code, exit=p.returncode, stdout_bytes=len(p.stdout), stderr=p.stderr.decode())

def production_tls_context():
    keylog = ROOT / 'production-context-must-not-write.keylog'
    with patch.dict(os.environ, {'SSLKEYLOGFILE':str(keylog)}, clear=True):
        ctx = sf._tls_context()
    assert ctx.check_hostname and ctx.verify_mode == ssl.CERT_REQUIRED
    assert ctx.keylog_filename is None and not keylog.exists()
    return dict(check_hostname=ctx.check_hostname, verify_mode=int(ctx.verify_mode), keylog=None)

def static_fetch_failure():
    def failing_admission(url):
        raise RuntimeError('SYNTHETIC_SECRET_URL_BODY_CREDENTIAL')
    out, err = io.StringIO(), io.StringIO()
    with Fixture([]) as f, contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        assert f.fetch(on_attempt=failing_admission)['code'] == 'fetch_failed'
        assert not f.requests and not any(e[0]=='pin' for e in f.events)
    assert out.getvalue() == err.getvalue() == ''
    return dict(code='fetch_failed', stdout='', stderr='', no_exception_chain=True, zero_connect=True)

def url_rejection(url, code='invalid_url', **options):
    with Fixture([]) as f:
        assert f.fetch(url=url, **options)['code'] == code, f.evidence()
        assert not f.events, f.evidence()
        return f.evidence()

def attempt_boundary():
    with Fixture([wire(b'', b'Location: /next\r\n', b'302 Found')]) as f:
        assert f.fetch(attempt_limit=1)['code'] == 'attempt_limit', f.evidence()
        assert len(f.requests) == 1 and sum(e[0]=='admit' for e in f.events)==1
        return f.evidence()

def pdf_graph_evidence():
    raw = pdf_fixture('field_aa')
    reader = PdfReader(io.BytesIO(raw), strict=True)
    field = reader.trailer['/Root']['/AcroForm']['/Fields'][0].get_object()
    widget = reader.pages[0]['/Annots'][0].get_object()
    assert widget['/Parent'] is field
    assert field['/AA']['/K']['/S'] == '/JavaScript'
    return dict(field_type=str(field['/FT']), action=str(field['/AA']['/K']['/S']), widget_parent_verified=True)

def main():
    record('production_tls_context_no_keylog', production_tls_context)
    record('fetch_static_exception_no_output', static_fetch_failure)
    record('pdf_field_graph_validated', pdf_graph_evidence)
    record('tls_real_pin_sni_single_dns_anonymous', tls_success)
    for kind in ('untrusted', 'wrong_hostname'):
        record('tls_' + kind, lambda kind=kind: cert_case(kind))
    for kind in ('allowed', 'denied_host', 'denied_second_admission', 'same_host_private'):
        record('redirect_' + kind, lambda kind=kind: redirect_case(kind))
    for ip in ('127.0.0.1', '10.0.0.1', '169.254.169.254', '::1', '::ffff:93.184.216.34', '2002:0808:0808::1', 'ff02::1'):
        record('dns_mixed_' + ip, lambda ip=ip: mixed_dns(ip))
    for kind in ('headers', 'body', 'chunks'):
        record('deadline_real_' + kind, lambda kind=kind: slow_case(kind))
    record('cancel_real_body', cancellation)
    record('attempt_one_no_second_get', attempt_boundary)
    for name, url, code in [
        ('explicit_port',f'https://{HOST}:443/','invalid_url'),
        ('userinfo',f'https://user:SYNTHETIC_SECRET@{HOST}/','invalid_url'),
        ('literal','https://127.0.0.1/','invalid_url'),
        ('control',f'https://{HOST}/\r\nX: secret','invalid_url'),
        ('backslash',f'https://{HOST}/\\other','invalid_url'),
        ('subdomain',f'https://sub.{HOST}/','host_denied'),
    ]:
        record('url_' + name, lambda url=url,code=code: url_rejection(url,code))
    cases = [
        ('chunk_valid', b'Transfer-Encoding: chunked\r\n', b'5\r\nhello\r\n0\r\n\r\n', 'success', b'hello'),
        ('chunk_te_trailing_space', b'Transfer-Encoding: chunked \r\n', b'5\r\nhello\r\n0\r\n\r\n', 'success', b'hello'),
        ('chunk_bad_data_separator', b'Transfer-Encoding: chunked\r\n', b'5\r\nhelloXX0\r\n\r\n', 'fetch_failed', None),
        ('chunk_missing_final_blank', b'Transfer-Encoding: chunked\r\n', b'5\r\nhello\r\n0\r\n', 'fetch_failed', None),
        ('chunk_truncated_payload', b'Transfer-Encoding: chunked\r\n', b'5\r\nhell', 'fetch_failed', None),
        ('chunk_nonhex_plus', b'Transfer-Encoding: chunked\r\n', b'+5\r\nhello\r\n0\r\n\r\n', 'fetch_failed', None),
        ('cl_understated', b'Content-Length: 4\r\n', b'hello', 'fetch_failed', None),
        ('cl_truncated', b'Content-Length: 6\r\n', b'hello', 'fetch_failed', None),
        ('cl_duplicate', b'Content-Length: 5\r\nContent-Length: 5\r\n', b'hello', 'fetch_failed', None),
        ('te_cl_conflict', b'Content-Length: 5\r\nTransfer-Encoding: chunked\r\n', b'5\r\nhello\r\n0\r\n\r\n', 'fetch_failed', None),
        ('gzip_reject', b'Content-Encoding: gzip\r\n', b'hello', 'unsupported_media', None),
        ('chunk_oversize', b'Transfer-Encoding: chunked\r\n', b'6\r\nhello!\r\n0\r\n\r\n', 'byte_limit', None),
    ]
    for name, headers, body, code, expected in cases:
        limit = 5 if name == 'chunk_oversize' else 100
        record(name, lambda headers=headers,body=body,code=code,expected=expected,limit=limit: http_case(wire(body, headers), code, expected, max_bytes=limit))
    for extra in (0,1):
        body = b'x'*(20971520+extra)
        record('real_20mib_' + str(extra), lambda body=body,extra=extra: http_case(wire(body), 'byte_limit' if extra else 'success', body))
    for feature, code in ((None,'success'),('open_action','invalid_source'),('encrypted','encrypted_pdf'),('attachment','invalid_source'),('field_aa','invalid_source'),('outline_js','invalid_source')):
        raw = pdf_fixture(feature)
        (ROOT / ('fixture-' + str(feature) + '.pdf')).write_bytes(raw)
        record('pdf_' + str(feature), lambda raw=raw,code=code: extract_case(raw, 'application/pdf', code))
    for count in (200,201):
        record('pdf_pages_' + str(count), lambda count=count: extract_case(pdf_fixture(count=count), 'application/pdf', 'success' if count==200 else 'page_limit'))
    for extra in (0,1):
        text = 'x'*(65536-len('--- Page 1 ---\n')+extra)
        record('pdf_compressed_text_' + str(extra), lambda text=text,extra=extra: extract_case(pdf_fixture('compressed',text=text),'application/pdf','content_limit' if extra else 'success'))
        prefix, suffix = b'<p>ok</p><!--', b'-->'
        raw = prefix + b'x'*(20971520-len(prefix)-len(suffix)+extra) + suffix
        record('html_raw_20mib_' + str(extra), lambda raw=raw,extra=extra: extract_case(raw,'text/html','content_limit' if extra else 'success'))
        raw = b'<p>'+b'&#x1F600;'*(16384+extra)+b'</p>'
        record('html_entities_text_' + str(extra), lambda raw=raw,extra=extra: extract_case(raw,'text/html','content_limit' if extra else 'success'))
    text_cases = [
        ('utf8_limit_exact', ('中'*21845+'a').encode(), 'success'),
        ('utf8_limit_over', ('中'*21845+'ab').encode(), 'content_limit'),
        ('nfc_shrink_exact', ('e\u0301'*32768).encode(), 'success'),
        ('nfc_expand_over', ('\u0344'*16385).encode(), 'content_limit'),
        ('surrogate_utf8', b'\xed\xa0\x80', 'invalid_source'),
        ('control_nul', b'a\0b', 'invalid_source'),
        ('control_c1', 'a\x85b'.encode(), 'invalid_source'),
        ('normalization', '\ufeffe\u0301\r\nx\ry'.encode(), 'success'),
    ]
    for name, raw, code in text_cases:
        record(name, lambda raw=raw,code=code: extract_case(raw, 'text/plain', code))
    for tag in ('script','style','iframe','object','template','noscript'):
        raw = f'<p>before</p><{tag}/>SYNTHETIC_HIDDEN</{tag}><p>after</p>'.encode()
        record('html_selfclose_' + tag, lambda raw=raw: extract_case(raw, 'text/html', text='before\nafter'))
    # SVG is a foreign element: its self-closing syntax really ends the element.
    record('html_svg_selfclose_is_outside', lambda: extract_case(b'<p>before</p><svg/>SYNTHETIC_VISIBLE</svg><p>after</p>', 'text/html', text='before\nSYNTHETIC_VISIBLE\nafter'))
    # Bogus declarations are ignored by HTMLParser, not required to be rejected.
    record('html_bogus_declaration_ignored', lambda: extract_case(b'<![SYNTHETIC_SECRET]><p>body</p>', 'text/html', text='body'))
    record('html_illegal_output_control', lambda: extract_case(b'<p>body\x01</p>', 'text/html', 'invalid_source'))
    for name, raw, media, code, extra in [
        ('cli_malformed_pdf', b'%PDF-1.7\nSYNTHETIC_SECRET_BODY', 'application/pdf','parse_failed',None),
        ('cli_active_pdf',pdf_fixture('open_action'),'application/pdf','invalid_source',None),
        ('cli_bogus_declaration',b'<![SYNTHETIC_SECRET]><p>body</p>','text/html','success',None),
        ('cli_control_html',b'<p>SYNTHETIC_SECRET_BODY\x01</p>','text/html','invalid_source',None),
        ('cli_encrypted_pdf',pdf_fixture('encrypted'),'application/pdf','encrypted_pdf',None),
        ('cli_empty',b'','text/plain','no_text',None),
        ('cli_pages_over',pdf_fixture(count=201),'application/pdf','page_limit',None),
        ('cli_content_over',b'x'*65537,'text/plain','content_limit',None),
        ('cli_invalid_arg',b'SYNTHETIC_SECRET_BODY','text/plain','invalid_source',['--SYNTHETIC_SECRET_ARGUMENT']),
        ('cli_bad_utf8',b'SYNTHETIC_SECRET_BODY\xff','text/plain','invalid_source',None),
        ('cli_unicode_success',('e\u0301'*32768).encode(),'text/plain','success',None),
        ('cli_pdf_field_aa',pdf_fixture('field_aa'),'application/pdf','invalid_source',None),
    ]:
        record(name, lambda raw=raw,media=media,code=code,extra=extra: cli_case(raw,media,code,extra))
    summary = dict(total=len(RESULTS), passed=sum(x['passed'] for x in RESULTS), failed=[x['name'] for x in RESULTS if not x['passed']])
    (ROOT / 'results.json').write_text(json.dumps(dict(summary=summary, results=RESULTS), indent=2, ensure_ascii=False))
    print('SUMMARY ' + json.dumps(summary), flush=True)
    return 1 if summary['failed'] else 0

if __name__ == '__main__':
    raise SystemExit(main())

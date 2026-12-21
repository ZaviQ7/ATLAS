"""Read-only phone dashboard. Bind to the Pi's private IPv4 address."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress, json, secrets, shutil, ssl, sys, time, threading
from datetime import date
from pathlib import Path
import engine as e
import miami as m

cache = {}
guard = threading.Lock()


def state():
    rows = sorted([m.load(p) for p in m.ROOT.glob('low-???.gz')],key=lambda r:r['day'])
    recent = sorted(m.ROOT.glob('day-???.gz'),key=lambda p:p.stat().st_mtime,reverse=True)
    last = max([m.load(p)['samples'][-1][0] for p in recent[:2]],default=0)
    current = {}
    dates = {c:str((e.datetime.now(e.timezone.utc)-e.timedelta(hours=off)).date())
             for c,(_,off) in e.a.SITES.items()}
    for row in rows:
        for c,item in row.pop('intraday',{}).items():
            if dates.get(c)==item['day']:
                current[c]=item
    return dict(rows=rows,wx=current,dates=dates,last=last,free=shutil.disk_usage(m.ROOT).free,
                size=sum(p.stat().st_size for p in m.ROOT.glob('*.gz')))


def live(key):
    high = key.startswith('H_')
    city = key.split('_')[-1]
    day = (e.datetime.now(e.timezone.utc)-e.timedelta(hours=e.a.SITES[city][1])).date()
    if key not in cache or time.time()-cache[key]['at']>90 or cache[key]['day']!=str(day):
        name,q = (e.high_book if high else e.a.book)(city,day)
        cache[key] = dict(at=time.time(),event=name,book=q,day=str(day))
    return cache[key]


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def reply(self,code,body,kind='application/json'):
        data = body if isinstance(body,bytes) else json.dumps(body).encode()
        self.send_response(code)
        for k,v in [('Content-Type',kind),('Content-Length',str(len(data))),('Cache-Control','no-store'),
                    ('Referrer-Policy','no-referrer'),('X-Frame-Options','DENY'),
                    ('Content-Security-Policy',"default-src 'none'; connect-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'")]:
            self.send_header(k,v)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path=='/':
            return self.reply(200,Path(__file__).with_name('board4.html').read_bytes(),'text/html; charset=utf-8')
        if not secrets.compare_digest(self.headers.get('Authorization','').encode(),b'Bearer '+token):
            return self.reply(401,{})
        if self.path=='/state':
            return self.reply(200,state())
        if self.path.startswith('/quotes/') and self.path[8:] in e.KEYS:
            try:
                with guard:
                    result=live(self.path[8:])
                return self.reply(200,result)
            except Exception:
                return self.reply(503,{})
        self.reply(404,{})


class Server(ThreadingHTTPServer):
    def get_request(self):
        sock,addr = super().get_request()
        sock.settimeout(8)
        return context.wrap_socket(sock,server_side=True),addr


if __name__=='__main__':
    ip = ipaddress.IPv4Address(sys.argv[1])
    if not any(ip in ipaddress.ip_network(n) for n in ['192.168.0.0/16','10.0.0.0/8','172.16.0.0/12','127.0.0.0/8']):
        sys.exit('Use a private LAN address')
    token=(m.ROOT/'access').read_bytes().strip()
    if len(token)<32:
        sys.exit('Invalid token')
    context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(m.ROOT/'cert.pem',m.ROOT/'key.pem')
    Server((str(ip),8765),Handler).serve_forever()

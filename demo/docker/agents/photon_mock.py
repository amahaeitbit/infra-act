#!/usr/bin/env python3
"""
photon-mock — stand-in for the Photon push-notification service + a LIVE web
dashboard so you can watch alerts arrive in your browser.

  POST /api/push      receive a notification (the alert-agent posts here)
  GET  /api/messages  JSON list of received notifications (the page polls this)
  GET  /              live HTML dashboard (auto-refreshing)
  GET  /healthz       ok

Pure stdlib. Listens on :9099 (mapped to localhost by docker-compose).
"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LOCK = threading.Lock()
MESSAGES = []  # newest first

PAGE = """<!doctype html><html lang=en><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<title>Photon · infra-act alerts</title>
<style>
 :root{--bg:#0b0d12;--card:#151922;--mut:#8b93a7;--bd:#232a38;
  --info:#5b9dff;--warn:#f0a93b;--crit:#ff5d5d;--ok:#36c692;--tx:#e7ebf3}
 *{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--tx);
  font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}
 header{padding:20px 28px;border-bottom:1px solid var(--bd);display:flex;
  align-items:center;gap:14px}
 .dot{width:11px;height:11px;border-radius:50%;background:var(--ok);
  box-shadow:0 0 10px var(--ok);animation:p 2s infinite}
 @keyframes p{50%{opacity:.4}}
 h1{font-size:17px;margin:0;font-weight:600}
 .sub{color:var(--mut);font-size:13px}
 .wrap{max-width:820px;margin:0 auto;padding:24px}
 .m{background:var(--card);border:1px solid var(--bd);border-left-width:4px;
  border-radius:12px;padding:14px 16px;margin:12px 0;animation:in .35s ease}
 @keyframes in{from{opacity:0;transform:translateY(-6px)}}
 .m.info{border-left-color:var(--info)}.m.warning{border-left-color:var(--warn)}
 .m.critical{border-left-color:var(--crit)}
 .t{font-weight:600;display:flex;justify-content:space-between;gap:10px}
 .b{color:var(--mut);margin-top:4px;font-size:14px}
 .sev{font-size:11px;text-transform:uppercase;letter-spacing:.5px;
  padding:2px 8px;border-radius:20px;font-weight:700}
 .sev.info{background:rgba(91,157,255,.15);color:var(--info)}
 .sev.warning{background:rgba(240,169,59,.15);color:var(--warn)}
 .sev.critical{background:rgba(255,93,93,.15);color:var(--crit)}
 .time{color:var(--mut);font-size:12px;font-weight:400}
 .empty{color:var(--mut);text-align:center;padding:60px 0}
</style></head><body>
<header><span class=dot></span>
 <div><h1>Photon · infra-act</h1>
 <div class=sub>live administrator notifications — RoCE / BGP / GPU self-healing</div></div>
</header>
<div class=wrap><div id=list><div class=empty>Waiting for notifications…</div></div></div>
<script>
const icon={info:'🔔',warning:'⚠️',critical:'🚨'};
async function tick(){
 try{const r=await fetch('/api/messages');const ms=await r.json();
  const el=document.getElementById('list');
  if(!ms.length){el.innerHTML='<div class=empty>Waiting for notifications…</div>';return}
  el.innerHTML=ms.map(m=>`<div class="m ${m.severity}">
   <div class=t><span>${icon[m.severity]||'🔔'} ${m.title}</span>
    <span class="sev ${m.severity}">${m.severity}</span></div>
   <div class=b>${m.message}</div>
   <div class=time>${new Date(m.timestamp*1000).toLocaleTimeString()}</div></div>`).join('');
 }catch(e){}
}
setInterval(tick,1500);tick();
</script></body></html>"""


class H(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype="application/json"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path == "/" or self.path.startswith("/index"):
            self._send(200, PAGE, "text/html; charset=utf-8")
        elif self.path.startswith("/api/messages"):
            with LOCK:
                self._send(200, MESSAGES)
        elif self.path.startswith("/healthz"):
            self._send(200, {"ok": True})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        ln = int(self.headers.get("Content-Length", 0) or 0)
        raw = self.rfile.read(ln) if ln else b"{}"
        try:
            msg = json.loads(raw or b"{}")
        except Exception:
            msg = {}
        if self.path.startswith("/api/push"):
            msg.setdefault("timestamp", int(time.time()))
            msg.setdefault("severity", "info")
            with LOCK:
                MESSAGES.insert(0, msg)
                del MESSAGES[200:]
            print(f"[photon-mock] push: [{msg.get('severity')}] {msg.get('title')}",
                  flush=True)
            self._send(200, {"ok": True})
        else:
            self._send(404, {"error": "not found"})


def main():
    srv = ThreadingHTTPServer(("0.0.0.0", 9099), H)
    print("[photon-mock] dashboard on :9099  (POST /api/push)", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""
fabric-sim — the LIVE demo "cluster + fabric" state service.

Stands in for the Kubernetes API + the BGP EVPN fabric. Holds the state of a
small leaf-spine cluster (nodes, ECMP paths, BGP/BFD sessions, node conditions)
and exposes a tiny REST API the other containers talk to:

  GET  /state                 -> full JSON state
  POST /inject {"type":...}   -> inject a fault (pfc_storm | path_degrade | bgp_down)
  POST /heal                  -> clear all injected faults
  POST /condition             -> agents write a node condition
  GET  /healthz               -> ok

Pure stdlib, no deps. Listens on :8080.
"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LOCK = threading.Lock()

# Populated by init_state() (after _node is defined).
STATE = {"cluster": "infra-act", "updated": 0, "nodes": {}}



def _node(name):
    return {
        "name": name,
        "pfc_pps": 5,
        "bw_gbps": 95,
        "uplinks": [
            {"iface": "ens1f0", "peer": "spine-1", "bgp": "Established", "bfd": "up"},
            {"iface": "ens1f1", "peer": "spine-2", "bgp": "Established", "bfd": "up"},
        ],
        "paths": [
            {"via": "10.0.0.1", "spine": "spine-1", "loss": 0.0, "rtt": 1.8},
            {"via": "10.0.0.2", "spine": "spine-2", "loss": 0.0, "rtt": 1.9},
        ],
        "conditions": {},   # written by path-monitor / probe agents
        "faulted": False,
    }


def init_state():
    with LOCK:
        STATE["nodes"] = {n: _node(n) for n in
                          ("gpu-node-01", "gpu-node-02", "gpu-node-03")}
        STATE["updated"] = int(time.time())


def inject(kind, node="gpu-node-03"):
    with LOCK:
        n = STATE["nodes"].get(node)
        if not n:
            return
        n["faulted"] = True
        if kind == "pfc_storm":
            n["pfc_pps"] = 8000
            n["bw_gbps"] = 12
        elif kind == "path_degrade":
            n["paths"][1]["loss"] = 37.0
            n["paths"][1]["rtt"] = 14.6
        elif kind == "bgp_down":
            n["uplinks"][1]["bgp"] = "Active"
            n["uplinks"][1]["bfd"] = "down"
            n["paths"][1]["loss"] = 100.0
        STATE["updated"] = int(time.time())


def heal():
    with LOCK:
        for n in STATE["nodes"].values():
            if n["faulted"]:
                fresh = _node(n["name"])
                # keep conditions so recovery transitions are visible
                fresh["conditions"] = n["conditions"]
                STATE["nodes"][n["name"]] = fresh
        STATE["updated"] = int(time.time())


def set_condition(node, ctype, status, reason):
    with LOCK:
        n = STATE["nodes"].get(node)
        if n:
            n["conditions"][ctype] = {"status": status, "reason": reason,
                                      "ts": int(time.time())}
            STATE["updated"] = int(time.time())


class H(BaseHTTPRequestHandler):
    def _send(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):  # quiet
        pass

    def do_GET(self):
        if self.path.startswith("/state"):
            with LOCK:
                self._send(200, STATE)
        elif self.path.startswith("/healthz"):
            self._send(200, {"ok": True})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        ln = int(self.headers.get("Content-Length", 0) or 0)
        raw = self.rfile.read(ln) if ln else b"{}"
        try:
            data = json.loads(raw or b"{}")
        except Exception:
            data = {}
        if self.path.startswith("/inject"):
            inject(data.get("type", "path_degrade"), data.get("node", "gpu-node-03"))
            self._send(200, {"ok": True, "injected": data})
        elif self.path.startswith("/heal"):
            heal()
            self._send(200, {"ok": True})
        elif self.path.startswith("/condition"):
            set_condition(data["node"], data["type"], data["status"],
                          data.get("reason", ""))
            self._send(200, {"ok": True})
        else:
            self._send(404, {"error": "not found"})


def main():
    init_state()
    srv = ThreadingHTTPServer(("0.0.0.0", 8080), H)
    print("[fabric-sim] listening on :8080 (3 nodes, leaf-spine + ECMP)", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()

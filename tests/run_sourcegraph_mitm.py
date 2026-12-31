#!/usr/bin/env python3
"""Paired Sourcegraph proof in an isolated synthetic TLS/DNS namespace."""
import gzip, hashlib, json, os, pathlib, shutil, ssl, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import tui_agent_subprocess as base
import coder_file_tool_wire as filewire


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def sse(payload, finish=None):
    return base.sse_chunk(payload, finish)


def file_result(index=1, rich=False):
    if rich:
        return {"__typename":"FileMatch","repository":{"name":"owner/repo"},"file":{"path":"main.go","url":"https://example.com/owner/repo/main.go","content":"package main\n\nfunc main() {\n\tprintln(\"match\")\n}\n"},"lineMatches":[{"lineNumber":4,"preview":"\tprintln(\"match\")","offsetAndLengths":[]}]}
    return {"__typename":"FileMatch","repository":{"name":"owner/repo"},"file":{"path":f"file{index}.go","url":"","content":""},"lineMatches":[]}


def response_for(query):
    if query.startswith("context probe"):
        return 200, {"data":{"search":{"results":{"matchCount":2,"resultCount":1,"limitHit":True,"results":[file_result(rich=True)]}}}}
    if query == "cap probe":
        return 200, {"data":{"search":{"results":{"matchCount":21,"resultCount":21,"limitHit":False,"results":[file_result(i) for i in range(1,22)]}}}}
    if query == "api error probe":
        return 200, {"errors":[{"message":"bad query"},{"message":"timeout"}]}
    if query == "empty probe":
        return 200, {"data":{"search":{"results":{"matchCount":0,"resultCount":0,"limitHit":False,"results":[]}}}}
    if query == "malformed probe":
        return 200, {"data":{}}
    if query == "invalid json probe":
        return 202, None
    if query == "corrupt gzip probe":
        return 203, None
    if query == "timeout probe":
        return 201, None
    return 500, None


class SourcegraphHandler(BaseHTTPRequestHandler):
    hits=[]
    def log_message(self,*args): pass
    def do_POST(self):
        raw=self.rfile.read(int(self.headers.get("content-length","0")))
        try: query=json.loads(raw).get("variables",{}).get("query","")
        except Exception: query=""
        type(self).hits.append({"path":self.path,"raw_body":raw.decode("utf-8","replace"),"query":query,"content_type":self.headers.get("Content-Type",""),"user_agent":self.headers.get("User-Agent",""),"accept_encoding":self.headers.get("Accept-Encoding","")})
        status,payload=response_for(query)
        if status == 201:
            self.send_response(200); self.send_header("content-type","application/json"); self.send_header("content-length","2"); self.end_headers()
            time.sleep(2.0)
            try: self.wfile.write(b"{}")
            except Exception: pass
            return
        if status == 202:
            body=b"not-json"
            self.send_response(200); self.send_header("content-type","application/json"); self.send_header("content-length",str(len(body))); self.end_headers(); self.wfile.write(body); return
        if status == 203:
            body=b"not-a-gzip-stream"
            self.send_response(200); self.send_header("content-type","application/json"); self.send_header("content-encoding","gzip"); self.send_header("content-length",str(len(body))); self.end_headers(); self.wfile.write(body); return
        body=b"sourcegraph backend broken" if payload is None else json.dumps(payload,separators=(",",":"),ensure_ascii=False).encode()
        compressed = query == "empty probe"
        if compressed: body = gzip.compress(body)
        self.send_response(status); self.send_header("content-type","application/json")
        if compressed: self.send_header("content-encoding","gzip")
        self.send_header("content-length",str(len(body))); self.end_headers(); self.wfile.write(body)


class ProviderHandler(BaseHTTPRequestHandler):
    payloads=[]
    def log_message(self,*args): pass
    def send_body(self,body):
        self.send_response(200); self.send_header("content-type","text/event-stream"); self.send_header("content-length",str(len(body))); self.end_headers(); self.wfile.write(body)
    def tool_call(self,call_id,args):
        encoded=json.dumps(args,separators=(",",":"),ensure_ascii=False)
        self.send_body("".join([sse({"role":"assistant"}),sse({"tool_calls":[{"id":call_id,"type":"function","index":0,"function":{"name":"sourcegraph","arguments":""}}]}),sse({"tool_calls":[{"index":0,"function":{"arguments":encoded}}]}),sse({},"tool_calls"),"data: [DONE]\n\n"]).encode())
    def finish_response(self,text):
        self.send_body("".join([sse({"role":"assistant","content":text}),sse({},"stop"),"data: [DONE]\n\n"]).encode())
    def do_POST(self):
        payload=json.loads(self.rfile.read(int(self.headers.get("content-length","0"))))
        type(self).payloads.append(payload)
        if not payload.get("tools"):
            self.finish_response("synthetic-title"); return
        count=sum(1 for m in payload.get("messages",[]) if m.get("role")=="tool")
        calls=[
            {"query":"context probe <&> β","count":10,"context_window":1},
            {"query":"cap probe","count":25},
            {"query":"api error probe"},
            {"query":"empty probe"},
            {"query":"broken probe"},
            {"query":"malformed probe"},
            {"query":"invalid json probe"},
            {"query":"corrupt gzip probe"},
            {"query":"timeout probe","timeout":1},
        ]
        if count < len(calls): self.tool_call(f"sg_{count+1}",calls[count])
        else: self.finish_response("sourcegraph-complete")


def run_side(binary,root,port):
    project=root/"project"; project.mkdir(parents=True)
    (project/"AGENTS.md").write_text("# Synthetic fixture\n")
    config={"providers":{"local":{"type":"openai-compat","base_url":f"http://127.0.0.1:{port}/v1","api_key":"synthetic","models":[{"id":"synthetic-model"}]}},"models":{"large":{"provider":"local","model":"synthetic-model"}}}
    (project/"crush.json").write_text(json.dumps(config))
    data=root/"data"; data.mkdir()
    env=os.environ.copy(); env.update({"CRUSH_DISABLE_METRICS":"1","CRUSH_DISABLE_PROVIDER_AUTO_UPDATE":"1","NO_PROXY":"127.0.0.1,localhost"})
    env.pop("HTTP_PROXY",None); env.pop("HTTPS_PROXY",None)
    before=len(ProviderHandler.payloads)
    proc=subprocess.run([binary,"--cwd",str(project),"--data-dir",str(data),"run","-q","x"],cwd=project,env=env,capture_output=True,text=True,timeout=45,stdin=subprocess.DEVNULL)
    return proc,ProviderHandler.payloads[before:],project,data


def outputs(payloads):
    final=None
    for payload in payloads:
        if payload.get("tools"): final=payload
    return [] if final is None else [str(m.get("content","")) for m in final.get("messages",[]) if m.get("role")=="tool"]


def inner():
    upstream,blood,cert,key,artifact_path=sys.argv[2:7]
    ProviderHandler.payloads=[]; SourcegraphHandler.hits=[]
    provider=ThreadingHTTPServer(("127.0.0.1",0),ProviderHandler); provider.daemon_threads=True
    sourcegraph=ThreadingHTTPServer(("127.0.0.1",443),SourcegraphHandler); sourcegraph.daemon_threads=True
    context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); context.load_cert_chain(cert,key)
    sourcegraph.socket=context.wrap_socket(sourcegraph.socket,server_side=True)
    threads=[threading.Thread(target=s.serve_forever,daemon=True) for s in (provider,sourcegraph)]
    for thread in threads: thread.start()
    root=pathlib.Path(tempfile.mkdtemp(prefix="crush-sourcegraph-mitm-"))
    try:
        up_proc,up_payloads,up_project,up_data=run_side(upstream,root/"up",provider.server_port)
        up_hits=list(SourcegraphHandler.hits); SourcegraphHandler.hits.clear()
        bl_proc,bl_payloads,bl_project,bl_data=run_side(blood,root/"bl",provider.server_port)
        bl_hits=list(SourcegraphHandler.hits)
    finally:
        provider.shutdown(); sourcegraph.shutdown(); provider.server_close(); sourcegraph.server_close()
        for thread in threads: thread.join(3)
    up_norm_all=[filewire.normalize_json(p,up_project,up_data) for p in up_payloads]
    bl_norm_all=[filewire.normalize_json(p,bl_project,bl_data) for p in bl_payloads]
    up_title=[p for p in up_norm_all if not p.get("tools")]; bl_title=[p for p in bl_norm_all if not p.get("tools")]
    up_norm=[p for p in up_norm_all if p.get("tools")]; bl_norm=[p for p in bl_norm_all if p.get("tools")]
    up_outputs=outputs(up_payloads); bl_outputs=outputs(bl_payloads)
    expected=["context probe <&> β","cap probe","api error probe","empty probe","broken probe","malformed probe","invalid json probe","corrupt gzip probe","timeout probe"]
    comparisons={
      "returncodes_equal_zero":up_proc.returncode==0 and bl_proc.returncode==0,
      "stdout_exact":up_proc.stdout==bl_proc.stdout,
      "stderr_empty":not up_proc.stderr and not bl_proc.stderr,
      "provider_wire_exact":up_norm==bl_norm,
      "title_wire_exact":up_title==bl_title,
      "sourcegraph_hit_count_exact":len(up_hits)==len(bl_hits)==9,
      "sourcegraph_queries_exact":[h["query"] for h in up_hits]==[h["query"] for h in bl_hits]==expected,
      "graphql_raw_bodies_exact":[h["raw_body"] for h in up_hits]==[h["raw_body"] for h in bl_hits],
      "graphql_paths_exact":[h["path"] for h in up_hits]==[h["path"] for h in bl_hits]==["/.api/graphql"]*9,
      "required_headers_exact":all(h["content_type"]=="application/json" and h["user_agent"]=="crush/1.0" for h in up_hits+bl_hits) and len({h["accept_encoding"] for h in up_hits+bl_hits})==1,
      "result_cardinalities_exact":len(up_outputs)==len(bl_outputs)==9 and up_outputs[1].count("## Result ")==20 and bl_outputs[1].count("## Result ")==20,
      "formatted_and_error_outputs_exact":up_outputs==bl_outputs and "4|  \tprintln(\"match\")" in up_outputs[0] and up_outputs[2]=="## Sourcegraph API Error\n\n- bad query\n- timeout\n" and up_outputs[3].endswith("No results found. Try a different query.\n") and up_outputs[4]=="Request failed with status code: 500, response: sourcegraph backend broken" and up_outputs[5]=="Failed to format results: invalid response format: missing search field" and "context deadline exceeded" in up_outputs[8],
    }
    report={"date":"2026-12-31","purpose":"Prove real Sourcegraph GraphQL execution against the exact upstream binary without external network access.","method":"Isolated user+mount+network namespace maps sourcegraph.com to loopback and uses a synthetic CA only inside that namespace. Deterministic provider drives nine calls covering exact POST body bytes/Go HTML JSON escaping, headers, context formatting, count 25 clamp to 20, GraphQL errors, gzip-decoded empty results, HTTP 500 wording, malformed structure classification, initial invalid-JSON wording, corrupt gzip wording, explicit one-second timeout behavior, and provider-wire equality.","upstream_sha256":sha256(upstream),"blood_sha256":sha256(blood),"comparisons":comparisons,"upstream_hits":up_hits,"blood_hits":bl_hits,"output_facts":{"upstream_result_counts":[t.count("## Result ") for t in up_outputs],"blood_result_counts":[t.count("## Result ") for t in bl_outputs],"upstream_outputs":up_outputs,"blood_outputs":bl_outputs},"stdout":{"upstream":up_proc.stdout,"blood":bl_proc.stdout},"stderr":{"upstream":up_proc.stderr,"blood":bl_proc.stderr},"passed":all(comparisons.values())}
    if not comparisons["provider_wire_exact"]: report.update({"upstream_wires":up_norm,"blood_wires":bl_norm})
    pathlib.Path(artifact_path).write_text(json.dumps(report,indent=2,sort_keys=True)+"\n")
    shutil.rmtree(root,ignore_errors=True)
    print(json.dumps({"passed":report["passed"],"failed":sorted(k for k,v in comparisons.items() if not v)}))
    if not report["passed"]: raise SystemExit(1)


def outer():
    upstream=str(pathlib.Path(sys.argv[1]).resolve()); blood=str(pathlib.Path(sys.argv[2]).resolve())
    work=pathlib.Path(tempfile.mkdtemp(prefix="crush-sourcegraph-cert-"))
    try:
        ca_key=work/"ca.key"; ca_crt=work/"ca.crt"; leaf_key=work/"leaf.key"; leaf_csr=work/"leaf.csr"; leaf_crt=work/"leaf.crt"; ext=work/"leaf.ext"
        ext.write_text("subjectAltName=DNS:sourcegraph.com\nextendedKeyUsage=serverAuth\n")
        subprocess.run(["openssl","req","-x509","-newkey","rsa:2048","-sha256","-days","2","-nodes","-subj","/CN=Crush Synthetic Sourcegraph CA","-keyout",str(ca_key),"-out",str(ca_crt)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        subprocess.run(["openssl","req","-newkey","rsa:2048","-nodes","-subj","/CN=sourcegraph.com","-keyout",str(leaf_key),"-out",str(leaf_csr)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        subprocess.run(["openssl","x509","-req","-in",str(leaf_csr),"-CA",str(ca_crt),"-CAkey",str(ca_key),"-CAcreateserial","-days","2","-sha256","-extfile",str(ext),"-out",str(leaf_crt)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        hosts=work/"hosts"; hosts.write_text(pathlib.Path("/etc/hosts").read_text()+"\n127.0.0.1 sourcegraph.com\n")
        artifact=str((pathlib.Path.cwd()/"docs/ux/sourcegraph-mitm-proof-2026-12-31.json").resolve())
        script=str(pathlib.Path(__file__).resolve())
        shell=f"mount --bind {hosts} /etc/hosts && mount --bind {ca_crt} /etc/ssl/certs/ca-certificates.crt && ip link set lo up && exec python3 {script} --inner {upstream} {blood} {leaf_crt} {leaf_key} {artifact}"
        proc=subprocess.run(["unshare","-Urmn","sh","-c",shell],text=True,capture_output=True,timeout=120)
        print(proc.stdout,end="")
        if proc.stderr: print(proc.stderr,file=sys.stderr,end="")
        return proc.returncode
    finally:
        shutil.rmtree(work,ignore_errors=True)


if len(sys.argv)>1 and sys.argv[1]=="--inner":
    inner()
elif __name__=="__main__":
    raise SystemExit(outer())

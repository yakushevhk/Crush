#!/usr/bin/env python3
"""Paired physical proof for Anthropic binary attachment wire conversion."""
import base64, hashlib, json, pathlib, shutil, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import tui_runtime_block_wire as runtime
from tui_file_paste import PNG, MP3, paste_text, terminal_rows, escaped, compare_rowsets
from tui_main_editor_cursor import cursor_state, capture_sgr, compare_rows

UPSTREAM_SHA = runtime.UPSTREAM_SHA


def sse_text(text):
    events = [
        {"type": "message_start", "message": {"id": "msg_live", "type": "message", "role": "assistant", "model": "synthetic-model", "content": [], "stop_reason": None, "usage": {"input_tokens": 4, "output_tokens": 1}}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 2}},
        {"type": "message_stop"},
    ]
    return ''.join('event: '+event['type']+'\n'+'data: '+json.dumps(event,separators=(',',':'))+'\n\n' for event in events).encode()


def user_text(message):
    content = message.get('content')
    if isinstance(content, str): return content
    if isinstance(content, list):
        return ''.join(part.get('text','') for part in content if isinstance(part,dict) and part.get('type')=='text')
    return ''


class AnthropicHandler(BaseHTTPRequestHandler):
    payloads=[]
    lock=threading.Lock()
    def log_message(self,*args): pass
    def do_POST(self):
        body=json.loads(self.rfile.read(int(self.headers.get('content-length','0'))))
        with type(self).lock: type(self).payloads.append(body)
        last=user_text(body.get('messages',[{}])[-1]) if body.get('messages') else ''
        token='z' if last.strip()=='z' else 'x'
        raw=sse_text('bench-response-'+token)
        self.send_response(200)
        self.send_header('content-type','text/event-stream')
        self.send_header('content-length',str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def make_project(root,port):
    project=bp.make_project(root,port)
    cfg=json.loads((project/'crush.json').read_text())
    cfg['providers']['local']['type']='anthropic'
    cfg['providers']['local']['base_url']=f'http://127.0.0.1:{port}'
    cfg['providers']['local']['models'][0]['capabilities']={'vision':True,'audio':True}
    (project/'crush.json').write_text(json.dumps(cfg))
    (project/'img one.png').write_bytes(PNG)
    (project/'sound.mp3').write_bytes(MP3)
    return project


def run_submit(binary,side,project,root,out_dir,case,pasted):
    data=root/f'data-anth-{case}-{side}';data.mkdir()
    unique=f'anth{case[:4]}{side}'
    session,_=bp.launch(binary,side,project,data,60,30,unique,global_data=root/f'global-anth-{case}-{side}')
    with AnthropicHandler.lock:start=len(AnthropicHandler.payloads)
    try:
        if not bp.wait_text(session,'NORMAL',timeout=8)[0]:raise RuntimeError(f'{side} {case} no landing')
        paste_text(session,pasted);time.sleep(.25)
        bp.send(session,'x');time.sleep(.15)
        pre_cursor=cursor_state(session)
        pre_raw=capture_sgr(session,out_dir/f'{side}-{case}-editor.sgr.txt')
        pre_rows=terminal_rows(pre_raw,[23,24,25,26])
        bp.send(session,'Enter')
        if not bp.wait_text(session,'bench-response-x',timeout=8)[0]:raise RuntimeError(f'{side} {case} no response')
        time.sleep(.7)
        final_raw=capture_sgr(session,out_dir/f'{side}-{case}-final.sgr.txt')
        final_rows=terminal_rows(final_raw,list(range(1,13)))
        bp.send(session,'z');time.sleep(.12);bp.send(session,'Enter')
        if not bp.wait_text(session,'bench-response-z',timeout=8)[0]:raise RuntimeError(f'{side} {case} no second response')
        time.sleep(.5)
        with AnthropicHandler.lock:payloads=list(AnthropicHandler.payloads[start:])
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        time.sleep(.2)
        restored,_=bp.launch(binary,side,project,data,60,30,unique+'r',global_data=root/f'global-anth-{case}-{side}',extra_args='--continue')
        try:
            if not bp.wait_text(restored,'bench-response-x',timeout=8)[0]:raise RuntimeError(f'{side} {case} no restore')
            time.sleep(.3)
            restored_raw=capture_sgr(restored,out_dir/f'{side}-{case}-restored.sgr.txt')
            restored_rows=terminal_rows(restored_raw,list(range(1,13)))
        finally:
            subprocess.run(['tmux','kill-session','-t',restored],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        return {'pre_cursor':pre_cursor,'pre_rows':pre_rows,'final_rows':final_rows,'restored_rows':restored_rows,'payloads':payloads}
    finally:
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)


def sha256(path):return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def main():
    if len(sys.argv)!=3:raise SystemExit('usage: tui_file_paste_anthropic.py UPSTREAM_BIN BLOOD_BIN')
    root=pathlib.Path(tempfile.mkdtemp(prefix='anthropic-file-proof-'))
    out_dir=pathlib.Path('docs/ux/file-paste-anthropic');shutil.rmtree(out_dir,ignore_errors=True);out_dir.mkdir(parents=True)
    AnthropicHandler.payloads=[]
    server=ThreadingHTTPServer(('127.0.0.1',0),AnthropicHandler);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    upstream_bin=pathlib.Path(sys.argv[1]).resolve();blood_bin=pathlib.Path(sys.argv[2]).resolve()
    try:
        project=make_project(root,server.server_port)
        cases={'image':escaped(project/'img one.png'),'mp3':escaped(project/'sound.mp3'),'multiple':escaped(project/'img one.png')+' '+escaped(project/'sound.mp3')}
        up={case:run_submit(upstream_bin,'upstream',project,root,out_dir,case,pasted) for case,pasted in cases.items()}
        blood={case:run_submit(blood_bin,'blood',project,root,out_dir,case,pasted) for case,pasted in cases.items()}
    finally:
        server.shutdown();server.server_close();thread.join(3);shutil.rmtree(root,ignore_errors=True)
    comparisons={
        'editor_cursors_exact':all(up[c]['pre_cursor']==blood[c]['pre_cursor'] for c in cases),
        'provider_request_counts_exact':all(len(up[c]['payloads'])==len(blood[c]['payloads']) and len(up[c]['payloads'])>=2 for c in cases),
        'provider_payloads_exact':all(sorted(json.dumps(x,sort_keys=True) for x in up[c]['payloads'])==sorted(json.dumps(x,sort_keys=True) for x in blood[c]['payloads']) for c in cases),
        'anthropic_image_blocks_present':all(any(part.get('type')=='image' and part.get('source',{}).get('type')=='base64' for payload in up[c]['payloads'] for msg in payload.get('messages',[]) for part in (msg.get('content') if isinstance(msg.get('content'),list) else [])) for c in ['image','multiple']),
        'anthropic_audio_omitted':not any(part.get('type')=='input_audio' for payload in up['mp3']['payloads'] for msg in payload.get('messages',[]) for part in (msg.get('content') if isinstance(msg.get('content'),list) else [])),
    }
    reports={}
    for case in cases:
        compare_rowsets(comparisons,reports,f'{case}_editor_row',up[case]['pre_rows'],blood[case]['pre_rows'],case=='multiple')
        compare_rowsets(comparisons,reports,f'{case}_final_row',up[case]['final_rows'],blood[case]['final_rows'],case=='multiple')
        compare_rowsets(comparisons,reports,f'{case}_restored_row',up[case]['restored_rows'],blood[case]['restored_rows'],case=='multiple')
    report={
      'date':'2026-12-31',
      'purpose':'Prove Anthropic pasted binary attachment conversion and transcript persistence against exact upstream revision '+UPSTREAM_SHA+'.',
      'method':'Paired real tmux sessions at 60x30 with deterministic loopback Anthropic SSE. Image and MP3 paths are pasted, submitted, followed by a second turn, and restored with --continue. Terminal rows are canonical cells plus SGR, with multi-attachment chip rows canonicalized as unordered whole styled chip blocks because upstream same-paste file reads complete concurrently; complete decoded provider request objects are compared exactly.',
      'scope_limitations':['Covers Anthropic image and unsupported-audio omission through the measured local messages API fixture. PDF/plain-text document blocks, cache control, provider warnings, other Anthropic-compatible clouds, pixel parity, deterministic same-paste chip ordering, and real authenticated service behavior remain open.'],
      'upstream_sha256':sha256(upstream_bin),'blood_sha256':sha256(blood_bin),
      'upstream':up,'blood':blood,'row_canonical':reports,'comparisons':comparisons,'passed':all(comparisons.values())
    }
    artifact=pathlib.Path('docs/ux/tui-file-paste-anthropic-proof-2026-12-31.json')
    artifact.write_text(json.dumps(report,indent=2,sort_keys=True)+'\n')
    print(json.dumps({'passed':report['passed'],'failed':[k for k,v in comparisons.items() if not v]}))
    return 0 if report['passed'] else 1

if __name__=='__main__':sys.exit(main())

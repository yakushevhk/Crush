#!/usr/bin/env python3
"""Paired physical/SQL proof for bang shell persistence, title generation, and resume."""
import hashlib,json,pathlib,shutil,sqlite3,subprocess,sys,tempfile,threading,time
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
from tui_main_editor_cursor import cursor_state,capture_sgr
from cell_sgr_compare import compare_sgr_lines

ROOT=pathlib.Path(__file__).resolve().parents[1]
ARTIFACT=ROOT/'docs'/'ux'/'tui-bang-shell-persistence-proof-2027-01-02.json'
UPSTREAM_SHA='b97e2cce1646ced0bcce9429ddc1ac8035cd56e9'
FIRST="!printf 'abc\\n'"
SECOND="!printf 'line01\\nline02\\nline03\\nline04\\nline05\\nline06\\nline07\\nline08\\nline09\\nline10\\nline11\\nline12\\n'; exit 7"

def sha(path):return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()

def launch(binary,side,project,data,root,tag,extra=''):
    session,_=bp.launch(binary,side,project,data,80,24,f'ps{side[:2]}{tag}',global_data=root/f'global-{side}-{tag}',extra_args=extra)
    if not bp.wait_text(session,'NORMAL',timeout=8)[0]:raise RuntimeError(f'{side} no landing')
    return session

def type_command(session,command):
    subprocess.run(['tmux','send-keys','-t',session,'-l',command],check=True)
    bp.send(session,'Enter')

def sql_snapshot(data):
    con=sqlite3.connect(data/'crush.db')
    sessions=[]
    for row in con.execute('select title,message_count,prompt_tokens,completion_tokens,cost,parent_session_id,summary_message_id,todos,channel,summary_cut_message_id,prev_summary_message_id,prev_summary_cut_message_id from sessions order by created_at,id'):
        sessions.append(tuple('' if x is None else x for x in row))
    messages=[]
    for row in con.execute('select role,parts,model,finished_at,provider,is_summary_message,model_name,prism_model_id,prism_model_name,prism_hypercredit_savings,prism_dollar_savings,prism_model_effort_id,prism_model_effort_name from messages order by created_at,id'):
        messages.append(tuple('' if x is None else x for x in row))
    con.close()
    return {'sessions':sessions,'messages':messages}

def run_side(binary,side,project,root,out):
    tag='run'
    data=root/f'data-{side}';data.mkdir(parents=True)
    before=bp.BenchHandler.request_count
    first=launch(binary,side,project,data,root,tag)
    try:
        type_command(first,FIRST);time.sleep(1.25)
        type_command(first,SECOND);time.sleep(1.15)
        live=capture_sgr(first,out/f'{side}-live.sgr.txt').splitlines()
        live_cursor=cursor_state(first)
    finally:
        subprocess.run(['tmux','kill-session','-t',first],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    time.sleep(.15)
    snap=sql_snapshot(data)
    con=sqlite3.connect(data/'crush.db');sid=con.execute('select id from sessions order by created_at desc limit 1').fetchone()[0];con.close()
    resumed=launch(binary,side,project,data,root,'resume',extra='--session '+sid)
    try:
        time.sleep(.35)
        resumed_cap=capture_sgr(resumed,out/f'{side}-resume.sgr.txt').splitlines()
        resumed_cursor=cursor_state(resumed)
    finally:
        subprocess.run(['tmux','kill-session','-t',resumed],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    return {'sql':snap,'live':live,'live_cursor':live_cursor,'resume':resumed_cap,'resume_cursor':resumed_cursor,'requests':bp.BenchHandler.request_count-before}

def cursor_match(a,b):
    if a.get('visible') or b.get('visible'):return a==b
    return a.get('visible') is False and b.get('visible') is False

def main():
    upstream=pathlib.Path(sys.argv[1]).resolve();blood=pathlib.Path(sys.argv[2]).resolve()
    if len(sys.argv)>3:
        out=pathlib.Path(sys.argv[3]).resolve();out.mkdir(parents=True,exist_ok=True);cleanup=False
    else:
        out=pathlib.Path(tempfile.mkdtemp(prefix='bang-persist-proof-'));cleanup=True
    bp.BenchHandler.request_count=0
    server=ThreadingHTTPServer(('127.0.0.1',0),bp.BenchHandler)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    root=pathlib.Path(tempfile.mkdtemp(prefix='bang-persist-root-'))
    errors=[]
    try:
        project=bp.make_project(root,server.server_port)
        up=run_side(upstream,'upstream',project,root,out)
        bl=run_side(blood,'blood',project,root,out)
        comparisons=0;results={}
        for name in ('live','resume'):
            res=compare_sgr_lines(up[name],bl[name],canonical=True,normalize_placeholders=True)
            comparisons+=1;results[name]=res
            if res['rows'] or res['cells']:errors.append(f'{name}: {res["rows"]} rows/{res["cells"]} cells differ')
            if not cursor_match(up[name+'_cursor'],bl[name+'_cursor']):errors.append(f'{name}: cursor mismatch')
        if up['sql']!=bl['sql']:
            errors.append('normalized SQL snapshot mismatch')
            results['sql_upstream']=up['sql'];results['sql_blood']=bl['sql']
        else:
            results['sql_rows']={'sessions':len(up['sql']['sessions']),'messages':len(up['sql']['messages']),'exact_normalized_match':True}
        if up['requests']!=bl['requests'] or up['requests']!=1:
            errors.append(f'title provider request count mismatch upstream={up["requests"]} blood={bl["requests"]}')
        else:
            results['title_provider_requests_each']=up['requests']
        artifact={
            'suite':'tui_bang_shell_persistence_title_resume',
            'passed':not errors,
            'comparisons':comparisons,
            'errors':errors,
            'geometry_results':results,
            'upstream_sha':UPSTREAM_SHA,
            'upstream_binary':str(upstream),
            'upstream_binary_sha256':sha(upstream),
            'blood_binary':str(blood),
            'blood_binary_sha256':sha(blood),
            'width':80,'height':24,
            'scope':'Two deterministic bang shell commands in one session: SQL shell_command/finish parts, initial New Session replacement by asynchronous mock-provider title, title usage settlement (4 prompt + 5 completion tokens), live rendering, and exact --session resume at 80x24. SQL comparison normalizes only random ids/timestamps; message parts are byte-exact JSON strings.',
            'known_gaps':['pending/crashed shell rows are persisted only at completion rather than exact pending-row lifecycle','title generation starts after completion and uses startup-resolved model selections; model-switch title freshness is open','provider error/retry/cancel title breadth is not covered here','true PTY, interactive !!/!!!, shell mouse/copy breadth, Unicode grapheme and pixel parity remain open'],
        }
        ARTIFACT.write_text(json.dumps(artifact,indent=2,sort_keys=True)+'\n')
        print(json.dumps({'passed':not errors,'comparisons':comparisons,'errors':errors,'artifact':str(ARTIFACT)}))
        return 0 if not errors else 1
    finally:
        server.shutdown();shutil.rmtree(root,ignore_errors=True)
        if cleanup:shutil.rmtree(out,ignore_errors=True)
if __name__=='__main__':raise SystemExit(main())

#!/usr/bin/env python3
"""Paired SQL/resume proof for interactive !! terminal persistence and !!! privacy."""
import hashlib,json,pathlib,re,shutil,sqlite3,subprocess,sys,tempfile,threading,time
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
from tui_main_editor_cursor import cursor_state,capture_sgr
from cell_sgr_compare import compare_sgr_lines

ROOT=pathlib.Path(__file__).resolve().parents[1]
ARTIFACT=ROOT/'docs'/'ux'/'interactive-terminal-persistence-proof-2027-01-02.json'
UPSTREAM_SHA='b97e2cce1646ced0bcce9429ddc1ac8035cd56e9'

def sha(path):return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()
def ctrl_q(session):subprocess.run(['tmux','send-keys','-t',session,'-H','11'],check=True)
def type_literal(session,text):subprocess.run(['tmux','send-keys','-t',session,'-l',text],check=True)
def submit(session,text):type_literal(session,text);bp.send(session,'Enter')

def sql_snapshot(data):
    con=sqlite3.connect(data/'crush.db')
    sessions=[tuple('' if x is None else x for x in row) for row in con.execute('select title,message_count,prompt_tokens,completion_tokens,cost,parent_session_id,summary_message_id,todos,channel,summary_cut_message_id,prev_summary_message_id,prev_summary_cut_message_id from sessions order by created_at,id')]
    messages=[]
    for row in con.execute('select role,parts,model,finished_at,provider,is_summary_message,model_name,prism_model_id,prism_model_name,prism_hypercredit_savings,prism_dollar_savings,prism_model_effort_id,prism_model_effort_name from messages order by created_at,id'):
        row=list('' if x is None else x for x in row)
        row[1]=re.sub(r'"time":\d+','"time":0',row[1])
        row[3]=0 if row[3] else ''
        messages.append(tuple(row))
    messages.sort()
    con.close();return {'sessions':sessions,'messages':messages}

def launch(binary,side,project,data,root,tag,extra=''):
    session,_=bp.launch(binary,side,project,data,80,24,f'ip{side[:2]}{tag}',global_data=root/f'global-{side}-{tag}',extra_args=extra)
    if not bp.wait_text(session,'NORMAL',timeout=8)[0]:raise RuntimeError(f'{side} no landing')
    return session

def run_side(binary,side,project,root,out):
    data=root/f'data-{side}';data.mkdir(parents=True)
    before=bp.BenchHandler.request_count
    sess=launch(binary,side,project,data,root,'run')
    try:
        submit(sess,'hello');time.sleep(.8)
        submit(sess,'!!printf ih');time.sleep(1.25)
        submit(sess,'!!printf iz; sleep 5');time.sleep(.3)
        ctrl_q(sess);time.sleep(.55);ctrl_q(sess);bp.wait_text(sess,'exit 137',timeout=1.8);time.sleep(.2)
        submit(sess,'!!!printf hidden');time.sleep(1.0)
        live=capture_sgr(sess,out/f'{side}-live.sgr.txt').splitlines();live_cursor=cursor_state(sess)
    finally:
        subprocess.run(['tmux','kill-session','-t',sess],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    time.sleep(.2)
    snap=sql_snapshot(data)
    con=sqlite3.connect(data/'crush.db');sid=con.execute('select id from sessions order by created_at desc limit 1').fetchone()[0];con.close()
    resumed=launch(binary,side,project,data,root,'re','--session '+sid)
    try:
        time.sleep(.45)
        resume=capture_sgr(resumed,out/f'{side}-resume.sgr.txt').splitlines();resume_cursor=cursor_state(resumed)
    finally:
        subprocess.run(['tmux','kill-session','-t',resumed],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    return {'sql':snap,'live':live,'live_cursor':live_cursor,'resume':resume,'resume_cursor':resume_cursor,'requests':bp.BenchHandler.request_count-before}

def cursor_match(a,b):
    if a.get('visible') or b.get('visible'):return a==b
    return a.get('visible') is False and b.get('visible') is False

def main():
    upstream=pathlib.Path(sys.argv[1]).resolve();blood=pathlib.Path(sys.argv[2]).resolve()
    if len(sys.argv)>3:
        out=pathlib.Path(sys.argv[3]).resolve();out.mkdir(parents=True,exist_ok=True);cleanup=False
    else:
        out=pathlib.Path(tempfile.mkdtemp(prefix='iterm-persist-proof-'));cleanup=True
    bp.BenchHandler.request_count=0
    # Title generation is intentionally concurrent upstream. Delay only the
    # synthetic title response so this SQL proof measures the deterministic
    # post-turn additive-settlement ordering instead of randomly passing or
    # failing on which writer wins the same-row race.
    bp.BenchHandler.title_delay=.35
    server=ThreadingHTTPServer(('127.0.0.1',0),bp.BenchHandler)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    root=pathlib.Path(tempfile.mkdtemp(prefix='iterm-persist-root-'))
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
        if up['requests']!=bl['requests']:
            errors.append(f'provider request count mismatch upstream={up["requests"]} blood={bl["requests"]}')
        else:results['provider_requests_each']=up['requests']
        artifact={'suite':'tui_interactive_terminal_persistence','passed':not errors,'comparisons':comparisons,'errors':errors,'geometry_results':results,'upstream_sha':UPSTREAM_SHA,'upstream_binary':str(upstream),'upstream_binary_sha256':sha(upstream),'blood_binary':str(blood),'blood_binary_sha256':sha(blood),'width':80,'height':24,'scope':'Interactive terminal SQL persistence in an established chat session: natural !! completion, ctrl+q SIGKILL exit 137 completion, omission of !!! private terminal output, live transcript, and exact --session resume. SQL comparison excludes random ids/timestamps and canonicalizes same-second random-id row ordering, but compares message part JSON byte-exactly; the mock title response is delayed so both sides deterministically exercise post-turn additive utility settlement rather than the upstream-concurrent writer race.','known_gaps':['agent-owned terminal tools and handover are not implemented','landing-hidden terminal rows are sessionless and are not persisted upstream or in Blood','terminal scrollback/mouse/paste breadth, resize reflow, and pixel parity remain open']}
        ARTIFACT.write_text(json.dumps(artifact,indent=2,sort_keys=True)+'\n')
        print(json.dumps({'passed':not errors,'comparisons':comparisons,'errors':errors,'artifact':str(ARTIFACT)}))
        return 0 if not errors else 1
    finally:
        bp.BenchHandler.title_delay=0.0
        server.shutdown();shutil.rmtree(root,ignore_errors=True)
        if cleanup:shutil.rmtree(out,ignore_errors=True)
if __name__=='__main__':raise SystemExit(main())

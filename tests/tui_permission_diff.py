#!/usr/bin/env python3
"""Paired physical proof for write/edit permission diff dialogs."""
import json, os, pathlib, re, shutil, sqlite3, subprocess, sys, threading, time, hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from cell_sgr_compare import compare_sgr_lines, parse_cells, canonical_cell, DEFAULT_STYLE, blank_dynamic_placeholders

UPSTREAM_SHA = "b97e2cce1646ced0bcce9429ddc1ac8035cd56e9"

def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()

def tmux(*args):
    subprocess.run(["tmux", *args], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

def capture(session, path):
    subprocess.run(["tmux", "capture-pane", "-p", "-e", "-t", session, "-S", "-200"], check=True, stdout=open(path, "w"), stderr=subprocess.DEVNULL)
    text = pathlib.Path(path).read_text(errors="replace")
    plain = re.sub(r"\x1b(?:\[[0-9;:?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))", "", text)
    pathlib.Path(str(path).replace(".sgr.txt", ".sgr.plain.txt")).write_text(plain)
    return plain

def final_chunks():
    return [
        {"choices": [{"delta": {"role": "assistant", "content": "diff-complete"}}]},
        {"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 1, "completion_tokens": 1}},
    ]

def tool_chunks(call_id, name, arguments):
    return [
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(arguments, separators=(",", ":"))}}]}}]},
        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
    ]

def response_chunks(payload, case):
    if not payload.get("tools"):
        return final_chunks()
    tool_ids = {str(m.get("tool_call_id", "")) for m in payload.get("messages", []) if m.get("role") == "tool"}
    if "diffwrite" in tool_ids or "diffedit" in tool_ids:
        return final_chunks()
    if case in ("edit_existing", "edit_deny", "edit_add_newline", "edit_remove_newline", "multi_hunk", "batch_hunks", "write_overwrite_deny"):
        if "diffview" not in tool_ids:
            return tool_chunks("diffview", "view", {"file_path": "file.txt"})
        if case in ("multi_hunk", "batch_hunks", "write_overwrite_deny"):
            context="\n".join(f"c{i}" for i in range(1,9))
            if case == "write_overwrite_deny":
                return tool_chunks("diffwrite", "write", {"file_path": "file.txt", "content": "alpha\nONE\n"+context+"\nEIGHT\nomega\n"})
            if case == "batch_hunks":
                return tool_chunks("diffedit", "edit", {"file_path": "file.txt", "edits": [{"old_string": "one", "new_string": "ONE"}, {"old_string": "eight", "new_string": "EIGHT"}]})
            return tool_chunks("diffedit", "edit", {"file_path": "file.txt", "old_string": "one\n"+context+"\neight", "new_string": "ONE\n"+context+"\nEIGHT"})
        if case == "edit_add_newline":
            return tool_chunks("diffedit", "edit", {"file_path": "file.txt", "old_string": "beta", "new_string": "beta\n"})
        if case == "edit_remove_newline":
            return tool_chunks("diffedit", "edit", {"file_path": "file.txt", "old_string": "beta\n", "new_string": "beta"})
        return tool_chunks("diffedit", "edit", {"file_path": "file.txt", "old_string": "beta", "new_string": "gamma"})
    if case == "long_write":
        return tool_chunks("diffwrite", "write", {"file_path": "new.txt", "content": "1234567890123456789012345678901234567890123456789012345678901234567890\nsecond\n"})
    return tool_chunks("diffwrite", "write", {"file_path": "new.txt", "content": "alpha\ngamma\n"})

def normalize_lines(lines):
    out=[]
    for line in lines:
        line=re.sub(r"in [0-9]+s", "in <TIME>", line)
        line=re.sub(r"• [0-9]{2}:[0-9]{2}", "• <CLOCK>", line)
        out.append(line.rstrip())
    return out

def cropped_dialog_compare(out_dir, side_a, side_b, case, stage="prompt"):
    # Dialog occupies rows 4..22 and columns 8..71 in the deterministic
    # 80x24 fixture. Compare canonical cell+SGR state inside that rectangle.
    a_lines=(out_dir/f"{side_a}-{case}-{stage}.sgr.txt").read_text(errors="replace").splitlines()[3:22]
    b_lines=(out_dir/f"{side_b}-{case}-{stage}.sgr.txt").read_text(errors="replace").splitlines()[3:22]
    details=[]
    total=0
    for row,(a_line,b_line) in enumerate(zip(a_lines,b_lines)):
        a=parse_cells(a_line); b=parse_cells(b_line)
        bad=[]
        for col in range(8,72):
            ca=canonical_cell(a[col]); cb=canonical_cell(b[col])
            if ca!=cb:
                bad.append({"col":col,"upstream":repr(ca),"blood":repr(cb)})
        if bad:
            details.append({"row":row+4,"count":len(bad),"cells":bad[:12]})
            total+=len(bad)
    return {"rows":len(details),"cells":total,"details":details,"columns":"8..71","screen_rows":"4..22"}


def normalized_canonical(cell):
    char,style=canonical_cell(cell)
    merged=dict(DEFAULT_STYLE); merged.update(style)
    return char,merged

def cropped_final_transcript_compare(out_dir, side_a, side_b, case):
    # Rows 4..14 cover the completed tool cards/transcript while excluding
    # the header path; elapsed-second digits in the metadata row are normalized.
    a_lines=(out_dir/f"{side_a}-{case}-final.sgr.txt").read_text(errors="replace").splitlines()[3:14]
    b_lines=(out_dir/f"{side_b}-{case}-final.sgr.txt").read_text(errors="replace").splitlines()[3:14]
    details=[]; total=0
    for row,(a_line,b_line) in enumerate(zip(a_lines,b_lines)):
        a=blank_dynamic_placeholders(parse_cells(a_line)); b=blank_dynamic_placeholders(parse_cells(b_line)); bad=[]
        for col in range(max(len(a),len(b))):
            ca=normalized_canonical(a[col] if col<len(a) else (" ",{}))
            cb=normalized_canonical(b[col] if col<len(b) else (" ",{}))
            if ca!=cb: bad.append({"col":col,"upstream":repr(ca),"blood":repr(cb)})
        if bad:
            details.append({"row":row+4,"count":len(bad),"cells":bad[:12]}); total+=len(bad)
    return {"rows":len(details),"cells":total,"details":details,"screen_rows":"4..14"}


def dialog_compare(out_dir, side_a, side_b, case):
    a_raw=(out_dir/f"{side_a}-{case}-prompt.sgr.txt").read_text(errors="replace").splitlines()
    b_raw=(out_dir/f"{side_b}-{case}-prompt.sgr.txt").read_text(errors="replace").splitlines()
    return compare_sgr_lines(a_raw,b_raw,canonical=True,normalize_placeholders=True)


def stage_compare(out_dir, side_a, side_b, case, stage):
    a_raw=(out_dir/f"{side_a}-{case}-{stage}.sgr.txt").read_text(errors="replace").splitlines()
    b_raw=(out_dir/f"{side_b}-{case}-{stage}.sgr.txt").read_text(errors="replace").splitlines()
    return compare_sgr_lines(a_raw,b_raw,canonical=True,normalize_placeholders=True)

def file_tool_metadata(side, data_dir):
    """Current compact write/edit metadata in completion order, decoded plus raw JSON."""
    out=[]
    if side=="upstream":
        db=data_dir/"crush.db"
        if not db.exists(): return out
        con=sqlite3.connect(db)
        try:
            for (parts_json,) in con.execute("select parts from messages order by created_at,rowid"):
                try: parts=json.loads(parts_json)
                except Exception: continue
                for part in parts:
                    data=part.get("data",{}) if isinstance(part,dict) else {}
                    if part.get("type")=="tool_result" and data.get("name") in ("write","edit"):
                        raw=data.get("metadata") or "{}"
                        try: meta=json.loads(raw)
                        except Exception: meta={"_malformed":raw}
                        out.append({"name":data.get("name"),"metadata":meta,"metadata_raw":raw})
        finally: con.close()
        return out
    sessions=data_dir/"sessions"
    if sessions.exists():
        for messages in sorted(sessions.glob("*/messages.jsonl")):
            for line in messages.read_text(errors="replace").splitlines():
                try: message=json.loads(line)
                except Exception: continue
                if message.get("role")=="tool" and message.get("tool_name") in ("write","edit"):
                    raw=message.get("metadata_json") or "{}"
                    try: meta=json.loads(raw)
                    except Exception: meta={"_malformed":raw}
                    out.append({"name":message.get("tool_name"),"metadata":meta,"metadata_raw":raw})
    return out

def settled_file_tool_metadata(side, data_dir, timeout=2.5):
    deadline=time.time()+timeout
    latest=[]
    while time.time()<deadline:
        latest=file_tool_metadata(side,data_dir)
        if latest and all("diff" in item.get("metadata",{}) for item in latest):
            return latest
        time.sleep(0.08)
    return latest

def run_case(side, binary, case, fixture_root, out_dir, cols, rows, mouse_hook=None):
    root=fixture_root/side/case
    project=root/"project"; data=root/"data"
    project.mkdir(parents=True); data.mkdir(parents=True)
    (project/"AGENTS.md").write_text("# Synthetic fixture\n")
    if case in ("multi_hunk", "batch_hunks", "write_overwrite_deny"):
        context="\n".join(f"c{i}" for i in range(1,9))
        (project/"file.txt").write_text("alpha\none\n"+context+"\neight\nomega\n")
    elif case == "edit_add_newline":
        (project/"file.txt").write_text("alpha\nbeta")
    else:
        (project/"file.txt").write_text("alpha\nbeta\n")
    state={"requests":0,"errors":[],"payloads":[]}
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args): return
        def do_POST(self):
            try:
                raw=self.rfile.read(int(self.headers.get("Content-Length","0")))
                payload=json.loads(raw.decode())
                state["requests"]+=1; state["payloads"].append(payload)
                body="".join("data: "+json.dumps(item,separators=(",",":"))+"\n\n" for item in response_chunks(payload,case))+"data: [DONE]\n\n"
                encoded=body.encode()
                self.send_response(200); self.send_header("content-type","text/event-stream"); self.send_header("content-length",str(len(encoded))); self.end_headers(); self.wfile.write(encoded)
            except Exception as exc:
                state["errors"].append(str(exc))
                try: self.send_error(500)
                except Exception: pass
    server=ThreadingHTTPServer(("127.0.0.1",0),Handler); server.daemon_threads=True
    thread=threading.Thread(target=server.serve_forever,daemon=True); thread.start()
    (project/"crush.json").write_text(json.dumps({"providers":{"local":{"type":"openai-compat","base_url":f"http://127.0.0.1:{server.server_port}/v1","api_key":"synthetic","models":[{"id":"synthetic-model"}]}},"models":{"large":{"provider":"local","model":"synthetic-model"}}}))
    session=f"crush-permdiff-{side}-{case}-{os.getpid()}"
    try:
        if side=="upstream":
            shell=f"cd '{project}' && exec env TERM=xterm-256color CRUSH_DISABLE_METRICS=1 CRUSH_DISABLE_PROVIDER_AUTO_UPDATE=1 HTTPS_PROXY=http://127.0.0.1:1 NO_PROXY=127.0.0.1,localhost '{binary}' --cwd '{project}' --data-dir '{data}'"
        else:
            shell=f"cd '{project}' && exec env TERM=xterm-256color CRUSH_TUI=1 '{binary}' --cwd '{project}' --data-dir '{data}' --normal interactive"
        tmux("new-session","-d","-s",session,"-x",str(cols),"-y",str(rows),shell+"; sleep 3600")
        time.sleep(1.5)
        tmux("send-keys","-t",session,"go"); tmux("send-keys","-t",session,"Enter")
        deadline=time.time()+8
        prompt=""
        while time.time()<deadline:
            time.sleep(0.15)
            prompt=capture(session,out_dir/f"{side}-{case}-prompt.sgr.txt")
            if "Permission Required" in prompt: break
        time.sleep(0.4)
        prompt=capture(session,out_dir/f"{side}-{case}-prompt.sgr.txt")
        if mouse_hook is not None and "Permission Required" in prompt:
            mouse_hook(session, out_dir, side, case)
        if case == "write_new" and "Permission Required" in prompt:
            tmux("send-keys","-t",session,"f")
            time.sleep(0.35)
            capture(session,out_dir/f"{side}-{case}-fullscreen.sgr.txt")
            tmux("send-keys","-t",session,"f")
            time.sleep(0.25)
        if case in ("write_new","edit_existing") and "Permission Required" in prompt:
            tmux("send-keys","-t",session,"t")
            time.sleep(0.65)
            capture(session,out_dir/f"{side}-{case}-split.sgr.txt")
            tmux("send-keys","-t",session,"t")
            time.sleep(0.25)
        if case in ("multi_hunk","batch_hunks") and "Permission Required" in prompt:
            tmux("send-keys","-t",session,"S-Down")
            time.sleep(0.35)
            capture(session,out_dir/f"{side}-{case}-scroll1.sgr.txt")
            for _ in range(8):
                tmux("send-keys","-t",session,"S-Down")
            time.sleep(0.45)
            capture(session,out_dir/f"{side}-{case}-bottom.sgr.txt")
        if case=="long_write" and "Permission Required" in prompt:
            tmux("send-keys","-t",session,"S-Right")
            time.sleep(0.35)
            capture(session,out_dir/f"{side}-{case}-hscroll.sgr.txt")
        approved=False
        final=""
        if "Permission Required" in prompt:
            deny=case.endswith("_deny")
            if case == "write_overwrite_deny":
                # Mutate the file behind the pending dialog. Upstream computes
                # write diff metadata before requesting permission, so denial
                # must keep the pre-prompt snapshot rather than rereading this.
                (project/"file.txt").write_text("externally\nchanged\n")
            tmux("send-keys","-t",session,"d" if deny else "a")
            approved=not deny
            if deny:
                time.sleep(1.8)
                final=capture(session,out_dir/f"{side}-{case}-final.sgr.txt")
            else:
                deadline=time.time()+7
                while time.time()<deadline:
                    time.sleep(0.2)
                    final=capture(session,out_dir/f"{side}-{case}-final.sgr.txt")
                    if "diff-complete" in final:
                        time.sleep(0.45)
                        final=capture(session,out_dir/f"{side}-{case}-final.sgr.txt")
                        break
        target=project/("new.txt" if case in ("write_new","write_deny","long_write") else "file.txt")
        file_content=target.read_text() if target.exists() else None
        return {"prompt_visible":"Permission Required" in prompt,"approved":approved,"final_visible":"diff-complete" in final,"requests":state["requests"],"errors":state["errors"],"file_content":file_content,"file_tool_metadata":settled_file_tool_metadata(side,data),"payloads":state["payloads"],"project":str(project),"plain":normalize_lines(prompt.splitlines())}
    finally:
        subprocess.run(["tmux","kill-session","-t",session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        server.shutdown(); server.server_close(); thread.join(3)

def normalized_payloads(result):
    text=json.dumps(result["payloads"],sort_keys=True,separators=(",",":"))
    return text.replace(result["project"],"<PROJECT>")


def normalized_wire_groups(result):
    # The title request is concurrent with the first agent request in the real
    # upstream architecture, so its arrival order against that agent request is
    # a timing artifact rather than a wire-shape difference. Compare it as its
    # own group while preserving order inside the agent/tool continuation sequence.
    titles=[]; agents=[]
    for payload in result["payloads"]:
        normalized=json.dumps(payload,sort_keys=True,separators=(",",":")).replace(result["project"],"<PROJECT>")
        if "You will generate a short title" in normalized:
            titles.append(normalized)
        else:
            agents.append(normalized)
    return titles,agents


def wire_diff_summary(up,bl):
    up_titles,up_agents=normalized_wire_groups(up); bl_titles,bl_agents=normalized_wire_groups(bl)
    if up_titles==bl_titles and up_agents==bl_agents: return {"equal":True}
    a="".join(up_agents); b="".join(bl_agents)
    at=next((i for i,(x,y) in enumerate(zip(a,b)) if x!=y),min(len(a),len(b)))
    return {"equal":False,"title_equal":up_titles==bl_titles,"first_difference":at,"upstream_excerpt":a[max(0,at-180):at+360],"blood_excerpt":b[max(0,at-180):at+360],"upstream_length":len(a),"blood_length":len(b)}


def main():
    upstream=pathlib.Path(sys.argv[1] if len(sys.argv)>1 else "/tmp/crush-upstream-bin").resolve()
    blood=pathlib.Path(sys.argv[2] if len(sys.argv)>2 else "/tmp/crush-blood-shellfinal3").resolve()
    out_dir=pathlib.Path(sys.argv[3] if len(sys.argv)>3 else "docs/ux/permission-diff").resolve(); out_dir.mkdir(parents=True,exist_ok=True)
    fixture_root=pathlib.Path("/tmp/crush-permission-diff-fixture"); shutil.rmtree(fixture_root,ignore_errors=True); fixture_root.mkdir(parents=True)
    cases={}
    try:
        for case in ["write_new","write_deny","write_overwrite_deny","edit_existing","edit_deny","edit_add_newline","edit_remove_newline","multi_hunk","batch_hunks","long_write"]:
            up=run_case("upstream",upstream,case,fixture_root,out_dir,80,24)
            bl=run_case("blood",blood,case,fixture_root,out_dir,80,24)
            canonical=cropped_dialog_compare(out_dir,"upstream","blood",case)
            fullscreen_toggle=stage_compare(out_dir,"upstream","blood",case,"fullscreen") if case=="write_new" else {"rows":0,"cells":0}
            split_mode=cropped_dialog_compare(out_dir,"upstream","blood",case,"split") if case in ("write_new","edit_existing") else {"rows":0,"cells":0,"details":[]}
            scroll1=cropped_dialog_compare(out_dir,"upstream","blood",case,"scroll1") if case in ("multi_hunk","batch_hunks") else {"rows":0,"cells":0,"details":[]}
            bottom=cropped_dialog_compare(out_dir,"upstream","blood",case,"bottom") if case in ("multi_hunk","batch_hunks") else {"rows":0,"cells":0,"details":[]}
            hscroll=cropped_dialog_compare(out_dir,"upstream","blood",case,"hscroll") if case=="long_write" else {"rows":0,"cells":0,"details":[]}
            fullscreen=dialog_compare(out_dir,"upstream","blood",case)
            final_transcript=cropped_final_transcript_compare(out_dir,"upstream","blood",case)
            if case in ("multi_hunk", "batch_hunks"):
                context="\n".join(f"c{i}" for i in range(1,9))
                expected_content="alpha\nONE\n"+context+"\nEIGHT\nomega\n"
            elif case == "write_deny":
                expected_content=None
            elif case in ("edit_deny", "write_overwrite_deny"):
                expected_content="alpha\nbeta\n" if case == "edit_deny" else "externally\nchanged\n"
            elif case == "long_write":
                expected_content="1234567890123456789012345678901234567890123456789012345678901234567890\nsecond\n"
            elif case == "edit_add_newline":
                expected_content="alpha\nbeta\n"
            elif case == "edit_remove_newline":
                expected_content="alpha\nbeta"
            else:
                expected_content="alpha\ngamma\n"
            comparisons={
                "prompt_visible_exact": up["prompt_visible"] and bl["prompt_visible"],
                "canonical_cell_sgr_exact": canonical["rows"]==0 and canonical["cells"]==0,
                "final_transcript_cell_sgr_exact": final_transcript["rows"]==0 and final_transcript["cells"]==0,
                "no_server_errors": not up["errors"] and not bl["errors"],
                "approval_completes": (not up["approved"] and not bl["approved"] and bool(up["final_visible"] or up["requests"]) and bool(bl["final_visible"] or bl["requests"])) if case.endswith("_deny") else (up["approved"] and bl["approved"] and up["final_visible"] and bl["final_visible"]),
                "filesystem_effect_exact": up["file_content"]==expected_content and bl["file_content"]==expected_content,
                "provider_wire_exact": wire_diff_summary(up,bl)["equal"],
                "file_tool_metadata_exact": up["file_tool_metadata"]==bl["file_tool_metadata"],
            }
            if case == "write_new":
                comparisons["fullscreen_cell_sgr_exact"] = fullscreen_toggle["rows"]==0 and fullscreen_toggle["cells"]==0
            if case in ("write_new","edit_existing"):
                comparisons["split_cell_sgr_exact"] = split_mode["rows"]==0 and split_mode["cells"]==0
            if case in ("multi_hunk","batch_hunks"):
                comparisons["scrolled_cell_sgr_exact"] = scroll1["rows"]==0 and scroll1["cells"]==0 and bottom["rows"]==0 and bottom["cells"]==0
            if case == "long_write":
                comparisons["horizontal_scroll_cell_sgr_exact"] = hscroll["rows"]==0 and hscroll["cells"]==0
            hidden={"plain","payloads","project"}
            cases[case]={"upstream":{k:v for k,v in up.items() if k not in hidden},"blood":{k:v for k,v in bl.items() if k not in hidden},"canonical":canonical,"fullscreen_toggle":fullscreen_toggle,"split_mode":split_mode,"scroll1":scroll1,"bottom":bottom,"hscroll":hscroll,"final_transcript":final_transcript,"full_screen_informational":fullscreen,"wire_diff":wire_diff_summary(up,bl),"comparisons":comparisons,"passed":all(comparisons.values())}
    finally:
        shutil.rmtree(fixture_root,ignore_errors=True)
    report={"date":"2026-12-30","purpose":"Prove upstream-shaped write/edit permission diff dialogs, compact success/denied metadata bytes, transcript cards, approval/denial execution, filesystem effects, and provider wires against exact upstream revision "+UPSTREAM_SHA+".","method":"Paired real tmux captures at 80x24 with deterministic mock providers; concurrent title-request arrival order is normalized while the agent/tool sequence remains ordered. The measured acceptance gate is canonical cell+SGR equality inside the cropped 80x24 permission-dialog rectangle at initial/fullscreen/split plus vertical/horizontal-scrolled positions where exercised, plus rows 4..14 of the completed transcript and raw write/edit metadata JSON bytes. Full-screen comparison is retained only as informational evidence because the paired fixture paths necessarily differ and other transcript workflows remain partial.","upstream_sha256":sha256(upstream),"blood_sha256":sha256(blood),"cases":cases,"passed":all(c["passed"] for c in cases.values())}
    artifact=pathlib.Path("docs/ux/tui-permission-diff-proof-2026-12-30.json"); artifact.write_text(json.dumps(report,indent=2,sort_keys=True)+"\n")
    print(json.dumps({"passed":report["passed"],"failed":[f"{n}.{k}" for n,c in cases.items() for k,v in c["comparisons"].items() if not v],"case_passed":{n:c["passed"] for n,c in cases.items()}}))
    return 0 if report["passed"] else 1
if __name__=="__main__": sys.exit(main())

#!/usr/bin/env python3
"""Paired physical proof for pasted image/audio file-path attachments."""
import base64, hashlib, json, pathlib, shutil, subprocess, sys, tempfile, threading, time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import tui_runtime_block_wire as runtime
from tui_main_editor_cursor import cursor_state, capture_sgr, compare_rows
from cell_sgr_compare import parse_cells, canonical_cell

UPSTREAM_SHA = runtime.UPSTREAM_SHA
PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==')
WAV = (b'RIFF' + (36).to_bytes(4,'little') + b'WAVEfmt ' + (16).to_bytes(4,'little') + (1).to_bytes(2,'little') + (1).to_bytes(2,'little') + (8000).to_bytes(4,'little') + (8000).to_bytes(4,'little') + (1).to_bytes(2,'little') + (8).to_bytes(2,'little') + b'data' + (0).to_bytes(4,'little'))
MP3 = b'ID3\x04\x00\x00\x00\x00\x00\x00' + b'\x00' * 32


def paste_text(session, text):
    subprocess.run(['tmux','send-keys','-t',session,'-l','\x1b[200~'+text+'\x1b[201~'],check=True,stdout=subprocess.DEVNULL)


def terminal_rows(raw, rows):
    lines = raw.splitlines()
    return [parse_cells(lines[row]) if row < len(lines) else [] for row in rows]


def mask_digits(cells):
    return [('0' if ch.isdigit() else ch, style) for ch, style in cells]


def make_project(root, port):
    project = bp.make_project(root, port)
    cfg = json.loads((project/'crush.json').read_text())
    cfg['providers']['local']['models'][0]['capabilities'] = {'vision': True, 'audio': True}
    (project/'crush.json').write_text(json.dumps(cfg))
    (project/'img one.png').write_bytes(PNG)
    (project/'sound.wav').write_bytes(WAV)
    (project/'sound.mp3').write_bytes(MP3)
    (project/'plain.txt').write_text('not an attachment\n')
    return project


def escaped(path):
    return str(path).replace(' ', '\\ ')


def run_editor_case(binary, side, project, root, out_dir, case, pasted):
    data = root / f'data-file-{case}-{side}'; data.mkdir()
    session, _ = bp.launch(binary, side, project, data, 60, 30, f'file{case[:6]}{side}', global_data=root/f'global-file-{case}-{side}')
    try:
        if not bp.wait_text(session,'NORMAL',timeout=8)[0]: raise RuntimeError(f'{side} {case} no landing')
        paste_text(session, pasted); time.sleep(.25)
        bp.send(session,'x'); time.sleep(.2)
        cur = cursor_state(session)
        raw = capture_sgr(session,out_dir/f'{side}-{case}.sgr.txt')
        rows = terminal_rows(raw,[23,24,25,26])
        return {'cursor':cur,'rows':rows,'raw_has_img':'img one.png' in raw,'raw_has_audio':'sound.wav' in raw,'raw_has_plain':'plain.txt' in raw}
    finally:
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)


def run_submit(binary, side, project, root, out_dir, case, pasted):
    data = root / f'data-file-submit-{case}-{side}'; data.mkdir()
    session, _ = bp.launch(binary, side, project, data, 60, 30, f'filesub{case[:4]}{side}', global_data=root/f'global-file-submit-{case}-{side}')
    with bp.BenchHandler.lock: start = len(bp.BenchHandler.chat_payloads)
    try:
        if not bp.wait_text(session,'NORMAL',timeout=8)[0]: raise RuntimeError(f'{side} {case} no landing')
        paste_text(session,pasted); time.sleep(.25)
        bp.send(session,'x'); time.sleep(.15)
        bp.send(session,'Enter')
        if not bp.wait_text(session,'bench-response-x',timeout=7)[0]: raise RuntimeError(f'{side} {case} no response')
        time.sleep(.6)
        cur = cursor_state(session)
        raw = capture_sgr(session,out_dir/f'{side}-{case}-submit.sgr.txt')
        rows = terminal_rows(raw,list(range(1,13)))
        with bp.BenchHandler.lock: payloads=list(bp.BenchHandler.chat_payloads[start:])
        with bp.BenchHandler.lock: second_start = len(bp.BenchHandler.chat_payloads)
        bp.send(session,'z'); time.sleep(.12); bp.send(session,'Enter')
        if not bp.wait_text(session,'bench-response-z',timeout=7)[0]: raise RuntimeError(f'{side} {case} no second response')
        time.sleep(.35)
        with bp.BenchHandler.lock: second_payloads=list(bp.BenchHandler.chat_payloads[second_start:])
        bp.send(session,'y'); time.sleep(.25)
        cleared_raw=capture_sgr(session,out_dir/f'{side}-{case}-cleared.sgr.txt')
        cleared_rows=terminal_rows(cleared_raw,[23,24,25,26])
        cleared_cursor=cursor_state(session)
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        time.sleep(.2)
        restored_session,_=bp.launch(binary,side,project,data,60,30,f'fileres{case[:4]}{side}',global_data=root/f'global-file-submit-{case}-{side}',extra_args='--continue')
        try:
            if not bp.wait_text(restored_session,'bench-response-x',timeout=7)[0]: raise RuntimeError(f'{side} {case} no restore')
            time.sleep(.3)
            restored_cursor=cursor_state(restored_session)
            restored_raw=capture_sgr(restored_session,out_dir/f'{side}-{case}-restored.sgr.txt')
            restored_rows=terminal_rows(restored_raw,list(range(1,13)))
        finally:
            subprocess.run(['tmux','kill-session','-t',restored_session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        return {'cursor':cur,'rows':rows,'payloads':payloads,'second_payloads':second_payloads,'cleared_rows':cleared_rows,'cleared_cursor':cleared_cursor,'cleared_has_chip':any(('img one.png' in ''.join(ch for ch,_ in row) or 'sound.wav' in ''.join(ch for ch,_ in row)) for row in cleared_rows),'restored_rows':restored_rows,'restored_cursor':restored_cursor}
    finally:
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)


def chip_order_key(cells):
    cells=[canonical_cell(cell) for cell in cells]
    icons=[i for i,(ch,_) in enumerate(cells) if ch in ('■','≡')]
    if len(icons)<2:
        return ('plain',cells)
    blocks=[]
    boundaries=[]
    for icon in icons:
        start=max(0,icon-1)
        end=icon
        while end+1<len(cells) and cells[end+1][1].get('bg') in (49,102):
            end+=1
        blocks.append((start,end,cells[start:end+1]))
    pieces=[]
    for start,end,block in blocks:
        pieces.append((end+1, ''.join(ch for ch,_ in block), block))
    ordered=sorted((text,block) for _,text,block in pieces)
    prefix=cells[:blocks[0][0]]
    suffix=cells[blocks[-1][1]+1:]
    gaps=[]
    for index in range(len(blocks)-1):
        gaps.append(cells[blocks[index][1]+1:blocks[index+1][0]])
    return ('chips',prefix,tuple((text,tuple(block)) for text,block in ordered),tuple(tuple(gap) for gap in gaps),suffix)


def compare_rowsets(comparisons, reports, prefix, up_rows, blood_rows, normalize_chip_order=False):
    for i,(up,blood) in enumerate(zip(up_rows,blood_rows)):
        if any(ch=='◇' for ch,_ in up) or any(ch=='◇' for ch,_ in blood):
            up=mask_digits(up); blood=mask_digits(blood)
        cmp=compare_rows(up,blood)
        up_key=chip_order_key(up) if normalize_chip_order else ('plain',up)
        blood_key=chip_order_key(blood) if normalize_chip_order else ('plain',blood)
        if normalize_chip_order and (up_key[0]=='chips' or blood_key[0]=='chips'):
            cmp=dict(cmp)
            cmp['chip_order_normalized']=True
            cmp['normalized_equal']=up_key==blood_key
            comparisons[prefix+str(i+1)+'_canonical_cell_sgr_exact']=cmp['normalized_equal']
        else:
            comparisons[prefix+str(i+1)+'_canonical_cell_sgr_exact']=cmp['cells']==0
        reports[prefix+str(i+1)]=cmp


def sha256(path): return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def main():
    if len(sys.argv)!=3: raise SystemExit('usage: tui_file_paste.py UPSTREAM_BIN BLOOD_BIN')
    root=pathlib.Path(tempfile.mkdtemp(prefix='file-paste-proof-'))
    out_dir=pathlib.Path('docs/ux/file-paste'); shutil.rmtree(out_dir,ignore_errors=True); out_dir.mkdir(parents=True)
    server=ThreadingHTTPServer(('127.0.0.1',0),bp.BenchHandler); thread=threading.Thread(target=server.serve_forever,daemon=True); thread.start()
    upstream_bin=pathlib.Path(sys.argv[1]).resolve(); blood_bin=pathlib.Path(sys.argv[2]).resolve()
    try:
        project=make_project(root,server.server_port)
        cases={
          'image': escaped(project/'img one.png'),
          'audio': escaped(project/'sound.wav'),
          'mp3': escaped(project/'sound.mp3'),
          'multiple': escaped(project/'img one.png')+' '+escaped(project/'sound.wav'),
          'fallback': escaped(project/'plain.txt'),
        }
        up_cases={case:run_editor_case(upstream_bin,'upstream',project,root,out_dir,case,pasted) for case,pasted in cases.items()}
        blood_cases={case:run_editor_case(blood_bin,'blood',project,root,out_dir,case,pasted) for case,pasted in cases.items()}
        up_submit={case:run_submit(upstream_bin,'upstream',project,root,out_dir,case,pasted) for case,pasted in {'image':cases['image'],'audio':cases['audio'],'mp3':cases['mp3'],'multiple':cases['multiple']}.items()}
        blood_submit={case:run_submit(blood_bin,'blood',project,root,out_dir,case,pasted) for case,pasted in {'image':cases['image'],'audio':cases['audio'],'mp3':cases['mp3'],'multiple':cases['multiple']}.items()}
    finally:
        server.shutdown(); server.server_close(); thread.join(3); shutil.rmtree(root,ignore_errors=True)
    comparisons={
      'editor_cursor_states_exact':all(up_cases[c]['cursor']==blood_cases[c]['cursor'] and up_cases[c]['cursor'].get('visible') for c in cases),
      'image_chip_attached':up_cases['image']['raw_has_img'] and blood_cases['image']['raw_has_img'],
      'audio_chip_attached':up_cases['audio']['raw_has_audio'] and blood_cases['audio']['raw_has_audio'],
      'mp3_chip_attached':'sound.mp3' in ''.join(ch for row in up_cases['mp3']['rows'] for ch,_ in row) and 'sound.mp3' in ''.join(ch for row in blood_cases['mp3']['rows'] for ch,_ in row),
      'multiple_chips_attached':up_cases['multiple']['raw_has_img'] and up_cases['multiple']['raw_has_audio'] and blood_cases['multiple']['raw_has_img'] and blood_cases['multiple']['raw_has_audio'],
      'unsupported_file_pastes_as_text':up_cases['fallback']['raw_has_plain'] and blood_cases['fallback']['raw_has_plain'],
      'provider_request_counts_exact':all(len(up_submit[c]['payloads'])==2 and len(blood_submit[c]['payloads'])==2 and len(up_submit[c]['second_payloads'])==1 and len(blood_submit[c]['second_payloads'])==1 for c in up_submit),
      'provider_payloads_exact':all(sorted(json.dumps(x,sort_keys=True) for x in up_submit[c]['payloads'])==sorted(json.dumps(x,sort_keys=True) for x in blood_submit[c]['payloads']) and sorted(json.dumps(x,sort_keys=True) for x in up_submit[c]['second_payloads'])==sorted(json.dumps(x,sort_keys=True) for x in blood_submit[c]['second_payloads']) for c in up_submit),
      'attachments_cleared_after_submit':all(not up_submit[c]['cleared_has_chip'] and not blood_submit[c]['cleared_has_chip'] for c in up_submit),
      'submit_cursors_exact':all(up_submit[c]['cursor']==blood_submit[c]['cursor'] for c in up_submit),
      'cleared_cursors_exact':all(up_submit[c]['cleared_cursor']==blood_submit[c]['cleared_cursor'] for c in up_submit),
      'restored_cursors_exact':all(up_submit[c]['restored_cursor']==blood_submit[c]['restored_cursor'] for c in up_submit),
    }
    reports={}
    for case in cases:
      compare_rowsets(comparisons,reports,f'{case}_editor_row',up_cases[case]['rows'],blood_cases[case]['rows'],case=='multiple')
    for case in up_submit:
      compare_rowsets(comparisons,reports,f'{case}_submit_final_row',up_submit[case]['rows'],blood_submit[case]['rows'],case=='multiple')
      compare_rowsets(comparisons,reports,f'{case}_restored_row',up_submit[case]['restored_rows'],blood_submit[case]['restored_rows'],case=='multiple')
      for row in range(4):
        cmp=compare_rows(up_submit[case]['cleared_rows'][row],blood_submit[case]['cleared_rows'][row])
        reports[f'{case}_cleared_editor_row{row}']=cmp
        comparisons[f'{case}_cleared_editor_row{row}_canonical_cell_sgr_exact']=cmp['cells']==0
    report={
      'date':'2026-12-31',
      'purpose':'Prove pasted image/audio file-path attachment lifecycle against exact upstream revision '+UPSTREAM_SHA+'.',
      'method':'Paired real tmux sessions at 60x30 with deterministic local mock provider and tiny synthetic PNG/WAV files. Bracketed pasted file paths include an escaped space. Editor chip rows, cursors, final and --continue transcript rows, plus the subsequent-turn provider history, are compared as canonical terminal cells plus SGR state; complete provider request objects are compared after JSON decoding. Multi-attachment chip rows are additionally canonicalized as unordered sets of whole styled chip blocks because upstream reads same-paste files through concurrent Bubble Tea commands with no ordering guarantee.',
      'scope_limitations':['This proof covers valid image/audio file paths only. Directory and over-5MiB warnings, unsupported-model warnings, attachment removal/focus/mouse/preview/truncation/N-more, Windows Terminal quoting, non-OpenAI provider binary wire shapes, deterministic same-paste chip ordering, and pixel parity remain open; the measured multi-attachment row is order-normalized rather than byte-position exact by design.'],
      'upstream_sha256':sha256(upstream_bin),'blood_sha256':sha256(blood_bin),
      'upstream_cases':up_cases,'blood_cases':blood_cases,'upstream_submit':up_submit,'blood_submit':blood_submit,
      'row_canonical':reports,'comparisons':comparisons,'passed':all(comparisons.values())
    }
    artifact=pathlib.Path('docs/ux/tui-file-paste-proof-2026-12-31.json')
    artifact.write_text(json.dumps(report,indent=2,sort_keys=True)+'\n')
    print(json.dumps({'passed':report['passed'],'failed':[k for k,v in comparisons.items() if not v]}))
    return 0 if report['passed'] else 1

if __name__=='__main__': sys.exit(main())

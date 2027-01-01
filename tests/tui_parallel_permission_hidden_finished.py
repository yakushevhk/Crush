#!/usr/bin/env python3
"""Paired physical proof for permission-mediated hidden all-finished restoration of same-message parallel fetch tools."""
import hashlib, json, pathlib, re, shutil, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import coder_file_tool_wire as filewire
import tui_agent_subprocess as base
from tui_main_editor_cursor import capture_sgr, compare_rows
from cell_sgr_compare import parse_cells, blank_dynamic_placeholders
from tui_session_switch_busy import rewrite_titles, picker_select, terminal_rows, UPSTREAM_SHA
from tui_queue_expanded import plain_terminal


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def normalize_dynamic(cells):
    text = ''.join(ch for ch, _ in cells)
    positions = set()
    for needle in ('hidden-slow', 'hidden-fast'):
        start = 0
        while True:
            at = text.find(needle, start)
            if at < 0:
                break
            positions.update(range(at, at + len(needle)))
            start = at + 1
    timer = 'Running ' in text or 'took=' in text or ' via ' in text
    return [('0' if index in positions or (timer and ch.isdigit()) else ch, style) for index, (ch, style) in enumerate(cells)]


class HiddenParallelHandler(BaseHTTPRequestHandler):
    payloads = []
    errors = []
    fetch_events = []
    lock = threading.Lock()

    def log_message(self, *args):
        pass

    @staticmethod
    def user_text(payload):
        raw = ''
        for message in reversed(payload.get('messages', [])):
            if message.get('role') != 'user':
                continue
            content = message.get('content', '')
            if isinstance(content, str):
                raw = content
            elif isinstance(content, list):
                raw = ''.join(part.get('text', '') for part in content if isinstance(part, dict))
            if raw:
                break
        return raw.strip()

    def send_headers(self):
        self.send_response(200)
        self.send_header('content-type', 'text/event-stream')
        self.end_headers()

    def write(self, chunk):
        self.wfile.write(chunk.encode())
        self.wfile.flush()

    def finish_text(self, text):
        self.send_headers()
        self.write(base.sse_chunk({'role':'assistant'}))
        self.write(base.sse_chunk({'content':text}))
        self.write(base.sse_chunk({}, 'stop'))
        self.write(base.sse_chunk({}, usage={'prompt_tokens': 4, 'completion_tokens': 5, 'total_tokens': 9}))
        self.write('data: [DONE]\n\n')

    def do_GET(self):
        if self.path.startswith('/hidden-fast'):
            delay, body = 0.8, b'parallel hidden fast\n'
        elif self.path.startswith('/hidden-slow'):
            delay, body = 2.5, b'parallel hidden slow\n'
        else:
            self.send_response(404); self.send_header('content-length','0'); self.end_headers(); return
        started = time.monotonic()
        time.sleep(delay)
        self.send_response(200)
        self.send_header('content-type', 'text/plain; charset=utf-8')
        self.send_header('content-length', str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except BrokenPipeError:
            pass
        with type(self).lock:
            type(self).fetch_events.append({'path': self.path.split('?',1)[0], 'started': started, 'ended': time.monotonic()})

    def do_POST(self):
        try:
            payload = json.loads(self.rfile.read(int(self.headers.get('content-length','0'))))
            with type(self).lock:
                type(self).payloads.append(payload)
            text = self.user_text(payload)
            messages = payload.get('messages', [])
            has_tool_result = bool(messages and messages[-1].get('role') == 'tool')
            if text == 'streamone':
                self.finish_text('stream-token-one')
                return
            if text == 'streamtwo':
                self.finish_text('stream-token-two')
                return
            if text == 'parallelpermhidden' and payload.get('tools') and not has_tool_result:
                time.sleep(2.0)
                port = self.server.server_port
                one = json.dumps({'url':f'http://127.0.0.1:{port}/hidden-slow','format':'text'}, separators=(',',':'))
                two = json.dumps({'url':f'http://127.0.0.1:{port}/hidden-fast','format':'text'}, separators=(',',':'))
                self.send_headers()
                for chunk in [
                    base.sse_chunk({'role':'assistant'}),
                    base.sse_chunk({'tool_calls':[{'id':'parallel_hidden_slow','type':'function','index':0,'function':{'name':'fetch','arguments':''}}]}),
                    base.sse_chunk({'tool_calls':[{'index':0,'function':{'arguments':one}}]}),
                    base.sse_chunk({'tool_calls':[{'id':'parallel_hidden_fast','type':'function','index':1,'function':{'name':'fetch','arguments':''}}]}),
                    base.sse_chunk({'tool_calls':[{'index':1,'function':{'arguments':two}}]}),
                    base.sse_chunk({}, 'tool_calls'),
                    'data: [DONE]\n\n',
                ]:
                    self.write(chunk)
                return
            if has_tool_result:
                time.sleep(3.0)
            self.finish_text('parallel hidden done')
        except Exception as exc:
            type(self).errors.append(repr(exc))


def run_side(binary, side, project, root, out_dir):
    data = root / f'data-{side}'
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, 100, 30, f'parallelhidden{side}', global_data=root / f'global-{side}')
    with HiddenParallelHandler.lock:
        start_count = len(HiddenParallelHandler.payloads)
        start_events = len(HiddenParallelHandler.fetch_events)
    try:
        if not bp.wait_text(session, 'NORMAL', timeout=8)[0]:
            raise RuntimeError(side + ' did not reach landing')
        bp.type_prompt(session, 'streamone')
        if not bp.wait_token(session, 'stream-token-one', timeout=7)[0]:
            raise RuntimeError(side + ' first prompt did not complete')
        time.sleep(0.35)
        bp.send(session, 'C-n')
        time.sleep(0.4)
        bp.type_prompt(session, 'streamtwo')
        if not bp.wait_token(session, 'stream-token-two', timeout=7)[0]:
            raise RuntimeError(side + ' second prompt did not complete')
        time.sleep(0.5)
        rewrite_titles(data, side)

        picker_select(session, 'alpha session')
        bp.type_prompt(session, 'parallelpermhidden')
        picker_select(session, 'beta session')
        if not bp.wait_text(session, 'Permission Required', timeout=6)[0]:
            raise RuntimeError(side + ' hidden permission dialog missing')
        time.sleep(0.2)
        # Permission dialogs deliberately absorb keystrokes during upstream's input grace window.
        time.sleep(1.0)
        beta_hidden_raw = capture_sgr(session, out_dir / f'{side}-beta-hidden.sgr.txt')
        bp.send(session, 'Right')
        time.sleep(0.2)
        bp.send(session, 'Enter')
        time.sleep(0.8)
        time.sleep(1.0)
        time.sleep(1.0)
        picker_select(session, 'alpha session')
        alpha_mid_raw = capture_sgr(session, out_dir / f'{side}-alpha-mid.sgr.txt')
        if not bp.wait_text(session, 'parallel hidden done', timeout=10)[0]:
            raise RuntimeError(side + ' hidden parallel turn did not finish')
        time.sleep(0.4)
        alpha_final_raw = capture_sgr(session, out_dir / f'{side}-alpha-final.sgr.txt')
        with HiddenParallelHandler.lock:
            payloads = [p for p in HiddenParallelHandler.payloads[start_count:] if p.get('tools') and (HiddenParallelHandler.user_text(p) == 'parallelpermhidden' or (p.get('messages') and p['messages'][-1].get('role') == 'tool'))]
            events = list(HiddenParallelHandler.fetch_events[start_events:])
        rows = list(range(3, 30))
        return {
            'beta_hidden_rows': terminal_rows(beta_hidden_raw, rows),
            'alpha_mid_rows': terminal_rows(alpha_mid_raw, rows),
            'alpha_final_rows': terminal_rows(alpha_final_raw, rows),
            'beta_hidden_plain': plain_terminal(beta_hidden_raw),
            'alpha_mid_plain': plain_terminal(alpha_mid_raw),
            'alpha_final_plain': plain_terminal(alpha_final_raw),
            'payloads': payloads,
            'events': events,
        }
    finally:
        subprocess.run(['tmux', 'kill-session', '-t', session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def compare_exact_rows(comparisons, reports, prefix, up_rows, blood_rows):
    for index, (up, blood) in enumerate(zip(up_rows, blood_rows)):
        cmp = compare_rows(blank_dynamic_placeholders(normalize_dynamic(up)), blank_dynamic_placeholders(normalize_dynamic(blood)))
        reports[prefix + str(index)] = cmp
        comparisons[prefix + str(index) + '_canonical_cell_sgr_exact'] = cmp['cells'] == 0


def overlap_seconds(events):
    if len(events) != 2:
        return 0.0
    return max(0.0, min(event['ended'] for event in events) - max(event['started'] for event in events))


def count_running(lines):
    return sum(1 for line in lines if line.strip().startswith('Running '))


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: tui_parallel_permission_hidden_finished.py UPSTREAM_BIN BLOOD_BIN')
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix='parallel-permission-hidden-finished-proof-'))
    out_dir = pathlib.Path('docs/ux/parallel-permission-hidden-finished')
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    server = ThreadingHTTPServer(('127.0.0.1', 0), HiddenParallelHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        project = bp.make_project(root, server.server_port)
        HiddenParallelHandler.payloads = []
        HiddenParallelHandler.errors = []
        HiddenParallelHandler.fetch_events = []
        upstream = run_side(upstream_bin, 'upstream', project, root, out_dir)
        blood = run_side(blood_bin, 'blood', project, root, out_dir)
    finally:
        server.shutdown(); server.server_close(); thread.join(3); shutil.rmtree(root, ignore_errors=True)

    up_payloads = [filewire.normalize_json(p, root / 'project', root / 'data-upstream') for p in upstream['payloads']]
    blood_payloads = [filewire.normalize_json(p, root / 'project', root / 'data-blood') for p in blood['payloads']]
    comparisons = {
        'server_errors_empty': not HiddenParallelHandler.errors,
        'two_tool_payloads_each': len(upstream['payloads']) == 2 and len(blood['payloads']) == 2,
        'payloads_exact': up_payloads == blood_payloads and len(up_payloads) == 2,
        'permission_dialog_beta_upstream': 'Permission Required' in upstream['beta_hidden_plain'],
        'permission_dialog_beta_blood': 'Permission Required' in blood['beta_hidden_plain'],
        'fetch_overlap_upstream': overlap_seconds(upstream['events']) > 0.7,
        'fetch_overlap_blood': overlap_seconds(blood['events']) > 0.7,
        'beta_hides_results_upstream': 'parallel hidden fast' not in upstream['beta_hidden_plain'] and 'parallel hidden slow' not in upstream['beta_hidden_plain'],
        'beta_hides_results_blood': 'parallel hidden fast' not in blood['beta_hidden_plain'] and 'parallel hidden slow' not in blood['beta_hidden_plain'],
        'restored_fast_result_upstream': 'parallel hidden fast' in upstream['alpha_mid_plain'],
        'restored_fast_result_blood': 'parallel hidden fast' in blood['alpha_mid_plain'],
        'restored_slow_result_upstream': 'parallel hidden slow' in upstream['alpha_mid_plain'],
        'restored_slow_result_blood': 'parallel hidden slow' in blood['alpha_mid_plain'],
        'restored_no_tool_timer_upstream': count_running(upstream['alpha_mid_plain'].splitlines()) == 0,
        'restored_no_tool_timer_blood': count_running(blood['alpha_mid_plain'].splitlines()) == 0,
        'final_results_upstream': 'parallel hidden fast' in upstream['alpha_final_plain'] and 'parallel hidden slow' in upstream['alpha_final_plain'],
        'final_results_blood': 'parallel hidden fast' in blood['alpha_final_plain'] and 'parallel hidden slow' in blood['alpha_final_plain'],
    }
    reports = {}
    compare_exact_rows(comparisons, reports, 'beta_hidden_row', upstream['beta_hidden_rows'], blood['beta_hidden_rows'])
    compare_exact_rows(comparisons, reports, 'alpha_mid_row', upstream['alpha_mid_rows'], blood['alpha_mid_rows'])
    compare_exact_rows(comparisons, reports, 'alpha_final_row', upstream['alpha_final_rows'], blood['alpha_final_rows'])
    artifact = {
        'date': '2027-01-01',
        'purpose': 'Prove hidden restoration for two permission-mediated same-message parallel fetch calls with both results finished before hidden focus returns while the final provider continuation remains open, against exact upstream revision ' + UPSTREAM_SHA + '.',
        'method': 'Paired real tmux sessions at 100x30 with one deterministic loopback OpenAI-compatible provider/server. Alpha starts two parallel fetch calls, focus switches to beta before their hidden permission request is emitted, the beta-visible dialog receives Allow-for-session, both queued calls autoapprove/overlap hidden, then focus returns after the 0.8s fast and 2.5s slow endpoints both finished while the final provider continuation remains delayed. Captures compare beta isolation, restored permissioned all-finished parallel state, and final state. Canonical terminal cells plus SGR are compared on rows 3-29 after normalizing only the equal-length hidden-slow/hidden-fast endpoint labels and digits on Running/took/turn timer rows; text/order/spacing/colors/card structure otherwise remain exact.',
        'scope_limitations': ['Covers two same-host fetch calls with one Allow-for-session decision and an all-finished/provider-waiting return in one hidden session at 100x30. It does not cover cross-host/program/deny choices, both-running or mixed finished/running permissioned returns beyond their separate proofs, bash/nonparallel tools, saturation, cancellation, repeated switching, multiple hidden sessions, narrow widths/themes, restart persistence, typed finish timestamps independent of UI event delivery, or pixel parity.'],
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'row_canonical': reports,
        'upstream_payloads': up_payloads,
        'blood_payloads': blood_payloads,
        'upstream_events': upstream['events'],
        'blood_events': blood['events'],
        'comparisons': comparisons,
        'passed': all(comparisons.values()),
    }
    pathlib.Path('docs/ux/tui-parallel-permission-hidden-finished-proof-2027-01-01.json').write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'passed': artifact['passed'], 'failed': [k for k,v in comparisons.items() if not v]}))
    return 0 if artifact['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())

#!/usr/bin/env python3
"""Paired proof for SIGINT-ignoring parent plus same-process-group child cleanup."""
import hashlib, json, pathlib, shutil, subprocess, sys, tempfile, threading, time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import coder_anthropic_tool_wire as cw
import coder_anthropic_stream_lifecycle as lifecycle
from tui_job_kill import KillHandler, compare_exact_rows, process_state, sha256, terminal_rows, stripped_rows

UPSTREAM_SHA = 'b97e2cce1646ced0bcce9429ddc1ac8035cd56e9'
MARKERS = ('job.pid', 'child.pid', 'parent-int', 'child-int', 'finished', 'child-finished')


def wait_file_text(path, timeout=3.0):
    start = time.time()
    while time.time() - start < timeout:
        try:
            value = path.read_text().strip()
            if value:
                return value
        except FileNotFoundError:
            pass
        time.sleep(0.02)
    raise RuntimeError(str(path) + ' missing')


def wait_process_end(pid, timeout=3.0):
    start = time.time()
    state = process_state(pid)
    while time.time() - start < timeout:
        state = process_state(pid)
        if state == 'gone' or state.startswith('Z'):
            return True, state, time.time() - start
        time.sleep(0.03)
    return False, state, time.time() - start


def run_side(binary, side, project, root, out_dir):
    data = root / f'data-{side}'
    data.mkdir()
    for marker in MARKERS:
        try:
            (project / marker).unlink()
        except FileNotFoundError:
            pass
    KillHandler.second_started = threading.Event()
    KillHandler.allow_second = threading.Event()
    session, _ = bp.launch(binary, side, project, data, 80, 30, 'jobstubborn' + side, global_data=root / f'global-{side}')
    with KillHandler.lock:
        start_count = len(KillHandler.payloads)
    try:
        if not bp.wait_text(session, 'NORMAL', timeout=8)[0]:
            raise RuntimeError(side + ' did not reach landing')
        bp.send(session, 'x')
        time.sleep(0.1)
        bp.send(session, 'Enter')
        if not KillHandler.second_started.wait(6.0):
            raise RuntimeError(side + ' second tool request missing')
        parent_pid = int(wait_file_text(project / 'job.pid'))
        child_pid = int(wait_file_text(project / 'child.pid'))
        time.sleep(0.25)
        mid_raw = bp.capture_sgr(session, out_dir / f'{side}-mid.sgr.txt') if hasattr(bp, 'capture_sgr') else None
        if mid_raw is None:
            from tui_main_editor_cursor import capture_sgr
            mid_raw = capture_sgr(session, out_dir / f'{side}-mid.sgr.txt')
        kill_release = time.monotonic()
        KillHandler.allow_second.set()
        final_seen, final_wait, _ = bp.wait_text(session, 'done', timeout=8)
        kill_duration = time.monotonic() - kill_release
        time.sleep(0.25)
        from tui_main_editor_cursor import capture_sgr
        final_raw = capture_sgr(session, out_dir / f'{side}-final.sgr.txt')
        parent_done, parent_state, parent_wait = wait_process_end(parent_pid)
        child_done, child_state, child_wait = wait_process_end(child_pid)
        with KillHandler.lock:
            payloads = list(KillHandler.payloads[start_count:])
        return {
            'mid_rows': terminal_rows(mid_raw, list(range(3, 24))),
            'final_rows': terminal_rows(final_raw, list(range(3, 24))),
            'final_seen': final_seen,
            'final_wait_seconds': final_wait,
            'kill_duration_seconds': kill_duration,
            'parent_pid': parent_pid,
            'child_pid': child_pid,
            'parent_done': parent_done,
            'parent_state': parent_state,
            'parent_wait_seconds': parent_wait,
            'child_done': child_done,
            'child_state': child_state,
            'child_wait_seconds': child_wait,
            'parent_int_exists': (project / 'parent-int').exists(),
            'child_int_exists': (project / 'child-int').exists(),
            'finished_exists': (project / 'finished').exists(),
            'child_finished_exists': (project / 'child-finished').exists(),
            'payloads': [p for p in payloads if p.get('tools')],
        }
    finally:
        subprocess.run(['tmux','kill-session','-t',session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


FIXTURE = '''import os, pathlib, signal, time

def parent_interrupted(signum, frame):
    pathlib.Path('parent-int').write_text(str(signum))

def child_interrupted(signum, frame):
    pathlib.Path('child-int').write_text(str(signum))

signal.signal(signal.SIGINT, parent_interrupted)
pathlib.Path('job.pid').write_text(str(os.getpid()))
child = os.fork()
if child == 0:
    signal.signal(signal.SIGINT, child_interrupted)
    pathlib.Path('child.pid').write_text(str(os.getpid()))
    time.sleep(30)
    pathlib.Path('child-finished').write_text('bad')
    os._exit(0)
print('job-start', flush=True)
time.sleep(30)
pathlib.Path('finished').write_text('bad')
'''


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: tui_job_kill_stubborn.py UPSTREAM_BIN BLOOD_BIN')
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix='bash-job-kill-stubborn-proof-'))
    out_dir = pathlib.Path('docs/ux/bash-job-kill-stubborn')
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    KillHandler.payloads = []
    KillHandler.errors = []
    server = ThreadingHTTPServer(('127.0.0.1', 0), KillHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        project = lifecycle.make_project(root / 'project', server.server_port)
        (project / 'longjob.py').write_text(FIXTURE)
        config = json.loads((project / 'crush.json').read_text())
        config['permissions'] = {'safe_commands': ['python3 longjob.py']}
        (project / 'crush.json').write_text(json.dumps(config))
        KillHandler.tool_requests = 0
        upstream = run_side(upstream_bin, 'upstream', project, root, out_dir)
        KillHandler.tool_requests = 0
        blood = run_side(blood_bin, 'blood', project, root, out_dir)
    finally:
        server.shutdown(); server.server_close(); thread.join(3)

    project_root = root / 'project'
    up_payloads = [lifecycle.normalize_json(p, project_root, root / 'data-upstream') for p in upstream['payloads']]
    blood_payloads = [lifecycle.normalize_json(p, project_root, root / 'data-blood') for p in blood['payloads']]
    comparisons = {
        'server_errors_empty': not KillHandler.errors,
        'final_visible_upstream': upstream['final_seen'],
        'final_visible_blood': blood['final_seen'],
        'parent_sigint_observed_upstream': upstream['parent_int_exists'],
        'parent_sigint_observed_blood': blood['parent_int_exists'],
        'child_sigint_observed_upstream': upstream['child_int_exists'],
        'child_sigint_observed_blood': blood['child_int_exists'],
        'parent_killed_upstream': upstream['parent_done'],
        'parent_killed_blood': blood['parent_done'],
        'child_killed_upstream': upstream['child_done'],
        'child_killed_blood': blood['child_done'],
        'parent_never_finished_upstream': not upstream['finished_exists'],
        'parent_never_finished_blood': not blood['finished_exists'],
        'child_never_finished_upstream': not upstream['child_finished_exists'],
        'child_never_finished_blood': not blood['child_finished_exists'],
        'upstream_waits_full_two_second_timer': upstream['kill_duration_seconds'] >= 1.85,
        'blood_waits_full_two_second_timer': blood['kill_duration_seconds'] >= 1.85,
        'kill_durations_bounded': upstream['kill_duration_seconds'] < 5.0 and blood['kill_duration_seconds'] < 5.0,
        'three_tool_payloads_each': len(upstream['payloads']) == 3 and len(blood['payloads']) == 3,
        'payloads_exact': up_payloads == blood_payloads and len(up_payloads) == 3,
        'final_job_kill_upstream': any('Job' in text and '(Kill)' in text and 'PID 001' in text for text in stripped_rows(upstream['final_rows'])),
        'final_job_kill_blood': any('Job' in text and '(Kill)' in text and 'PID 001' in text for text in stripped_rows(blood['final_rows'])),
    }
    reports = {}
    compare_exact_rows(comparisons, reports, 'mid_row', upstream['mid_rows'], blood['mid_rows'])
    compare_exact_rows(comparisons, reports, 'final_row', upstream['final_rows'], blood['final_rows'])
    artifact = {
        'date': '2027-01-01',
        'purpose': 'Prove upstream process-group cancellation semantics for a SIGINT-ignoring background parent whose forked child remains in the same isolated process group.',
        'method': 'Paired real tmux sessions at 80x30 with deterministic loopback Anthropic SSE. Both parent and child install SIGINT handlers that only write marker files and continue running. After job_kill, both processes must observe SIGINT, neither may reach its 30-second completion marker, and both must disappear through SIGKILL escalation. The measured kill duration includes a fixed roughly tenth-second streamed tool-input tail, so the proof asserts the full escalation timer as a lower bound rather than exact wall equality. Canonical cell+SGR comparisons use the same digit/inter-tool-animation normalization as the ordinary job-kill proof.',
        'scope_limitations': ['Covers one stubborn parent plus one child in the same process group at 80x30. Descendant-exits-before-timer behavior is intentionally still tested as upstream full-timer semantics. Detached/new-process-group descendants, already-exited shells, still-exiting retries beyond five seconds, concurrent jobs, nested grandchildren, cancellation interactions, resize/themes, and pixel parity remain open.'],
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'upstream': {k:v for k,v in upstream.items() if k not in ('mid_rows','final_rows','payloads')},
        'blood': {k:v for k,v in blood.items() if k not in ('mid_rows','final_rows','payloads')},
        'upstream_payloads': up_payloads,
        'blood_payloads': blood_payloads,
        'row_canonical': reports,
        'comparisons': comparisons,
        'passed': all(comparisons.values()),
    }
    path = pathlib.Path('docs/ux/tui-job-kill-stubborn-proof-2027-01-01.json')
    path.write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'passed': artifact['passed'], 'failed': [k for k,v in comparisons.items() if not v], 'upstream_duration': upstream['kill_duration_seconds'], 'blood_duration': blood['kill_duration_seconds']}))
    shutil.rmtree(root, ignore_errors=True)
    return 0 if artifact['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())

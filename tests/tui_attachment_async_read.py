#!/usr/bin/env python3
"""Paired physical proof that pasted file reads complete asynchronously."""
import base64, hashlib, json, os, pathlib, shutil, subprocess, sys, tempfile, threading, time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import tui_runtime_block_wire as runtime
from tui_file_paste import PNG, paste_text
from tui_main_editor_cursor import cursor_state, capture_sgr, compare_rows
from cell_sgr_compare import parse_cells, blank_dynamic_placeholders

UPSTREAM_SHA = runtime.UPSTREAM_SHA
PNG_B64 = base64.b64encode(PNG).decode()


def type_literal(session, text):
    subprocess.run(['tmux', 'send-keys', '-t', session, '-l', text], check=True, stdout=subprocess.DEVNULL)


def rows_from(raw, rows):
    lines = raw.splitlines()
    return [blank_dynamic_placeholders(parse_cells(lines[row])) if row < len(lines) else [] for row in rows]


def rowset_diff(up_rows, blood_rows):
    reports = {}
    count = 0
    for i, (up, blood) in enumerate(zip(up_rows, blood_rows)):
        cmp = compare_rows(up, blood)
        reports[str(i)] = cmp
        count += cmp['cells']
    return count, reports


def release_fifo(fifo):
    return subprocess.Popen([
        sys.executable, '-c',
        'import base64,pathlib,sys; pathlib.Path(sys.argv[1]).write_bytes(base64.b64decode(sys.argv[2]))',
        str(fifo), PNG_B64,
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def run_side(binary, side, project, root, out_dir):
    data = root / f'data-async-{side}'
    data.mkdir()
    session, _ = bp.launch(binary, side, project, data, 60, 30, f'asyncpaste{side}', global_data=root / f'global-async-{side}')
    writer = None
    fifo = project / 'fifoimage.png'
    try:
        if not bp.wait_text(session, 'NORMAL', timeout=8)[0]:
            raise RuntimeError(f'{side} no landing')
        paste_text(session, str(fifo))
        time.sleep(.12)
        type_literal(session, 'abc')
        responsive, responsive_latency, responsive_polls = bp.wait_text(session, 'abc', timeout=.7)
        time.sleep(.1)
        initial_raw = capture_sgr(session, out_dir / f'{side}-blocked.sgr.txt')
        initial_rows = rows_from(initial_raw, [23, 24, 25, 26, 27])
        initial_cursor = cursor_state(session)
        writer = release_fifo(fifo)
        chip_visible, chip_latency, chip_polls = bp.wait_text(session, 'fifoimage.png', timeout=2.5)
        writer_status = writer.wait(timeout=2.5)
        time.sleep(.15)
        final_raw = capture_sgr(session, out_dir / f'{side}-released.sgr.txt')
        final_rows = rows_from(final_raw, [23, 24, 25, 26, 27])
        final_cursor = cursor_state(session)
        return {
            'responsive_before_fifo_writer': responsive,
            'responsive_latency': responsive_latency,
            'responsive_polls': responsive_polls,
            'initial_rows': initial_rows,
            'initial_cursor': initial_cursor,
            'chip_visible_after_release': chip_visible,
            'chip_latency': chip_latency,
            'chip_polls': chip_polls,
            'writer_status': writer_status,
            'final_rows': final_rows,
            'final_cursor': final_cursor,
        }
    finally:
        if writer is not None and writer.poll() is None:
            writer.kill()
        subprocess.run(['tmux', 'kill-session', '-t', session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def process_alive(pid):
    if pid is None:
        return False
    try:
        os.kill(pid, 0)
        return True
    except (ProcessLookupError, PermissionError):
        return False


def run_shutdown_side(binary, side, project, root, out_dir):
    data = root / f'data-async-shutdown-{side}'
    data.mkdir()
    session, pid = bp.launch(binary, side, project, data, 60, 30, f'asyncshut{side}', global_data=root / f'global-async-shutdown-{side}')
    fifo = project / 'fifoimage.png'
    try:
        if not bp.wait_text(session, 'NORMAL', timeout=8)[0]:
            raise RuntimeError(f'{side} shutdown no landing')
        paste_text(session, str(fifo))
        time.sleep(.25)
        bp.send(session, 'C-c')
        time.sleep(.12)
        bp.send(session, 'C-c')
        start = time.monotonic()
        exited = False
        while time.monotonic() - start < 2.0:
            if not process_alive(pid):
                exited = True
                break
            time.sleep(.01)
        latency = time.monotonic() - start
        capture_sgr(session, out_dir / f'{side}-shutdown.sgr.txt') if subprocess.run(['tmux','has-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode == 0 else None
        return {'ctrl_c_exited_with_writerless_fifo_read_pending': exited, 'exit_wait_latency': latency, 'pid': pid}
    finally:
        if pid is not None and process_alive(pid):
            try:
                os.kill(pid, 9)
            except ProcessLookupError:
                pass
        subprocess.run(['tmux', 'kill-session', '-t', session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def close_fifo_zero(fifo):
    return subprocess.Popen([
        sys.executable, '-c',
        'import os,sys; fd=os.open(sys.argv[1], os.O_WRONLY); os.close(fd)',
        str(fifo),
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def run_zero_writer_side(binary, side, project, root, out_dir):
    data = root / f'data-async-zero-{side}'
    data.mkdir()
    session, _ = bp.launch(binary, side, project, data, 60, 30, f'asynczero{side}', global_data=root / f'global-async-zero-{side}')
    writer = None
    fifo = project / 'fifoimage.png'
    try:
        if not bp.wait_text(session, 'NORMAL', timeout=8)[0]:
            raise RuntimeError(f'{side} zero no landing')
        paste_text(session, str(fifo))
        time.sleep(.25)
        writer = close_fifo_zero(fifo)
        writer_status = writer.wait(timeout=2.5)
        chip_visible, chip_latency, chip_polls = bp.wait_text(session, 'fifoimage.png', timeout=1.5)
        time.sleep(.15)
        final_raw = capture_sgr(session, out_dir / f'{side}-zero-writer.sgr.txt')
        return {
            'writer_status': writer_status,
            'chip_visible_after_zero_writer': chip_visible,
            'chip_latency': chip_latency,
            'chip_polls': chip_polls,
            'rows': rows_from(final_raw, [23, 24, 25, 26, 27]),
            'cursor': cursor_state(session),
        }
    finally:
        if writer is not None and writer.poll() is None:
            writer.kill()
        subprocess.run(['tmux', 'kill-session', '-t', session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def run_breadth_side(binary, side, project, root, count=12):
    data = root / f'data-async-breadth-{side}'
    data.mkdir()
    session, pid = bp.launch(binary, side, project, data, 60, 30, f'asyncbread{side}', global_data=root / f'global-async-breadth-{side}')
    writers = []
    fifos = [project / f'fifobreadth{i}.png' for i in range(count)]
    try:
        if not bp.wait_text(session, 'NORMAL', timeout=8)[0]:
            raise RuntimeError(f'{side} breadth no landing')
        paste_text(session, ' '.join(str(f) for f in fifos))
        time.sleep(.35)
        start = time.monotonic()
        for fifo in fifos:
            writers.append(close_fifo_zero(fifo))
        statuses = []
        for writer in writers:
            try:
                statuses.append(writer.wait(timeout=1.6))
            except subprocess.TimeoutExpired:
                statuses.append(None)
        latency = time.monotonic() - start
        completed = sum(1 for status in statuses if status == 0)
        return {
            'fifo_count': count,
            'writer_statuses': statuses,
            'zero_writers_completed': completed,
            'all_zero_writers_completed': completed == count,
            'completion_latency': latency,
        }
    finally:
        for writer in writers:
            if writer.poll() is None:
                writer.kill()
        if pid is not None and process_alive(pid):
            try:
                os.kill(pid, 9)
            except ProcessLookupError:
                pass
        subprocess.run(['tmux', 'kill-session', '-t', session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def make_project(root, port):
    project = bp.make_project(root, port)
    cfg = json.loads((project / 'crush.json').read_text())
    cfg['providers']['local']['models'][0]['capabilities'] = {'vision': True, 'audio': True}
    (project / 'crush.json').write_text(json.dumps(cfg))
    os.mkfifo(project / 'fifoimage.png')
    for i in range(12):
        os.mkfifo(project / f'fifobreadth{i}.png')
    return project


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: tui_attachment_async_read.py UPSTREAM_BIN BLOOD_BIN')
    root = pathlib.Path(tempfile.mkdtemp(prefix='async-paste-proof-'))
    out_dir = pathlib.Path('docs/ux/attachment-async-read')
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    server = ThreadingHTTPServer(('127.0.0.1', 0), bp.BenchHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    try:
        project = make_project(root, server.server_port)
        upstream = run_side(upstream_bin, 'upstream', project, root, out_dir)
        blood = run_side(blood_bin, 'blood', project, root, out_dir)
        upstream_shutdown = run_shutdown_side(upstream_bin, 'upstream', project, root, out_dir)
        blood_shutdown = run_shutdown_side(blood_bin, 'blood', project, root, out_dir)
        upstream_zero = run_zero_writer_side(upstream_bin, 'upstream', project, root, out_dir)
        blood_zero = run_zero_writer_side(blood_bin, 'blood', project, root, out_dir)
        upstream_breadth = run_breadth_side(upstream_bin, 'upstream', project, root)
        blood_breadth = run_breadth_side(blood_bin, 'blood', project, root)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(3)
        shutil.rmtree(root, ignore_errors=True)
    initial_diff, initial_reports = rowset_diff(upstream['initial_rows'], blood['initial_rows'])
    final_diff, final_reports = rowset_diff(upstream['final_rows'], blood['final_rows'])
    zero_diff, zero_reports = rowset_diff(upstream_zero['rows'], blood_zero['rows'])
    comparisons = {
        'upstream_responsive_while_fifo_read_blocked': upstream['responsive_before_fifo_writer'],
        'blood_responsive_while_fifo_read_blocked': blood['responsive_before_fifo_writer'],
        'initial_canonical_cell_sgr_exact': initial_diff == 0,
        'initial_cursor_exact': upstream['initial_cursor'] == blood['initial_cursor'],
        'upstream_chip_arrives_after_fifo_release': upstream['chip_visible_after_release'] and upstream['writer_status'] == 0,
        'blood_chip_arrives_after_fifo_release': blood['chip_visible_after_release'] and blood['writer_status'] == 0,
        'final_canonical_cell_sgr_exact': final_diff == 0,
        'final_cursor_exact': upstream['final_cursor'] == blood['final_cursor'],
        'upstream_writerless_fifo_read_does_not_block_shutdown': upstream_shutdown['ctrl_c_exited_with_writerless_fifo_read_pending'],
        'blood_writerless_fifo_read_does_not_block_shutdown': blood_shutdown['ctrl_c_exited_with_writerless_fifo_read_pending'],
        'upstream_zero_writer_completes': upstream_zero['writer_status'] == 0,
        'blood_zero_writer_completes': blood_zero['writer_status'] == 0,
        'zero_writer_chip_visibility_exact': upstream_zero['chip_visible_after_zero_writer'] == blood_zero['chip_visible_after_zero_writer'],
        'zero_writer_canonical_cell_sgr_exact': zero_diff == 0,
        'zero_writer_cursor_exact': upstream_zero['cursor'] == blood_zero['cursor'],
        'upstream_twelve_concurrent_zero_fifo_writers_complete': upstream_breadth['all_zero_writers_completed'],
        'blood_twelve_concurrent_zero_fifo_writers_complete': blood_breadth['all_zero_writers_completed'],
        'breadth_completion_count_exact': upstream_breadth['zero_writers_completed'] == blood_breadth['zero_writers_completed'],
    }
    report = {
        'date': '2027-01-02',
        'purpose': 'Physically prove that pasted file-path reads are asynchronous UI commands rather than blocking editor paste handling.',
        'method': 'Paste the path of a FIFO named fifoimage.png into paired real tmux sessions at 60x30. FIFO opens block until a writer arrives. Type abc before opening the writer, measure whether the editor remains responsive, then write one PNG byte stream and close the FIFO so the asynchronous read completes and the attachment chip arrives. A separate zero-byte writer opens and closes the FIFO without writing; its terminal state is compared exactly. A breadth case pastes twelve FIFO paths at once and proves all zero-byte writers can open and close, exceeding the old fixed eight-worker breadth. Another paired session pastes the same writerless FIFO and sends ctrl+c twice while the read is still pending, proving shutdown does not wait forever for the asynchronous read.',
        'upstream_reference': UPSTREAM_SHA,
        'upstream_semantics': 'internal/ui/model/ui.go handlePasteMsg returns tea.Batch(handleFilePathPaste(path)...); each command performs os.Stat/os.ReadFile off the Update path and returns message.Attachment or warning asynchronously.',
        'scope_limitations': [
            'This proves asynchronous lifecycle and editor responsiveness for one blocked FIFO read. It does not prove exact scheduler distribution for equal-size files.',
            'Pixel parity is not claimed.',
        ],
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'upstream': upstream,
        'blood': blood,
        'upstream_shutdown': upstream_shutdown,
        'blood_shutdown': blood_shutdown,
        'upstream_zero_writer': upstream_zero,
        'blood_zero_writer': blood_zero,
        'zero_writer_row_reports': zero_reports,
        'upstream_breadth': upstream_breadth,
        'blood_breadth': blood_breadth,
        'initial_row_reports': initial_reports,
        'final_row_reports': final_reports,
        'comparisons': comparisons,
        'passed': all(comparisons.values()),
    }
    pathlib.Path('docs/ux/tui-attachment-async-read-proof-2027-01-02.json').write_text(json.dumps(report, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'passed': report['passed'], 'failed': [k for k, v in comparisons.items() if not v]}))
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())

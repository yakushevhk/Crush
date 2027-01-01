#!/usr/bin/env python3
"""Paired physical proof for queued binary attachments that become their own fallback turn."""
import hashlib, json, pathlib, shutil, sys, tempfile, threading, time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import coder_anthropic_stream_lifecycle as lifecycle
import tui_midturn_user_fallback as base
from tui_file_paste import PNG, escaped, paste_text

UPSTREAM_SHA = base.UPSTREAM_SHA
MIDTURN_NOTE = base.MIDTURN_NOTE
QUEUED_PROMPT = base.QUEUED_PROMPT


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def image_entries(payloads):
    entries = []
    for payload_index, payload in enumerate(payloads):
        for message_index, message in enumerate(payload.get('messages', [])):
            content = message.get('content')
            if not isinstance(content, list):
                continue
            images = [block for block in content if isinstance(block, dict) and block.get('type') == 'image']
            if not images:
                continue
            text = ''.join(block.get('text', '') for block in content if isinstance(block, dict) and block.get('type') == 'text')
            entries.append({
                'payload_index': payload_index,
                'message_index': message_index,
                'role': message.get('role'),
                'text': text,
                'image_count': len(images),
                'media_types': [image.get('source', {}).get('media_type') for image in images],
                'data': [image.get('source', {}).get('data') for image in images],
                'cache_control': [image.get('cache_control') for image in images],
            })
    return entries


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: tui_midturn_user_binary_fallback.py UPSTREAM_BIN BLOOD_BIN')
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix='midturn-user-binary-fallback-proof-'))
    out_dir = pathlib.Path('docs/ux/midturn-user-binary-fallback')
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    handler = base.FallbackQueueHandler
    handler.payloads = []
    handler.errors = []
    server = ThreadingHTTPServer(('127.0.0.1', 0), handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        project = lifecycle.make_project(root / 'project', server.server_port)
        (project / 'img one.png').write_bytes(PNG)
        config = json.loads((project / 'crush.json').read_text())
        config['providers']['local']['models'][0]['capabilities'] = {'vision': True}
        (project / 'crush.json').write_text(json.dumps(config))
        image_path = escaped(project / 'img one.png')
        def paste_image(session):
            paste_text(session, image_path)
            time.sleep(0.25)
        handler.tool_requests = 0
        upstream = base.run_side(upstream_bin, 'upstream', project, root, out_dir, before_queued=paste_image)
        handler.tool_requests = 0
        blood = base.run_side(blood_bin, 'blood', project, root, out_dir, before_queued=paste_image)
    finally:
        server.shutdown(); server.server_close(); thread.join(3); shutil.rmtree(root, ignore_errors=True)

    up_payloads = [lifecycle.normalize_json(p, root / 'project', root / 'data-upstream') for p in upstream['payloads']]
    blood_payloads = [lifecycle.normalize_json(p, root / 'project', root / 'data-blood') for p in blood['payloads']]
    up_images = image_entries(up_payloads)
    blood_images = image_entries(blood_payloads)
    up_texts = base.wire_texts(up_payloads)
    blood_texts = base.wire_texts(blood_payloads)
    expected_data = ['iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==']
    comparisons = {
        'server_errors_empty': not handler.errors,
        'two_agent_payloads_upstream': len(upstream['payloads']) == 2,
        'two_agent_payloads_blood': len(blood['payloads']) == 2,
        'payloads_exact': up_payloads == blood_payloads and len(up_payloads) == 2,
        'no_midturn_note_wire_upstream': not any(MIDTURN_NOTE in text for text in up_texts),
        'no_midturn_note_wire_blood': not any(MIDTURN_NOTE in text for text in blood_texts),
        'second_turn_image_wire_upstream': len(up_images) == 1 and up_images[0]['payload_index'] == 1 and up_images[0]['text'] == QUEUED_PROMPT and up_images[0]['data'] == expected_data and up_images[0]['media_types'] == ['image/png'],
        'second_turn_image_wire_blood': len(blood_images) == 1 and blood_images[0]['payload_index'] == 1 and blood_images[0]['text'] == QUEUED_PROMPT and blood_images[0]['data'] == expected_data and blood_images[0]['media_types'] == ['image/png'],
        'image_entries_exact': up_images == blood_images,
        'queued_editor_chip_cleared_upstream': 'img one.png' not in upstream['queued_plain'],
        'queued_editor_chip_cleared_blood': 'img one.png' not in blood['queued_plain'],
        'fallback_transcript_chip_upstream': 'img one.png' in upstream['fallback_plain'],
        'fallback_transcript_chip_blood': 'img one.png' in blood['fallback_plain'],
        'final_transcript_chip_upstream': 'img one.png' in upstream['final_plain'],
        'final_transcript_chip_blood': 'img one.png' in blood['final_plain'],
        'fallback_timer_continues_upstream': upstream['fallback_spinner_elapsed_seconds'] is not None and upstream['fallback_spinner_elapsed_seconds'] >= 2,
        'fallback_timer_continues_blood': blood['fallback_spinner_elapsed_seconds'] is not None and blood['fallback_spinner_elapsed_seconds'] >= 2,
    }
    reports = {}
    base.compare_exact_rows(comparisons, reports, 'queued_row', upstream['queued_rows'], blood['queued_rows'])
    base.compare_exact_rows(comparisons, reports, 'fallback_row', upstream['fallback_rows'], blood['fallback_rows'])
    base.compare_exact_rows(comparisons, reports, 'final_row', upstream['final_rows'], blood['final_rows'])
    artifact = {
        'date': '2027-01-01',
        'purpose': 'Prove that a queued user prompt carrying a binary image attachment becomes its own subsequent turn with the attachment preserved when the first response finishes without another tool step, matching upstream queue fallback lifecycle against exact upstream revision ' + UPSTREAM_SHA + '.',
        'method': 'Paired real tmux sessions at 80x30 with a deterministic loopback Anthropic SSE server. The first response streams a partial token and finishes without a tool call after the user pastes an escaped PNG path and queues a prompt. The queued entry therefore cannot fold into the first turn and must become the second agent request. The second response is held at a partial token so the fallback transcript frame can be captured before completion. Captures compare canonical terminal cells plus SGR with dynamic placeholder/clock/duration phases normalized; decoded provider wires are compared after machine-path normalization.',
        'scope_limitations': ['Covers one visible non-empty user prompt with one one-pixel PNG attachment at 80x30 on the Anthropic wire. Audio, multiple/mixed attachments, OpenAI/Responses provider wires, cancellation/queue-clear interleavings, restart behavior, per-session queue indexing, other sizes/themes, and pixel parity remain open.'],
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'upstream': {'first_wait_seconds': upstream['first_wait_seconds'], 'partial_wait_seconds': upstream['partial_wait_seconds'], 'done_wait_seconds': upstream['done_wait_seconds'], 'fallback_spinner_elapsed_seconds': upstream['fallback_spinner_elapsed_seconds'], 'payloads': up_payloads, 'image_entries': up_images},
        'blood': {'first_wait_seconds': blood['first_wait_seconds'], 'partial_wait_seconds': blood['partial_wait_seconds'], 'done_wait_seconds': blood['done_wait_seconds'], 'fallback_spinner_elapsed_seconds': blood['fallback_spinner_elapsed_seconds'], 'payloads': blood_payloads, 'image_entries': blood_images},
        'row_reports': reports,
        'comparisons': comparisons,
    }
    artifact['passed'] = all(comparisons.values())
    pathlib.Path('docs/ux/tui-midturn-user-binary-fallback-proof-2027-01-01.json').write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'passed': artifact['passed'], 'failed': [k for k, v in comparisons.items() if not v], 'upstream_done_wait': upstream['done_wait_seconds'], 'blood_done_wait': blood['done_wait_seconds']}, sort_keys=True))
    return 0 if artifact['passed'] else 1

if __name__ == '__main__':
    sys.exit(main())

#!/usr/bin/env python3
"""Paired physical proof for queued user binary image attachments folded into active turns."""
import hashlib, json, pathlib, shutil, subprocess, sys, tempfile, threading
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import coder_anthropic_stream_lifecycle as lifecycle
import tui_midturn_user_attachment as base
from tui_file_paste import PNG, escaped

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
        raise SystemExit('usage: tui_midturn_user_binary_attachment.py UPSTREAM_BIN BLOOD_BIN')
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix='midturn-user-binary-attachment-proof-'))
    out_dir = pathlib.Path('docs/ux/midturn-user-binary-attachment')
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    handler = base.AttachmentFoldHandler
    handler.payloads = []
    handler.errors = []
    server = ThreadingHTTPServer(('127.0.0.1', 0), handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        project = lifecycle.make_project(root / 'project', server.server_port)
        (project / 'foreground.py').write_text('import time\ntime.sleep(4)\nprint(\'fg-out\', flush=True)\n')
        (project / 'img one.png').write_bytes(PNG)
        config = json.loads((project / 'crush.json').read_text())
        config['permissions'] = {'safe_commands': ['python3 foreground.py']}
        config['providers']['local']['models'][0]['capabilities'] = {'vision': True}
        (project / 'crush.json').write_text(json.dumps(config))
        base.PASTE_CONTENT = escaped(project / 'img one.png')
        handler.tool_requests = 0
        upstream = base.run_side(upstream_bin, 'upstream', project, root, out_dir)
        handler.tool_requests = 0
        blood = base.run_side(blood_bin, 'blood', project, root, out_dir)
    finally:
        server.shutdown(); server.server_close(); thread.join(3); shutil.rmtree(root, ignore_errors=True)

    up_payloads = [lifecycle.normalize_json(p, root / 'project', root / 'data-upstream') for p in upstream['payloads']]
    blood_payloads = [lifecycle.normalize_json(p, root / 'project', root / 'data-blood') for p in blood['payloads']]
    up_images = image_entries(up_payloads)
    blood_images = image_entries(blood_payloads)
    expected_data = ['iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==']
    comparisons = {
        'server_errors_empty': not handler.errors,
        'folded_ack_visible_upstream': upstream['ack_seen'],
        'folded_ack_visible_blood': blood['ack_seen'],
        'restored_followup_visible_upstream': upstream['restored_seen'],
        'restored_followup_visible_blood': blood['restored_seen'],
        'three_tool_payloads_after_restart_upstream': len(upstream['payloads']) == 3,
        'three_tool_payloads_after_restart_blood': len(blood['payloads']) == 3,
        'payloads_exact': up_payloads == blood_payloads and len(up_payloads) == 3,
        'active_folded_image_wire_upstream': bool(up_images) and MIDTURN_NOTE + QUEUED_PROMPT in up_images[0]['text'] and up_images[0]['data'] == expected_data and up_images[0]['media_types'] == ['image/png'],
        'active_folded_image_wire_blood': bool(blood_images) and MIDTURN_NOTE + QUEUED_PROMPT in blood_images[0]['text'] and blood_images[0]['data'] == expected_data and blood_images[0]['media_types'] == ['image/png'],
        'restored_image_wire_upstream': bool(up_images) and MIDTURN_NOTE + QUEUED_PROMPT in up_images[-1]['text'] and up_images[-1]['data'] == expected_data and up_images[-1]['payload_index'] == 2,
        'restored_image_wire_blood': bool(blood_images) and MIDTURN_NOTE + QUEUED_PROMPT in blood_images[-1]['text'] and blood_images[-1]['data'] == expected_data and blood_images[-1]['payload_index'] == 2,
        'image_entries_exact': up_images == blood_images and len(up_images) == 2,
        'queued_editor_chip_cleared_upstream': 'img one.png' not in upstream['queued_plain'],
        'queued_editor_chip_cleared_blood': 'img one.png' not in blood['queued_plain'],
        'folded_transcript_chip_upstream': 'img one.png' in upstream['folded_plain'],
        'folded_transcript_chip_blood': 'img one.png' in blood['folded_plain'],
    }
    reports = {}
    for name in ('queued', 'folded', 'final', 'restored'):
        base.compare_exact_rows(comparisons, reports, name + '_row', upstream[name + '_rows'], blood[name + '_rows'])
    artifact = {
        'date': '2027-01-01',
        'purpose': 'Prove queued user binary image attachment folding into an active agent turn, exact Anthropic multipart wire shape, queue-pill removal, and post-restart binary replay against exact upstream revision ' + UPSTREAM_SHA + '.',
        'method': 'Paired real tmux sessions at 80x30 with a deterministic loopback Anthropic SSE server. The first model step executes a safe foreground bash command; the user pastes an escaped image file path and submits a second prompt while that tool is busy. The second provider response is held open for a folded capture; each process is then restarted with --continue and a third follow-up prompt proves persisted binary attachment replay. Captures compare canonical terminal cells plus SGR with clock/duration digits and process-random placeholder/spinner phases normalized; decoded provider wires are compared after machine-path normalization.',
        'scope_limitations': ['Covers one visible non-empty user prompt with one one-pixel PNG attachment queued behind one safe foreground bash command at 80x30 on the Anthropic wire. Audio, multiple binary attachments, mixed text+binary attachments, fallback own-turn attachments, OpenAI/Responses provider wires, unsupported-model filtering, cancellation sequencing, other sizes/themes, and pixel parity remain open.'],
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'upstream': {'ack_seen': upstream['ack_seen'], 'ack_wait_seconds': upstream['ack_wait_seconds'], 'payloads': up_payloads, 'image_entries': up_images},
        'blood': {'ack_seen': blood['ack_seen'], 'ack_wait_seconds': blood['ack_wait_seconds'], 'payloads': blood_payloads, 'image_entries': blood_images},
        'row_reports': reports,
        'comparisons': comparisons,
        'passed': all(comparisons.values()),
    }
    pathlib.Path('docs/ux/tui-midturn-user-binary-attachment-proof-2027-01-01.json').write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'passed': artifact['passed'], 'failed': [k for k, v in comparisons.items() if not v], 'upstream_ack_wait': upstream['ack_wait_seconds'], 'blood_ack_wait': blood['ack_wait_seconds']}))
    return 0 if artifact['passed'] else 1

if __name__ == '__main__':
    sys.exit(main())

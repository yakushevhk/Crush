#!/usr/bin/env python3
"""Paired physical proof for queued mixed text/image/audio attachments folded into active turns."""
import base64, hashlib, json, pathlib, shutil, sys, tempfile, threading, time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import coder_anthropic_stream_lifecycle as lifecycle
import tui_midturn_user_attachment as base
import tui_midturn_user_binary_attachment as binary_base
from tui_file_paste import PNG, MP3, escaped

UPSTREAM_SHA = base.UPSTREAM_SHA
MIDTURN_NOTE = base.MIDTURN_NOTE
QUEUED_PROMPT = base.QUEUED_PROMPT
PASTE_CONTENT = base.PASTE_CONTENT
ATTACHMENT_WIRE = base.ATTACHMENT_WIRE
EXPECTED_PNG = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=='


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def part_types(payloads):
    types = []
    for payload in payloads:
        for message in payload.get('messages', []):
            content = message.get('content')
            if isinstance(content, list):
                types.extend(block.get('type') for block in content if isinstance(block, dict))
    return types


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: tui_midturn_user_mixed_attachment.py UPSTREAM_BIN BLOOD_BIN')
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix='midturn-user-mixed-attachment-proof-'))
    out_dir = pathlib.Path('docs/ux/midturn-user-mixed-attachment')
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
        (project / 'sound.mp3').write_bytes(MP3)
        config = json.loads((project / 'crush.json').read_text())
        config['permissions'] = {'safe_commands': ['python3 foreground.py']}
        config['providers']['local']['models'][0]['capabilities'] = {'vision': True, 'audio': True}
        (project / 'crush.json').write_text(json.dumps(config))
        image_path = escaped(project / 'img one.png')
        audio_path = escaped(project / 'sound.mp3')
        def paste_mixed(session):
            base.paste_text(session, PASTE_CONTENT)
            time.sleep(0.18)
            base.paste_text(session, image_path)
            time.sleep(0.18)
            base.paste_text(session, audio_path)
            time.sleep(0.25)
        handler.tool_requests = 0
        upstream = base.run_side(upstream_bin, 'upstream', project, root, out_dir, before_queued=paste_mixed)
        handler.tool_requests = 0
        blood = base.run_side(blood_bin, 'blood', project, root, out_dir, before_queued=paste_mixed)
    finally:
        server.shutdown(); server.server_close(); thread.join(3); shutil.rmtree(root, ignore_errors=True)

    up_payloads = [lifecycle.normalize_json(p, root / 'project', root / 'data-upstream') for p in upstream['payloads']]
    blood_payloads = [lifecycle.normalize_json(p, root / 'project', root / 'data-blood') for p in blood['payloads']]
    up_images = binary_base.image_entries(up_payloads)
    blood_images = binary_base.image_entries(blood_payloads)
    mp3_b64 = base64.b64encode(MP3).decode()
    all_types = part_types(up_payloads) + part_types(blood_payloads)
    comparisons = {
        'server_errors_empty': not handler.errors,
        'folded_ack_visible_upstream': upstream['ack_seen'],
        'folded_ack_visible_blood': blood['ack_seen'],
        'restored_followup_visible_upstream': upstream['restored_seen'],
        'restored_followup_visible_blood': blood['restored_seen'],
        'three_tool_payloads_after_restart_upstream': len(upstream['payloads']) == 3,
        'three_tool_payloads_after_restart_blood': len(blood['payloads']) == 3,
        'payloads_exact': up_payloads == blood_payloads and len(up_payloads) == 3,
        'active_text_attachment_wire_upstream': len(up_payloads) >= 2 and base.payloads_contain([up_payloads[1]], MIDTURN_NOTE + QUEUED_PROMPT + ATTACHMENT_WIRE),
        'active_text_attachment_wire_blood': len(blood_payloads) >= 2 and base.payloads_contain([blood_payloads[1]], MIDTURN_NOTE + QUEUED_PROMPT + ATTACHMENT_WIRE),
        'restored_text_attachment_wire_upstream': len(up_payloads) == 3 and base.payloads_contain([up_payloads[-1]], MIDTURN_NOTE + QUEUED_PROMPT + ATTACHMENT_WIRE),
        'restored_text_attachment_wire_blood': len(blood_payloads) == 3 and base.payloads_contain([blood_payloads[-1]], MIDTURN_NOTE + QUEUED_PROMPT + ATTACHMENT_WIRE),
        'active_image_wire_upstream': bool(up_images) and MIDTURN_NOTE + QUEUED_PROMPT in up_images[0]['text'] and up_images[0]['data'] == [EXPECTED_PNG] and up_images[0]['media_types'] == ['image/png'],
        'active_image_wire_blood': bool(blood_images) and MIDTURN_NOTE + QUEUED_PROMPT in blood_images[0]['text'] and blood_images[0]['data'] == [EXPECTED_PNG] and blood_images[0]['media_types'] == ['image/png'],
        'restored_image_wire_upstream': bool(up_images) and up_images[-1]['payload_index'] == 2 and up_images[-1]['data'] == [EXPECTED_PNG],
        'restored_image_wire_blood': bool(blood_images) and blood_images[-1]['payload_index'] == 2 and blood_images[-1]['data'] == [EXPECTED_PNG],
        'image_entries_exact': up_images == blood_images and len(up_images) == 2,
        'anthropic_audio_omitted': 'input_audio' not in all_types and mp3_b64 not in json.dumps(up_payloads) and mp3_b64 not in json.dumps(blood_payloads),
        'queued_editor_chips_cleared_upstream': 'paste_1.txt' not in upstream['queued_plain'] and 'img one.png' not in upstream['queued_plain'] and 'sound.mp3' not in upstream['queued_plain'],
        'queued_editor_chips_cleared_blood': 'paste_1.txt' not in blood['queued_plain'] and 'img one.png' not in blood['queued_plain'] and 'sound.mp3' not in blood['queued_plain'],
        'folded_transcript_text_chip_upstream': 'paste_1.txt' in upstream['folded_plain'],
        'folded_transcript_text_chip_blood': 'paste_1.txt' in blood['folded_plain'],
        'folded_transcript_binary_chips_upstream': 'img one.png' in upstream['folded_plain'] and 'sound.mp3' in upstream['folded_plain'],
        'folded_transcript_binary_chips_blood': 'img one.png' in blood['folded_plain'] and 'sound.mp3' in blood['folded_plain'],
    }
    reports = {}
    for name in ('queued', 'folded', 'final', 'restored'):
        base.compare_exact_rows(comparisons, reports, name + '_row', upstream[name + '_rows'], blood[name + '_rows'])
    artifact = {
        'date': '2027-01-01',
        'purpose': 'Prove queued mixed text/image/audio attachment folding into an active agent turn, exact combined Anthropic wire shape, transcript chips, and post-restart replay against exact upstream revision ' + UPSTREAM_SHA + '.',
        'method': 'Paired real tmux sessions at 80x30 with a deterministic loopback Anthropic SSE server. The first model step executes a safe foreground bash command; the user sequentially creates an eleven-line text paste, pastes an escaped PNG path, and pastes an escaped MP3 path before submitting a second prompt while the tool is busy. The second provider response is held open for a folded capture; each process is then restarted with --continue and a third follow-up prompt proves persisted mixed-attachment replay. Captures compare canonical terminal cells plus SGR with clock/duration digits and process-random placeholder/spinner phases normalized; decoded provider wires are compared after machine-path normalization.',
        'scope_limitations': ['Covers one visible non-empty user prompt with one text paste, one one-pixel PNG, and one small MP3 queued behind one safe foreground bash command at 80x30 on the Anthropic wire. Multiple images, multiple text pastes, fallback mixed attachments, OpenAI/Responses audio-capable wires, unsupported-model filtering, cancellation sequencing, other sizes/themes, deterministic same-paste ordering, and pixel parity remain open.'],
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'upstream': {'ack_seen': upstream['ack_seen'], 'ack_wait_seconds': upstream['ack_wait_seconds'], 'payloads': up_payloads, 'image_entries': up_images},
        'blood': {'ack_seen': blood['ack_seen'], 'ack_wait_seconds': blood['ack_wait_seconds'], 'payloads': blood_payloads, 'image_entries': blood_images},
        'row_reports': reports,
        'comparisons': comparisons,
        'passed': all(comparisons.values()),
    }
    pathlib.Path('docs/ux/tui-midturn-user-mixed-attachment-proof-2027-01-01.json').write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'passed': artifact['passed'], 'failed': [k for k, v in comparisons.items() if not v], 'upstream_ack_wait': upstream['ack_wait_seconds'], 'blood_ack_wait': blood['ack_wait_seconds']}))
    return 0 if artifact['passed'] else 1

if __name__ == '__main__':
    sys.exit(main())

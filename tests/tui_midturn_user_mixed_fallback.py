#!/usr/bin/env python3
"""Paired physical proof for queued mixed attachments that become their own fallback turn."""
import base64, hashlib, json, pathlib, shutil, sys, tempfile, threading, time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import coder_anthropic_stream_lifecycle as lifecycle
import tui_midturn_user_attachment as attachment_base
import tui_midturn_user_fallback as base
import tui_midturn_user_binary_attachment as binary_base
from tui_file_paste import PNG, MP3, escaped

UPSTREAM_SHA = base.UPSTREAM_SHA
MIDTURN_NOTE = base.MIDTURN_NOTE
QUEUED_PROMPT = base.QUEUED_PROMPT
PASTE_CONTENT = attachment_base.PASTE_CONTENT
ATTACHMENT_WIRE = attachment_base.ATTACHMENT_WIRE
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
        raise SystemExit('usage: tui_midturn_user_mixed_fallback.py UPSTREAM_BIN BLOOD_BIN')
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix='midturn-user-mixed-fallback-proof-'))
    out_dir = pathlib.Path('docs/ux/midturn-user-mixed-fallback')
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
        (project / 'sound.mp3').write_bytes(MP3)
        config = json.loads((project / 'crush.json').read_text())
        config['providers']['local']['models'][0]['capabilities'] = {'vision': True, 'audio': True}
        (project / 'crush.json').write_text(json.dumps(config))
        image_path = escaped(project / 'img one.png')
        audio_path = escaped(project / 'sound.mp3')
        def paste_mixed(session):
            attachment_base.paste_text(session, PASTE_CONTENT)
            time.sleep(0.18)
            attachment_base.paste_text(session, image_path)
            time.sleep(0.18)
            attachment_base.paste_text(session, audio_path)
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
    up_texts = base.wire_texts(up_payloads)
    blood_texts = base.wire_texts(blood_payloads)
    mp3_b64 = base64.b64encode(MP3).decode()
    all_types = part_types(up_payloads) + part_types(blood_payloads)
    comparisons = {
        'server_errors_empty': not handler.errors,
        'two_agent_payloads_upstream': len(upstream['payloads']) == 2,
        'two_agent_payloads_blood': len(blood['payloads']) == 2,
        'payloads_exact': up_payloads == blood_payloads and len(up_payloads) == 2,
        'no_midturn_note_wire_upstream': not any(MIDTURN_NOTE in text for text in up_texts),
        'no_midturn_note_wire_blood': not any(MIDTURN_NOTE in text for text in blood_texts),
        'second_turn_text_attachment_wire_upstream': len(up_payloads) == 2 and any(text == QUEUED_PROMPT + ATTACHMENT_WIRE for text in base.wire_texts([up_payloads[-1]])),
        'second_turn_text_attachment_wire_blood': len(blood_payloads) == 2 and any(text == QUEUED_PROMPT + ATTACHMENT_WIRE for text in base.wire_texts([blood_payloads[-1]])),
        'second_turn_image_wire_upstream': len(up_images) == 1 and up_images[0]['payload_index'] == 1 and up_images[0]['data'] == [EXPECTED_PNG] and up_images[0]['media_types'] == ['image/png'],
        'second_turn_image_wire_blood': len(blood_images) == 1 and blood_images[0]['payload_index'] == 1 and blood_images[0]['data'] == [EXPECTED_PNG] and blood_images[0]['media_types'] == ['image/png'],
        'image_entries_exact': up_images == blood_images,
        'anthropic_audio_omitted': 'input_audio' not in all_types and mp3_b64 not in json.dumps(up_payloads) and mp3_b64 not in json.dumps(blood_payloads),
        'queued_editor_chips_cleared_upstream': 'paste_1.txt' not in upstream['queued_plain'] and 'img one.png' not in upstream['queued_plain'] and 'sound.mp3' not in upstream['queued_plain'],
        'queued_editor_chips_cleared_blood': 'paste_1.txt' not in blood['queued_plain'] and 'img one.png' not in blood['queued_plain'] and 'sound.mp3' not in blood['queued_plain'],
        'fallback_transcript_text_chip_upstream': 'paste_1.txt' in upstream['fallback_plain'],
        'fallback_transcript_text_chip_blood': 'paste_1.txt' in blood['fallback_plain'],
        'fallback_transcript_binary_chips_upstream': 'img one.png' in upstream['fallback_plain'] and 'sound.mp3' in upstream['fallback_plain'],
        'fallback_transcript_binary_chips_blood': 'img one.png' in blood['fallback_plain'] and 'sound.mp3' in blood['fallback_plain'],
        'fallback_timer_continues_upstream': upstream['fallback_spinner_elapsed_seconds'] is not None and upstream['fallback_spinner_elapsed_seconds'] >= 2,
        'fallback_timer_continues_blood': blood['fallback_spinner_elapsed_seconds'] is not None and blood['fallback_spinner_elapsed_seconds'] >= 2,
    }
    reports = {}
    base.compare_exact_rows(comparisons, reports, 'queued_row', upstream['queued_rows'], blood['queued_rows'])
    base.compare_exact_rows(comparisons, reports, 'fallback_row', upstream['fallback_rows'], blood['fallback_rows'])
    base.compare_exact_rows(comparisons, reports, 'final_row', upstream['final_rows'], blood['final_rows'])
    artifact = {
        'date': '2027-01-01',
        'purpose': 'Prove that a queued user prompt carrying mixed text/image/audio attachments becomes its own subsequent fallback turn with all representable attachment content preserved when the first response finishes without another tool step, matching upstream lifecycle against exact upstream revision ' + UPSTREAM_SHA + '.',
        'method': 'Paired real tmux sessions at 80x30 with a deterministic loopback Anthropic SSE server. The first response streams a partial token and finishes without a tool call after the user creates an eleven-line text paste, an image attachment, and an audio attachment before queueing a prompt. The queued entry therefore cannot fold into the first turn and must become the second agent request. The second response is held at a partial token so the fallback transcript frame can be captured before completion. Captures compare canonical terminal cells plus SGR with dynamic placeholder/clock/duration phases normalized; decoded provider wires are compared after machine-path normalization.',
        'scope_limitations': ['Covers one visible non-empty user prompt with one text paste, one one-pixel PNG, and one small MP3 at 80x30 on the Anthropic wire. Multiple images/text pastes, OpenAI/Responses audio-capable wires, unsupported-model filtering, restart behavior, cancellation/queue-clear interleavings, per-session queue indexing, other sizes/themes, deterministic same-paste ordering, and pixel parity remain open.'],
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'upstream': {'first_wait_seconds': upstream['first_wait_seconds'], 'partial_wait_seconds': upstream['partial_wait_seconds'], 'done_wait_seconds': upstream['done_wait_seconds'], 'fallback_spinner_elapsed_seconds': upstream['fallback_spinner_elapsed_seconds'], 'payloads': up_payloads, 'image_entries': up_images},
        'blood': {'first_wait_seconds': blood['first_wait_seconds'], 'partial_wait_seconds': blood['partial_wait_seconds'], 'done_wait_seconds': blood['done_wait_seconds'], 'fallback_spinner_elapsed_seconds': blood['fallback_spinner_elapsed_seconds'], 'payloads': blood_payloads, 'image_entries': blood_images},
        'row_reports': reports,
        'comparisons': comparisons,
    }
    artifact['passed'] = all(comparisons.values())
    pathlib.Path('docs/ux/tui-midturn-user-mixed-fallback-proof-2027-01-01.json').write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'passed': artifact['passed'], 'failed': [k for k, v in comparisons.items() if not v], 'upstream_done_wait': upstream['done_wait_seconds'], 'blood_done_wait': blood['done_wait_seconds']}, sort_keys=True))
    return 0 if artifact['passed'] else 1

if __name__ == '__main__':
    sys.exit(main())

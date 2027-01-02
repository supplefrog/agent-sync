"""Archive eligibility and retry against disposable SQLite projections."""

from contextlib import closing, redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/archive-t3-codex-threads/scripts'))
import archive_codex as helper


def replies(*messages):
    return io.StringIO('\n'.join(map(json.dumps, ({'id': 0, 'result': {}}, *messages))))


@patch.object(helper.subprocess, 'Popen')
class ArchiveTests(unittest.TestCase):
    def test_stop_on_bad_transport_without_losing_prior_errors(self, start):
        ids = [str(UUID(int=i)) for i in range(1, 4)]
        server = start.return_value.__enter__.return_value
        for tail in ([], [{'id': 2, 'error': None}], [{'id': 2, 'error': {}}]):
            with self.subTest(tail=tail):
                server.reset_mock()
                server.stdout = replies({'id': 1, 'error': {'message': 'unavailable'}}, *tail)
                server.stdin.close.side_effect = BrokenPipeError()
                errors = helper.archive('codex', ids)
                self.assertEqual(errors[ids[0]], 'unavailable')
                self.assertIn('app-server', errors)
                self.assertEqual(server.stdin.write.call_count, 4)  # handshake plus two requests
                server.wait.assert_called_once()

    def test_only_resolved_unshared_matches_then_confirm_on_disk(self, start):
        with tempfile.TemporaryDirectory() as home:
            root = Path(home)
            t3, batch = root / 'host.db', root / 'ids.json'
            ids = ['ready', 'shared', 'weak', 'missing', 'open', 'done', 'deleted', 'absent', 'other-app']
            batch.write_text(json.dumps(ids + ['unknown']))
            ids.append('second')
            native = {k: str(UUID(int=i)) for i, k in enumerate(ids, 1)}
            with closing(sqlite3.connect(t3)) as db:
                db.executescript('''
                    CREATE TABLE orchestration_v2_projection_threads
                        (thread_id, archived_at, deleted_at, default_provider);
                    CREATE TABLE orchestration_v2_projection_provider_threads
                        (thread_id, provider_thread_id, driver, payload_json);
                ''')
                for name in ids + ['other']:
                    db.execute('INSERT INTO orchestration_v2_projection_threads VALUES (?, ?, ?, ?)',
                               (name, None if name in ('open', 'other') else 1,
                                1 if name == 'deleted' else None, 'other' if name == 'other-app' else 'codex'))
                    if name in ('absent', 'other-app'):
                        continue
                    ref = dict(nativeId=native['shared' if name == 'other' else name],
                               strength='weak' if name == 'weak' else 'strong')
                    db.execute('INSERT INTO orchestration_v2_projection_provider_threads VALUES (?, ?, ?, ?)',
                               (name, name, 'codex', json.dumps({'nativeThreadRef': ref})))
                db.commit()
            argv = ['archive_codex', str(batch), '--t3-db', str(t3)]
            with (closing(sqlite3.connect(root / 'state_5.sqlite')) as db, patch.object(sys, 'argv', argv),
                  patch.dict('os.environ', CODEX_HOME=home), redirect_stdout(io.StringIO())):
                db.execute('CREATE TABLE threads (id, archived)')
                db.executemany('INSERT INTO threads VALUES (?, ?)',
                               [(native[v], int(v == 'done')) for v in ids if v != 'missing'])
                db.commit()
                self.assertEqual(helper.main(), 0)
                argv.append('--apply')
                with (patch.dict('os.environ', CODEX_HOME=str(root / 'other')), redirect_stderr(io.StringIO()),
                      patch.object(sys, 'argv', argv + ['--codex-db', str(root / 'state_5.sqlite')]),
                      self.assertRaises(SystemExit)):
                    helper.main()
                start.assert_not_called()
                server = start.return_value.__enter__.return_value
                server.stdout = replies({'id': 1, 'result': {}})
                with redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(helper.main(), 1)
                calls = [json.loads(c.args[0]) for c in server.stdin.write.call_args_list]
                self.assertEqual([c['method'] for c in calls], ['initialize', 'initialized', 'thread/archive'])
                self.assertEqual(calls[-1]['params']['threadId'], native['ready'])
                state = json.loads(output.getvalue())
                self.assertEqual(set(state['errors']), {native['shared']})
                unresolved = {k for k, row in state['threads'].items() if row['unresolved']}
                self.assertEqual(unresolved, {'missing', 'weak', 'unknown', 'deleted', 'absent'})
                batch.write_text('["ready"]')
                server.stdout = replies({'id': 1, 'result': {}})
                self.assertEqual(helper.main(), 1)  # API success alone is not confirmation.

                def persist_first(line):
                    msg = json.loads(line)
                    if msg['method'] == 'thread/archive' and msg['id'] == 1:
                        db.execute('UPDATE threads SET archived=1 WHERE id=?', (msg['params']['threadId'],))
                        db.commit()

                server.stdin.write.side_effect = persist_first
                for partial in (True, False):
                    with self.subTest(partial=partial), redirect_stdout(io.StringIO()) as output:
                        db.execute('UPDATE threads SET archived=0 WHERE id=?', (native['ready'],))
                        db.commit()
                        batch.write_text(json.dumps(['ready', 'second'] if partial else ['ready']))
                        server.stdout = replies({'id': 1, 'method': 'ping'}, {'id': 1, 'result': {}})
                        self.assertEqual(helper.main(), int(partial))
                        state = json.loads(output.getvalue())
                        self.assertTrue(state['threads']['ready']['codex'][native['ready']])
                        if partial:
                            self.assertFalse(state['threads']['second']['codex'][native['second']])
                            self.assertIn('app-server', state['errors'])
                start.reset_mock()
                self.assertEqual(helper.main(), 0)
                start.assert_not_called()

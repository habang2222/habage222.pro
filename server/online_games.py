"""Invite and public game rooms with server-validated moves and seat ownership."""
import hashlib
import json
import re
import secrets
import shutil
import subprocess
import time
from pathlib import Path

from flask import abort, g, jsonify, request

GAMES_SCHEMA = """
CREATE TABLE IF NOT EXISTS game_rooms (
 code TEXT PRIMARY KEY, mode TEXT NOT NULL, size INTEGER NOT NULL, public INTEGER NOT NULL,
 host TEXT NOT NULL, guest TEXT, host_name TEXT NOT NULL, guest_name TEXT,
 version INTEGER NOT NULL DEFAULT 1, round_no INTEGER NOT NULL DEFAULT 1,
 updated INTEGER NOT NULL, position TEXT NOT NULL, history TEXT NOT NULL DEFAULT '[]',
 score_votes INTEGER NOT NULL DEFAULT 0, rematch_votes INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS game_rooms_lobby ON game_rooms(public,updated DESC);
CREATE INDEX IF NOT EXISTS game_rooms_cleanup ON game_rooms(updated);
CREATE TABLE IF NOT EXISTS game_results (
 code TEXT NOT NULL REFERENCES game_rooms(code) ON DELETE CASCADE,
 round_no INTEGER NOT NULL, winner INTEGER, reason TEXT NOT NULL, score TEXT,
 PRIMARY KEY(code,round_no)
);
"""

CODE_ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'
ROOM_CODE = re.compile(r'[' + CODE_ALPHABET + r']{8}\Z')
TOKEN = re.compile(r'[a-f0-9]{48}\Z')
ROOM_LIFE = 7 * 86400
MAX_HISTORY = 1500
MODES = {'gomoku': (15,), 'go': (9, 13, 19), 'chess': (8,), 'janggi': (9,)}


def evaluate(app, mode, size, history, action=None, side=None):
    """Run the shared rules with fixed paths and structured data on stdin."""
    directory = Path(__file__).resolve().parent
    bundled_node = directory / 'runtime' / 'node'
    node = str(bundled_node) if bundled_node.is_file() else shutil.which('node')
    if not node:
        abort(503)
    data = dict(mode=mode, size=size, history=history, action=action, side=side)
    try:
        output = subprocess.run(
            [node, '--max-old-space-size=96', str(directory / 'game-engine.mjs'), app.config['SITE_ROOT']],
            input=json.dumps(data), text=True, capture_output=True, check=True, timeout=4,
        )
        return json.loads(output.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        app.logger.error('Board rules process could not evaluate a room')
        abort(503)


def register_online_games(app, db, fail, payload, rate_limit, secure):
    cookie = '__Host-habang_games' if secure else 'habang_games'

    def client_id():
        token = request.cookies.get(cookie, '')
        return hashlib.sha256(token.encode()).hexdigest() if TOKEN.fullmatch(token) else None

    def player(row):
        identity = client_id()
        if identity and row['host'] == identity:
            return 0
        if identity and row['guest'] == identity:
            return 1
        return None

    def credited_side(seat, round_no):
        return seat if round_no % 2 else 1-seat

    def lookup(code):
        code = code.upper()
        if not ROOM_CODE.fullmatch(code):
            abort(404)
        row = db().execute('SELECT * FROM game_rooms WHERE code=? AND updated>=?',
                           (code, int(time.time()) - ROOM_LIFE)).fetchone()
        if row is None:
            abort(404)
        return row

    def describe(row):
        position = json.loads(row['position'])
        seat = player(row)
        totals = [0, 0, 0]
        for group in db().execute('SELECT winner,count(*) AS n FROM game_results WHERE code=? GROUP BY winner',
                                  (row['code'],)):
            totals[2 if group['winner'] is None else group['winner']] = group['n']
        results = [dict(result) for result in db().execute('''SELECT round_no,winner,reason,score
            FROM game_results WHERE code=? ORDER BY round_no DESC LIMIT 8''', (row['code'],))]
        return dict(code=row['code'], mode=row['mode'], size=row['size'], public=bool(row['public']),
                    ready=row['guest'] is not None, names=[row['host_name'], row['guest_name']],
                    version=row['version'], round=row['round_no'], seat=seat,
                    side=None if seat is None else credited_side(seat, row['round_no']),
                    scoreVotes=row['score_votes'], rematchVotes=row['rematch_votes'],
                    position=position, totals=totals, results=results)

    def display_name(default):
        return g.user['display_name'] if g.user else default

    @app.get('/api/games/lobby')
    def games_lobby():
        rooms = db().execute('''SELECT code,mode,size,host_name,guest,position
            FROM game_rooms WHERE public=1 AND updated>=?
            ORDER BY guest IS NOT NULL, updated DESC LIMIT 60''', (int(time.time()) - 12*3600,)).fetchall()
        public_rooms = [dict(code=row['code'], mode=row['mode'], size=row['size'], host=row['host_name'],
                             ready=row['guest'] is not None, finished=bool(json.loads(row['position'])['result']))
                        for row in rooms]
        response = jsonify(rooms=public_rooms)
        if client_id() is None:
            response.set_cookie(cookie, secrets.token_hex(24), max_age=30*86400, secure=secure,
                                httponly=True, samesite='Lax', path='/')
        return response

    @app.post('/api/games/rooms')
    def create_game_room():
        identity = client_id()
        if identity is None:
            return fail('게임 페이지를 새로고침한 뒤 다시 시도해 주세요.', 409)
        if not rate_limit('game-room-create', 20, 3600):
            return fail('방을 너무 자주 만들었습니다. 잠시 후 다시 시도해 주세요.', 429)
        data = payload()
        mode, size, public = data.get('mode'), data.get('size'), data.get('public')
        if (not isinstance(mode,str) or mode not in MODES or type(size) is not int
                or size not in MODES[mode] or type(public) is not bool):
            return fail('게임과 공개 여부를 선택해 주세요.')
        position = evaluate(app,mode,size,[])
        timestamp = int(time.time())
        connection = db()
        with connection:
            connection.execute('DELETE FROM game_rooms WHERE updated<?', (timestamp - ROOM_LIFE,))
            while True:
                code = ''.join(secrets.choice(CODE_ALPHABET) for _ in range(8))
                result = connection.execute('''INSERT OR IGNORE INTO game_rooms
                    (code,mode,size,public,host,host_name,updated,position) VALUES(?,?,?,?,?,?,?,?)''',
                    (code,mode,size,int(public),identity,display_name('방장'),timestamp,json.dumps(position)))
                if result.rowcount:
                    break
        return jsonify(describe(lookup(code))), 201

    @app.get('/api/games/rooms/<code>')
    def game_room(code):
        row = lookup(code)
        if request.args.get('since', type=int) == row['version']:
            return '', 204
        return jsonify(describe(row))

    @app.post('/api/games/rooms/<code>/join')
    def join_game_room(code):
        row = lookup(code)
        identity = client_id()
        if identity is None:
            return fail('게임 페이지를 새로고침한 뒤 다시 시도해 주세요.', 409)
        if player(row) is not None:
            return jsonify(describe(row))
        with db():
            changed = db().execute('''UPDATE game_rooms SET guest=?,guest_name=?,version=version+1,updated=?
                WHERE code=? AND guest IS NULL''',
                (identity,display_name('도전자'),int(time.time()),row['code'])).rowcount
        if not changed:
            return fail('두 자리가 모두 찼습니다. 관전할 수 있습니다.', 409)
        return jsonify(describe(lookup(row['code'])))

    @app.post('/api/games/rooms/<code>/action')
    def game_action(code):
        row = lookup(code)
        seat = player(row)
        if seat is None:
            return fail('대국 참가자만 조작할 수 있습니다.', 403)
        if row['guest'] is None:
            return fail('상대가 입장하면 대국을 시작합니다.', 409)
        data = payload()
        if type(data.get('version')) is not int or data['version'] != row['version']:
            return fail('대국이 갱신되었습니다. 다시 시도해 주세요.', 409)
        kind = data.get('kind')
        if kind not in ('move','pass','dead','approveScore','resume','resign','rematch'):
            return fail('지원하지 않는 대국 요청입니다.')
        if not rate_limit('game-action', 180, 60, client_id()):
            return fail('요청이 너무 많습니다. 잠시 후 다시 시도해 주세요.', 429)
        position = json.loads(row['position'])
        history = json.loads(row['history'])
        round_no, votes, rematch = row['round_no'], row['score_votes'], row['rematch_votes']
        side = credited_side(seat, round_no)
        was_finished = bool(position['result'])
        if kind == 'rematch':
            if not was_finished:
                return fail('대국이 끝난 뒤 다시 대국할 수 있습니다.', 409)
            rematch |= 1 << seat
            if rematch == 3:
                round_no += 1
                history, votes, rematch = [], 0, 0
                position = evaluate(app,row['mode'],row['size'],history)
        elif was_finished:
            return fail('이미 끝난 대국입니다.', 409)
        elif kind == 'resign':
            votes = 0
            position['result'] = dict(winner=1-side, reason='resign')
        else:
            if kind == 'approveScore':
                if not position['scoring']:
                    return fail('두 번 연속 통과한 뒤 계가할 수 있습니다.', 409)
                votes |= 1 << seat
            elif kind in ('dead','resume'):
                votes = 0
            if kind != 'approveScore' or votes == 3:
                if len(history) >= MAX_HISTORY:
                    position['result'] = dict(winner=None, reason='limit')
                else:
                    keys = ('x','y','toX','toY') if kind == 'move' else ('x','y') if kind == 'dead' else ()
                    event = {key:data[key] for key in keys if key in data}
                    if any(type(value) is not int or not 0 <= value < 19 for value in event.values()):
                        return fail('게임판 좌표를 확인해 주세요.')
                    if kind == 'move' and 'promotion' in data:
                        if data['promotion'] not in ('q','r','b','n'):
                            return fail('승격할 말을 선택해 주세요.')
                        event['promotion'] = data['promotion']
                    event['kind'] = 'score' if kind == 'approveScore' else kind
                    updated = evaluate(app,row['mode'],row['size'],history,event,side)
                    if updated.get('invalid'):
                        return fail('지금은 이 수를 둘 수 없습니다. 차례와 게임 규칙을 확인해 주세요.', 422)
                    position = updated
                    history.append(event | {'side':side})
        result = position['result']
        connection = db()
        with connection:
            changed = connection.execute('''UPDATE game_rooms SET version=version+1, updated=?,
                position=?,history=?,round_no=?,score_votes=?,rematch_votes=? WHERE code=? AND version=?''',
                (int(time.time()),json.dumps(position),json.dumps(history),round_no,votes,rematch,
                 row['code'],row['version'])).rowcount
            if not changed:
                return fail('대국이 갱신되었습니다. 다시 시도해 주세요.', 409)
            if result and not was_finished:
                winner = result['winner']
                if winner is not None:
                    winner = credited_side(winner, round_no)
                points = position['estimate']['points'] if result['reason'] == 'score' else None
                connection.execute('INSERT INTO game_results VALUES(?,?,?,?,?)',
                    (row['code'],round_no,winner,result['reason'],json.dumps(points) if points else None))
        return jsonify(describe(lookup(row['code'])))

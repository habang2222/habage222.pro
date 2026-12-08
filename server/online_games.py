"""Invite and public game rooms with server-validated moves and seat ownership."""
import hashlib
import json
import re
import secrets
import shutil
import subprocess
import threading
import time
from pathlib import Path

from flask import abort, g, jsonify, request
from flask_sock import Sock
from werkzeug.exceptions import NotFound

import room_variants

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
CREATE TABLE IF NOT EXISTS game_room_names (
 code TEXT PRIMARY KEY REFERENCES game_rooms(code) ON DELETE CASCADE, name TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS game_presence (
 code TEXT NOT NULL REFERENCES game_rooms(code) ON DELETE CASCADE,
 tab TEXT NOT NULL, identity TEXT NOT NULL, seen INTEGER NOT NULL,
 PRIMARY KEY(code,tab,identity)
);
CREATE INDEX IF NOT EXISTS game_presence_expiry ON game_presence(seen);
CREATE TABLE IF NOT EXISTS game_chat (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 code TEXT NOT NULL REFERENCES game_rooms(code) ON DELETE CASCADE,
 seat INTEGER NOT NULL, name TEXT NOT NULL, body TEXT NOT NULL, sent INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS game_chat_room ON game_chat(code,id DESC);
"""

CODE_ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'
ROOM_CODE = re.compile(r'[' + CODE_ALPHABET + r']{8}\Z')
TOKEN = re.compile(r'[a-f0-9]{48}\Z')
TAB = re.compile(r'[a-f0-9]{32}\Z')
PRESENCE_TTL = 60
MAX_HISTORY = 1500
MODES = {'gomoku': (15,), 'go': (9, 13, 19), 'chess': (8,), 'janggi': (9,)}
MODES.update({mode:(size,) for mode, size in room_variants.VARIANTS.items()})


def evaluate(app, mode, size, history, action=None, side=None, position=None):
    """Run the shared rules with fixed paths and structured data on stdin."""
    directory = Path(__file__).resolve().parent
    bundled_node = directory / 'runtime' / 'node'
    node = str(bundled_node) if bundled_node.is_file() else shutil.which('node')
    if not node:
        abort(503)
    snapshot = position if mode == 'go' and position and '_goKeys' in position else None
    data = dict(mode=mode, size=size, history=[] if snapshot else history, action=action, side=side,
                snapshot=snapshot)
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
    sockets = threading.BoundedSemaphore(3)
    next_prune = 0

    def sweep():
        nonlocal next_prune
        if time.monotonic() < next_prune:
            return
        next_prune = time.monotonic() + 10
        cutoff = int(time.time()) - PRESENCE_TTL
        with db():
            db().execute('DELETE FROM game_presence WHERE seen<=?', (cutoff,))
            db().execute('''DELETE FROM game_rooms WHERE updated<=?
                AND NOT EXISTS (SELECT 1 FROM game_presence p WHERE p.code=game_rooms.code)''', (cutoff,))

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
        row = db().execute('''SELECT r.*, n.name FROM game_rooms r
            LEFT JOIN game_room_names n USING(code) WHERE r.code=?
            AND (r.updated>? OR EXISTS (SELECT 1 FROM game_presence p WHERE p.code=r.code AND p.seen>?))''',
            (code, int(time.time()) - PRESENCE_TTL, int(time.time()) - PRESENCE_TTL)).fetchone()
        if row is None:
            abort(404)
        return row

    def describe(row):
        seat = player(row)
        side = None if seat is None else credited_side(seat, row['round_no'])
        position = json.loads(row['position'])
        if row['mode'] in room_variants.VARIANTS:
            position = room_variants.for_viewer(position, side)
        else:
            for key in ('_goKeys', '_goPasses'):
                position.pop(key, None)
        totals = [0, 0, 0]
        for group in db().execute('SELECT winner,count(*) AS n FROM game_results WHERE code=? GROUP BY winner',
                                  (row['code'],)):
            totals[2 if group['winner'] is None else group['winner']] = group['n']
        results = [dict(result) for result in db().execute('''SELECT round_no,winner,reason,score
            FROM game_results WHERE code=? ORDER BY round_no DESC LIMIT 8''', (row['code'],))]
        return dict(code=row['code'], name=row['name'] or row['host_name'] + '의 방',
                    mode=row['mode'], size=row['size'], public=bool(row['public']),
                    ready=row['guest'] is not None, names=[row['host_name'], row['guest_name']],
                    version=row['version'], round=row['round_no'], seat=seat,
                    side=side,
                    scoreVotes=row['score_votes'], rematchVotes=row['rematch_votes'],
                    position=position, totals=totals, results=results)

    def display_name(default):
        return g.user['display_name'] if g.user else default

    def tab_id(data):
        tab = data.get('tab')
        return tab if isinstance(tab, str) and TAB.fullmatch(tab) else client_id()

    def mark_present(connection, code, tab, identity, timestamp):
        connection.execute('''INSERT INTO game_presence(code,tab,identity,seen)
            VALUES(?,?,?,?) ON CONFLICT(code,tab,identity) DO UPDATE SET seen=excluded.seen''',
            (code, tab, identity, timestamp))
        connection.execute('''DELETE FROM game_presence WHERE code=? AND identity=? AND tab IN
            (SELECT tab FROM game_presence WHERE code=? AND identity=?
             ORDER BY seen DESC, tab=? DESC LIMIT -1 OFFSET 8)''', (code, identity, code, identity, tab))

    def fresh_position(mode, size):
        return room_variants.start(mode) if mode in room_variants.VARIANTS else evaluate(app,mode,size,[])

    def sync(code, cursor):
        cutoff = int(time.time()) - PRESENCE_TTL
        status = db().execute('''SELECT r.version,
            r.updated>? AS fresh,
            EXISTS (SELECT 1 FROM game_presence p WHERE p.code=r.code AND p.identity=r.host AND p.seen>?) AS host_online,
            EXISTS (SELECT 1 FROM game_presence p WHERE p.code=r.code AND p.identity=r.guest AND p.seen>?) AS guest_online,
            COALESCE((SELECT max(id) FROM game_chat c WHERE c.code=r.code),0) AS chat
            FROM game_rooms r WHERE code=?''', (cutoff, cutoff, cutoff, code)).fetchone()
        if status is None or not any(status[key] for key in ('fresh','host_online','guest_online')):
            return None, None
        online = status['host_online'] + 2*status['guest_online']
        revision = status['version'], status['chat'], online
        if revision == cursor:
            return revision, {}
        result = dict(version=revision[0], chatVersion=revision[1], online=online)
        if cursor[0] != revision[0]:
            try:
                result['room'] = describe(lookup(code))
            except NotFound:
                return None, None
        if cursor[1] != revision[1]:
            result['chat'] = [dict(row) for row in reversed(db().execute('''SELECT id,seat,name,body,sent
                FROM game_chat WHERE code=? ORDER BY id DESC LIMIT 60''', (code,)).fetchall())]
        return revision, result

    @app.get('/api/games/lobby')
    def games_lobby():
        sweep()
        cutoff = int(time.time()) - PRESENCE_TTL
        rooms = db().execute('''SELECT r.code,mode,size,host_name,guest,position,n.name
            FROM game_rooms r LEFT JOIN game_room_names n USING(code) WHERE public=1
            AND (updated>? OR EXISTS (SELECT 1 FROM game_presence p WHERE p.code=r.code AND p.seen>?))
            ORDER BY guest IS NOT NULL, updated DESC LIMIT 60''', (cutoff, cutoff)).fetchall()
        public_rooms = [dict(code=row['code'], name=row['name'] or row['host_name'] + '의 방',
                             mode=row['mode'], size=row['size'], host=row['host_name'],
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
        name = data.get('name', '')
        if not isinstance(name, str) or len(name.strip()) > 40 or any(ord(char) < 32 for char in name.strip()):
            return fail('방 이름은 한 줄로 40자까지 입력해 주세요.')
        host = display_name('방장')
        position = fresh_position(mode, size)
        sweep()
        timestamp = int(time.time())
        connection = db()
        with connection:
            while True:
                code = ''.join(secrets.choice(CODE_ALPHABET) for _ in range(8))
                result = connection.execute('''INSERT OR IGNORE INTO game_rooms
                    (code,mode,size,public,host,host_name,updated,position) VALUES(?,?,?,?,?,?,?,?)''',
                    (code,mode,size,int(public),identity,host,timestamp,json.dumps(position)))
                if result.rowcount:
                    break
            connection.execute('INSERT INTO game_room_names VALUES(?,?)', (code,name.strip() or host + '의 방'))
            mark_present(connection, code, tab_id(data), identity, timestamp)
        return jsonify(describe(lookup(code))), 201

    @app.get('/api/games/rooms/<code>')
    def game_room(code):
        row = lookup(code)
        if request.args.get('since', type=int) == row['version']:
            return '', 204
        return jsonify(describe(row))

    @app.get('/api/games/rooms/<code>/sync')
    def sync_game_room(code):
        if not ROOM_CODE.fullmatch(code):
            abort(404)
        cursor = tuple(request.args.get(key,-1,type=int) for key in ('since','chat','online'))
        _, update = sync(code, cursor)
        if update is None:
            abort(404)
        return jsonify(update) if update else ('', 204)

    @app.before_request
    def protect_game_handshake():
        if request.endpoint == 'game_stream' and (
                request.headers.get('Origin') != app.config['BASE_URL'] or client_id() is None):
            abort(403)

    @Sock(app).route('/api/games/rooms/<code>/live', endpoint='game_stream')
    def game_stream(ws, code):
        if not ROOM_CODE.fullmatch(code) or not sockets.acquire(blocking=False):
            ws.close(1013)
            return
        try:
            cursor = (-1,-1,-1)
            while ws.connected:
                cursor, update = sync(code, cursor)
                if update is None:
                    ws.send('{"closed":true}')
                    sweep()
                    break
                if update:
                    ws.send(json.dumps(update, ensure_ascii=False))
                # Every worker reads the same committed SQLite state. Keeping the
                # socket read-only leaves writes protected by the normal CSRF flow.
                if ws.receive(timeout=.18) is not None:
                    ws.close(1008)
                    break
        finally:
            sockets.release()

    @app.post('/api/games/rooms/<code>/presence')
    def game_presence(code):
        row = lookup(code)
        identity = client_id()
        if player(row) is None:
            return fail('대국 참가자만 입장 상태를 갱신할 수 있습니다.', 403)
        data = payload()
        tab = tab_id(data)
        connection = db()
        with connection:
            if data.get('leave') is True:
                connection.execute('DELETE FROM game_presence WHERE code=? AND tab=? AND identity=?',
                                   (row['code'],tab,identity))
                connection.execute('''DELETE FROM game_rooms WHERE code=? AND NOT EXISTS
                    (SELECT 1 FROM game_presence WHERE code=? AND seen>?)''',
                    (row['code'],row['code'],int(time.time())-PRESENCE_TTL))
            else:
                connection.execute('BEGIN IMMEDIATE')
                if not connection.execute('SELECT 1 FROM game_rooms WHERE code=?', (row['code'],)).fetchone():
                    abort(404)
                mark_present(connection, row['code'], tab, identity, int(time.time()))
        return '', 204

    @app.post('/api/games/rooms/<code>/chat')
    def game_chat(code):
        row = lookup(code)
        seat = player(row)
        if seat is None:
            return fail('참가자만 채팅을 보낼 수 있습니다.', 403)
        body = payload().get('body')
        if not isinstance(body, str) or not 1 <= len(body.strip()) <= 240:
            return fail('메시지는 1~240자로 입력해 주세요.')
        if not rate_limit('game-chat', 20, 30, client_id()):
            return fail('메시지를 너무 빠르게 보냈습니다. 잠시 뒤 다시 보내 주세요.', 429)
        connection = db()
        with connection:
            connection.execute('BEGIN IMMEDIATE')
            if not connection.execute('SELECT 1 FROM game_rooms WHERE code=?', (row['code'],)).fetchone():
                abort(404)
            connection.execute('INSERT INTO game_chat(code,seat,name,body,sent) VALUES(?,?,?,?,?)',
                               (row['code'],seat,row['host_name'] if seat == 0 else row['guest_name'],
                                body.strip(),int(time.time())))
            connection.execute('''DELETE FROM game_chat WHERE code=? AND id <
                (SELECT id FROM game_chat WHERE code=? ORDER BY id DESC LIMIT 1 OFFSET 59)''',
                (row['code'],row['code']))
        return '', 204

    @app.post('/api/games/rooms/<code>/join')
    def join_game_room(code):
        row = lookup(code)
        identity = client_id()
        if identity is None:
            return fail('게임 페이지를 새로고침한 뒤 다시 시도해 주세요.', 409)
        if player(row) is not None:
            return jsonify(describe(row))
        connection = db()
        with connection:
            timestamp = int(time.time())
            changed = connection.execute('''UPDATE game_rooms SET guest=?,guest_name=?,version=version+1,updated=?
                WHERE code=? AND guest IS NULL''',
                (identity,display_name('도전자'),timestamp,row['code'])).rowcount
            if changed:
                mark_present(connection, row['code'], tab_id(payload()), identity, timestamp)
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
        variant = row['mode'] in room_variants.VARIANTS
        if kind not in (('variant','resign','rematch') if variant else
                        ('move','pass','dead','approveScore','resume','resign','rematch')):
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
                position = fresh_position(row['mode'],row['size'])
        elif was_finished:
            return fail('이미 끝난 대국입니다.', 409)
        elif kind == 'resign':
            votes = 0
            position['result'] = dict(winner=1-side, reason='resign')
        elif variant:
            if not room_variants.apply(position, side, data):
                return fail('지금은 이 선택을 할 수 없습니다. 차례와 게임 규칙을 확인해 주세요.', 422)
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
                    updated = evaluate(app,row['mode'],row['size'],history,event,side,position)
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

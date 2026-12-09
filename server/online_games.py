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
from werkzeug.exceptions import Forbidden, NotFound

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
CREATE TABLE IF NOT EXISTS game_room_capacity (
 code TEXT PRIMARY KEY REFERENCES game_rooms(code) ON DELETE CASCADE,
 capacity INTEGER NOT NULL CHECK(capacity BETWEEN 2 AND 4)
);
CREATE TABLE IF NOT EXISTS game_extra_players (
 code TEXT NOT NULL REFERENCES game_rooms(code) ON DELETE CASCADE,
 seat INTEGER NOT NULL CHECK(seat IN (2,3)), identity TEXT NOT NULL, name TEXT NOT NULL,
 PRIMARY KEY(code,seat), UNIQUE(code,identity)
);
CREATE VIEW IF NOT EXISTS game_room_players AS
 SELECT code,0 AS seat,host AS identity,host_name AS name FROM game_rooms
 UNION ALL SELECT code,1,guest,guest_name FROM game_rooms WHERE guest IS NOT NULL
 UNION ALL SELECT code,seat,identity,name FROM game_extra_players;
CREATE TABLE IF NOT EXISTS game_player_accounts (
 code TEXT NOT NULL REFERENCES game_rooms(code) ON DELETE CASCADE,
 seat INTEGER NOT NULL, account TEXT NOT NULL, PRIMARY KEY(code,seat)
);
CREATE TABLE IF NOT EXISTS game_room_bans (
 code TEXT NOT NULL REFERENCES game_rooms(code) ON DELETE CASCADE,
 identity TEXT NOT NULL, account TEXT, PRIMARY KEY(code,identity)
);
CREATE TABLE IF NOT EXISTS game_result_rosters (
 code TEXT NOT NULL, round_no INTEGER NOT NULL, identities TEXT NOT NULL,
 PRIMARY KEY(code,round_no),
 FOREIGN KEY(code,round_no) REFERENCES game_results(code,round_no) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS game_flexible_rooms (
 code TEXT PRIMARY KEY REFERENCES game_rooms(code) ON DELETE CASCADE,
 round_seats TEXT
);
CREATE TABLE IF NOT EXISTS game_flexible_members (
 code TEXT NOT NULL REFERENCES game_rooms(code) ON DELETE CASCADE,
 seat INTEGER NOT NULL CHECK(seat BETWEEN 1 AND 7),
 identity TEXT NOT NULL, name TEXT NOT NULL, queued INTEGER NOT NULL,
 PRIMARY KEY(code,seat), UNIQUE(code,identity)
);
CREATE VIEW IF NOT EXISTS game_members AS
 SELECT code,seat,identity,name FROM game_room_players
 UNION ALL SELECT code,seat,identity,name FROM game_flexible_members;
"""

CODE_ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'
ROOM_CODE = re.compile(r'[' + CODE_ALPHABET + r']{8}\Z')
TOKEN = re.compile(r'[a-f0-9]{48}\Z')
TAB = re.compile(r'[a-f0-9]{32}\Z')
PRESENCE_TTL = 60
MAX_MEMBERS = 8
MAX_HISTORY = 1500
MODES = {'gomoku': (15,), 'go': (9, 13, 19), 'chess': (8,), 'janggi': (9,)}
MODES.update({mode:(size,) for mode, size in room_variants.VARIANTS.items()})
MODES['route-race'] = (room_variants.LEGACY_ROUTE_SIZE, room_variants.ROUTE_SIZE)
MAX_PLAYERS = {'gomoku':3, **dict.fromkeys(room_variants.VARIANTS,4)}


def evaluate(app, mode, size, history, action=None, side=None, position=None, capacity=2):
    """Run the shared rules with fixed paths and structured data on stdin."""
    directory = Path(__file__).resolve().parent
    bundled_node = directory / 'runtime' / 'node'
    node = str(bundled_node) if bundled_node.is_file() else shutil.which('node')
    if not node:
        abort(503)
    snapshot = position if mode == 'go' and position and '_goKeys' in position else None
    data = dict(mode=mode, size=size, history=[] if snapshot else history, action=action, side=side,
                snapshot=snapshot, capacity=capacity)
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
            prune_waiting()

    def client_id():
        token = request.cookies.get(cookie, '')
        return hashlib.sha256(token.encode()).hexdigest() if TOKEN.fullmatch(token) else None

    def roster(code):
        return {entry['seat']:entry for entry in db().execute(
            'SELECT seat,identity,name FROM game_members WHERE code=?', (code,))}

    def account_id():
        return g.user['id'] if g.user else None

    def is_banned(code):
        return db().execute('SELECT 1 FROM game_room_bans WHERE code=? AND (identity=? OR account=?)',
                            (code,client_id(),account_id())).fetchone() is not None

    def player(row, seats=None):
        identity = client_id()
        if identity:
            seats = roster(row['code']) if seats is None else seats
            return next((seat for seat, entry in seats.items() if entry['identity'] == identity),None)
        return None

    def side_for(seat, round_no, capacity):
        return (seat-round_no+1) % capacity

    def lookup(code):
        code = code.upper()
        if not ROOM_CODE.fullmatch(code):
            abort(404)
        row = db().execute('''SELECT r.*, n.name, COALESCE(l.capacity,2) AS capacity,
            f.code IS NOT NULL AS flexible, f.round_seats FROM game_rooms r
            LEFT JOIN game_room_names n USING(code) LEFT JOIN game_room_capacity l USING(code)
            LEFT JOIN game_flexible_rooms f USING(code) WHERE r.code=?
            AND (r.updated>? OR EXISTS (SELECT 1 FROM game_presence p WHERE p.code=r.code AND p.seen>?))''',
            (code, int(time.time()) - PRESENCE_TTL, int(time.time()) - PRESENCE_TTL)).fetchone()
        if row is None:
            abort(404)
        if is_banned(row['code']):
            abort(403)
        return row

    def describe(row):
        seats = roster(row['code'])
        capacity = row['capacity']
        limit = member_limit(row)
        playing = active_seats(row,seats)
        seat = player(row, seats)
        side = playing.index(seat) if seat in playing else None
        position = json.loads(row['position'])
        if row['mode'] in room_variants.VARIANTS:
            position = room_variants.for_viewer(position, side)
        else:
            for key in ('_goKeys', '_goPasses'):
                position.pop(key, None)
        totals, losses, draws = [0]*limit, [0]*limit, 0
        current_identities = {entry['identity']:seat_no for seat_no,entry in seats.items()}
        for result in db().execute('''SELECT winner, identities FROM game_results
                LEFT JOIN game_result_rosters USING(code,round_no) WHERE code=?''',(row['code'],)):
            if result['winner'] is None:
                draws += 1
                continue
            played = json.loads(result['identities']) if result['identities'] else identity_list(seats,capacity)
            for seat_no, identity in enumerate(played):
                if identity in current_identities:
                    current = current_identities[identity]
                    if seat_no == result['winner']:
                        totals[current] += 1
                    else:
                        losses[current] += 1
        results = [dict(result) for result in db().execute('''SELECT round_no,winner,reason,score
            FROM game_results WHERE code=? ORDER BY round_no DESC LIMIT 8''', (row['code'],))]
        return dict(code=row['code'], name=row['name'] or row['host_name'] + '의 방',
                    mode=row['mode'], size=row['size'], public=bool(row['public']),
                    ready=bool(playing), count=len(seats), capacity=capacity, flexible=bool(row['flexible']),
                    playSeats=playing, canJoin=bool(free_seats(row,seats)),
                    names=[seats[index]['name'] if index in seats else None for index in range(limit)],
                    version=row['version'], round=row['round_no'], seat=seat,
                    side=side,
                    scoreVotes=row['score_votes'], rematchVotes=row['rematch_votes'],
                    position=position, totals=totals+[draws], losses=losses, results=results)

    def identity_list(seats, capacity):
        return [seats[index]['identity'] if index in seats else None for index in range(capacity)]

    def member_limit(row):
        return MAX_MEMBERS if row['flexible'] else row['capacity']

    def active_seats(row, seats):
        if row['flexible']:
            return json.loads(row['round_seats']) if row['round_seats'] else []
        if len(seats) != row['capacity']:
            return []
        return sorted(seats,key=lambda seat:side_for(seat,row['round_no'],row['capacity']))

    def free_seats(row, seats):
        occupied = set(seats) | set(active_seats(row,seats))
        return [seat for seat in range(1,member_limit(row)) if seat not in occupied]

    def prune_waiting(code=None):
        cutoff = int(time.time()) - PRESENCE_TTL
        expired = db().execute('''DELETE FROM game_flexible_members AS s
            WHERE (? IS NULL OR s.code=?) AND NOT EXISTS (
                SELECT 1 FROM game_flexible_rooms f, json_each(f.round_seats) AS active
                WHERE f.code=s.code AND active.value=s.seat)
            AND NOT EXISTS (SELECT 1 FROM game_presence p WHERE p.code=s.code AND p.identity=s.identity AND p.seen>?)
            RETURNING code,seat''',(code,code,cutoff)).fetchall()
        if expired:
            db().executemany('DELETE FROM game_player_accounts WHERE code=? AND seat=?',expired)
            db().executemany('UPDATE game_rooms SET version=version+1 WHERE code=?',
                             [(code,) for code in {entry['code'] for entry in expired}])

    def remember_account(connection, code, seat):
        account = account_id()
        if account:
            connection.execute('INSERT OR IGNORE INTO game_player_accounts VALUES(?,?,?)',
                               (code,seat,account))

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

    def fresh_position(mode, size, capacity):
        return (room_variants.start(mode,capacity,size) if mode in room_variants.VARIANTS
                else evaluate(app,mode,size,[],capacity=capacity))

    def sync(code, cursor):
        cutoff = int(time.time()) - PRESENCE_TTL
        status = db().execute('''SELECT r.version,
            r.updated>? AS fresh,
            COALESCE((SELECT SUM(1 << s.seat) FROM game_members s WHERE s.code=r.code
              AND EXISTS (SELECT 1 FROM game_presence p WHERE p.code=r.code AND p.identity=s.identity AND p.seen>?)),0) AS online,
            COALESCE((SELECT max(id) FROM game_chat c WHERE c.code=r.code),0) AS chat
            FROM game_rooms r WHERE code=?''', (cutoff, cutoff, code)).fetchone()
        if status is None or not (status['fresh'] or status['online']):
            return None, None
        if is_banned(code):
            return None, dict(banned=True)
        revision = status['version'], status['chat'], status['online']
        if revision == cursor:
            return revision, {}
        result = dict(version=revision[0], chatVersion=revision[1], online=revision[2])
        if cursor[0] != revision[0]:
            try:
                result['room'] = describe(lookup(code))
            except NotFound:
                return None, None
            except Forbidden:
                return None, dict(banned=True)
        if cursor[1] != revision[1]:
            result['chat'] = [dict(row) for row in reversed(db().execute('''SELECT id,seat,name,body,sent
                FROM game_chat WHERE code=? ORDER BY id DESC LIMIT 60''', (code,)).fetchall())]
        return revision, result

    @app.get('/api/games/lobby')
    def games_lobby():
        sweep()
        cutoff = int(time.time()) - PRESENCE_TTL
        rooms = db().execute('''SELECT r.code,mode,size,host_name,position,n.name,
            COALESCE(l.capacity,2) AS capacity, f.code IS NOT NULL AS flexible, f.round_seats,
            (SELECT count(*) FROM game_members s WHERE s.code=r.code) AS count
            FROM game_rooms r LEFT JOIN game_room_names n USING(code)
            LEFT JOIN game_room_capacity l USING(code) LEFT JOIN game_flexible_rooms f USING(code) WHERE public=1
            AND (updated>? OR EXISTS (SELECT 1 FROM game_presence p WHERE p.code=r.code AND p.seen>?))
            AND NOT EXISTS (SELECT 1 FROM game_room_bans b WHERE b.code=r.code AND (b.identity=? OR b.account=?))
            ORDER BY count=capacity, updated DESC LIMIT 60''', (cutoff,cutoff,client_id(),account_id())).fetchall()
        public_rooms = [dict(code=row['code'], name=row['name'] or row['host_name'] + '의 방',
                             mode=row['mode'], size=row['size'], host=row['host_name'],
                             ready=bool(row['round_seats']) if row['flexible'] else row['count'] == row['capacity'],
                             count=row['count'], capacity=row['capacity'], flexible=bool(row['flexible']),
                             canJoin=row['count'] < member_limit(row),
                             finished=bool(json.loads(row['position'])['result']))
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
        flexible = 'capacity' not in data
        capacity = MAX_PLAYERS.get(mode,2) if flexible else data['capacity']
        if type(capacity) is not int or not 2 <= capacity <= MAX_PLAYERS.get(mode,2):
            return fail('이 게임에서 선택할 수 있는 참가 인원을 확인해 주세요.')
        name = data.get('name', '')
        if not isinstance(name, str) or len(name.strip()) > 40 or any(ord(char) < 32 for char in name.strip()):
            return fail('방 이름은 한 줄로 40자까지 입력해 주세요.')
        host = display_name('방장')
        position = fresh_position(mode,size,2 if flexible else capacity)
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
            connection.execute('INSERT INTO game_room_capacity VALUES(?,?)', (code,capacity))
            if flexible:
                connection.execute('INSERT INTO game_flexible_rooms(code) VALUES(?)',(code,))
            remember_account(connection, code, 0)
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
                    if update.get('banned'):
                        break
                # Every worker reads the same committed SQLite state. Keeping the
                # socket read-only leaves writes protected by the normal CSRF flow.
                if ws.receive(timeout=.18) is not None:
                    ws.close(1008)
                    break
        finally:
            sockets.release()

    @app.post('/api/games/rooms/<code>/presence')
    def game_presence(code):
        identity = client_id()
        data = payload()
        tab = tab_id(data)
        connection = db()
        with connection:
            connection.execute('BEGIN IMMEDIATE')
            row = lookup(code)
            seat = player(row)
            if seat is None:
                return fail('대국 참가자만 입장 상태를 갱신할 수 있습니다.', 403)
            if data.get('leave') is True:
                connection.execute('DELETE FROM game_presence WHERE code=? AND tab=? AND identity=?',
                                   (row['code'],tab,identity))
                if row['flexible']:
                    prune_waiting(row['code'])
                connection.execute('''DELETE FROM game_rooms WHERE code=? AND NOT EXISTS
                    (SELECT 1 FROM game_presence WHERE code=? AND seen>?)''',
                    (row['code'],row['code'],int(time.time())-PRESENCE_TTL))
            else:
                remember_account(connection, row['code'], seat)
                mark_present(connection, row['code'], tab, identity, int(time.time()))
        return '', 204

    @app.post('/api/games/rooms/<code>/chat')
    def game_chat(code):
        row = lookup(code)
        if player(row) is None:
            return fail('참가자만 채팅을 보낼 수 있습니다.', 403)
        body = payload().get('body')
        if not isinstance(body, str) or not 1 <= len(body.strip()) <= 240:
            return fail('메시지는 1~240자로 입력해 주세요.')
        if not rate_limit('game-chat', 20, 30, client_id()):
            return fail('메시지를 너무 빠르게 보냈습니다. 잠시 뒤 다시 보내 주세요.', 429)
        connection = db()
        with connection:
            connection.execute('BEGIN IMMEDIATE')
            row = lookup(code)
            seats = roster(row['code'])
            seat = player(row,seats)
            if seat is None:
                return fail('참가자만 채팅을 보낼 수 있습니다.', 403)
            connection.execute('INSERT INTO game_chat(code,seat,name,body,sent) VALUES(?,?,?,?,?)',
                               (row['code'],seat,seats[seat]['name'],body.strip(),int(time.time())))
            connection.execute('''DELETE FROM game_chat WHERE code=? AND id <
                (SELECT id FROM game_chat WHERE code=? ORDER BY id DESC LIMIT 1 OFFSET 59)''',
                (row['code'],row['code']))
        return '', 204

    @app.post('/api/games/rooms/<code>/join')
    def join_game_room(code):
        identity = client_id()
        if identity is None:
            return fail('게임 페이지를 새로고침한 뒤 다시 시도해 주세요.', 409)
        data = payload()
        connection = db()
        with connection:
            connection.execute('BEGIN IMMEDIATE')
            row = lookup(code)
            seats = roster(row['code'])
            seat = player(row,seats)
            timestamp = int(time.time())
            if seat is None:
                if row['flexible']:
                    prune_waiting(row['code'])
                    seats = roster(row['code'])
                free = free_seats(row,seats)
                if not free:
                    return fail('참가 대기 자리가 모두 찼습니다. 관전할 수 있습니다.', 409)
                seat = free[0]
                name = display_name('도전자' if not row['flexible'] and row['capacity'] == 2 else f'참가자 {seat+1}')
                if row['flexible']:
                    connection.execute('INSERT INTO game_flexible_members VALUES(?,?,?,?,?)',
                                       (row['code'],seat,identity,name,time.time_ns()))
                elif seat == 1:
                    connection.execute('UPDATE game_rooms SET guest=?,guest_name=? WHERE code=?',
                                       (identity,name,row['code']))
                else:
                    connection.execute('INSERT INTO game_extra_players VALUES(?,?,?,?)',
                                       (row['code'],seat,identity,name))
                connection.execute('UPDATE game_rooms SET version=version+1,updated=? WHERE code=?',
                                   (timestamp,row['code']))
            remember_account(connection, row['code'], seat)
            mark_present(connection, row['code'], tab_id(data), identity, timestamp)
        return jsonify(describe(lookup(row['code'])))

    def next_players(row):
        waiting = db().execute('''SELECT s.seat FROM game_flexible_members s WHERE s.code=?
           AND EXISTS (SELECT 1 FROM game_presence p WHERE p.code=s.code AND p.identity=s.identity AND p.seen>?)
           ORDER BY EXISTS (SELECT 1 FROM json_each(?) WHERE value=s.seat),s.queued,s.seat LIMIT ?''',
           (row['code'],int(time.time())-PRESENCE_TTL,row['round_seats'],row['capacity']-1))
        return [0]+[entry['seat'] for entry in waiting]

    @app.post('/api/games/rooms/<code>/start')
    def start_game_round(code):
        row = lookup(code)
        if player(row) != 0:
            return fail('방장만 게임을 시작할 수 있습니다.',403)
        if not row['flexible']:
            return fail('이 방은 정원이 차면 시작합니다.',409)
        if row['round_seats'] and not json.loads(row['position'])['result']:
            return fail('이미 게임을 진행 중입니다.',409)
        data = payload()
        if type(data.get('version')) is not int or data['version'] != row['version']:
            return fail('참가자가 바뀌었습니다. 다시 시도해 주세요.',409)
        participants = next_players(row)
        if len(participants) < 2:
            return fail('접속 중인 참가자가 두 명 이상 있어야 시작할 수 있습니다.',409)
        position = fresh_position(row['mode'],row['size'],len(participants))
        round_no = row['round_no'] + int(bool(row['round_seats']))
        rotation = (round_no-1) % len(participants)
        order = sorted(participants)
        playing = order[rotation:]+order[:rotation]
        connection = db()
        with connection:
            connection.execute('BEGIN IMMEDIATE')
            current = lookup(row['code'])
            if current['version'] != row['version'] or next_players(current) != participants:
                return fail('참가자가 바뀌었습니다. 다시 시도해 주세요.',409)
            connection.execute('UPDATE game_flexible_rooms SET round_seats=? WHERE code=?',
                               (json.dumps(playing),row['code']))
            # Players who waited through the last round keep their place ahead
            # of those selected for the new one.
            timestamp = time.time_ns()
            connection.executemany('UPDATE game_flexible_members SET queued=? WHERE code=? AND seat=?',
                                   [(timestamp+index,row['code'],seat) for index,seat in enumerate(participants[1:])])
            connection.execute('''UPDATE game_rooms SET position=?,history='[]',round_no=?,score_votes=0,
                rematch_votes=0,version=version+1,updated=? WHERE code=?''',
                (json.dumps(position),round_no,int(time.time()),row['code']))
            mark_present(connection,row['code'],tab_id(data),client_id(),int(time.time()))
        return jsonify(describe(lookup(row['code'])))

    @app.post('/api/games/rooms/<code>/ban')
    def ban_game_player(code):
        row = lookup(code)
        if player(row) != 0:
            return fail('방장만 참가자를 차단할 수 있습니다.', 403)
        data = payload()
        seat = data.get('seat')
        if type(seat) is not int or not 1 <= seat < member_limit(row):
            return fail('차단할 참가자를 선택해 주세요.')
        if type(data.get('version')) is not int or data['version'] != row['version']:
            return fail('방이 갱신됐습니다. 참가자를 확인한 뒤 다시 시도해 주세요.', 409)
        connection = db()
        # Prepare a clean board outside the write transaction. The version check
        # below ensures the confirmed seat and current round have not changed.
        playing = active_seats(row,roster(row['code']))
        reset = fresh_position(row['mode'],row['size'],2 if row['flexible'] else row['capacity']) if seat in playing else None
        with connection:
            connection.execute('BEGIN IMMEDIATE')
            row = lookup(code)
            if data['version'] != row['version']:
                return fail('방이 갱신됐습니다. 참가자를 확인한 뒤 다시 시도해 주세요.', 409)
            seats = roster(row['code'])
            if seat not in seats:
                return fail('이미 비어 있는 자리입니다.', 409)
            account = connection.execute('''SELECT account FROM game_player_accounts a WHERE code=? AND seat=?
                AND NOT EXISTS (SELECT 1 FROM game_player_accounts b
                                WHERE b.code=a.code AND b.account=a.account AND b.seat<>a.seat)''',
                (row['code'],seat)).fetchone()
            identity = seats[seat]['identity']
            connection.execute('INSERT OR IGNORE INTO game_room_bans VALUES(?,?,?)',
                               (row['code'],identity,account['account'] if account else None))
            connection.execute('''INSERT OR IGNORE INTO game_result_rosters
                SELECT code,round_no,? FROM game_results WHERE code=?''',
                (json.dumps(identity_list(seats,row['capacity'])),row['code']))
            connection.execute('DELETE FROM game_presence WHERE code=? AND identity=?',(row['code'],identity))
            connection.execute('DELETE FROM game_player_accounts WHERE code=? AND seat=?',(row['code'],seat))
            if row['flexible']:
                connection.execute('DELETE FROM game_flexible_members WHERE code=? AND seat=?',(row['code'],seat))
                if reset:
                    connection.execute('UPDATE game_flexible_rooms SET round_seats=NULL WHERE code=?',(row['code'],))
            elif seat == 1:
                connection.execute('UPDATE game_rooms SET guest=NULL,guest_name=NULL WHERE code=?',(row['code'],))
            else:
                connection.execute('DELETE FROM game_extra_players WHERE code=? AND seat=?',(row['code'],seat))
            if reset:
                connection.execute('''UPDATE game_rooms SET position=?,history='[]',round_no=round_no+1,
                    score_votes=0,rematch_votes=0 WHERE code=?''',(json.dumps(reset),row['code']))
            connection.execute('UPDATE game_rooms SET version=version+1,updated=? WHERE code=?',
                               (int(time.time()),row['code']))
        return jsonify(describe(lookup(row['code'])))

    @app.post('/api/games/rooms/<code>/action')
    def game_action(code):
        row = lookup(code)
        seats = roster(row['code'])
        playing = active_seats(row,seats)
        capacity = len(playing)
        seat = player(row,seats)
        if seat is None:
            return fail('대국 참가자만 조작할 수 있습니다.', 403)
        if not playing:
            return fail('대국이 아직 시작되지 않았습니다.',409)
        if seat not in playing:
            return fail('이번 판은 관전하고 다음 판부터 참가할 수 있습니다.',403)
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
        side = playing.index(seat)
        was_finished = bool(position['result'])
        if kind == 'rematch':
            if row['flexible']:
                return fail('방장이 다음 판을 시작할 수 있습니다.',409)
            if not was_finished:
                return fail('대국이 끝난 뒤 다시 대국할 수 있습니다.', 409)
            rematch |= 1 << seat
            if rematch == (1 << capacity)-1:
                round_no += 1
                history, votes, rematch = [], 0, 0
                position = fresh_position(row['mode'],row['size'],capacity)
        elif was_finished:
            return fail('이미 끝난 대국입니다.', 409)
        elif side in position.get('out',[]):
            return fail('이번 경기를 이미 기권했습니다.', 409)
        elif kind == 'resign':
            votes = 0
            if variant:
                room_variants.resign(position,side)
            elif capacity == 2:
                position['result'] = dict(winner=1-side, reason='resign')
            else:
                event = dict(kind='resign')
                position = evaluate(app,row['mode'],row['size'],history,event,side,capacity=capacity)
                history.append(event | {'side':side})
        elif variant:
            if not room_variants.apply(position, side, data):
                if row['mode'] == 'route-race' and data.get('play') == 'wall':
                    return fail('장벽을 겹치거나 교차해 놓을 수 없고, 모든 참가자의 도착 경로가 남아야 합니다.',422)
                if row['mode'] == 'number-meld' and data.get('play') == 'layout':
                    return fail('테이블 타일을 모두 유효한 조합에 넣고 손패를 하나 이상 내려놓아 주세요. 첫 등록은 24점 이상이어야 합니다.',422)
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
                    updated = evaluate(app,row['mode'],row['size'],history,event,side,position,capacity)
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
                    winner = playing[winner]
                points = position['estimate']['points'] if result['reason'] == 'score' else None
                connection.execute('INSERT INTO game_results VALUES(?,?,?,?,?)',
                    (row['code'],round_no,winner,result['reason'],json.dumps(points) if points else None))
                connection.execute('INSERT INTO game_result_rosters VALUES(?,?,?)',
                    (row['code'],round_no,json.dumps(identity_list(
                        {seat_no:seats[seat_no] for seat_no in playing},member_limit(row)))))
        return jsonify(describe(lookup(row['code'])))

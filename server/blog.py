"""Member posts and streamed attachments stored alongside the site database."""
import errno
import hashlib
import hmac
import os
import re
import secrets
import time
import unicodedata
from contextlib import ExitStack
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile, ZipInfo

from flask import Response, abort, g, jsonify, request, send_file

BLOG_SCHEMA = """
CREATE TABLE IF NOT EXISTS blog_posts (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 author_id TEXT NOT NULL REFERENCES users(id),
 title TEXT NOT NULL, body TEXT NOT NULL,
 created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL,
 revision INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS blog_files (
 id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES users(id),
 post_id INTEGER REFERENCES blog_posts(id),
 name TEXT NOT NULL, size INTEGER NOT NULL, received INTEGER NOT NULL DEFAULT 0,
 touched_at INTEGER NOT NULL, discarded INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS blog_files_post ON blog_files(post_id);
CREATE INDEX IF NOT EXISTS blog_files_cleanup ON blog_files(post_id, touched_at);
CREATE TABLE IF NOT EXISTS blog_view_totals (
 post_id INTEGER PRIMARY KEY REFERENCES blog_posts(id) ON DELETE CASCADE,
 views INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS blog_view_marks (
 day INTEGER NOT NULL, post_id INTEGER NOT NULL REFERENCES blog_posts(id) ON DELETE CASCADE,
 viewer TEXT NOT NULL, PRIMARY KEY(day, post_id, viewer)
);
CREATE INDEX IF NOT EXISTS blog_view_marks_post ON blog_view_marks(post_id);
"""

CHUNK_SIZE = 4 * 1024 * 1024
STAGING_TTL = 24 * 60 * 60
UPLOAD_ID = re.compile(r'[0-9a-f]{32}\Z')
ZIP_BLOCK_SIZE = 1024 * 1024
WINDOWS_DEVICE = re.compile(r'(?i)(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])')


def zip_names(names):
    """Preserve ordinary names, avoiding collisions and special paths on extraction."""
    used = set()
    for name in names:
        safe = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', '_', name).strip(' .') or 'file'
        first = safe.split('.', 1)[0].rstrip()
        if WINDOWS_DEVICE.fullmatch(first):
            safe = '_' + safe
        stem, ext = os.path.splitext(safe)
        ext = ext.encode('utf-8')[:40].decode('utf-8', 'ignore')
        stem = stem.encode('utf-8')[:190].decode('utf-8', 'ignore').rstrip(' .') or 'file'
        candidate = stem + ext
        number = 2
        while unicodedata.normalize('NFC', candidate).casefold() in used:
            candidate = f'{stem} ({number}){ext}'
            number += 1
        used.add(unicodedata.normalize('NFC', candidate).casefold())
        yield candidate


class ZipBuffer:
    """Unseekable sink for one piece of a streamed ZIP at a time."""

    def __init__(self):
        self.data = bytearray()

    def write(self, data):
        self.data.extend(data)
        return len(data)

    def flush(self):
        pass

    def drain(self):
        chunk = bytes(self.data)
        self.data.clear()
        return chunk


def stream_archive(entries):
    buffer = ZipBuffer()
    with ZipFile(buffer, 'w', compression=ZIP_STORED, allowZip64=True) as archive:
        for name, size, source in entries:
            info = ZipInfo(name)
            info.file_size = size
            with archive.open(info, 'w', force_zip64=size >= 2**31-1) as entry:
                while data := source.read(ZIP_BLOCK_SIZE):
                    entry.write(data)
                    yield buffer.drain()
            yield buffer.drain()
    yield buffer.drain()


def register_blog(app, db, fail, payload, require_user, require_verified_user, admins):
    storage = Path(app.config['DATABASE']).resolve().parent / 'blog-files'
    storage.mkdir(mode=0o700, exist_ok=True)

    def now():
        return int(time.time())

    def can_edit(author_id):
        return bool(g.user and (g.user['id'] == author_id or g.user['id'] in admins))

    def collect():
        """Only unlinked rows are eligible. Serialize with publish and append."""
        connection = db()
        with connection:
            connection.execute('BEGIN IMMEDIATE')
            rows = connection.execute('''SELECT id FROM blog_files WHERE post_id IS NULL
                AND (discarded=1 OR touched_at<?) LIMIT 64''', (now() - STAGING_TTL,)).fetchall()
            for row in rows:
                try:
                    (storage / row['id']).unlink(missing_ok=True)
                except OSError:
                    app.logger.warning('Could not reclaim an unlinked blog attachment')
                    continue
                connection.execute('DELETE FROM blog_files WHERE id=?', (row['id'],))

    def staged(upload_id):
        row = db().execute('''SELECT * FROM blog_files WHERE id=? AND owner_id=?
            AND post_id IS NULL AND discarded=0 AND touched_at>=?''',
            (upload_id, g.user['id'], now() - STAGING_TTL)).fetchone()
        if not row:
            abort(404)
        return row

    def post(post_id):
        if not 0 < post_id < 2**63:
            abort(404)
        row = db().execute('''SELECT p.*, u.display_name AS author, COALESCE(v.views,0) AS views
            FROM blog_posts p JOIN users u ON u.id=p.author_id
            LEFT JOIN blog_view_totals v ON v.post_id=p.id WHERE p.id=?''', (post_id,)).fetchone()
        if row is None:
            abort(404)
        return row

    def post_summary(row):
        return dict(id=row['id'], title=row['title'], author=row['author'],
                    created=row['created_at'], updated=row['updated_at'], views=row['views'])

    def post_files(post_id):
        return db().execute('SELECT id,name,size FROM blog_files WHERE post_id=? ORDER BY rowid',
                            (post_id,)).fetchall()

    @app.get('/api/blog/posts')
    def blog_posts():
        before = request.args.get('before', default=2**63-1, type=int)
        rows = db().execute('''SELECT p.id, p.title, p.created_at, p.updated_at,
                substr(p.body,1,180) AS excerpt, u.display_name AS author, COALESCE(v.views,0) AS views,
                (SELECT count(*) FROM blog_files f WHERE f.post_id=p.id) AS files
            FROM blog_posts p JOIN users u ON u.id=p.author_id
            LEFT JOIN blog_view_totals v ON v.post_id=p.id WHERE p.id<?
            ORDER BY p.id DESC LIMIT 21''', (max(0, min(before, 2**63-1)),)).fetchall()
        return jsonify(posts=[post_summary(row) | dict(excerpt=row['excerpt'], files=row['files'])
                              for row in rows[:20]],
                       next=rows[19]['id'] if len(rows) > 20 else None)

    @app.get('/api/blog/posts/<int:post_id>')
    def blog_post(post_id):
        row = post(post_id)
        files = post_files(row['id'])
        return jsonify(post_summary(row) | dict(body=row['body'], revision=row['revision'],
                       mayEdit=can_edit(row['author_id']), files=[dict(item) for item in files]))

    @app.post('/api/blog/posts/<int:post_id>/view')
    def record_blog_view(post_id):
        day = now() // 86400
        identity = 'user:' + g.user['id'] if g.user else 'guest:' + g.token
        viewer = hmac.new(app.config['SECRET_KEY'].encode(), f'blog-view:{day}:{identity}'.encode(),
                          hashlib.sha256).hexdigest()
        connection = db()
        with connection:
            connection.execute('BEGIN IMMEDIATE')
            row = post(post_id)
            added = connection.execute('INSERT OR IGNORE INTO blog_view_marks VALUES(?,?,?)',
                                       (day, post_id, viewer)).rowcount
            if not added:
                return jsonify(views=row['views'])
            connection.execute('DELETE FROM blog_view_marks WHERE day<?', (day-1,))
            views = connection.execute('''INSERT INTO blog_view_totals VALUES(?,1)
                ON CONFLICT(post_id) DO UPDATE SET views=views+1 RETURNING views''',
                (post_id,)).fetchone()['views']
        return jsonify(views=views)

    @app.get('/api/blog/posts/<int:post_id>/files')
    def blog_attachment_list(post_id):
        row = post(post_id)
        return jsonify(files=[dict(file) for file in post_files(row['id'])])

    @app.get('/api/blog/posts/<int:post_id>/files.zip')
    def download_blog_archive(post_id):
        require_verified_user()
        row = post(post_id)
        files = post_files(row['id'])
        if not files:
            abort(404)
        headers = {'Content-Disposition': f'attachment; filename="blog-{post_id}-attachments.zip"'}
        if request.method == 'HEAD':
            return Response(mimetype='application/zip', headers=headers)
        opened = ExitStack()
        entries = []
        try:
            names = zip_names(file['name'] for file in files)
            for file, name in zip(files, names):
                handle = opened.enter_context((storage / file['id']).open('rb'))
                if os.fstat(handle.fileno()).st_size != file['size']:
                    raise FileNotFoundError('Attachment differs from its stored size')
                entries.append((name, file['size'], handle))
        except FileNotFoundError:
            opened.close()
            return fail('첨부 파일이 변경됐습니다. 목록을 새로고침해 주세요.', 404)
        except OSError:
            opened.close()
            return fail('지금은 파일을 묶을 수 없습니다. 잠시 후 다시 시도해 주세요.', 503)
        response = Response(stream_archive(entries), mimetype='application/zip', headers=headers)
        response.call_on_close(opened.close)
        return response

    @app.post('/api/blog/uploads')
    def begin_blog_upload():
        require_user()
        data = payload()
        name = data.get('name')
        size = data.get('size')
        if (not isinstance(name, str) or not 1 <= len(name) <= 255 or not name.strip()
                or any(ord(char) < 32 or ord(char) == 127 or 0xD800 <= ord(char) <= 0xDFFF
                       for char in name)
                or '/' in name or '\\' in name or name in ('.', '..')):
            return fail('파일 이름을 확인해 주세요.')
        if type(size) is not int or not 0 <= size < 2**63:
            return fail('파일 크기를 확인해 주세요.')
        collect()
        upload_id = secrets.token_hex(16)
        created = False
        try:
            with db():
                with (storage / upload_id).open('xb'):
                    created = True
                db().execute('INSERT INTO blog_files(id,owner_id,name,size,touched_at) VALUES(?,?,?,?,?)',
                             (upload_id, g.user['id'], name, size, now()))
        except OSError as error:
            if created:
                (storage / upload_id).unlink(missing_ok=True)
            if error.errno in (errno.ENOSPC, errno.EDQUOT):
                return fail('서버 저장 공간이 부족합니다.', 507)
            raise
        except Exception:
            if created:
                (storage / upload_id).unlink(missing_ok=True)
            raise
        return jsonify(id=upload_id, chunkSize=CHUNK_SIZE), 201

    @app.put('/api/blog/uploads/<upload_id>')
    def append_blog_upload(upload_id):
        require_user()
        row = staged(upload_id)
        if request.mimetype != 'application/octet-stream':
            return fail('파일 조각 형식을 확인해 주세요.', 415)
        request.max_content_length = CHUNK_SIZE
        length = request.content_length
        offset = request.args.get('offset', type=int)
        if (length is None or not 0 < length <= CHUNK_SIZE or offset is None
                or not 0 <= offset <= row['size'] - length):
            return fail('파일 조각 크기 또는 위치를 확인해 주세요.')
        data = request.get_data(cache=False)
        if len(data) != length:
            return fail('전송이 중단되었습니다. 다시 시도해 주세요.')
        connection = db()
        try:
            with connection:
                connection.execute('BEGIN IMMEDIATE')
                row = staged(upload_id)
                if row['received'] != offset:
                    return jsonify(error='이미 전송한 위치이거나 전송 순서가 달라졌습니다.',
                                   received=row['received']), 409
                with (storage / upload_id).open('r+b') as file:
                    # Discard bytes left by an interrupted write before retrying.
                    file.seek(0, 2)
                    if file.tell() < offset:
                        return fail('임시 파일이 손상되었습니다. 다시 업로드해 주세요.', 409)
                    file.truncate(offset)
                    file.seek(offset)
                    file.write(data)
                    file.flush()
                    os.fsync(file.fileno())
                connection.execute('UPDATE blog_files SET received=?,touched_at=? WHERE id=?',
                                   (offset + length, now(), upload_id))
        except OSError as error:
            if error.errno in (errno.ENOSPC, errno.EDQUOT):
                return fail('서버 저장 공간이 부족합니다.', 507)
            raise
        return jsonify(received=offset + length)

    @app.delete('/api/blog/uploads/<upload_id>')
    def discard_blog_upload(upload_id):
        require_user()
        with db():
            db().execute('''UPDATE blog_files SET discarded=1
                WHERE id=? AND owner_id=? AND post_id IS NULL''', (upload_id, g.user['id']))
        collect()
        return '', 204

    def save(post_id=None):
        require_user()
        data = payload()
        title, body = data.get('title'), data.get('body')
        uploads, keep = data.get('uploads', []), data.get('keepFiles', [])
        if (not isinstance(title, str) or not 1 <= len(title.strip()) <= 140
                or not isinstance(body, str) or len(body) > 2800
                or any(0xD800 <= ord(char) <= 0xDFFF for char in title + body)):
            return fail('제목(1~140자)과 본문(최대 2,800자)을 확인해 주세요.')
        if not all(isinstance(items, list) and all(isinstance(item, str) and UPLOAD_ID.fullmatch(item)
                       for item in items) and len(items) == len(set(items)) for items in (uploads, keep)):
            return fail('첨부 파일 목록을 확인해 주세요.')
        timestamp = now()
        connection = db()
        with connection:
            connection.execute('BEGIN IMMEDIATE')
            if post_id is not None:
                current = post(post_id)
                if not can_edit(current['author_id']):
                    abort(403)
                if current['revision'] != data.get('revision'):
                    return fail('다른 곳에서 글이 변경됐습니다. 최신 글을 열어 다시 수정해 주세요.', 409)
                original = {row['id'] for row in connection.execute(
                    'SELECT id FROM blog_files WHERE post_id=?', (post_id,))}
                if not set(keep) <= original:
                    return fail('첨부 파일 목록이 변경됐습니다.', 409)
            elif keep:
                abort(400)
            if not body.strip() and not (uploads or keep):
                return fail('본문을 쓰거나 파일을 첨부해 주세요.')
            for upload_id in uploads:
                row = staged(upload_id)
                if (row['received'] != row['size'] or not (storage / upload_id).is_file()
                        or (storage / upload_id).stat().st_size != row['size']):
                    return fail('파일 업로드가 아직 완료되지 않았습니다.', 409)
            if post_id is None:
                post_id = connection.execute('''INSERT INTO blog_posts
                    (author_id,title,body,created_at,updated_at) VALUES(?,?,?,?,?)''',
                    (g.user['id'], title.strip(), body.strip(), timestamp, timestamp)).lastrowid
                status = 201
            else:
                connection.execute('''UPDATE blog_posts SET title=?,body=?,updated_at=?,revision=revision+1
                    WHERE id=?''', (title.strip(), body.strip(), timestamp, post_id))
                connection.executemany('UPDATE blog_files SET post_id=NULL,discarded=1 WHERE id=?',
                                       ((removed,) for removed in original - set(keep)))
                status = 200
            connection.executemany('UPDATE blog_files SET post_id=? WHERE id=?',
                                   ((post_id, upload_id) for upload_id in uploads))
        collect()
        return jsonify(id=post_id), status

    @app.post('/api/blog/posts')
    def create_blog_post():
        return save()

    @app.patch('/api/blog/posts/<int:post_id>')
    def edit_blog_post(post_id):
        return save(post_id)

    @app.delete('/api/blog/posts/<int:post_id>')
    def delete_blog_post(post_id):
        require_user()
        connection = db()
        with connection:
            connection.execute('BEGIN IMMEDIATE')
            row = post(post_id)
            if not can_edit(row['author_id']):
                abort(403)
            connection.execute('UPDATE blog_files SET post_id=NULL,discarded=1 WHERE post_id=?', (post_id,))
            connection.execute('DELETE FROM blog_posts WHERE id=?', (post_id,))
        collect()
        return '', 204

    @app.get('/api/blog/files/<upload_id>')
    def download_blog_file(upload_id):
        require_verified_user()
        row = db().execute('SELECT name FROM blog_files WHERE id=? AND post_id IS NOT NULL',
                           (upload_id,)).fetchone()
        if row is None or not UPLOAD_ID.fullmatch(upload_id):
            abort(404)
        try:
            return send_file(storage / upload_id, mimetype='application/octet-stream',
                             download_name=row['name'], as_attachment=True, conditional=True)
        except FileNotFoundError:
            abort(404)

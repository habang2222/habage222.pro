import tempfile
from contextlib import closing
import unittest
from pathlib import Path
import hashlib
import io
import sqlite3
import time
import zipfile

from app import create_app
from blog import CHUNK_SIZE


class BlogTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.origin = 'https://test.example'
        self.app = create_app(dict(TESTING=True, BASE_URL=self.origin, DATABASE=str(self.directory / 'test.db'),
                                   ADMIN_USER_IDS='admin', SECRET_KEY='test-secret-not-for-production-' * 2))
        self.owner = self.client_as('owner')
        self.other = self.client_as('other')
        self.admin = self.client_as('admin')
        self.guest = self.app.test_client()

    def client_as(self, user):
        client = self.app.test_client()
        token = 'test-token-' + user
        now = int(time.time())
        with closing(sqlite3.connect(self.directory / 'test.db')) as conn, conn:
            conn.execute('INSERT INTO users(id,display_name,created_at,email_verified_at,registration_completed_at) '
                         'VALUES(?,?,?,?,?)', (user, user, now, now, now))
            conn.execute('INSERT INTO sessions VALUES(?,?,?,?)',
                         (hashlib.sha256(token.encode()).hexdigest(), user, now + 600, now))
        client.set_cookie('__Host-habang_sid', token, domain='test.example')
        return client

    def request(self, client, path, method='GET', *, json=None, chunk=None, csrf=True, extra=None):
        headers = {'Origin': self.origin} | (extra or {})
        if csrf and method != 'GET':
            session = client.get('/api/session', base_url=self.origin)
            headers['X-CSRF-Token'] = session.json['csrfToken']
        args = {'json': json} if chunk is None else {'data': chunk, 'content_type': 'application/octet-stream'}
        return client.open('/api/blog' + path, base_url=self.origin, method=method, headers=headers, **args)

    def test_chunked_upload_publish_and_attachment_download(self):
        size = CHUNK_SIZE + 4
        self.assertEqual(self.request(self.guest, '/uploads', 'POST', json={'name':'테스트.html','size':size}).status_code, 401)
        opened = self.request(self.owner, '/uploads', 'POST', json={'name':'테스트.html','size':size})
        self.assertEqual(opened.status_code, 201)
        file_id = opened.json['id']
        path = '/uploads/' + file_id
        post = {'title':'자료 테스트','body':'<script>text</script>','uploads':[file_id]}
        self.assertEqual(self.request(self.other, path + '?offset=0', 'PUT', chunk=b'a').status_code, 404)
        self.assertEqual(self.request(self.owner, path + '?offset=0', 'PUT', chunk=b'a', csrf=False).status_code, 403)
        self.assertEqual(self.request(self.owner, '/posts', 'POST', json=post).status_code, 409)
        self.assertEqual(self.request(self.owner, path + '?offset=0', 'PUT', chunk=b'a' * CHUNK_SIZE).json['received'], CHUNK_SIZE)
        retry = self.request(self.owner, path + '?offset=0', 'PUT', chunk=b'a' * CHUNK_SIZE)
        self.assertEqual((retry.status_code, retry.json['received']), (409, CHUNK_SIZE))
        self.assertEqual(self.request(self.owner, path + '?offset=' + str(CHUNK_SIZE), 'PUT', chunk=b'last').status_code, 200)
        self.assertEqual(self.request(self.other, '/posts', 'POST', json=post).status_code, 404)
        saved = self.request(self.owner, '/posts', 'POST', json=post)
        self.assertEqual(saved.status_code, 201)
        post_path = '/posts/' + str(saved.json['id'])
        self.assertEqual(self.request(self.guest, post_path).json['body'], '<script>text</script>')
        self.assertFalse(self.request(self.other, post_path).json['mayEdit'])
        download = '/files/' + file_id
        self.assertEqual(self.request(self.guest, download).status_code, 401)
        response = self.request(self.other, download, extra={'Range':'bytes=-4'})
        try:
            self.assertEqual(response.status_code, 206)
            self.assertEqual(response.data, b'last')
            self.assertTrue(response.headers['Content-Disposition'].startswith('attachment;'))
            self.assertEqual(response.mimetype, 'application/octet-stream')
        finally:
            response.close()
        revision = self.request(self.admin, post_path).json['revision']
        edited = {'title':'관리자 수정','body':'수정됨','keepFiles':[file_id],'revision':revision}
        self.assertEqual(self.request(self.other, post_path, 'PATCH', json=edited).status_code, 403)
        self.assertEqual(self.request(self.admin, post_path, 'PATCH', json=edited).status_code, 200)
        self.assertEqual(self.request(self.owner, post_path, 'PATCH', json=edited).status_code, 409)
        self.assertEqual(self.request(self.other, post_path, 'DELETE', json={}).status_code, 403)
        self.assertEqual(self.request(self.admin, post_path, 'DELETE', json={}).status_code, 204)
        self.assertEqual(self.request(self.owner, download).status_code, 404)
        self.assertFalse((self.directory / 'blog-files' / file_id).exists())

    def test_retry_reconciles_incomplete_disk_write_and_cancel_clears_file(self):
        start = self.request(self.owner, '/uploads', 'POST', json={'name':'x.bin','size':4})
        file_id = start.json['id']
        path = '/uploads/' + file_id
        file = self.directory / 'blog-files' / file_id
        self.assertEqual(self.request(self.owner,path+'?offset=0','PUT',chunk=b'ab').status_code,200)
        with file.open('ab') as f:
            f.write(b'incomplete previous write')
        self.assertEqual(self.request(self.owner,path+'?offset=2','PUT',chunk=b'cd').status_code,200)
        self.assertEqual(file.read_bytes(), b'abcd')
        self.assertEqual(self.request(self.other,path,'DELETE',json={}).status_code,204)
        self.assertTrue(file.exists())
        self.assertEqual(self.request(self.owner,path,'DELETE',json={}).status_code,204)
        self.assertFalse(file.exists())

    def test_attachment_list_and_archive_with_duplicate_names(self):
        fixtures = [('강의.txt', b'one'), ('강의.txt', b'two'), ('CON.txt', b'')]
        uploads = []
        for filename, data in fixtures:
            opened = self.request(self.owner, '/uploads', 'POST', json={'name':filename,'size':len(data)})
            self.assertEqual(opened.status_code, 201)
            upload = opened.json['id']
            if data:
                self.assertEqual(self.request(self.owner, '/uploads/'+upload+'?offset=0', 'PUT', chunk=data).status_code, 200)
            uploads.append(upload)
        result = self.request(self.owner, '/posts', 'POST', json={'title':'Attachments','body':'','uploads':uploads})
        path = '/posts/' + str(result.json['id'])
        files = self.request(self.guest, path+'/files').json['files']
        self.assertEqual([file['id'] for file in files], uploads)
        self.assertEqual(self.request(self.guest, path+'/files.zip').status_code, 401)
        with self.request(self.other, path+'/files.zip') as response:
            self.assertEqual(response.mimetype, 'application/zip')
            self.assertTrue(response.headers['Content-Disposition'].startswith('attachment;'))
            with zipfile.ZipFile(io.BytesIO(response.data)) as archive:
                self.assertIsNone(archive.testzip())
                self.assertEqual(archive.namelist(), ['강의.txt', '강의 (2).txt', '_CON.txt'])
                self.assertEqual([archive.read(name) for name in archive.namelist()], [data for _,data in fixtures])

    def test_views_count_once_per_account_or_guest_session(self):
        saved = self.request(self.owner, '/posts', 'POST', json={'title':'Viewed','body':'Content'})
        path = '/posts/' + str(saved.json['id'])
        self.assertEqual(self.request(self.guest, path).json['views'], 0)
        self.assertEqual(self.request(self.guest, path+'/files').json['files'], [])
        self.assertEqual(self.request(self.owner, path+'/view', 'POST', json={}, csrf=False).status_code, 403)
        for viewer, number in ((self.owner,1), (self.other,2), (self.guest,3)):
            for _ in range(2):
                self.assertEqual(self.request(viewer, path+'/view', 'POST', json={}).json['views'], number)
        self.assertEqual(self.request(self.guest, '/posts').json['posts'][0]['views'], 3)
        self.assertEqual(self.request(self.owner, path, 'DELETE', json={}).status_code, 204)
        with closing(sqlite3.connect(self.directory / 'test.db')) as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM blog_view_marks').fetchone()[0], 0)

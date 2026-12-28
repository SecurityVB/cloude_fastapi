#!/usr/bin/env python3
"""Independent acceptance tests against a disposable PostgreSQL cluster and copied app.

Usage: python /path/to/tests/acceptance/smoke.py --repo /path/to/candidate --pg-bin /path/to/postgres/bin
Run with candidate's dependency environment. No existing DB or file store is used.
"""
import argparse
import concurrent.futures
import contextlib
import hashlib
import http.client
import http.cookiejar
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
import uuid

import psycopg


def unused_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


class Sandbox:
    def __init__(self, repo, pg_bin):
        self.repo = repo.resolve()
        self.pg_bin = pg_bin.resolve()
        self.app_port, self.pg_port = unused_port(), unused_port()
        while self.pg_port == self.app_port:
            self.pg_port = unused_port()
        self.secret = uuid.uuid4().hex + uuid.uuid4().hex
        self.tmp = tempfile.TemporaryDirectory(prefix='cloudqa-')
        self.root = Path(self.tmp.name)
        self.app = self.root / 'app'
        self.app.mkdir()
        self.data = self.root / 'pg'
        self.sock = self.root / 'socket'
        self.sock.mkdir()
        self.storage = self.root / 'storage'
        self.storage.mkdir()
        self.url = f'postgresql://qa@127.0.0.1:{self.pg_port}/postgres'
        self.env = {**os.environ, 'DATABASE_URL': self.url.replace('postgresql://', 'postgresql+psycopg://'),
                    'JWT_SECRET_KEY': self.secret, 'MAX_UPLOAD_REQUEST_BYTES': '65536',
                    'COOKIE_SECURE': 'false', 'DEFAULT_QUOTA_BYTES': '1000000',
                    'CATALOGS_DIR': str(self.storage / 'catalogs'), 'SHARING_DIR': str(self.storage / 'sharing'),
                    'STORAGE_ROOT': str(self.storage), 'UCATALOGS_DIR': str(self.storage / 'catalogs'),
                    'UFILES_DIR': str(self.storage / 'sharing')}
        self.process = None
        self.log = (self.root / 'app.log').open('w+')

    def run(self, *args, **kwargs):
        return subprocess.run(args, cwd=self.app, env=self.env, check=True, **kwargs)

    def start_database(self):
        # Only tracked candidate content; never copy candidate .env or file contents.
        archive = subprocess.check_output(['git', '-C', str(self.repo), 'archive', 'HEAD'])
        self.run('tar', '-xf', '-', input=archive)
        self.run(str(self.pg_bin/'initdb'), '-D', str(self.data), '-U', 'qa', '-A', 'trust', '--no-locale', '-E', 'UTF8', stdout=subprocess.DEVNULL)
        # TCP disabled for non-loopback; cluster never uses production/default port.
        self.run(str(self.pg_bin/'pg_ctl'), '-D', str(self.data), '-l', str(self.root/'pg.log'), '-o',
                 f'-h 127.0.0.1 -p {self.pg_port} -k {self.sock}', '-w', 'start', stdout=subprocess.DEVNULL)

    def migrate(self, revision='head'):
        self.run(sys.executable, '-m', 'alembic', 'upgrade', revision)

    def start_app(self):
        self.process = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'src.main:app', '--host', '127.0.0.1', '--port', str(self.app_port)],
                                       cwd=self.app, env=self.env, stdout=self.log, stderr=subprocess.STDOUT)
        for _ in range(100):
            if self.process.poll() is not None:
                raise RuntimeError('app exited during startup')
            try:
                self.client().request('GET', '/openapi.json')
                return
            except OSError:
                time.sleep(.1)
        raise RuntimeError('app did not respond')

    def stop_app(self):
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        self.process = None

    def close(self):
        self.stop_app()
        if self.data.exists():
            subprocess.run([str(self.pg_bin/'pg_ctl'), '-D', str(self.data), '-m', 'fast', '-w', 'stop'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.log.close()
        self.tmp.cleanup()

    def client(self):
        return Client(f'http://127.0.0.1:{self.app_port}')

    def sql(self, query, parameters=(), fetch=False):
        with psycopg.connect(self.url) as conn, conn.cursor() as cur:
            cur.execute(query, parameters)
            return cur.fetchall() if fetch else None


class Client:
    def __init__(self, base):
        self.base = base
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def request(self, method, path, *, query=None, data=None, files=None, headers=None):
        headers = dict(headers or {})
        if method not in {'GET','HEAD','OPTIONS'}:
            headers.setdefault('Origin',self.base)
        if query:
            path += '?' + urllib.parse.urlencode(query)
        if files is not None:
            boundary = uuid.uuid4().hex.encode()
            body = bytearray()
            for name, contents in files:
                body.extend(b'--' + boundary + b'\r\n')
                body.extend(b'Content-Disposition: form-data; name="ufiles"; filename="' + name.encode() + b'"\r\n')
                body.extend(b'Content-Type: application/octet-stream\r\n\r\n' + contents + b'\r\n')
            body.extend(b'--' + boundary + b'--\r\n')
            data = bytes(body)
            headers['Content-Type'] = f'multipart/form-data; boundary={boundary.decode()}'
        elif isinstance(data, dict):
            data = json.dumps(data).encode()
            headers['Content-Type'] = 'application/json'
        request = urllib.request.Request(self.base+path, data=data, method=method, headers=headers)
        try:
            response = self.opener.open(request, timeout=15)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            raw = response.read()
            try:
                payload = json.loads(raw)
            except (ValueError, UnicodeDecodeError):
                payload = raw
            return response.status, payload, response.headers

    def register(self, username):
        return self.request('POST', '/users/registration', data={'username':username, 'email':username+'@example.com', 'password':'QA-123456789-test'})

    def login(self, username, password='QA-123456789-test'):
        return self.request('POST', '/users/login', data={'username':username,'password':password})

    def upload(self, *files, path='/'):
        return self.request('POST', '/catalogs/upload', query={'path':path}, files=files)

    def listing(self, path='/'):
        return self.request('POST', '/catalogs/get', query={'path':path})

    def quota(self):
        return self.request('GET', '/catalogs/quota')

    def delete(self, path='/', **extra):
        return self.request('POST', '/catalogs/delete', query={'path':path, **extra})


class Acceptance(unittest.TestCase):
    sandbox = None

    def user(self):
        client = self.sandbox.client()
        name = 'qa' + uuid.uuid4().hex[:12]
        response = client.register(name)
        self.assertIn(response[0], (200, 201), response[:2])
        return client, name

    def assertStatus(self, response, *expected):
        self.assertIn(response[0], expected, response[:2])

    def test_fresh_migration_default_role(self):
        self.assertTrue(self.sandbox.default_role_present, 'clean DB migration did not seed default role')

    def test_authentication(self):
        anonymous = self.sandbox.client()
        self.assertStatus(anonymous.quota(), 401, 403)
        self.assertStatus(anonymous.listing(), 401, 403)
        self.assertStatus(anonymous.upload(('x.txt', b'abc')), 401, 403)
        self.assertStatus(anonymous.request('GET','/catalogs/quota',headers={'Cookie':'access_token=invalid.token.abc'}),401,403)
        user,name = self.user()
        self.assertStatus(anonymous.login(name,'wrong'),401)
        self.assertStatus(anonymous.login(name),200)
        self.assertStatus(anonymous.quota(),200)
        self.assertStatus(anonymous.request('POST','/users/logout'),200,204)
        self.assertStatus(anonymous.quota(),401,403)

    def test_duplicate_registration_and_invalid_input(self):
        user,name = self.user()
        another = self.sandbox.client()
        self.assertStatus(another.register(name),400,409,422)
        self.assertStatus(another.register('x'*31),400,422)
        self.assertStatus(user.quota(),200)

    def test_owner_quota_and_collision(self):
        a,an = self.user(); b,bn = self.user()
        initial = a.quota()[1]['available_bytes']
        b_initial = b.quota()[1]['available_bytes']
        self.assertStatus(a.upload(('same.txt',b'hello')),200,201)
        self.assertStatus(a.upload(('same.txt',b'wrong')),409)
        self.assertEqual(a.quota()[1]['available_bytes'], initial-5)
        self.assertEqual(b.quota()[1]['available_bytes'], b_initial)
        self.assertNotIn('same.txt',json.dumps(b.listing()[1],ensure_ascii=False))
        self.assertStatus(b.delete('same.txt'),404)
        self.assertStatus(b.upload(('same.txt',b'other content')),200,201)
        self.assertStatus(a.delete('same.txt'),200,204)
        self.assertEqual(a.quota()[1]['available_bytes'], initial)
        self.assertIn('same.txt',json.dumps(b.listing()[1],ensure_ascii=False))

    def test_traversal_and_invalid_names(self):
        user,name = self.user()
        for path in ('../escape','../../escape','/etc','a/../../escape','a\\..\\escape'):
            with self.subTest(path=path):
                self.assertStatus(user.upload(('x.txt',b'a'),path=path),400,403,422)
        for name in ('../escape','a/b.txt','a\\b.txt','..','.', 'x'*256):
            with self.subTest(name=name):
                self.assertStatus(user.upload((name,b'xx')),400,413,422)
        self.assertStatus(user.listing('missing-folder'),404)
        self.assertStatus(user.delete('missing-folder'),404)

    def test_request_limit(self):
        user,_ = self.user()
        before=user.quota()[1]['available_bytes']
        self.assertStatus(user.upload(('oversize.bin',b'a'*65536)),413)
        self.assertEqual(user.quota()[1]['available_bytes'],before)
        self.assertNotIn('oversize.bin',json.dumps(user.listing()[1]))

    def test_concurrent_quota_and_collision(self):
        user,name = self.user()
        other = self.sandbox.client(); self.assertStatus(other.login(name),200)
        self.sandbox.sql('UPDATE roles SET limit_bytes=1000 WHERE name=%s',('default',))
        try:
            with concurrent.futures.ThreadPoolExecutor(2) as pool:
                responses=list(pool.map(lambda item:item[0].upload(item[1]),[(user,('a.bin',b'x'*700)),(other,('b.bin',b'y'*700))]))
            self.assertIn(sorted(r[0] for r in responses),([200,413],[201,413]),responses)
            self.assertEqual(user.quota()[1]['available_bytes'],300)
            self.assertStatus(user.delete('/'),400,403,409)
            for name in user.listing()[1]['files']:
                self.assertStatus(user.delete(name),200,204)
            with concurrent.futures.ThreadPoolExecutor(2) as pool:
                responses=list(pool.map(lambda c:c.upload(('same.bin',b'a'*100)),[user,other]))
            self.assertIn(sorted(r[0] for r in responses),([200,409],[201,409]),responses)
            self.assertEqual(user.quota()[1]['available_bytes'],900)
        finally:
            self.sandbox.sql('UPDATE roles SET limit_bytes=1000000 WHERE name=%s',('default',))

    def test_folders_rename_move_download(self):
        a, _ = self.user(); b, _ = self.user()
        for path in ('docs', 'other', 'docs/nested'):
            self.assertStatus(a.request('POST','/catalogs/mkdir',query={'path':path}),200,201)
        self.assertStatus(a.request('POST','/catalogs/mkdir',query={'path':'docs'}),409)
        self.assertStatus(a.upload(('test.html',b'<script>bad()</script>'),path='docs/nested'),200,201)
        items=a.listing('docs/nested')[1]['items']
        file_id=next(i['id'] for i in items if i['name']=='test.html')
        response=a.request('GET','/catalogs/download',query={'file_id':file_id})
        self.assertStatus(response,200)
        self.assertEqual(response[1],b'<script>bad()</script>')
        self.assertIn('application/octet-stream',response[2]['Content-Type'])
        self.assertIn('attachment',response[2]['Content-Disposition'])
        self.assertEqual(response[2].get('X-Content-Type-Options'),'nosniff')
        self.assertStatus(b.request('GET','/catalogs/download',query={'file_id':file_id}),404,403)
        self.assertStatus(b.delete('docs/nested/test.html',file_id=file_id),404,403)
        self.assertStatus(b.request('POST','/catalogs/rename',query={'path':'docs/nested/test.html','name':'stolen','file_id':file_id}),404,403)
        self.assertStatus(a.request('POST','/catalogs/rename',query={'path':'docs/nested/test.html','name':'renamed.html','file_id':file_id}),200,204)
        self.assertStatus(a.request('POST','/catalogs/move',query={'path':'docs/nested/renamed.html','destination':'other','file_id':file_id}),200,204)
        self.assertIn('renamed.html',a.listing('other')[1]['files'])
        self.assertNotIn('renamed.html',a.listing('docs/nested')[1]['files'])
        self.assertStatus(a.request('POST','/catalogs/move',query={'path':'docs','destination':'docs/nested'}),400,409)
        self.assertStatus(a.request('POST','/catalogs/rename',query={'path':'other','name':'docs'}),409)
        self.assertStatus(a.request('POST','/catalogs/rename',query={'path':'other','name':'renamed-folder'}),200,204)
        self.assertIn('renamed.html',a.listing('renamed-folder')[1]['files'])
        self.assertStatus(a.request('GET','/catalogs/download',query={'file_id':file_id}),200)
        self.assertStatus(a.delete('renamed-folder'),200,204)
        self.assertStatus(a.request('GET','/catalogs/download',query={'file_id':file_id}),404)
        self.assertEqual(a.quota()[1]['used_bytes'],0)

    def test_profile_and_legacy_password_upgrade(self):
        user,name=self.user()
        profile=user.request('GET','/users/me')
        self.assertStatus(profile,200)
        self.assertIn(name,json.dumps(profile[1]))
        old=hashlib.sha256(b'QA-123456789-test').hexdigest()
        self.sandbox.sql('UPDATE users SET password=%s WHERE username=%s',(old,name))
        self.assertStatus(user.login(name),200)
        stored=self.sandbox.sql('SELECT password FROM users WHERE username=%s',(name,),True)[0][0]
        self.assertNotEqual(stored,old)
        self.assertNotEqual(stored,'QA-123456789-test')
        self.assertStatus(user.login(name),200)

    def test_csrf_logout_replay_and_share(self):
        user,name=self.user()
        cross={'Origin':'https://unrelated.invalid','Sec-Fetch-Site':'cross-site'}
        self.assertStatus(user.request('POST','/users/logout',headers=cross),403)
        self.assertStatus(user.request('POST','/catalogs/mkdir',query={'path':'csrf-folder'},headers=cross),403)
        self.assertStatus(user.request('POST','/catalogs/upload',query={'path':'/'},files=[('csrf.txt',b'a')],headers=cross),403)
        self.assertStatus(self.sandbox.client().request('POST','/users/login',data={'username':name,'password':'QA-123456789-test'},headers=cross),403)
        token=next(c.value for c in user.jar if c.name=='access_token')
        with contextlib.closing(http.client.HTTPConnection('127.0.0.1',self.sandbox.app_port,timeout=10)) as conn:
            conn.request('POST','/catalogs/mkdir?path=missing-origin',headers={'Cookie':'access_token='+token})
            response=conn.getresponse(); self.assertEqual(response.status,403,response.read())
        self.assertStatus(user.request('POST','/catalogs/mkdir',query={'path':'false-origin'},headers={'Origin':user.base+'.invalid','X-Cloud-Request':'1'}),403)
        self.assertStatus(self.sandbox.client().request('POST','/sharing/upload',files=[('local-only.txt',b'x')]),401,403)
        share=user.request('POST','/sharing/upload',files=[('local-only.txt',b'x')])
        self.assertStatus(share,200,201)
        share_id=share[1]['id']
        resp=self.sandbox.client().request('GET','/sharing/download/'+share_id)
        self.assertStatus(resp,200)
        self.assertEqual(resp[1],b'x')
        self.assertStatus(user.request('POST','/users/logout'),200,204)
        self.assertStatus(self.sandbox.client().request('GET','/catalogs/quota',headers={'Cookie':'access_token='+token}),401,403)

    def test_symlink_and_untracked_data(self):
        user,name=self.user(); b,bname=self.user()
        self.assertStatus(b.upload(('secret.txt',b'no exposure')),200,201)
        a_dir=self.sandbox.sql('SELECT directory FROM users WHERE username=%s',(name,),True)[0][0]
        b_dir=self.sandbox.sql('SELECT directory FROM users WHERE username=%s',(bname,),True)[0][0]
        root=self.sandbox.storage/'catalogs'
        if not (root/a_dir).exists():
            root=self.sandbox.app/'src/catalogs/ucatalogs'
        (root/a_dir/'link').symlink_to(root/b_dir,target_is_directory=True)
        try:
            self.assertStatus(user.listing('link'),400,403,404,409)
            self.assertStatus(user.upload(('evil.txt',b'x'),path='link'),400,403,404,409)
            self.assertStatus(user.delete('link'),400,403,404,409)
            self.assertIn('secret.txt',b.listing()[1]['files'])
            self.assertNotIn('evil.txt',b.listing()[1]['files'])
        finally:
            (root/a_dir/'link').unlink(missing_ok=True)

    def test_database_failure_rollback(self):
        user,name=self.user()
        directory=self.sandbox.sql('SELECT directory FROM users WHERE username=%s',(name,),True)[0][0]
        root=self.sandbox.storage/'catalogs'/directory
        self.sandbox.sql("CREATE FUNCTION qa_fail_insert() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'synthetic QA failure'; END; $$")
        self.sandbox.sql('CREATE TRIGGER qa_fail_insert BEFORE INSERT ON files FOR EACH ROW EXECUTE FUNCTION qa_fail_insert()')
        before=set(root.iterdir())
        quota=user.quota()[1]['available_bytes']
        try:
            response=user.upload(('rollback.txt',b'x'*300))
            self.assertGreaterEqual(response[0],400,response[:2])
            self.assertNotIn('synthetic QA failure',str(response[1]))
            self.assertEqual(user.quota()[1]['available_bytes'],quota)
            self.assertEqual(set(root.iterdir()),before)
            self.assertNotIn('rollback.txt',user.listing()[1]['files'])
        finally:
            self.sandbox.sql('DROP TRIGGER qa_fail_insert ON files')
            self.sandbox.sql('DROP FUNCTION qa_fail_insert()')
        self.assertStatus(user.upload(('rollback.txt',b'y')),200,201)

    def test_chunked_upload_limit(self):
        user,_=self.user()
        quota=user.quota()[1]['available_bytes']
        token=next(c.value for c in user.jar if c.name=='access_token')
        boundary='qachunked'
        header=(f'--{boundary}\r\nContent-Disposition: form-data; name="ufiles"; filename="chunk.bin"\r\nContent-Type: application/octet-stream\r\n\r\n').encode()
        def chunks():
            yield header
            for _ in range(10): yield b'w'*8192
            yield (f'\r\n--{boundary}--\r\n').encode()
        with contextlib.closing(http.client.HTTPConnection('127.0.0.1',self.sandbox.app_port,timeout=10)) as conn:
            conn.request('POST','/catalogs/upload?path=%2F',body=chunks(),headers={'Content-Type':f'multipart/form-data; boundary={boundary}','Cookie':'access_token='+token,'Origin':user.base},encode_chunked=True)
            response=conn.getresponse(); body=response.read(); self.assertEqual(response.status,413,body)
        self.assertEqual(user.quota()[1]['available_bytes'],quota)
        self.assertNotIn('chunk.bin',user.listing()[1]['files'])

    def test_share_revoke_quota_race(self):
        user,_=self.user(); stranger,_=self.user()
        initial=user.quota()[1]['available_bytes']
        for _ in range(5):
            created=user.request('POST','/sharing/upload',files=[('fixture.txt',b'local')]); self.assertStatus(created,200,201)
            token=created[1]['id']; self.assertEqual(user.quota()[1]['available_bytes'],initial-5)
            self.assertStatus(stranger.request('DELETE','/sharing/'+token),404,403)
            with concurrent.futures.ThreadPoolExecutor(2) as pool:
                download=pool.submit(self.sandbox.client().request,'GET','/sharing/download/'+token)
                revoke=pool.submit(user.request,'DELETE','/sharing/'+token)
                self.assertStatus(download.result(),200,404)
                self.assertStatus(revoke.result(),200,204)
            self.assertStatus(self.sandbox.client().request('GET','/sharing/download/'+token),404)
            self.assertEqual(user.quota()[1]['available_bytes'],initial)

    def test_case_alias_and_duplicate_names(self):
        user,_=self.user()
        self.assertStatus(user.request('POST','/catalogs/mkdir',query={'path':'qaFolder'}),200,201)
        self.assertStatus(user.upload(('a.txt',b'x'),path='qaFolder'),200,201)
        # On case-insensitive macOS, aliases must not create incompatible duplicate DB paths.
        alt=user.upload(('second.txt',b'y'),path='QAFOLDER')
        self.assertStatus(alt,200,201,400,404,409)
        regular=user.listing('qaFolder')
        self.assertStatus(regular,200)
        if alt[0] in (200,201):
            self.assertIn('second.txt',regular[1]['files'])
        self.assertStatus(user.delete('qaFolder'),200,204)
        self.assertEqual(user.quota()[1]['used_bytes'],0)

    def test_restart_persists(self):
        user,name=self.user()
        self.assertStatus(user.upload(('persistent.txt',b'restart test')),200,201)
        quota=user.quota()[1]['available_bytes']
        self.sandbox.stop_app(); self.sandbox.start_app()
        self.assertStatus(user.login(name),200)
        self.assertIn('persistent.txt',json.dumps(user.listing()[1]))
        self.assertEqual(user.quota()[1]['available_bytes'],quota)
        self.assertStatus(user.delete('persistent.txt'),200,204)


def legacy_upgrade(repo, pg_bin):
    box=Sandbox(repo,pg_bin)
    try:
        box.start_database(); box.migrate('91fe0d06425b')
        directory='a'*32; server_name='b'*32; content=b'legacy fixture data'
        # The candidate's configured location is used; baseline fallback is also populated.
        for root in (box.storage/'catalogs',box.app/'src/catalogs/ucatalogs'):
            (root/directory).mkdir(parents=True,exist_ok=True)
            (root/directory/server_name).write_bytes(content)
        box.sql('INSERT INTO roles(name,"limit") VALUES (%s,%s)',('default','2MB'))
        box.sql('INSERT INTO users(username,email,password,directory,role) VALUES (%s,%s,%s,%s,%s)',
                ('legacy','legacy@example.com',hashlib.sha256(b'QA-123456789-test').hexdigest(),directory,'default'))
        owner=box.sql('SELECT id FROM users WHERE username=%s',('legacy',),True)[0][0]
        box.sql('INSERT INTO files(filename,server_filename,path,owner) VALUES (%s,%s,%s,%s)',('legacy.txt',server_name,directory,owner))
        box.migrate()
        assert box.sql('SELECT limit_bytes FROM roles WHERE name=%s',('default',),True)==[(2*1024*1024,)]
        assert box.sql('SELECT used_bytes FROM users WHERE id=%s',(owner,),True)==[(len(content),)]
        assert box.sql('SELECT size_bytes FROM files WHERE owner=%s',(owner,),True)==[(len(content),)]
        box.start_app(); client=box.client(); assert client.login('legacy')[0]==200
        listing=client.listing()[1]; assert 'legacy.txt' in listing['files']
        if 'items' in listing:
            file_id=next(i['id'] for i in listing['items'] if i['name']=='legacy.txt')
            resp=client.request('GET','/catalogs/download',query={'file_id':file_id})
            assert resp[0]==200 and resp[1]==content,resp[:2]
        assert client.quota()[1]['available_bytes']==2*1024*1024-len(content)
        print('legacy upgrade: PASS (old role quota, bytes, original file, login preserved)')
        return True
    except Exception:
        import traceback
        traceback.print_exc()
        print('legacy upgrade: FAIL',file=sys.stderr)
        return False
    finally:
        box.close()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo',type=Path,required=True)
    parser.add_argument('--pg-bin',type=Path,required=True)
    parser.add_argument('--chrome',type=Path,help='Optional Chromium binary for actual UI E2E; requires Node.js 22+')
    args=parser.parse_args()
    box=Sandbox(args.repo,args.pg_bin)
    print('candidate',subprocess.check_output(['git','-C',str(args.repo),'rev-parse','HEAD'],text=True).strip(),flush=True)
    try:
        box.start_database(); box.migrate()
        box.default_role_present=bool(box.sql('SELECT name FROM roles WHERE name=%s',('default',),True))
        if not box.default_role_present:
            print('WARNING: candidate migration lacks default role; seeding only for further tests',file=sys.stderr)
            box.sql('INSERT INTO roles(name, limit_bytes) VALUES (%s,%s)',('default',1000000))
        box.sql('UPDATE roles SET limit_bytes=1000000 WHERE name=%s',('default',))
        box.start_app()
        Acceptance.sandbox=box
        result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Acceptance))
        browser_ok=True
        if args.chrome:
            browser_ok=subprocess.run(['node',str(Path(__file__).with_name('browser.mjs')),f'http://127.0.0.1:{box.app_port}',str(args.chrome)]).returncode==0
        migrated = legacy_upgrade(args.repo, args.pg_bin)
        return 0 if result.wasSuccessful() and migrated and browser_ok else 1
    except Exception:
        box.log.flush(); box.log.seek(0); print(box.log.read()[-8000:],file=sys.stderr)
        raise
    finally:
        box.close()

if __name__=='__main__':
    sys.exit(main())

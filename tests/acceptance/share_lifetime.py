#!/usr/bin/env python3
"""Independent new share-lifetime acceptance suite; run in addition to smoke.py.

Uses fresh PostgreSQL and a tracked-code-only archive, never production files.
"""
import argparse
import concurrent.futures
import contextlib
from datetime import datetime
import hashlib
import http.client
import io
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import time
import unittest
import zipfile

from smoke import Sandbox

OLD_RELEASE = 'cd39ebb01e6bb0601b0b6a639982c09e80ad5968'
OLD_ONCE_RELEASE = '3b390e7e54ab532d8108ca2323ecc5d61063d9db'
ONCE_TTL = 10800
LIFETIMES = {'10m': 600, '1h': 3600, '5h': 18000, '24h': 86400}


def key(token):
    return hashlib.sha256(token.encode()).hexdigest()


class SharingAcceptance(unittest.TestCase):
    sandbox = None

    def setUp(self):
        self.owner = self.sandbox.client()
        self.name = f'shareqa{time.time_ns()}'
        result = self.owner.register(self.name)
        self.assertIn(result[0], (200, 201), result[:2])
        self.recipient = self.sandbox.client()

    def assertStatus(self, result, *expected):
        self.assertIn(result[0], expected, result[:2])

    def publish(self, lifetime=None, files=(('fixture.txt', b'fixture bytes'),)):
        start = int(time.time())
        query = {'lifetime': lifetime} if lifetime is not None else None
        result = self.owner.request('POST', '/sharing/upload', query=query, files=files)
        self.assertStatus(result, 200, 201)
        payload = result[1]
        self.assertEqual(payload['lifetime'], lifetime or '24h')
        self.assertEqual(payload['one_time'], lifetime == 'once')
        ttl = ONCE_TTL if lifetime == 'once' else LIFETIMES[lifetime or '24h']
        self.assertGreaterEqual(payload['expires_at'], start + ttl)
        self.assertLessEqual(payload['expires_at'], int(time.time()) + ttl)
        token = payload['id']
        self.assertEqual(len(token), 32)
        self.assertTrue((self.sandbox.storage / 'sharing' / key(token)).is_file())
        return token

    def download(self, token, method='GET', headers=None):
        return self.recipient.request(method, '/sharing/download/' + token, headers=headers)

    def used(self):
        return self.owner.quota()[1]['used_bytes']

    def wait_deleted(self, token, expected_usage=0):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            record = self.sandbox.sql('SELECT token_hash FROM shares WHERE token_hash=%s',(key(token),),True)
            if not record and not (self.sandbox.storage/'sharing'/key(token)).exists() and self.used() == expected_usage:
                return
            time.sleep(.05)
        self.fail(f'share record, physical copy or quota remained after {token[:4]}…')

    def test_timed_options_and_default(self):
        for lifetime in (*LIFETIMES, None):
            with self.subTest(lifetime=lifetime):
                token = self.publish(lifetime)
                self.assertEqual(self.used(), len(b'fixture bytes'))
                for _ in range(2):
                    result = self.download(token)
                    self.assertStatus(result, 200)
                    self.assertEqual(result[1], b'fixture bytes')
                self.assertStatus(self.owner.request('DELETE','/sharing/'+token),200,204)
                self.wait_deleted(token)
                self.assertStatus(self.download(token),404,410)

    def test_access_validation_and_share_quota(self):
        self.assertStatus(self.owner.request('POST','/sharing/upload',query={'lifetime':'1d'},files=[('fixture.txt',b'x')]),400,422)
        self.assertStatus(self.recipient.request('POST','/sharing/upload',query={'lifetime':'once'},files=[('fixture.txt',b'x')]),401,403)
        self.assertEqual(self.used(),0)
        token = self.publish('once')
        stranger = self.sandbox.client(); self.assertStatus(stranger.register('stranger'+str(time.time_ns())),200,201)
        self.assertStatus(stranger.request('DELETE','/sharing/'+token),403,404)
        self.assertStatus(self.download(token,'POST',{'Origin':'https://evil.invalid','Sec-Fetch-Site':'cross-site'}),403)
        for headers in ({'Origin':'null','Sec-Fetch-Site':'same-origin','Sec-Fetch-Mode':'navigate'},
                        {'Origin':'null','Sec-Fetch-Site':'cross-site','Sec-Fetch-Mode':'navigate','Sec-Fetch-User':'?1'},
                        {'Origin':'null','Sec-Fetch-Site':'same-origin','Sec-Fetch-Mode':'cors','Sec-Fetch-User':'?1'}):
            self.assertStatus(self.download(token,'POST',headers),403)
        self.assertStatus(self.owner.request('POST','/catalogs/mkdir',query={'path':'null-origin'},headers={'Origin':'null','Sec-Fetch-Site':'same-origin','Sec-Fetch-Mode':'navigate','Sec-Fetch-User':'?1'}),403)
        # Anonymous explicit POST without same-origin evidence must not burn a token.
        with contextlib.closing(http.client.HTTPConnection('127.0.0.1',self.sandbox.app_port,timeout=10)) as conn:
            conn.request('POST','/sharing/download/'+token)
            response=conn.getresponse(); self.assertEqual(response.status,403,response.read())
        partial = self.download(token,'POST',{'Range':'bytes=0-1'})
        self.assertStatus(partial,400,405,416)
        self.assertEqual(self.used(),len(b'fixture bytes'))
        self.assertStatus(self.owner.request('DELETE','/sharing/'+token),200,204)
        self.wait_deleted(token)

    def test_once_landing_head_prefetch_and_preserve_original(self):
        content=b'original personal file remains intact'
        self.assertStatus(self.owner.upload(('original.txt',content)),200,201)
        own_id=next(x['id'] for x in self.owner.listing()[1]['items'] if x['name']=='original.txt')
        baseline=self.used()
        token=self.publish('once',files=(('original.txt',content),))
        self.assertEqual(self.used(),baseline+len(content))
        for method,headers in [('GET',{}),('HEAD',{}),('GET',{'Purpose':'prefetch'}),('GET',{'Sec-Purpose':'prefetch'})]:
            result=self.download(token,method,headers)
            self.assertStatus(result,200,204)
            self.assertNotEqual(result[1],content)
            self.assertNotIn('attachment',result[2].get('Content-Disposition',''))
            self.assertEqual(self.used(),baseline+len(content))
        result=self.download(token,'POST',{'Origin':'null','Sec-Fetch-Site':'same-origin','Sec-Fetch-Mode':'navigate','Sec-Fetch-User':'?1','Sec-Fetch-Dest':'document'})
        self.assertStatus(result,200)
        self.assertEqual(result[1],content)
        self.assertIn('application/octet-stream',result[2]['Content-Type'])
        self.assertIn('attachment',result[2]['Content-Disposition'])
        self.assertEqual(result[2]['Cache-Control'],'no-store')
        self.wait_deleted(token,baseline)
        for method in ('GET','HEAD','POST'):
            self.assertStatus(self.download(token,method),404,410)
        own=self.owner.request('GET','/catalogs/download',query={'file_id':own_id})
        self.assertStatus(own,200); self.assertEqual(own[1],content)
        self.assertEqual(self.used(),len(content))

    def test_parallel_once_exactly_one_success(self):
        content=b'parallel one-time bytes'*1000
        token=self.publish('once',files=(('race.bin',content),))
        count=8
        import threading
        barrier=threading.Barrier(count)
        def attempt(_):
            client=self.sandbox.client(); barrier.wait(timeout=5)
            return client.request('POST','/sharing/download/'+token)
        with concurrent.futures.ThreadPoolExecutor(count) as pool:
            results=list(pool.map(attempt,range(count)))
        winners=[r for r in results if r[0]==200]
        self.assertEqual(len(winners),1,[r[0] for r in results])
        self.assertEqual(winners[0][1],content)
        self.assertTrue(all(r[0] in (200,404,409,410,423) for r in results),[r[0] for r in results])
        self.wait_deleted(token)
        self.assertStatus(self.download(token,'POST'),404,410)

    def test_once_zip_and_expiry_cleanup(self):
        token=self.publish('once',files=(('one.txt',b'one'),('two.txt',b'two')))
        response=self.download(token,'POST')
        self.assertStatus(response,200)
        with zipfile.ZipFile(io.BytesIO(response[1])) as archive:
            self.assertEqual(sorted(archive.namelist()),['one.txt','two.txt'])
            self.assertEqual(archive.read('one.txt'),b'one');self.assertEqual(archive.read('two.txt'),b'two')
        self.wait_deleted(token)
        expired=self.publish('10m')
        self.sandbox.sql('UPDATE shares SET expires_at=%s WHERE token_hash=%s',(int(time.time())-1,key(expired)))
        self.assertStatus(self.download(expired),404,410)
        # Run the actual cleanup command at server restart: no real-time 10 minute wait.
        self.sandbox.stop_app(); self.sandbox.start_app()
        self.wait_deleted(expired)
        self.assertStatus(self.download(expired),404,410)

    def test_restart_pending_claim_fails_closed(self):
        token=self.publish('once')
        # Simulate the durable claim left by a process killed during a transfer.
        self.sandbox.sql('UPDATE shares SET claim_id=%s,claimed_at=%s WHERE token_hash=%s',('a'*64,int(time.time()),key(token)))
        self.sandbox.stop_app(); self.sandbox.start_app()
        self.assertStatus(self.download(token,'POST'),404,410)
        self.wait_deleted(token)

    def test_aborted_client_safe_retry_or_consumed(self):
        content=b'block of test bytes'*300000
        token=self.publish('once',files=(('abort.bin',content),))
        # A reset socket after the headers is sent may occur before or after actual ASGI send.
        # The contract allows retry when failure is known, or fail-closed if delivery is ambiguous.
        with socket.create_connection(('127.0.0.1',self.sandbox.app_port),timeout=10) as client:
            client.sendall((f'POST /sharing/download/{token} HTTP/1.1\r\nHost: 127.0.0.1:{self.sandbox.app_port}\r\nOrigin: {self.owner.base}\r\nContent-Length: 0\r\n\r\n').encode())
            initial=client.recv(1024)
            self.assertIn(b'200',initial.split(b'\r\n',1)[0])
            client.setsockopt(socket.SOL_SOCKET,socket.SO_LINGER,struct.pack('ii',1,0))
        deadline=time.monotonic()+8
        while True:
            result=self.download(token,'POST')
            if result[0] not in (409,423) or time.monotonic()>=deadline:
                break
            time.sleep(.1)
        self.assertStatus(result,200,404,410)
        if result[0]==200:
            self.assertEqual(result[1],content)
        self.wait_deleted(token)
        self.assertStatus(self.download(token,'POST'),404,410)


def legacy_v101_upgrade(repo,pg_bin):
    box=Sandbox(repo,pg_bin)
    try:
        box.start_database()
        # Install old tracked source, execute genuine old endpoints, then swap to exact candidate source.
        def checkout(revision):
            box.stop_app()
            shutil.rmtree(box.app);box.app.mkdir()
            archive=subprocess.check_output(['git','-C',str(repo),'archive',revision])
            box.run('tar','-xf','-',input=archive)
        checkout(OLD_RELEASE);box.migrate();box.start_app()
        client=box.client(); assert client.register('oldshareqa')[0] in (200,201)
        original=b'old private file'; share=b'old timed share'
        assert client.upload(('legacy-original.txt',original))[0] in (200,201)
        response=client.request('POST','/sharing/upload',files=[('legacy-share.txt',share)])
        assert response[0] in (200,201),response[:2]
        token=response[1]['id']; expiry=response[1]['expires_at']
        used=client.quota()[1]['used_bytes']; session_cookie=next(c.value for c in client.jar if c.name=='access_token')
        before=box.sql('SELECT token_hash,expires_at,size_bytes FROM shares WHERE token_hash=%s',(key(token),),True)
        # First reproduce previously issued once links on genuine v1.0.2 source.
        checkout(OLD_ONCE_RELEASE);box.migrate();box.start_app()
        started=int(time.time())
        old_once=client.request('POST','/sharing/upload',query={'lifetime':'once'},files=[('legacy-once.txt',b'old one-time file')])
        assert old_once[0] in (200,201),old_once[:2]
        once_token=old_once[1]['id']; once_expiry=old_once[1]['expires_at']
        assert started+86400<=once_expiry<=int(time.time())+86400
        once_before=box.sql('SELECT token_hash,expires_at,size_bytes FROM shares WHERE token_hash=%s',(key(once_token),),True)
        used_with_once=client.quota()[1]['used_bytes']
        checkout('HEAD');box.migrate();box.start_app()
        assert next(c.value for c in client.jar if c.name=='access_token')==session_cookie
        assert client.quota()[0]==200 and client.quota()[1]['used_bytes']==used_with_once
        once_after=box.sql('SELECT token_hash,expires_at,size_bytes FROM shares WHERE token_hash=%s',(key(once_token),),True)
        assert once_before==once_after and once_after[0][1]==once_expiry
        landing=box.client().request('GET','/sharing/download/'+once_token)
        assert landing[0]==200 and 'text/html' in landing[2]['Content-Type']
        import re
        timestamp=re.search(rb'<time datetime="([^"]+)"',landing[1])
        assert timestamp and int(datetime.fromisoformat(timestamp.group(1).decode()).timestamp())==once_expiry
        response=box.client().request('POST','/sharing/download/'+once_token)
        assert response[0]==200 and response[1]==b'old one-time file',response[:2]
        deadline=time.monotonic()+8
        while client.quota()[1]['used_bytes']!=used and time.monotonic()<deadline: time.sleep(.05)
        assert client.quota()[1]['used_bytes']==used
        assert box.client().request('GET','/sharing/download/'+once_token)[0] in (404,410)
        listing=client.listing(); assert listing[0]==200
        file_id=next(f['id'] for f in listing[1]['items'] if f['name']=='legacy-original.txt')
        assert client.request('GET','/catalogs/download',query={'file_id':file_id})[1]==original
        after=box.sql('SELECT token_hash,expires_at,size_bytes FROM shares WHERE token_hash=%s',(key(token),),True)
        assert before==after and after[0][1]==expiry
        assert box.sql('SELECT lifetime FROM shares WHERE token_hash=%s',(key(token),),True)==[('24h',)]
        for _ in range(2):
            response=box.client().request('GET','/sharing/download/'+token)
            assert response[0]==200 and response[1]==share,response[:2]
        print('v1.0.1 migration/restart PASS: old session, personal file, timed share unchanged, issued 24h once expiry preserved and download succeeded')
        return True
    finally:
        box.close()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo',type=Path,required=True)
    parser.add_argument('--pg-bin',type=Path,required=True)
    args=parser.parse_args(); repo=args.repo.resolve()
    print('candidate',subprocess.check_output(['git','-C',str(repo),'rev-parse','HEAD'],text=True).strip(),flush=True)
    box=Sandbox(repo,args.pg_bin)
    try:
        box.env['MAX_UPLOAD_REQUEST_BYTES']='10000000'
        box.env['DEFAULT_QUOTA_BYTES']='15000000'
        box.start_database();box.migrate();box.start_app();SharingAcceptance.sandbox=box
        results=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(SharingAcceptance))
    finally:
        box.close()
    migrated=legacy_v101_upgrade(repo,args.pg_bin)
    return 0 if results.wasSuccessful() and migrated else 1

if __name__=='__main__':
    raise SystemExit(main())

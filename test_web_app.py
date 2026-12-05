"""Verify install resources are served while account data remains authenticated."""
import json
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from http.server import ThreadingHTTPServer
import server


class WebAppTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.token=server.TOKEN
        server.TOKEN='test-token-for-local-http-check'
        cls.http=ThreadingHTTPServer(('127.0.0.1',0),server.Handler)
        cls.thread=threading.Thread(target=cls.http.serve_forever,daemon=True)
        cls.thread.start()
        cls.url='http://127.0.0.1:'+str(cls.http.server_port)

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown()
        cls.http.server_close()
        cls.thread.join()
        server.TOKEN=cls.token

    def test_manifest_and_icons(self):
        with urlopen(self.url+'/manifest.webmanifest') as response:
            manifest=json.load(response)
            self.assertEqual(response.headers['Cache-Control'],'no-store')
        self.assertEqual(manifest['display'],'standalone')
        for icon in manifest['icons']:
            with urlopen(self.url+icon['src']) as response:
                self.assertEqual(response.headers['Content-Type'],'image/png')
                self.assertTrue(response.read().startswith(b'\x89PNG'))

    def test_worker_is_available(self):
        with urlopen(self.url+'/service-worker.js') as response:
            self.assertIn(b'Aurum is offline',response.read())
            self.assertEqual(response.headers['Cache-Control'],'no-store')

    def test_trades_still_need_admin_token(self):
        with self.assertRaises(HTTPError) as error:
            urlopen(self.url+'/api/trades')
        self.assertEqual(error.exception.code,401)
        request=Request(self.url+'/api/trades',headers={'X-Admin-Token':server.TOKEN})
        with urlopen(request) as response:
            self.assertIsInstance(json.load(response),dict)
            self.assertEqual(response.headers['Cache-Control'],'no-store')

    def test_live_prices_respond_while_training_lock_is_held(self):
        request=Request(self.url+'/api/live',headers={'X-Admin-Token':server.TOKEN})
        with server.lock:
            with urlopen(request,timeout=1) as response:
                self.assertIsInstance(json.load(response),dict)
        with self.assertRaises(HTTPError) as error:
            urlopen(self.url+'/api/live')
        self.assertEqual(error.exception.code,401)


if __name__=='__main__':
    unittest.main()

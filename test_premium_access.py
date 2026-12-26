import hashlib
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from contextlib import closing
from unittest.mock import patch
import premium_access as access


class PremiumTests(unittest.TestCase):
    def test_terminal_binding(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            name='Demo:42'
            config=root/'desktop-local-pairing.json'
            config.write_text(json.dumps(dict(terminal=name,token='example',premium=True)))
            self.assertFalse(access.active(root,name))
            with closing(sqlite3.connect(root/'membership-demo.sqlite')) as db:
                db.executescript('CREATE TABLE devices(terminal,token,uid); CREATE TABLE members(id,until);')
                db.execute('INSERT INTO devices VALUES(?,?,1)',(name,hashlib.sha256(b'example').hexdigest()))
                db.execute('INSERT INTO members VALUES(1,?)',(time.time()+60,))
                db.commit()
                self.assertTrue(access.active(root,name))
                self.assertFalse(access.active(root,'Demo:41'))
                db.execute('UPDATE members SET until=0')
                db.commit()
                self.assertFalse(access.active(root,name))

    def test_remote_expiration(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(access,'_remote',None):
            root=Path(tmp)
            name='Demo:42'
            (root/'member-connector.json').write_text(json.dumps(dict(terminal=name,token='ex',portal='https://example.org')))
            with patch('membership.connector.request',return_value=dict(premium=True,until=time.time()+120)),patch.object(access.time,'monotonic',return_value=11) as clock:
                access.refresh_remote(root,name)
                self.assertTrue(access.active(root,name))
                clock.return_value=27
                self.assertFalse(access.active(root,name))


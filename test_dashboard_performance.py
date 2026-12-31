import gzip
import unittest
from unittest.mock import Mock,patch
import server


class DashboardPerformance(unittest.TestCase):
    def test_slim_prices_skip_analysis_and_preserve_entitlement(self):
        reader=Mock()
        reader.read_quotes.return_value=dict(account=1,server='Demo',quotes={'BTCUSDm':{'bid':1}})
        with patch.object(server,'premium',return_value=False):
            data=server.dashboard_feed(reader,'quotes')
        reader.read.assert_not_called()
        self.assertFalse(data['premium_tools'])
        self.assertIn('server_time',data)
        self.assertEqual(data['quotes']['BTCUSDm']['bid'],1)

    def test_scope_projects_after_access_check_without_mutating_worker(self):
        report=dict(trace={'closed':12},regime={'trend':'up'},triangle_levels={'a':0},trendline={'stats':True})
        reader=Mock()
        reader.read.return_value=dict(account=1,server='Demo',scalp={'markets':{'BTCUSDm':report}})
        def read(view):return server.dashboard_feed(reader,view)['scalp']['markets']['BTCUSDm']
        with patch.object(server,'premium',return_value=True),patch.object(server,'snapshot',dict(
                connection='connected',account=dict(account=1,server='Demo',connected=True))):
            self.assertEqual(set(read('scalp')),{'trace','regime'})
            self.assertEqual(set(read('accountTrades')),{'regime'})
            self.assertEqual(set(read('trendline')),{'trendline'})
            self.assertEqual(set(read('instant')),{'triangle_levels'})
            self.assertEqual(len(read('')),4)
        with patch.object(server,'premium',return_value=False):
            self.assertEqual(read('trendline'),{})
            self.assertEqual(read('instant'),{})
        self.assertEqual(len(report),4)

    def test_assets(self):
        self.assertTrue(server.accepts_gzip('br, gzip;q=0.8'))
        self.assertFalse(server.accepts_gzip('gzip;q=0, br'))
        self.assertFalse(server.accepts_gzip(''))
        for name in ('dashboard.js','dashboard.html','aurum-bot.js'):
            path=server.ROOT/name
            packed=server.compressed_asset(path,path.stat().st_mtime_ns,path.stat().st_size)
            self.assertEqual(gzip.decompress(packed),path.read_bytes())
            self.assertLess(len(packed),path.stat().st_size)

    def test_dashboard_status_only_uses_current_account_settings(self):
        import json
        import threading
        from urllib.request import Request,urlopen
        state=dict(server.DEFAULT,instant_demo_ledger={'old':{}},
                   scalp_last_attempt={'Demo:42':{'status':'test'},'Other:1':{}})
        with patch.multiple(server,state=state,TOKEN='local-test',
                            snapshot=dict(account=dict(server='Demo',account=42)),
                            paired_controls=Mock(return_value={}),scalp_access=Mock(return_value={}),
                            uno_paper_status=Mock(return_value={})):
            with server.ThreadingHTTPServer(('127.0.0.1',0),server.Handler) as http:
                threading.Thread(target=http.serve_forever,daemon=True).start()
                def read(query):
                    request=Request('http://127.0.0.1:%s/api/status%s'%(http.server_port,query),
                                    headers={'X-Admin-Token':server.TOKEN})
                    with urlopen(request,timeout=3) as response:return json.load(response)['settings']
                try:
                    small=read('?view=dashboard')
                    self.assertNotIn('instant_demo_ledger',small)
                    self.assertEqual(set(small['scalp_last_attempt']),{'Demo:42'})
                    self.assertEqual(small['armed'],state['armed'])
                    self.assertIn('instant_demo_ledger',read(''))
                finally:http.shutdown()

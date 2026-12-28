import tempfile,unittest
from pathlib import Path
from peer import Client,Worker,scan
from wifi import local

class Pairing(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.accepted=[]
        self.server=Worker(('127.0.0.1',0),self.root/'cache',None,lambda data:'online',
                           approve=lambda ip:self.accepted.append(ip) or True)
        self.addCleanup(self.server.close)
        self.invite=self.server.invite
        self.address='127.0.0.1:'+str(self.server.server_port)

    def test_single_device(self):
        c=Client(self.address,self.invite)
        self.assertEqual(c.call('status'),'online')
        self.assertEqual(c.call('status'),'online')
        with self.assertRaises(PermissionError):Client(self.address,self.invite).call('status')
        self.assertEqual(self.accepted,['127.0.0.1'])
        self.assertFalse(self.server.invite)

    def test_expired(self):
        self.server.pair_expiry=0
        with self.assertRaises(PermissionError):Client(self.address,self.invite).call('status')
        self.assertFalse(self.accepted)

    def test_decline(self):
        self.server.approve=lambda ip:False
        with self.assertRaises(PermissionError):Client(self.address,self.invite).call('status')
        self.assertIsNone(self.server.bound_peer)

    def test_project_filter(self):
        base=self.root/'src'
        (base/'.git').mkdir(parents=True)
        for f in ['.git/config','.env','asset.key','private.PFX','run.cmd','a.blend','b.png']:
            (base/f).write_text('test')
        self.assertEqual(set(scan(base,True)),{'a.blend','b.png'})
        self.assertTrue(local('192.168.1.2'))
        self.assertFalse(local('0.0.0.0'))
        self.assertFalse(local('8.8.8.8'))

class ControlBoundary(unittest.TestCase):
    def test_paired_control(self):
        with tempfile.TemporaryDirectory() as folder:
            calls=[]
            worker=Worker(('127.0.0.1',0),Path(folder),None,calls.append,approve=lambda ip:True)
            try:
                client=Client('127.0.0.1:'+str(worker.server_port),worker.invite)
                for action in ('cmd','shell','terminal','log_path','result_path','unknown'):
                    with self.assertRaises(ValueError):client.call('control',action=action,id='')
                with self.assertRaises(ValueError):client.call('control',action='start',id='',cmd='test')
                with self.assertRaises(ValueError):client.call('cmd')
                self.assertEqual(calls,[])
                client.call('control',action='pause',id='')
                self.assertEqual(len(calls),1)
            finally:worker.close()

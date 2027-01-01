import tempfile,time,unittest
from pathlib import Path
from peer import Controller,Worker,scan
from wifi import local

def request(test,root,submit,approve=lambda ip:True,shared=None,hub=None):
    if not hub:
        hub=Controller('127.0.0.1',0)
        test.addCleanup(hub.close)
    previous=set(hub.requests())
    worker=Worker(hub.address,root,shared,submit,approve=approve,name='Laptop')
    test.addCleanup(worker.close)
    deadline=time.monotonic()+4
    while time.monotonic()<deadline:
        incoming=set(hub.requests())-previous
        if incoming and worker.code:return worker,incoming.pop()
        time.sleep(.01)
    test.fail(worker.error or 'No pending receiver')

def paired(test,root,submit,shared=None):
    worker,client=request(test,root,submit,shared=shared)
    client.pair(worker.code)
    return worker,client

class Pairing(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.accepted=[]
        self.server,self.c=request(self,self.root/'cache',lambda data:'online',
                                   lambda ip:self.accepted.append(ip) or True)

    def test_single_device(self):
        code=self.server.code
        with self.assertRaises(PermissionError):self.c.call('status')
        self.c.pair(code[:4]+'-'+code[4:])
        self.assertEqual(self.c.call('status'),'online')
        self.assertEqual(self.c.call('status'),'online')
        with self.assertRaises(PermissionError):self.c.pair(code)
        self.assertEqual(self.accepted,['127.0.0.1'])
        self.assertFalse(self.server.code)
        self.assertFalse(self.c.hub.requests())

    def test_expired(self):
        self.c.expires=0
        with self.assertRaises(TimeoutError):self.c.pair(self.server.code)
        self.assertFalse(self.accepted)

    def test_decline(self):
        self.server.approve=lambda ip:False
        with self.assertRaises(PermissionError):self.c.pair(self.server.code)
        self.assertIsNone(self.server.bound_peer)

    def test_cancel_before_pairing(self):
        self.server.close()
        deadline=time.monotonic()+2
        while self.c.hub.requests() and time.monotonic()<deadline:time.sleep(.01)
        self.assertFalse(self.c.hub.requests())
        self.assertFalse(self.accepted)

    def test_wrong_code(self):
        wrong='00000000' if self.server.code!='00000000' else '11111111'
        for _ in range(3):
            with self.assertRaises(PermissionError):self.c.pair(wrong)
        self.assertFalse(self.accepted)
        self.assertFalse(self.c.hub.requests())

    def test_same_ip_distinct_sessions(self):
        w,c=request(self,self.root/'other',lambda data:'other',hub=self.c.hub)
        self.assertNotEqual(self.c.address,c.address)
        self.assertEqual(len(self.c.hub.requests()),2)
        self.c.pair(self.server.code)
        c.pair(w.code)
        self.c.close()
        with self.assertRaises(PermissionError):self.c.call('status')
        self.assertEqual(c.call('status'),'other')
        self.c.hub.close()
        with self.assertRaises(PermissionError):c.call('status')

    def test_project_filter(self):
        base=self.root/'src'
        (base/'.git').mkdir(parents=True)
        for f in ['.git/config','.env','asset.key','private.PFX','run.cmd','a.blend','b.png']:
            (base/f).write_text('test')
        self.assertEqual(set(scan(base,True)),{'a.blend'})
        self.assertTrue(local('192.168.1.2'))
        self.assertFalse(local('0.0.0.0'))
        self.assertFalse(local('8.8.8.8'))

class ControlBoundary(unittest.TestCase):
    def test_paired_control(self):
        with tempfile.TemporaryDirectory() as folder:
            calls=[]
            worker,client=paired(self,Path(folder),calls.append)
            try:
                for action in ('cmd','shell','terminal','log_path','result_path','unknown'):
                    with self.assertRaises(ValueError):client.call('control',action=action,id='')
                with self.assertRaises(ValueError):client.call('control',action='start',id='',cmd='test')
                with self.assertRaises(ValueError):client.call('cmd')
                self.assertEqual(calls,[])
                client.call('control',action='pause',id='')
                self.assertEqual(len(calls),1)
            finally:worker.close()

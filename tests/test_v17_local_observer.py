import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from scripts.v17_local_observer import DemoStream, handler_for


class ObserverTests(unittest.TestCase):
    def test_replay_and_reject_research(self):
        stream=DemoStream()
        with self.assertRaises(ValueError): stream.publish({'mode':'REAL'})
        for i in range(3): stream.publish({'mode':'DEMO','step':i})
        self.assertEqual([i for i,_ in stream.batch(1,0)], [2,3])
        with self.assertRaises(ValueError): stream.batch(4,0)

    def test_actual_http_sse_resume(self):
        stream=DemoStream()
        stream.publish({'mode':'DEMO','step':0})
        stream.publish({'mode':'DEMO','step':1})
        server=ThreadingHTTPServer(('127.0.0.1',0),handler_for(stream))
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            url=f'http://127.0.0.1:{server.server_port}'
            with urllib.request.urlopen(url,timeout=3) as response:
                self.assertIn('DEMO',response.read().decode())
            req=urllib.request.Request(url+'/events',headers={'Last-Event-ID':'1'})
            with urllib.request.urlopen(req,timeout=3) as response:
                self.assertEqual(response.headers['Content-Type'],'text/event-stream; charset=utf-8')
                lines=[response.readline().decode() for _ in range(4)]
                self.assertIn('id: 2\n',lines)
                self.assertTrue(any('"step": 1' in line for line in lines))
        finally:
            server.shutdown();server.server_close();thread.join()


if __name__=='__main__': unittest.main()

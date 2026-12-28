import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
import blender_discovery as bd


class DiscoveryTests(unittest.TestCase):
    def test_numeric_order_and_upgrade(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = []
            for name in ('Blender 5.9','Blender 5.10','Blender 6.0 Beta','Blender 5.10.1'):
                p = Path(tmp)/name/'blender.exe'
                p.parent.mkdir()
                p.touch()
                paths.append(p)
            versions = dict(zip(paths,[(5,9,0),(5,10,0),(6,0,0),(5,10,1)]))
            with patch.object(bd,'version',side_effect=versions.get):
                found = bd.discover(paths+paths)
            self.assertEqual([v for v,p in found],[(5,10,1),(5,10,0),(5,9,0)])
            self.assertEqual(bd.recommendation(str(paths[0]),found,''),'upgrade')
            self.assertIsNone(bd.recommendation(str(paths[-1]),found,''))
            self.assertIsNone(bd.recommendation(str(paths[0]),found,'Blender 5.10.1'))
            self.assertEqual(bd.recommendation(str(paths[0]),found,'Blender 5.10.0'),'upgrade')
            self.assertEqual(bd.recommendation(str(paths[0])+'missing',found,''),'missing')
            self.assertIsNone(bd.recommendation(str(paths[2]),found,''))

    def test_portable_and_empty(self):
        self.assertIsNone(bd.recommendation('',[],''))
        self.assertEqual(bd.recommendation('',[((5,3,1),'C:/Downloads/blender/blender.exe')],''),'confirm')
        self.assertEqual(bd.recommendation('',[((5,3,1),'C:/Steam/blender/blender.exe')],''),'first')


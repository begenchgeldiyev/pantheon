from base64 import b64decode
from io import BytesIO
from pathlib import Path
import shutil
import subprocess
import sysconfig
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image
from hestia_media import extract


LIMITS=dict(bytes=1000000,pages=2,pixels=2000000,frames=2,duration=15,seconds=15,retention=3600)


def image(fmt='PNG'):
    out=BytesIO()
    Image.new('RGB',(90,60),'red').save(out,fmt)
    return out.getvalue()


def decode(data,mime,**overrides):
    return extract(BytesIO(data),dict(LIMITS,mime=mime,**overrides))


class SandboxTest(unittest.TestCase):
    def test_ubuntu_codec_libraries_load_without_host_etc(self):
        # A static build of ffprobe would mask broken Ubuntu loader links.
        abi=sysconfig.get_config_var('MULTIARCH')
        for lib in ('blas','lapack'):
            path=Path(f'/usr/lib/{abi}/lib{lib}.so.3')
            if not path.is_symlink() or path.readlink().parent!=Path('/etc/alternatives'):
                self.skipTest('no Ubuntu BLAS/LAPACK alternatives')
        with tempfile.TemporaryDirectory() as root:
            probe=Path(root)/'probe.py'
            probe.write_text('''from ctypes import CDLL
from pathlib import Path
import json
try:
    CDLL('libblas.so.3')
    CDLL('liblapack.so.3')
except OSError as error:
    print(json.dumps(str(error)))
    raise SystemExit
print(json.dumps(sorted(str(p) for p in Path('/etc').rglob('*'))))
''')
            with patch('hestia_media.__file__',str(probe)):
                visible=decode(b'OggS','audio/ogg')
        self.assertEqual(visible,['/etc/alternatives',f'/etc/alternatives/libblas.so.3-{abi}',
                                  f'/etc/alternatives/liblapack.so.3-{abi}'])


class MediaTest(unittest.TestCase):
    def test_reject_mislabelled_and_oversize(self):
        for data,mime,limits in [(image(),'image/jpeg',{}),(image(),'image/png',dict(bytes=20)),
                                  (image(),'image/png',dict(pixels=10)),(image()[:25],'image/png',{}),
                                  (b'%PDF-invalid','application/pdf',{}),(b'x','text/html',{})]:
            with self.assertRaises(ValueError):
                decode(data,mime,**limits)

    def test_verified_image_and_scan(self):
        for fmt,mime in [('PNG','image/png'),('JPEG','image/jpeg'),('PDF','application/pdf')]:
            item=decode(image(fmt),mime)
            self.assertEqual(len(item['images']),1)
            frame=Image.open(BytesIO(b64decode(item['images'][0]['data'])))
            self.assertGreater(frame.getpixel((20,20))[0],220)

    def test_text_must_not_hide_a_binary_media_type(self):
        with self.assertRaises(ValueError):
            decode(b'%PDF-1.4\n%%EOF','text/plain')

    def test_text_pdf_and_page_bound(self):
        out=BytesIO()
        im=Image.new('RGB',(80,80),'white')
        im.save(out,'PDF',save_all=True,append_images=[im])
        with self.assertRaises(ValueError):
            decode(out.getvalue(),'application/pdf',pages=1)
        pdf=b'''%PDF-1.4
1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj
2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj
3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Contents 4 0 R /Resources << /Font << /F 5 0 R >> >> >> endobj
4 0 obj << /Length 40 >> stream
BT /F 16 Tf 20 100 Td (TICKET) Tj ET
endstream endobj
5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj
trailer << /Root 1 0 R /Size 6 >>
%%EOF'''
        self.assertIn('TICKET',decode(pdf,'application/pdf')['text'])

    def test_voice_and_sampled_video(self):
        self.assertTrue(shutil.which('ffmpeg') and shutil.which('ffprobe'))
        sound=['-f','lavfi','-i','sine=frequency=600:duration=2']
        for video in (False,True):
            picture=['-f','lavfi','-i','color=blue:s=64x64:d=2'] if video else []
            encode=['-c:v','libx264','-c:a','aac','-movflags','frag_keyframe+empty_moov','-f','mp4'] if video else ['-c:a','libopus','-f','ogg']
            data=subprocess.check_output(['ffmpeg','-v','error',*picture,*sound,*encode,'pipe:1'])
            mime='video/mp4' if video else 'audio/ogg'
            item=decode(data,mime)
            self.assertGreater(len(b64decode(item['audio'])),16000)
            if video:
                self.assertTrue(item['sampled'])
                self.assertEqual(len(item['images']),2)
                self.assertGreater(item['images'][1]['at'],0)
                self.assertGreater(Image.open(BytesIO(b64decode(item['images'][0]['data']))).getpixel((20,20))[2],220)
            with self.assertRaises(ValueError):
                decode(data,mime,duration=1)

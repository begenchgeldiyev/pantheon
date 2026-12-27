"""Decode an individual trusted upload inside a disposable, offline worker."""
from base64 import b64encode
from io import BytesIO
import json
import math
from pathlib import Path
import re
import resource
import shutil
import subprocess
import sys
import sysconfig
import tempfile
from typing import BinaryIO


MAXIMUM=dict(bytes=32*1024*1024,pages=12,pixels=20000000,frames=12,duration=900,seconds=60,retention=604800)
TOOLS=('bwrap','pdfinfo','pdftotext','pdftoppm','ffprobe','ffmpeg')


def inventory():
    paths={name:shutil.which(name) for name in TOOLS}
    if not all(paths.values()):
        raise ValueError('missing media codec')
    return paths


def extract(stream: BinaryIO, limits: dict) -> dict:
    if set(limits)!={*MAXIMUM,'mime'} or any(type(limits[k]) is not int or not 1<=limits[k]<=maximum
                                             for k,maximum in MAXIMUM.items()):
        raise ValueError('invalid media bounds')
    data=stream.read(limits['bytes']+1)
    if not data or len(data)>limits['bytes']:
        raise ValueError('invalid size')
    paths=inventory()
    with tempfile.TemporaryDirectory() as root, tempfile.TemporaryFile() as output:
        source=Path(root)/'input'
        source.write_bytes(data)
        argv=[paths['bwrap'],'--unshare-all','--die-with-parent','--new-session','--clearenv',
              '--ro-bind','/usr/lib','/usr/lib','--ro-bind','/usr/lib64','/usr/lib64',
              '--symlink','usr/lib','/lib','--symlink','usr/lib64','/lib64',
              '--ro-bind','/usr/share','/usr/share','--ro-bind','/usr/bin/python3','/usr/bin/python3',
              '--ro-bind',str(Path(__file__).resolve()),'/worker.py','--ro-bind',str(source),'/input',
              '--dev','/dev','--proc','/proc','--tmpfs','/tmp','--chdir','/tmp','--setenv','PATH','/usr/bin']
        if limits['mime'] in ('audio/ogg','video/mp4'):
            # Ubuntu's FFmpeg dependencies cross /etc/alternatives. Recreate
            # only these links into the read-only library tree, never mount /etc.
            abi=sysconfig.get_config_var('MULTIARCH')
            for lib in ('blas','lapack'):
                soname=f'lib{lib}.so.3'
                argv.extend(['--symlink',f'/usr/lib/{abi}/{lib}/{soname}',f'/etc/alternatives/{soname}-{abi}'])
        for name,path in paths.items():
            if name!='bwrap':
                argv.extend(['--ro-bind',path,'/usr/bin/'+name])
        try:
            subprocess.run([*argv,'/usr/bin/python3','-I','/worker.py',json.dumps(limits)],check=True,
                           stdin=subprocess.DEVNULL,stderr=subprocess.DEVNULL,stdout=output,timeout=limits['seconds'])
            output.seek(0)
            return json.load(output)
        except (OSError,subprocess.SubprocessError,json.JSONDecodeError) as error:
            raise ValueError('unreadable media') from error


def _encoded(data):
    if not data:
        raise ValueError('empty output')
    return b64encode(data).decode('ascii')


def _run(*args):
    return subprocess.check_output(args,stdin=subprocess.DEVNULL)


def _image(stream,limits):
    from PIL import Image
    Image.MAX_IMAGE_PIXELS=limits['pixels']
    with Image.open(stream,formats=('JPEG','PNG','WEBP')) as im:
        if im.width*im.height>limits['pixels'] or getattr(im,'is_animated',False):
            raise ValueError('image bounds')
        if limits['mime'].startswith('image/') and Image.MIME[im.format]!=limits['mime']:
            raise ValueError('incorrect format')
        im.thumbnail((1400,1400))
        output=BytesIO()
        im.convert('RGB').save(output,'JPEG',quality=85)
        return _encoded(output.getvalue())


def _pdf(limits):
    info=_run('pdfinfo','/input')
    count=int(re.search(rb'(?m)^Pages:\s+(\d+)',info)[1])
    if not 1<=count<=limits['pages']:
        raise ValueError('page bounds')
    size=min(1300,math.isqrt(limits['pixels']))
    text=_run('pdftotext','-enc','UTF-8','/input','-').decode()[:32000]
    frames=[]
    for page in range(1,count+1):
        raw=_run('pdftoppm','-f',str(page),'-l',str(page),'-singlefile','-scale-to',str(size),'-jpeg','/input')
        frames.append(dict(page=page,data=_image(BytesIO(raw),limits)))
    return dict(text=text,images=frames)


def _av(limits):
    video=limits['mime']=='video/mp4'
    fmt='mov' if video else 'ogg'
    options=['-v','error','-protocol_whitelist','file,pipe','-f',fmt]
    info=json.loads(_run('ffprobe',*options,'-show_streams','-show_format','-of','json','/input'))
    duration=float(info['format']['duration'])
    streams={s['codec_type']:s for s in info['streams']}
    if (len(streams)!=len(info['streams']) or not 0<duration<=limits['duration'] or
            set(streams) not in ([{'video'},{'video','audio'}] if video else [{'audio'}])):
        raise ValueError('invalid streams')
    images=[]
    if video:
        track=streams['video']
        if track['codec_name'] not in ('h264','hevc','av1') or not 0<track['width']*track['height']<=limits['pixels']:
            raise ValueError('invalid video')
        for index in range(limits['frames']):
            at=index*duration/limits['frames']
            frame=_run('ffmpeg',*options,'-threads','1','-i','/input','-ss',str(at),'-frames:v','1',
                       '-an','-f','image2pipe','-vcodec','mjpeg','pipe:1')
            if frame:
                images.append(dict(at=round(at*1000),data=_image(BytesIO(frame),limits)))
        if not images:
            raise ValueError('missing frame')
    item=dict(images=images,sampled=video)
    if 'audio' in streams:
        if streams['audio']['codec_name'] not in ('aac','opus','vorbis'):
            raise ValueError('unexpected audio')
        audio=_run('ffmpeg',*options,'-threads','1','-i','/input','-vn','-t',str(limits['duration']),
                   '-ac','1','-ar','16000','-f','wav','pipe:1')
        item['audio']=_encoded(audio)
    return item


def _worker(limits):
    for kind,bound in [(resource.RLIMIT_AS,1024**3),(resource.RLIMIT_FSIZE,64*1024**2),
                       (resource.RLIMIT_CPU,limits['seconds']),(resource.RLIMIT_NOFILE,64)]:
        resource.setrlimit(kind,(bound,bound))
    mime=limits['mime']
    with open('/input','rb') as stream:
        header=stream.read(12)
    if mime in ('image/jpeg','image/png','image/webp'):
        return dict(images=[dict(data=_image('/input',limits))])
    if mime=='application/pdf' and header.startswith(b'%PDF-'):
        return _pdf(limits)
    if (mime=='audio/ogg' and header.startswith(b'OggS')) or (mime=='video/mp4' and header[4:8]==b'ftyp'):
        return _av(limits)
    if mime=='text/plain' and not header.startswith((b'%PDF-',b'OggS',b'RIFF')):
        text=Path('/input').read_text(encoding='utf-8')
        if '\x00' not in text and text.strip():
            return dict(text=text[:32000],images=[])
    raise ValueError('unknown media')


if __name__=='__main__':
    print(json.dumps(_worker(json.loads(sys.argv[1]))))

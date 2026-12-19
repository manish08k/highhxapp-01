"""Owner-only portable UTF-8 documents within a validated note folder."""
from hashlib import sha256
import os
from pathlib import Path
import stat
import tempfile

LIMIT = 2_000_000


def valid(name):
    return (isinstance(name,str) and name.lower().endswith('.txt') and 4<len(name)
            and len(name.encode('utf-8'))<=220 and name.isprintable()
            and name[0] not in '. ' and not any(c in name for c in '/\\:*?"<>|'))


def read(path):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as stream:
        info=os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:
            raise ValueError('Choose a regular text file without links.')
        raw=stream.read(LIMIT+1)
    if len(raw)>LIMIT or b'\0' in raw:
        raise ValueError('Choose UTF-8 text up to 2 MB.')
    return raw,stat.S_IMODE(info.st_mode)&0o777


def document(folder: Path, data: dict):
    op=data.get('op')
    if op=='list':
        return {'files':sorted((p.name for p in folder.iterdir() if valid(p.name)
                                and not p.is_symlink() and p.is_file()),key=str.casefold)}
    name=data.get('name')
    if not valid(name) or op not in ('read','save'):
        raise ValueError('Choose a valid .txt filename.')
    path=folder/name
    base=data.get('base')
    raw=b''
    mode=0o600
    if op=='read' or base is not None:
        try:
            raw,mode=read(path)
        except OSError:
            raise ValueError('File unavailable. Reload or save a copy.') from None
        if op=='read':
            return {'content':raw.decode('utf-8-sig'),'base':sha256(raw).hexdigest()}
        if sha256(raw).hexdigest()!=base:
            raise ValueError('File changed on disk. Save a copy or reload.')
    content=data.get('content')
    if not isinstance(content,str) or '\0' in content:
        raise ValueError('Expected plain text.')
    if b'\r\n' in raw and b'\n' not in raw.replace(b'\r\n',b''):
        content=content.replace('\r\n','\n').replace('\n','\r\n')
    out=content.encode('utf-8-sig' if raw.startswith(b'\xef\xbb\xbf') else 'utf-8')
    if len(out)>LIMIT:
        raise ValueError('Text exceeds 2 MB.')
    fd,temp=tempfile.mkstemp(dir=folder,prefix='.text-')
    try:
        with os.fdopen(fd,'wb') as stream:
            os.fchmod(fd,mode)
            stream.write(out)
            stream.flush()
            os.fsync(fd)
        if base is None:
            try:
                os.link(temp,path)
            except FileExistsError:
                raise ValueError('File exists. Choose another name or open it first.') from None
        else:
            if read(path)[0]!=raw:
                raise ValueError('File changed during save. Save a copy.')
            os.replace(temp,path)
    finally:
        Path(temp).unlink(missing_ok=True)
    return {'base':sha256(out).hexdigest()}

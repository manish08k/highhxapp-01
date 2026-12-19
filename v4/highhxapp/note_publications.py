"""Explicit read-only snapshots. No filesystem access from the reader endpoint."""
from hashlib import sha256
import hmac
import re
import secrets
from time import time

from .book_markup import ChapterMarkup, safe_xml, web_link

SCHEMA = ("""CREATE TABLE note_publications(
    slug TEXT PRIMARY KEY, title TEXT NOT NULL, source TEXT NOT NULL, body TEXT NOT NULL,
    credential TEXT, created INTEGER NOT NULL, expires INTEGER NOT NULL)""",
    "CREATE INDEX publication_expiry ON note_publications(expires)")


def snapshot(content):
    if not isinstance(content,str) or not content.strip() or len(content.encode())>524288:
        raise ValueError('Publish nonempty notes up to 512 KiB.')
    title,_,body=content.partition('\n')
    if len(title)>250 or not title.strip():
        raise ValueError('Start the note with a title of up to 250 characters.')
    def image(*args):
        raise ValueError('Attachments excluded.')
    def link(source,target,wiki):
        return None if wiki else web_link(target)
    rendered=ChapterMarkup('',body,image,link).render()
    return title,'<h1>'+safe_xml(title)+'</h1>'+rendered


def manage(db,data,origin,notes):
    now=int(time())
    db.execute('DELETE FROM note_publications WHERE expires<=?',(now,))
    action=data.get('op')
    if action=='list':
        rows=db.execute("""SELECT slug,title,source,created,expires,credential IS NOT NULL AS private
            FROM note_publications ORDER BY created DESC""")
        return {'origin':origin,'items':[dict(row) for row in rows]}
    if action=='remove':
        slug=data.get('slug')
        if not isinstance(slug,str) or not db.execute('DELETE FROM note_publications WHERE slug=?',(slug,)).rowcount:
            raise ValueError('Publication expired or already removed.')
        return {'ok':True}
    if action not in ('preview','publish') or not isinstance(data.get('path'),str):
        raise ValueError('Choose a note to publish.')
    note=notes.load(data['path'])
    title,html=snapshot(note.body)
    version=sha256(html.encode()).hexdigest()
    if action=='preview':
        return {'html':html,'version':version}
    if not origin or data.get('origin')!=origin or data.get('version')!=version:
        raise ValueError('Check the publishing address and preview the saved note again.')
    days=data.get('days')
    private=data.get('private')
    if type(days) is not int or not 1<=days<=365 or type(private) is not bool:
        raise ValueError('Choose visibility and a lifetime of 1 to 365 days.')
    if db.execute('SELECT count(*) FROM note_publications').fetchone()[0]>=500:
        raise ValueError('Remove old publications before creating more.')
    slug=secrets.token_urlsafe(18)
    secret=secrets.token_urlsafe(32) if private else ''
    digest=sha256(secret.encode()).hexdigest() if private else None
    db.execute('INSERT INTO note_publications VALUES(?,?,?,?,?,?,?)',
               (slug,title,data['path'],html,digest,now,now+days*86400))
    return {'url':origin+'/read/'+slug+('#'+secret if secret else '')}


def retrieve(db,slug,token=''):
    if not re.fullmatch(r'[A-Za-z0-9_-]{24}',slug):
        return None
    row=db.execute('SELECT credential,body FROM note_publications WHERE slug=? AND expires>?',
                   (slug,int(time()))).fetchone()
    if not row or (row[0] and not hmac.compare_digest(row[0],sha256(token.encode()).hexdigest())):
        return None
    return row[1]
